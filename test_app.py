import tempfile
import sqlite3
import unittest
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
            with sqlite3.connect(path) as con:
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

if __name__ == "__main__":
    unittest.main()
