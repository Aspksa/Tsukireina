"""Tsukireina local atlas, Python 3.10+, no third-party dependencies."""
import contextlib
import json
import logging
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import time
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
STARTED = time.time()

@contextlib.contextmanager
def database(path=None):
    con = sqlite3.connect(path or DB, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()

def init_db(path=None):
    with database(path) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("""CREATE TABLE IF NOT EXISTS records (
            id INTEGER PRIMARY KEY, sector TEXT NOT NULL, title TEXT NOT NULL,
            body TEXT NOT NULL DEFAULT '', created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_sector ON records(sector,id)")

def snapshot(path=None):
    with database(path) as con:
        counts = dict(con.execute("SELECT sector, COUNT(*) FROM records GROUP BY sector"))
        rows = [dict(r) for r in con.execute(
            "SELECT id,sector,title FROM records ORDER BY id DESC LIMIT 5000")]
    return {"database": True, "sectors": [{"name": s, "count": counts.get(s, 0)} for s in SECTORS],
            "nodes": rows, "total": sum(counts.values()), "uptime": int(time.time()-STARTED)}

def add_record(payload, path=None):
    sector = payload.get("sector")
    title = payload.get("title")
    body = payload.get("body", "")
    if sector not in SECTORS or not isinstance(title, str) or not title.strip() or len(title)>200:
        raise ValueError("Выберите раздел и введите название до 200 символов")
    if not isinstance(body, str) or len(body)>20000:
        raise ValueError("Текст не должен превышать 20 000 символов")
    with database(path) as con:
        return con.execute("INSERT INTO records(sector,title,body) VALUES(?,?,?)",
                           (sector,title.strip(),body)).lastrowid

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        logging.info(fmt, *args)

    def send_data(self, status, data, kind="application/json; charset=utf-8"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def valid_host(self):
        return self.headers.get("Host") == "127.0.0.1:" + str(self.server.server_port)

    def do_GET(self):
        if not self.valid_host():
            return self.send_data(403, {"error":"Forbidden host"})
        try:
            if self.path == "/":
                return self.send_data(200, (ROOT/"index.html").read_bytes(), "text/html; charset=utf-8")
            if self.path == "/api/status":
                return self.send_data(200, {"app":"Tsukireina", "token":TOKEN, **snapshot()})
            if self.path.startswith("/api/records?"):
                from urllib.parse import parse_qs, urlsplit
                s = parse_qs(urlsplit(self.path).query).get("sector",[""])[0]
                if s not in SECTORS:
                    raise ValueError("Неизвестный раздел")
                with database() as con:
                    rows = [dict(r) for r in con.execute(
                        "SELECT * FROM records WHERE sector=? ORDER BY id DESC LIMIT 200",(s,))]
                return self.send_data(200, rows)
            return self.send_data(404, {"error":"Не найдено"})
        except ValueError as exc:
            self.send_data(400, {"error":str(exc)})
        except Exception:
            logging.exception("GET failed")
            self.send_data(503, {"error":"Ошибка базы данных"})

    def do_POST(self):
        origin = "http://127.0.0.1:" + str(self.server.server_port)
        if (not self.valid_host() or self.headers.get("Origin") != origin or
            not secrets.compare_digest(self.headers.get("X-Local-Token",""), TOKEN)):
            return self.send_data(403, {"error":"Forbidden"})
        try:
            if self.path != "/api/records":
                return self.send_data(404, {"error":"Не найдено"})
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 100000:
                raise ValueError("Некорректный размер запроса")
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError("Ожидается объект JSON")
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
    try:
        webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        try:
            if json.loads(STATE.read_text(encoding="utf-8"))["token"] == TOKEN:
                STATE.unlink()
        except (OSError,ValueError,KeyError):
            pass

if __name__ == "__main__":
    main()
