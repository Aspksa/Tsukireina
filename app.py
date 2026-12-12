"""Tsukireina local atlas, Python 3.10+, no third-party dependencies."""
import cloud_chat
import contextlib
import json
import gzip
from collections import OrderedDict
import logging
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import time
import threading
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DB = DATA / "tsukireina.sqlite3"
STATE = DATA / "server.json"
SECTORS = ("Память", "Знания", "Навыки", "Опыт", "Личность", "Задачи",
           "Документы", "Проекты", "ВКонтакте", "Система")
TOKEN = secrets.token_urlsafe(32)
INSTANCE_ID = secrets.token_hex(12)
STARTED = time.time()

@contextlib.contextmanager
def database(path=None):
    con = sqlite3.connect(path or DB, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()

CHAT = cloud_chat.CloudChat(database, DATA)

def init_db(path=None):
    with database(path) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("BEGIN IMMEDIATE")
        cloud_chat.init_chat(con)
        con.execute("""CREATE TABLE IF NOT EXISTS records (
            id INTEGER PRIMARY KEY, sector TEXT NOT NULL, title TEXT NOT NULL,
            body TEXT NOT NULL DEFAULT '', created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        columns = {r["name"] for r in con.execute("PRAGMA table_info(records)")}
        for name, definition in (
            ("cluster", "TEXT NOT NULL DEFAULT 'Общее'"),
            ("read_count", "INTEGER NOT NULL DEFAULT 0"),
            ("last_read", "TEXT"),
        ):
            if name not in columns:
                con.execute(f"ALTER TABLE records ADD COLUMN {name} {definition}")
        con.execute("CREATE INDEX IF NOT EXISTS idx_sector ON records(sector,id)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_cluster ON records(sector,cluster,id)")
        con.execute("""CREATE TABLE IF NOT EXISTS record_links (
            source INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
            target INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
            PRIMARY KEY(source,target), CHECK(source < target)
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_link_target ON record_links(target)")
        columns={r["name"] for r in con.execute("PRAGMA table_info(record_links)")}
        if "kind" not in columns:
            con.execute("ALTER TABLE record_links ADD COLUMN kind TEXT NOT NULL DEFAULT 'related'")
        if "weight" not in columns:
            con.execute("ALTER TABLE record_links ADD COLUMN weight INTEGER NOT NULL DEFAULT 1")
        con.execute("CREATE TABLE IF NOT EXISTS atlas_sectors (name TEXT PRIMARY KEY, sort_order INTEGER NOT NULL)")
        con.executemany("INSERT OR IGNORE INTO atlas_sectors(name,sort_order) VALUES(?,?)",[(s,i) for i,s in enumerate(SECTORS)])
        con.execute("INSERT OR IGNORE INTO atlas_sectors SELECT DISTINCT sector,1000 FROM records")
        con.execute("""CREATE TABLE IF NOT EXISTS atlas_pins (
            record_id INTEGER PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
            x REAL NOT NULL, y REAL NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS atlas_events (
            id INTEGER PRIMARY KEY, sector TEXT NOT NULL, kind TEXT NOT NULL,
            record_id INTEGER, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_atlas_events_created ON atlas_events(created)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_atlas_events_sector ON atlas_events(sector,created)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_atlas_events_record ON atlas_events(record_id,id)")
        con.execute("CREATE TABLE IF NOT EXISTS atlas_settings (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL)")
        con.execute("CREATE TABLE IF NOT EXISTS atlas_camera (mode TEXT PRIMARY KEY, zoom REAL NOT NULL, x REAL NOT NULL, y REAL NOT NULL)")
        con.execute("""CREATE TABLE IF NOT EXISTS atlas_jobs (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0,
            interval_seconds INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'idle',
            next_run REAL, last_run REAL, message TEXT NOT NULL DEFAULT ''
        )""")
        columns={r["name"] for r in con.execute("PRAGMA table_info(atlas_jobs)")}
        if "started_at" not in columns:
            con.execute("ALTER TABLE atlas_jobs ADD COLUMN started_at REAL")
        con.executemany("INSERT OR IGNORE INTO atlas_jobs(id,title,interval_seconds) VALUES(?,?,?)",
                        [("integrity","Проверка SQLite",3600),("backup","Резервная копия SQLite",86400)])
        con.execute("""CREATE TABLE IF NOT EXISTS atlas_notices (
            id INTEGER PRIMARY KEY, level TEXT NOT NULL, message TEXT NOT NULL,
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        con.execute("CREATE TABLE IF NOT EXISTS atlas_revision (id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL)")
        con.execute("INSERT OR IGNORE INTO atlas_revision VALUES(1,0)")
        for table in ("records","record_links","atlas_sectors","atlas_pins","atlas_events","atlas_settings","atlas_camera","atlas_jobs","atlas_notices"):
            for action in ("INSERT","UPDATE","DELETE"):
                con.execute(f"CREATE TRIGGER IF NOT EXISTS revision_{table}_{action} AFTER {action} ON {table} BEGIN UPDATE atlas_revision SET version=version+1 WHERE id=1; END")
        con.execute("CREATE INDEX IF NOT EXISTS idx_events_created_sector ON atlas_events(created,sector)")

def event(con, sector, kind, rid):
    con.execute("INSERT INTO atlas_events(sector,kind,record_id) VALUES(?,?,?)",(sector,kind,rid))

def history(path=None):
    with database(path) as con:
        days = [dict(r) for r in con.execute("""
            SELECT date(created) AS day,kind,COUNT(*) AS count FROM atlas_events
            WHERE created >= datetime('now','-29 days','start of day')
            GROUP BY day,kind ORDER BY day
        """)]
        recent = [dict(r) for r in con.execute(
            "SELECT sector,kind,record_id,created FROM atlas_events ORDER BY id DESC LIMIT 50")]
        active = dict(con.execute("""
            SELECT sector,COUNT(*) FROM atlas_events WHERE created >= datetime('now','-24 hours') GROUP BY sector
        """))
    return {"days":days,"recent":recent,"activity":active}


NODE_FIELDS = "id,sector,title,cluster,created,last_read,read_count,length(CAST(body AS BLOB)) AS size_bytes,created AS modified"
DEFAULT_CLUSTER = "Общее"

def sector_names(con):
    return [r[0] for r in con.execute("SELECT name FROM atlas_sectors ORDER BY sort_order,name")]

def create_sector(name,path=None):
    if not isinstance(name,str) or not name.strip() or len(name.strip())>60:
        raise ValueError("Название раздела: 1–60 символов")
    name=name.strip()
    with database(path) as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("INSERT OR IGNORE INTO atlas_sectors VALUES(?,(SELECT COALESCE(MAX(sort_order),0)+1 FROM atlas_sectors))",(name,))
    return {"name":name}

def valid_scope(sector, cluster=None, con=None):
    if not isinstance(sector,str) or (sector not in SECTORS and (con is None or not con.execute("SELECT 1 FROM atlas_sectors WHERE name=?",(sector,)).fetchone())):
        raise ValueError("Неизвестный раздел")
    if cluster is not None and (not isinstance(cluster,str) or not cluster.strip() or len(cluster)>80):
        raise ValueError("Название кластера: от 1 до 80 символов")

def page_records(con, sector, cluster=None, offset=0, limit=200):
    valid_scope(sector, cluster, con)
    if type(offset) is not int or not 0 <= offset <= 10000000:
        raise ValueError("Некорректная страница")
    sql = "SELECT "+NODE_FIELDS+" FROM records WHERE sector=?"
    params = [sector]
    if cluster is not None:
        sql += " AND cluster=?"
        params.append(cluster)
    return [dict(r) for r in con.execute(sql+" ORDER BY id DESC LIMIT ? OFFSET ?", (*params,limit,offset))]

def links_for(con, ids):
    # Chunked queries stay below SQLite's variable limit, and the graph is bounded.
    links = set()
    for start in range(0,len(ids),400):
        batch=ids[start:start+400]
        marks=",".join("?" for _ in batch)
        for row in con.execute(
            f"SELECT source,target,kind,weight FROM record_links WHERE source IN ({marks}) OR target IN ({marks}) LIMIT 2000",
            (*batch,*batch)):
            links.add((row["source"],row["target"],row["kind"],row["weight"]))
        if len(links)>=2000:
            break
    return [{"source":a,"target":b,"kind":k,"weight":w} for a,b,k,w in sorted(links)[:2000]]

def snapshot(path=None):
    with database(path) as con:
        counts = dict(con.execute("SELECT sector, COUNT(*) FROM records GROUP BY sector"))
        names=sector_names(con)
        rows = [r for s in names for r in page_records(con,s,limit=min(500,max(1,5000//len(names))))]
        clusters = {s:[] for s in names}
        for r in con.execute("SELECT sector,cluster,COUNT(*) AS count FROM records GROUP BY sector,cluster ORDER BY count DESC,cluster"):
            if r["sector"] in clusters:
                clusters[r["sector"]].append({"name":r["cluster"],"count":r["count"]})
        links = links_for(con,[r["id"] for r in rows])
        active = dict(con.execute("SELECT sector,COUNT(*) FROM atlas_events WHERE created >= datetime('now','-24 hours') GROUP BY sector"))
        jobs=[dict(r) for r in con.execute("SELECT * FROM atlas_jobs ORDER BY id")]
        notices=[dict(r) for r in con.execute("SELECT * FROM atlas_notices ORDER BY id DESC LIMIT 20")]
        pins=[dict(r) for r in con.execute("SELECT * FROM atlas_pins ORDER BY record_id")]
        camera={r["mode"]:{"zoom":r["zoom"],"x":r["x"],"y":r["y"]} for r in con.execute("SELECT * FROM atlas_camera")}
        saved=con.execute("SELECT value FROM atlas_settings WHERE id=1").fetchone()
        settings=json.loads(saved[0]) if saved else None
    return {"camera":camera,"settings":settings,"pins":pins,"jobs":jobs,"notices":notices,"database": True, "sectors": [{"name": s, "count": counts.get(s, 0), "clusters":clusters[s], "activity":active.get(s,0)} for s in names],
            "nodes": rows, "links":links, "total": sum(counts.values()), "uptime": int(time.time()-STARTED)}

def node_page(sector, cluster=None, offset=0, path=None):
    with database(path) as con:
        rows=page_records(con,sector,cluster,offset,1000)
        return {"nodes":rows,"links":links_for(con,[r["id"] for r in rows]),"offset":offset}

def load_settings(path=None):
    with database(path) as con:
        row=con.execute("SELECT value FROM atlas_settings WHERE id=1").fetchone()
    return json.loads(row[0]) if row else None

def save_settings(payload,path=None):
    modes=("rings","circles","hex","force","plate","hud","command","neural")
    themes=("lunar","imperial","cosmic","emerald","ruby","adaptive","metal","rubric","ocean","neon","burgundy","paper")
    result={}
    for key,allowed in (("mode",modes),("theme",themes),("grouping",("sector","cluster")),("density",(.5,1,1.5)),("quality",("auto","eco","balanced","ultra","fast")),("exportSize",("native","fhd","2k","4k","8k","svg"))):
        if key in payload:
            if payload[key] not in allowed or isinstance(payload[key],bool):
                raise ValueError("Недопустимая настройка: "+key)
            result[key]=payload[key]
    for key,lo,hi in (("shape",0,1),("speed",.25,2),("glow",0,1.5),("rotation",0,2),("attraction",0,2),("clusterSize",.65,1.35)):
        if key in payload:
            v=payload[key]
            if type(v) not in (int,float) or not lo<=v<=hi:
                raise ValueError("Недопустимое значение: "+key)
            result[key]=v
    for key in ("low","tour","labels"):
        if key in payload:
            if type(payload[key]) is not bool:
                raise ValueError("Недопустимое значение: "+key)
            result[key]=payload[key]
    with database(path) as con:
        con.execute("INSERT INTO atlas_settings(id,value) VALUES(1,?) ON CONFLICT(id) DO UPDATE SET value=excluded.value",
                    (json.dumps(result,ensure_ascii=False),))
    return result

def search_records(q,offset=0,path=None):
    if not isinstance(q,str) or not q.strip() or len(q)>200:
        raise ValueError("Введите запрос от 1 до 200 символов")
    if type(offset) is not int or not 0<=offset<=10000000:
        raise ValueError("Некорректная страница")
    with database(path) as con:
        con.create_function("fold",1,lambda s:(s or "").casefold(),deterministic=True)
        predicate="instr(fold(title),?)>0 OR instr(fold(body),?)>0 OR instr(fold(cluster),?)>0 OR instr(fold(sector),?)>0 OR CAST(id AS TEXT)=?"
        term=q.strip().casefold()
        args=(term,term,term,term,term)
        # Scan the case-folded predicate once, retaining only bounded IDs.
        total=0
        match_ids=[]
        page_ids=[]
        for (rid,) in con.execute("SELECT id FROM records WHERE "+predicate+" ORDER BY id DESC",args):
            if total<5000:
                match_ids.append(rid)
            if offset<=total<offset+50:
                page_ids.append(rid)
            total+=1
        rows=[]
        if page_ids:
            marks=",".join("?" for _ in page_ids)
            rows=[dict(r) for r in con.execute("SELECT "+NODE_FIELDS+f" FROM records WHERE id IN ({marks}) ORDER BY id DESC",page_ids)]
    return {"nodes":rows,"total":total,"offset":offset,"match_ids":match_ids}

CAMERA_MODES=("rings","circles","hex","force","plate","hud","command","neural")

def load_camera(path=None):
    with database(path) as con:
        return {r["mode"]:{"zoom":r["zoom"],"x":r["x"],"y":r["y"]} for r in con.execute("SELECT * FROM atlas_camera")}

def save_camera(payload,path=None):
    mode=payload.get("mode")
    if mode not in CAMERA_MODES:
        raise ValueError("Неизвестная геометрия")
    values=[]
    for key,lo,hi in (("zoom",.5,20),("x",-20000,20000),("y",-20000,20000)):
        value=payload.get(key)
        if type(value) not in (int,float) or not lo<=value<=hi:
            raise ValueError("Некорректная камера: "+key)
        values.append(value)
    with database(path) as con:
        con.execute("INSERT INTO atlas_camera(mode,zoom,x,y) VALUES(?,?,?,?) ON CONFLICT(mode) DO UPDATE SET zoom=excluded.zoom,x=excluded.x,y=excluded.y",(mode,*values))
    return {"mode":mode,"zoom":values[0],"x":values[1],"y":values[2]}

def locate_record(rid,path=None):
    rid=positive_id(rid)
    with database(path) as con:
        row=con.execute("SELECT "+NODE_FIELDS+" FROM records WHERE id=?",(rid,)).fetchone()
        if not row:
            raise ValueError("Запись не найдена")
        rank=con.execute("SELECT COUNT(*) FROM records WHERE sector=? AND cluster=? AND id>?",(row["sector"],row["cluster"],rid)).fetchone()[0]
        offset=rank//1000*1000
        nodes=page_records(con,row["sector"],row["cluster"],offset,1000)
        return {"record":dict(row),"nodes":nodes,"links":links_for(con,[n["id"] for n in nodes]),"offset":offset}

def positive_id(value):
    if type(value) is not int or not 0 < value <= 9223372036854775807:
        raise ValueError("Некорректный ID записи")
    return value

def link_records(source, target, path=None, kind="related", weight=1):
    if kind not in ("related","reference","dependency") or type(weight) is not int or not 1<=weight<=5:
        raise ValueError("Некорректный тип или вес связи")
    a,b=sorted((positive_id(source),positive_id(target)))
    if a==b:
        raise ValueError("Нельзя связать запись с собой")
    with database(path) as con:
        if con.execute("SELECT COUNT(*) FROM records WHERE id IN (?,?)",(a,b)).fetchone()[0]!=2:
            raise ValueError("Одна из записей не найдена")
        prior=con.execute("SELECT kind,weight FROM record_links WHERE source=? AND target=?",(a,b)).fetchone()
        if prior is None or (prior["kind"],prior["weight"])!=(kind,weight):
            con.execute("INSERT INTO record_links(source,target,kind,weight) VALUES(?,?,?,?) ON CONFLICT(source,target) DO UPDATE SET kind=excluded.kind,weight=excluded.weight",(a,b,kind,weight))
            sector=con.execute("SELECT sector FROM records WHERE id=?",(source,)).fetchone()[0]
            event(con,sector,"link",source)
    return {"source":a,"target":b,"kind":kind,"weight":weight}

def read_record(rid,path=None):
    rid=positive_id(rid)
    with database(path) as con:
        if not con.execute("UPDATE records SET read_count=read_count+1,last_read=CURRENT_TIMESTAMP WHERE id=?",(rid,)).rowcount:
            raise ValueError("Запись не найдена")
        record=dict(con.execute("SELECT * FROM records WHERE id=?",(rid,)).fetchone())
        event(con,record["sector"],"read",rid)
        record["related"]=[r[0] for r in con.execute(
            "SELECT CASE WHEN source=? THEN target ELSE source END FROM record_links WHERE source=? OR target=? ORDER BY 1 LIMIT 200",(rid,rid,rid))]
        return record

def add_record(payload, path=None):
    sector = payload.get("sector")
    title = payload.get("title")
    body = payload.get("body", "")
    cluster = payload.get("cluster",DEFAULT_CLUSTER)
    if not isinstance(cluster,str):
        raise ValueError("Название кластера должно быть текстом")
    if not isinstance(title, str) or not title.strip() or len(title)>200:
        raise ValueError("Введите название до 200 символов")
    if not isinstance(body, str) or len(body)>20000:
        raise ValueError("Текст не должен превышать 20 000 символов")
    with database(path) as con:
        valid_scope(sector,cluster,con)
        rid=con.execute("INSERT INTO records(sector,title,body,cluster) VALUES(?,?,?,?)",
                        (sector,title.strip(),body,cluster.strip())).lastrowid
        event(con,sector,"create",rid)
        return rid

def configure_job(payload,path=None):
    key=payload.get("id")
    enabled=payload.get("enabled")
    if key not in ("integrity","backup") or type(enabled) is not bool:
        raise ValueError("Неизвестная задача или состояние")
    with database(path) as con:
        con.execute("UPDATE atlas_jobs SET enabled=?, next_run=CASE WHEN ? THEN ? ELSE NULL END WHERE id=?",
                    (int(enabled),int(enabled),time.time(),key))
    return {"id":key,"enabled":enabled}

def run_due_job(path=None):
    dbpath=Path(path or DB)
    with database(dbpath) as con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT * FROM atlas_jobs WHERE enabled=1 AND status!='running' AND next_run<=? ORDER BY next_run LIMIT 1",(time.time(),)).fetchone()
        if not row:
            return False
        key=row["id"]
        con.execute("UPDATE atlas_jobs SET status='running',message='',started_at=? WHERE id=?",(time.time(),key))
        event(con,"Система","job_start",None)
    try:
        if key=="integrity":
            with database(dbpath) as con:
                if [r[0] for r in con.execute("PRAGMA quick_check")]!=["ok"]:
                    raise RuntimeError("SQLite quick_check: ошибки")
            message="Проверка SQLite завершена: OK"
        elif key=="backup":
            destination=dbpath.parent/"backups"
            destination.mkdir(exist_ok=True)
            tmp=destination/"latest.tmp"
            with contextlib.closing(sqlite3.connect(dbpath)) as source, contextlib.closing(sqlite3.connect(tmp)) as target:
                source.backup(target)
            os.replace(tmp,destination/"latest.sqlite3")
            message="Резервная копия SQLite сохранена"
        else:
            raise RuntimeError("Неизвестная задача")
        status,level="ok","info"
    except Exception as exc:
        logging.exception("Maintenance job failed")
        status,level,message="error","error",str(exc)[:300]
    with database(dbpath) as con:
        con.execute("UPDATE atlas_jobs SET status=?,last_run=?,message=?,next_run=CASE WHEN enabled=1 THEN ? ELSE NULL END WHERE id=?",
                    (status,time.time(),message,time.time()+row["interval_seconds"],key))
        event(con,"Система","job_error" if status=="error" else "job_ok",None)
        con.execute("INSERT INTO atlas_notices(level,message) VALUES(?,?)",(level,message))
        con.execute("DELETE FROM atlas_notices WHERE id NOT IN (SELECT id FROM atlas_notices ORDER BY id DESC LIMIT 200)")
    return True

def maintenance_worker(stop):
    with database() as con:
        con.execute("UPDATE atlas_jobs SET status='error',message='Предыдущий процесс прерван' WHERE status='running'")
    while not stop.is_set():
        try:
            run_due_job()
        except Exception:
            logging.exception("Maintenance worker")
        stop.wait(2)

def pin_record(payload,path=None):
    rid=positive_id(payload.get("id"))
    enabled=payload.get("enabled")
    if type(enabled) is not bool:
        raise ValueError("Некорректное состояние")
    with database(path) as con:
        if not con.execute("SELECT 1 FROM records WHERE id=?",(rid,)).fetchone():
            raise ValueError("Запись не найдена")
        if enabled:
            x,y=payload.get("x"),payload.get("y")
            if any(type(v) not in (float,int) or not -20000<=v<=20000 for v in (x,y)):
                raise ValueError("Некорректные координаты")
            con.execute("INSERT INTO atlas_pins VALUES(?,?,?) ON CONFLICT(record_id) DO UPDATE SET x=excluded.x,y=excluded.y",(rid,x,y))
        else:
            con.execute("DELETE FROM atlas_pins WHERE record_id=?",(rid,))
    return {"id":rid,"enabled":enabled}

def neighborhood(rid,depth=3,path=None):
    rid=positive_id(rid)
    if type(depth) is not int or not 1<=depth<=3:
        raise ValueError("Глубина: 1–3")
    with database(path) as con:
        if not con.execute("SELECT 1 FROM records WHERE id=?",(rid,)).fetchone():
            raise ValueError("Запись не найдена")
        seen={rid:0}
        frontier=[rid]
        truncated=False
        for level in range(1,depth+1):
            nxt=[]
            for start in range(0,len(frontier),300):
                batch=frontier[start:start+300]
                marks=",".join("?" for _ in batch)
                sql=f"SELECT source,target FROM record_links WHERE source IN ({marks}) OR target IN ({marks}) ORDER BY source,target LIMIT 4001"
                rows=con.execute(sql,(*batch,*batch)).fetchall()
                if len(rows)>4000: truncated=True
                for a,b in rows[:4000]:
                    for candidate in (a,b):
                        if candidate in seen: continue
                        if len(seen)>=400:
                            truncated=True
                            continue
                        seen[candidate]=level
                        nxt.append(candidate)
            frontier=nxt
            if not frontier: break
        ids=list(seen)
        marks=",".join("?" for _ in ids)
        nodes=[{**dict(r),"depth":seen[r["id"]]} for r in con.execute("SELECT "+NODE_FIELDS+f" FROM records WHERE id IN ({marks})",ids)]
        links=[e for e in links_for(con,ids) if e["source"] in seen and e["target"] in seen]
    return {"root":rid,"nodes":nodes,"links":links,"truncated":truncated}

def project_history(rid,path=None):
    rid=positive_id(rid)
    with database(path) as con:
        row=con.execute("SELECT id,title,cluster FROM records WHERE id=? AND sector='Проекты'",(rid,)).fetchone()
        if row is None:
            raise ValueError("Проект не найден")
        events=[dict(r) for r in con.execute("SELECT kind,created,record_id FROM atlas_events WHERE record_id=? ORDER BY id DESC LIMIT 50",(rid,))]
        count=con.execute("SELECT COUNT(*) FROM atlas_events WHERE record_id=? AND created>=datetime('now','-24 hours')",(rid,)).fetchone()[0]
    return {"project":dict(row),"events":events,"activity_24h":count}

def event_stream(after=0,path=None):
    if type(after) is not int or after<0:
        raise ValueError("Некорректный курсор")
    with database(path) as con:
        latest=con.execute("SELECT COALESCE(MAX(id),0) FROM atlas_events").fetchone()[0]
        rows=[dict(r) for r in con.execute("SELECT id,sector,kind,record_id,created FROM atlas_events WHERE id>? ORDER BY id LIMIT 200",(after,))]
    return {"events":rows,"latest":latest}

_status_cache=OrderedDict()
_status_lock=threading.Lock()

def status_revision(path=None):
    with database(path) as con:
        version=con.execute("SELECT version FROM atlas_revision WHERE id=1").fetchone()[0]
    # Time-dependent 24h activity is refreshed at minute boundaries.
    return f"{version}:{int(time.time()//60)}"

def cached_status(since=None,path=None):
    key=str(Path(path or DB).resolve())
    revision=status_revision(path)
    if since==revision:
        return {"unchanged":True,"revision":revision}
    with _status_lock:
        entry=_status_cache.get(key)
        if entry and entry[0]==revision:
            _status_cache.move_to_end(key)
            return entry[1]
        data={"revision":revision,**snapshot(path)}
        _status_cache[key]=(revision,data)
        while len(_status_cache)>4:
            _status_cache.popitem(last=False)
        return data

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        logging.info(fmt, *args)

    def send_data(self, status, data, kind="application/json; charset=utf-8"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False, separators=(",",":")).encode("utf-8")
        compressed=len(data)>2048 and "gzip" in self.headers.get("Accept-Encoding","").lower()
        if compressed:
            data=gzip.compress(data,compresslevel=3)
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        if compressed:
            self.send_header("Content-Encoding","gzip")
        self.send_header("Vary","Accept-Encoding")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob: data:; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def valid_host(self):
        return self.headers.get("Host") == "127.0.0.1:" + str(self.server.server_port)

    def do_GET(self):
        if not self.valid_host():
            return self.send_data(403, {"error":"Forbidden host"})
        try:
            if self.path in ("/chat.js", "/chat.css"):
                mime = "text/javascript" if self.path.endswith(".js") else "text/css"
                return self.send_data(200, (ROOT/self.path[1:]).read_bytes(), mime+"; charset=utf-8")
            if self.path == "/living-atlas.js":
                return self.send_data(200, (ROOT/"living-atlas.js").read_bytes(), "text/javascript; charset=utf-8")
            if self.path == "/atlas-view.js":
                return self.send_data(200, (ROOT/"atlas-view.js").read_bytes(), "text/javascript; charset=utf-8")
            if self.path == "/":
                return self.send_data(200, (ROOT/"index.html").read_bytes(), "text/html; charset=utf-8")
            if self.path.startswith("/api/project?"):
                from urllib.parse import parse_qs,urlsplit
                return self.send_data(200,project_history(int(parse_qs(urlsplit(self.path).query).get("id",["0"])[0])))
            if self.path.startswith(("/api/neighborhood?","/api/events?")):
                from urllib.parse import parse_qs,urlsplit
                q=parse_qs(urlsplit(self.path).query)
                if self.path.startswith("/api/events?"):
                    return self.send_data(200,event_stream(int(q.get("after",["0"])[0])))
                return self.send_data(200,neighborhood(int(q.get("id",["0"])[0]),int(q.get("depth",["3"])[0])))
            if self.path == "/api/settings":
                return self.send_data(200,{"settings":load_settings()})
            if self.path == "/api/camera":
                return self.send_data(200,{"camera":load_camera()})
            if self.path.startswith("/api/locate?"):
                from urllib.parse import parse_qs,urlsplit
                return self.send_data(200,locate_record(int(parse_qs(urlsplit(self.path).query).get("id",["0"])[0])))
            if self.path.startswith("/api/search?"):
                from urllib.parse import parse_qs,urlsplit
                query=parse_qs(urlsplit(self.path).query)
                return self.send_data(200,search_records(query.get("q",[""])[0],int(query.get("offset",["0"])[0])))
            if self.path == "/api/history":
                return self.send_data(200,history())
            if self.path=="/api/status" or self.path.startswith("/api/status?"):
                from urllib.parse import parse_qs,urlsplit
                since=parse_qs(urlsplit(self.path).query).get("since",[None])[0]
                return self.send_data(200, {"app":"Tsukireina", "token":TOKEN, "instance":INSTANCE_ID, **cached_status(since)})
            if self.path=="/layout-worker.js":
                return self.send_data(200,(ROOT/"layout-worker.js").read_bytes(),"text/javascript; charset=utf-8")
            if self.path.startswith(("/api/records?","/api/nodes?")):
                from urllib.parse import parse_qs, urlsplit
                query=parse_qs(urlsplit(self.path).query)
                s=query.get("sector",[""])[0]
                cluster=query.get("cluster",[None])[0]
                offset=int(query.get("offset",["0"])[0])
                if self.path.startswith("/api/nodes?"):
                    return self.send_data(200,node_page(s,cluster,offset))
                with database() as con:
                    rows=page_records(con,s,cluster,offset,200)
                return self.send_data(200,rows)
            return self.send_data(404, {"error":"Не найдено"})
        except ValueError as exc:
            self.send_data(400, {"error":str(exc)})
        except Exception:
            logging.exception("GET failed")
            self.send_data(503, {"error":"Ошибка базы данных"})

    def handle_chat(self, payload):
        if self.path != "/api/chat/send":
            try:
                result = CHAT.action(self.path.rsplit("/", 1)[1], payload)
            except cloud_chat.ChatError as exc:
                return self.send_data(400, {"error": str(exc)})
            except Exception:
                return self.send_data(503, {"error": "Ошибка локального хранилища чата."})
            return self.send_data(200, result)

        self.send_response(200)
        self.send_header("Content-Type","application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def emit(event):
            self.wfile.write((json.dumps(event,ensure_ascii=False)+"\n").encode())
            self.wfile.flush()

        try:
            CHAT.send(payload, emit)
        except (BrokenPipeError, ConnectionResetError):
            return
        except cloud_chat.ChatError as exc:
            emit({"error":str(exc)})
        except Exception:
            emit({"error":"Не удалось получить или сохранить ответ."})

    def do_POST(self):
        origin = "http://127.0.0.1:" + str(self.server.server_port)
        if (not self.valid_host() or self.headers.get("Origin") != origin or
            not secrets.compare_digest(self.headers.get("X-Local-Token",""), TOKEN)):
            return self.send_data(403, {"error":"Forbidden"})
        try:
            if self.path not in cloud_chat.ROUTES and self.path not in ("/api/records","/api/read","/api/links","/api/settings","/api/jobs","/api/camera","/api/pin","/api/sectors"):
                return self.send_data(404, {"error":"Не найдено"})
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 100000:
                raise ValueError("Некорректный размер запроса")
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError("Ожидается объект JSON")
            if self.path in cloud_chat.ROUTES:
                return self.handle_chat(payload)
            if self.path == "/api/pin":
                return self.send_data(200,pin_record(payload))
            if self.path == "/api/sectors":
                return self.send_data(201,create_sector(payload.get("name")))
            if self.path == "/api/camera":
                return self.send_data(200,save_camera(payload))
            if self.path == "/api/jobs":
                return self.send_data(200,configure_job(payload))
            if self.path == "/api/settings":
                return self.send_data(200,{"settings":save_settings(payload)})
            if self.path == "/api/read":
                return self.send_data(200,read_record(payload.get("id")))
            if self.path == "/api/links":
                return self.send_data(201,link_records(payload.get("source"),payload.get("target"),kind=payload.get("kind","related"),weight=payload.get("weight",1)))
            self.send_data(201, {"id":add_record(payload)})
        except (ValueError, UnicodeError) as exc:
            self.send_data(400, {"error":str(exc)})
        except Exception:
            logging.exception("POST failed")
            self.send_data(503, {"error":"Ошибка сохранения"})

def existing_server():
    try:
        saved = json.loads(STATE.read_text(encoding="utf-8"))
        port = int(saved["port"])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status",timeout=1) as r:
            status = json.load(r)
        if status["app"] == "Tsukireina" and secrets.compare_digest(status["token"],saved["token"]):
            return port
    except Exception:
        pass
    return None

def main():
    if sys.version_info < (3,10):
        raise SystemExit("Python 3.10+ required")
    DATA.mkdir(exist_ok=True)
    logging.basicConfig(filename=DATA/"app.log",level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s",encoding="utf-8")
    port = existing_server()
    if port:
        webbrowser.open(f"http://127.0.0.1:{port}/")
        return
    init_db()
    server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    port = server.server_port
    STATE.write_text(json.dumps({"port":port,"token":TOKEN}),encoding="utf-8")
    url = f"http://127.0.0.1:{port}/"
    print("Tsukireina:", url, "\nSQLite:", DB, "\nCtrl+C to stop.")
    stop=threading.Event()
    worker=threading.Thread(target=maintenance_worker,args=(stop,),daemon=True)
    worker.start()
    try:
        webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        worker.join(timeout=3)
        server.server_close()
        try:
            if json.loads(STATE.read_text(encoding="utf-8"))["token"] == TOKEN:
                STATE.unlink()
        except (OSError,ValueError,KeyError):
            pass

if __name__ == "__main__":
    main()
