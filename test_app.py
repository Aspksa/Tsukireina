import tempfile
import sqlite3
import unittest
from unittest.mock import patch
from pathlib import Path
import app

class DatabaseTests(unittest.TestCase):
    def test_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"test.sqlite3"
            app.init_db(path)
            self.assertEqual(app.snapshot(path)["total"], 0)
            rid = app.add_record({"sector":"Память","title":"Тест","body":"Данные"},path)
            app.init_db(path)
            result=app.snapshot(path)
            self.assertEqual(result["total"],1)
            self.assertEqual(result["nodes"][0]["id"],rid)
            self.assertEqual(result["nodes"][0]["title"],"Тест")
            with self.assertRaises(ValueError):
                app.add_record({"sector":"invalid","title":"Test"},path)

    def test_migration_clusters_links_activity(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"old.sqlite3"
            with app.database(path) as con:
                con.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, sector TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
                con.execute("INSERT INTO records(sector,title) VALUES('Память','Старая')")
            app.init_db(path)
            app.init_db(path)
            b=app.add_record({"sector":"Знания","title":"Новая","cluster":"Python"},path)
            self.assertEqual(app.snapshot(path)["total"],2)
            self.assertEqual(app.node_page("Память","Общее",path=path)["nodes"][0]["id"],1)
            self.assertEqual(app.node_page("Знания","Python",path=path)["nodes"][0]["id"],b)
            app.link_records(1,b,path)
            app.link_records(b,1,path)
            self.assertEqual(len(app.snapshot(path)["links"]),1)
            row=app.read_record(b,path)
            self.assertEqual(row["read_count"],1)
            self.assertEqual(row["related"],[1])
            self.assertEqual(app.read_record(b,path)["read_count"],2)
            with self.assertRaises(ValueError):
                app.link_records(1,1,path)
            with self.assertRaises(ValueError):
                app.link_records(1,999,path)
            with self.assertRaises(ValueError):
                app.add_record({"sector":"Память","title":"x","cluster":""},path)

    def test_large_sector_and_paging(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"large.sqlite3"
            app.init_db(path)
            with app.database(path) as con:
                con.executemany("INSERT INTO records(sector,title) VALUES (?,?)",
                                [("Память",str(i)) for i in range(3000)])
            app.add_record({"sector":"Опыт","title":"Other"},path)
            data=app.snapshot(path)
            self.assertEqual(data["total"],3001)
            self.assertEqual(len(data["nodes"]),501)
            self.assertEqual(len(app.node_page("Память",offset=2000,path=path)["nodes"]),1000)
            self.assertEqual(len(app.node_page("Память",offset=3000,path=path)["nodes"]),0)

    def test_activity_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"history.sqlite3"
            app.init_db(path)
            a=app.add_record({"sector":"Память","title":"A"},path)
            b=app.add_record({"sector":"Знания","title":"B"},path)
            app.read_record(a,path)
            app.link_records(a,b,path)
            app.link_records(a,b,path)
            app.init_db(path)
            result=app.history(path)
            self.assertEqual(len(result["recent"]),4)
            self.assertEqual(result["activity"]["Память"],3)
            self.assertEqual(sum(r["count"] for r in result["days"]),4)
            self.assertEqual(app.snapshot(path)["sectors"][0]["activity"],3)

    def test_settings_and_search(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"settings.sqlite3"
            app.init_db(path)
            self.assertIsNone(app.load_settings(path))
            options={"mode":"hex","theme":"paper","grouping":"cluster","rotation":0,"attraction":1.5,"clusterSize":1.2,"labels":False}
            self.assertEqual(app.save_settings(options,path),options)
            app.init_db(path)
            self.assertEqual(app.load_settings(path),options)
            with self.assertRaises(ValueError):
                app.save_settings({"mode":"invalid"},path)
            with self.assertRaises(ValueError):
                app.save_settings({"rotation":True},path)
            rid=app.add_record({"sector":"Память","title":"Старая запись","body":"УНИКАЛЬНЫЙ текст","cluster":"Папка"},path)
            with app.database(path) as con:
                con.executemany("INSERT INTO records(sector,title) VALUES (?,?)",[("Опыт","Другая запись") for _ in range(600)])
            result=app.search_records("уникальный",path=path)
            self.assertEqual(result["total"],1)
            self.assertEqual(result["nodes"][0]["id"],rid)
            self.assertEqual(app.search_records("пАПКА",path=path)["total"],1)
            self.assertEqual(app.search_records("другая",50,path)["offset"],50)
            self.assertEqual(len(app.search_records("другая",50,path)["nodes"]),50)
            self.assertEqual(app.search_records("%",path=path)["total"],0)
            with self.assertRaises(ValueError):
                app.search_records("",path=path)

    def test_deep_atlas_jobs_and_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"deep.sqlite3"
            app.init_db(path)
            a=app.add_record({"sector":"Документы","title":"Текст","cluster":"Папка","body":"Привет"},path)
            snap=app.snapshot(path)
            self.assertEqual(len(snap["jobs"]),2)
            self.assertTrue(all(not j["enabled"] for j in snap["jobs"]))
            self.assertEqual(snap["nodes"][0]["size_bytes"],len("Привет".encode("utf-8")))
            self.assertEqual(snap["nodes"][0]["modified"],snap["nodes"][0]["created"])
            self.assertFalse(app.run_due_job(path))
            app.configure_job({"id":"integrity","enabled":True},path)
            self.assertTrue(app.run_due_job(path))
            self.assertEqual(next(j for j in app.snapshot(path)["jobs"] if j["id"]=="integrity")["status"],"ok")
            app.configure_job({"id":"backup","enabled":True},path)
            self.assertTrue(app.run_due_job(path))
            backup=path.parent/"backups"/"latest.sqlite3"
            self.assertTrue(backup.exists())
            self.assertEqual(app.snapshot(backup)["total"],1)
            self.assertEqual(len(app.snapshot(path)["notices"]),2)
            app.configure_job({"id":"backup","enabled":False},path)
            self.assertFalse(app.run_due_job(path))
            with self.assertRaises(ValueError):
                app.configure_job({"id":"unknown","enabled":True},path)
            app.save_settings({"mode":"command"},path)
            self.assertEqual(app.load_settings(path)["mode"],"command")

    def test_precision_camera_and_10000_records(self):
        import time
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"precision.sqlite3"
            app.init_db(path)
            app.save_camera({"mode":"rings","zoom":3.25,"x":12.5,"y":-80},path)
            app.save_camera({"mode":"hex","zoom":2,"x":0,"y":5},path)
            app.init_db(path)
            self.assertEqual(app.load_camera(path)["rings"],{"zoom":3.25,"x":12.5,"y":-80})
            self.assertEqual(app.load_camera(path)["hex"]["zoom"],2)
            with self.assertRaises(ValueError):
                app.save_camera({"mode":"rings","zoom":21,"x":0,"y":0},path)
            with app.database(path) as con:
                con.executemany("INSERT INTO records(sector,title,cluster) VALUES(?,?,?)",
                    [("Память",f"Record {i}","Bulk") for i in range(10000)])
            start=time.perf_counter()
            snap=app.snapshot(path)
            self.assertEqual(snap["total"],10000)
            self.assertEqual(len(snap["nodes"]),500)
            located=app.locate_record(1,path)
            self.assertEqual(located["offset"],9000)
            self.assertIn(1,[r["id"] for r in located["nodes"]])
            self.assertEqual(len(located["nodes"]),1000)
            self.assertEqual(app.search_records("Record 9999",path=path)["total"],1)
            elapsed=time.perf_counter()-start
            print(f"10k records snapshot+locate+search: {elapsed:.3f}s")
            self.assertLess(elapsed,10)

    def test_neural_50000(self):
        import time
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"neural.sqlite3"
            app.init_db(path)
            app.create_sector("Новый",path)
            ids=[app.add_record({"sector":"Новый","title":f"Узел {i}"},path) for i in range(4)]
            for a,b in zip(ids,ids[1:]):
                app.link_records(a,b,path,kind="dependency",weight=4)
            app.pin_record({"id":ids[0],"enabled":True,"x":300,"y":400},path)
            app.init_db(path)
            data=app.neighborhood(ids[0],3,path)
            self.assertEqual(len(data["nodes"]),4)
            self.assertEqual(max(n["depth"] for n in data["nodes"]),3)
            self.assertEqual(len(app.neighborhood(ids[0],1,path)["nodes"]),2)
            self.assertEqual(data["links"][0]["weight"],4)
            self.assertEqual(data["links"][0]["kind"],"dependency")
            self.assertEqual(app.snapshot(path)["pins"][0]["record_id"],ids[0])
            self.assertIn("Новый",[s["name"] for s in app.snapshot(path)["sectors"]])
            with app.database(path) as con:
                con.executemany("INSERT INTO records(sector,title,cluster) VALUES(?,?,?)",
                    [(app.SECTORS[i%10],f"Bulk {i}","Bulk") for i in range(50000)])
            start=time.perf_counter()
            for _ in range(20):
                snap=app.snapshot(path)
                self.assertEqual(snap["total"],50004)
                self.assertLessEqual(len(snap["nodes"]),5000)
                self.assertEqual(app.search_records("Bulk 49999",path=path)["total"],1)
                self.assertEqual(len(app.neighborhood(ids[0],3,path)["nodes"]),4)
            elapsed=time.perf_counter()-start
            print(f"50k database, 20 snapshot/search/graph cycles: {elapsed:.3f}s")
            self.assertLess(elapsed,60)
            app.pin_record({"id":ids[0],"enabled":False},path)
            self.assertFalse(app.snapshot(path)["pins"])
            self.assertTrue(app.event_stream(0,path)["events"])
            project=app.add_record({"sector":"Проекты","title":"Проект"},path)
            app.read_record(project,path)
            self.assertEqual(app.project_history(project,path)["activity_24h"],2)

    def test_ultra_cache_and_100000(self):
        import time
        # Only the wall clock drives cache expiry. Keep perf_counter real.
        with tempfile.TemporaryDirectory() as directory, patch("app.time.time", return_value=time.time()) as clock:
            path=Path(directory)/"ultra.sqlite3"
            app.init_db(path)
            with app.database(path) as con:
                self.assertEqual(con.execute("PRAGMA journal_mode").fetchone()[0],"wal")
                con.executemany("INSERT INTO records(sector,title,cluster) VALUES(?,?,?)",
                    [(app.SECTORS[i%10],f"Ultra {i}","Bulk") for i in range(100000)])
            start=time.perf_counter()
            first=app.cached_status(path=path)
            cold=time.perf_counter()-start
            self.assertEqual(first["total"],100000)
            self.assertLessEqual(len(first["nodes"]),5000)
            start=time.perf_counter()
            for _ in range(100):
                self.assertTrue(app.cached_status(first["revision"],path)["unchanged"])
            warm=time.perf_counter()-start
            start=time.perf_counter()
            for _ in range(10):
                app.snapshot(path)
            full=time.perf_counter()-start
            print(f"100k: cold snapshot={cold:.4f}s, unchanged poll avg={warm/100:.6f}s, uncached snapshot avg={full/10:.4f}s")
            self.assertEqual(app.search_records("Ultra 99999",path=path)["total"],1)
            app.save_camera({"mode":"rings","zoom":20,"x":55,"y":-99},path)
            self.assertEqual(app.load_camera(path)["rings"]["zoom"],20)
            updated=app.cached_status(first["revision"],path)
            self.assertFalse(updated.get("unchanged",False))
            self.assertEqual(updated["camera"]["rings"]["zoom"],20)
            clock.return_value += 60
            refreshed = app.cached_status(updated["revision"], path)
            self.assertNotEqual(refreshed["revision"], updated["revision"])
            self.assertEqual(refreshed["total"], 100000)
            app.save_settings({"quality":"ultra","exportSize":"8k"},path)
            self.assertEqual(app.load_settings(path)["quality"],"ultra")
            app.add_record({"sector":"Память","title":"New"},path)
            self.assertEqual(app.cached_status(path=path)["total"],100001)

if __name__ == "__main__":
    unittest.main()
