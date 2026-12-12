"""Cloud.ru Foundation Models client and local conversation store."""
import ctypes
import http.client
import json
import os
import re
import socket
import threading
import time

HOST = "foundation-models.api.cloud.ru"
SYSTEM = ("Ты Искорка, помощница в Tsukireina. По умолчанию отвечай по-русски. "
          "У тебя есть только сообщения этого диалога. Не утверждай, что имеешь "
          "доступ к атласу, файлам, аккаунтам или управлению компьютером.")
ROUTES = {"/api/chat/"+name for name in
          ("state", "models", "configure", "disconnect", "history", "delete", "send", "stop")}
LIMIT = 2_000_000


class ChatError(Exception):
    """Only fixed, user-facing messages may cross the local HTTP boundary."""


def init_chat(con):
    con.execute("""CREATE TABLE IF NOT EXISTS chat_config (
        id INTEGER PRIMARY KEY CHECK(id=1), model TEXT NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS chat_threads (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS chat_turns (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thread INTEGER NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
        question TEXT NOT NULL, answer TEXT NOT NULL, model TEXT NOT NULL,
        created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    con.execute("CREATE INDEX IF NOT EXISTS chat_history ON chat_turns(thread,id)")


def _windows_secret(data, protect):
    if os.name != "nt":
        raise ChatError("На этой системе ключ доступен только на время работы сервера.")

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    original = Blob(len(data), ctypes.addressof(buf))
    out = Blob()
    api = ctypes.windll.crypt32
    fn = api.CryptProtectData if protect else api.CryptUnprotectData
    # Current Windows account, CRYPTPROTECT_UI_FORBIDDEN.
    if not fn(ctypes.byref(original), None, None, None, None, 1, ctypes.byref(out)):
        raise ChatError("Windows не удалось обработать ключ. Введите его заново.")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.data))


def checked_key(key):
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,4096}", key.strip()):
        raise ChatError("Введите Key Secret без префикса Bearer и пробелов.")
    return key.strip()


def valid_model(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9._:/+@-]{1,240}", value))


class Generation:
    """Wake a blocking TLS read as soon as the user stops a response."""
    def __init__(self):
        self.stopped = threading.Event()
        self.sock = None

    def cancel(self):
        self.stopped.set()
        sock = self.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # The connection has already closed.

    def check(self):
        if self.stopped.is_set():
            raise ChatError("Ответ остановлен.")


def cloud_request(key, payload=None, generation=None):
    """Talk only to the fixed TLS endpoint. No redirects, retries or request logging."""
    conn = http.client.HTTPSConnection(HOST, timeout=90 if payload else 20)
    headers = {"Authorization": "Bearer " + key, "Accept": "application/json"}
    try:
        if payload is None:
            conn.request("GET", "/v1/models", headers=headers)
        else:
            if generation:
                generation.check()
                conn.connect()
                generation.sock = conn.sock
                generation.check()
            headers.update({"Content-Type": "application/json", "Accept": "text/event-stream, application/json"})
            conn.request("POST", "/v1/chat/completions",
                         body=json.dumps(payload, ensure_ascii=False).encode(), headers=headers)
        response = conn.getresponse()
        if response.status != 200:
            reason = {
                400: "Проверьте модель и длину диалога.",
                401: "Ключ отклонён. Проверьте Key Secret в настройках.",
                402: "Проверьте баланс и бюджет ключа.",
                403: "Нет доступа. Проверьте права ключа и доступ к модели.",
                404: "Модель недоступна. Обновите список в настройках.",
                413: "Слишком длинное сообщение.",
                422: "Выберите другую текстовую модель или сократите сообщение.",
                429: "Достигнут лимит запросов. Повторите позже."
            }.get(response.status, "Сервис недоступен. Повторите позже.")
            raise ChatError(f"Cloud.ru ({response.status}). {reason}")
        if payload is None or "text/event-stream" not in response.getheader("Content-Type", "").lower():
            raw = response.read(LIMIT+1)
            if len(raw) > LIMIT:
                raise ChatError("Ответ Cloud.ru превышает допустимый размер.")
            result = json.loads(raw)
            if payload is None:
                models = sorted({m["id"] for m in result["data"] if valid_model(m.get("id"))})
                if not models:
                    raise ChatError("Для этого ключа список моделей пуст.")
                yield models
            else:
                yield result["choices"][0]["message"]["content"]
            return

        total, finished, start = 0, False, time.monotonic()
        while True:
            raw = response.readline(262145)
            if not raw:
                if finished:
                    return
                raise ChatError("Cloud.ru прервал передачу ответа.")
            total += len(raw)
            if len(raw) > 262144 or total > LIMIT or time.monotonic()-start > 300:
                raise ChatError("Превышен лимит времени или объёма ответа.")
            if not raw.startswith(b"data:"):
                continue
            data = raw[5:].strip()
            if data == b"[DONE]":
                return
            event = json.loads(data)
            if "error" in event:
                raise ChatError("Модель прервала ответ. Проверьте доступ и лимиты.")
            if not event.get("choices"):
                continue
            choice = event["choices"][0]
            text = choice.get("delta", {}).get("content")
            if text:
                yield text
            if choice.get("finish_reason"):
                finished = True
    except (TimeoutError, socket.timeout) as exc:
        raise ChatError("Cloud.ru не ответил вовремя.") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise ChatError("Нет связи с Cloud.ru. Проверьте интернет и повторите позже.") from exc
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ChatError("Модель вернула неожиданный формат ответа.") from exc
    finally:
        if generation:
            generation.sock = None
        conn.close()


def thread_id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ChatError("Выберите диалог.")
    return value


class CloudChat:
    def __init__(self, database, data_dir):
        self.database = database
        self.key_file = data_dir / "cloud-key.dpapi"
        self.key = None
        self.lock = threading.Lock()
        self.pending = {}

    def credential(self):
        if self.key:
            return self.key
        if self.key_file.exists():
            return checked_key(_windows_secret(self.key_file.read_bytes(), False).decode("ascii"))
        raise ChatError("Сначала подключите Cloud.ru в настройках чата.")

    def state(self):
        with self.database() as con:
            config = con.execute("SELECT model FROM chat_config WHERE id=1").fetchone()
            rows = con.execute("""SELECT t.id,t.title,max(m.id) AS last_turn
                FROM chat_threads t JOIN chat_turns m ON m.thread=t.id
                GROUP BY t.id ORDER BY last_turn DESC""")
            threads = [dict(r) for r in rows]
        return {"configured": bool(config and (self.key or self.key_file.exists())),
                "remembered": self.key_file.exists(), "windows": os.name == "nt",
                "model": config[0] if config else "", "threads": threads}

    def action(self, kind, body):
        if kind == "models":
            with self.lock:
                key = checked_key(body["key"]) if body.get("key") else self.credential()
            models = next(cloud_request(key))
            return {"models": models}
        with self.lock:
            if kind == "stop":
                generation = self.pending.get(body.get("request"))
                if generation:
                    generation.cancel()
                return {"stopped": bool(generation)}
            if kind == "history":
                tid = thread_id(body.get("thread"))
                before = thread_id(body.get("before", 2**63-1))
                with self.database() as con:
                    rows = con.execute("""SELECT id,question,answer,model FROM chat_turns
                        WHERE thread=? AND id<? ORDER BY id DESC LIMIT 31""",(tid,before)).fetchall()
                return {"turns":[dict(r) for r in reversed(rows[:30])], "more":len(rows)>30}
            if kind == "state":
                return self.state()
            if self.pending:
                raise ChatError("Дождитесь ответа или остановите генерацию.")
            if kind == "configure":
                key = checked_key(body["key"]) if body.get("key") else self.credential()
                model = body.get("model")
                if not valid_model(model) or model == key or (len(key) >= 8 and key in model):
                    raise ChatError("Введите ID текстовой модели Cloud.ru.")
                remember = body.get("remember") is True
                if remember:
                    encrypted = _windows_secret(key.encode("ascii"), True)
                    self.key_file.parent.mkdir(parents=True, exist_ok=True)
                    tmp = self.key_file.with_suffix(".tmp")
                    tmp.write_bytes(encrypted)
                    tmp.replace(self.key_file)
                else:
                    self.key_file.unlink(missing_ok=True)
                self.key = None if remember else key
                with self.database() as con:
                    con.execute("INSERT OR REPLACE INTO chat_config VALUES(1,?)", (model,))
            elif kind == "disconnect":
                self.key_file.unlink(missing_ok=True)
                self.key = None
                with self.database() as con:
                    con.execute("DELETE FROM chat_config")
            elif kind == "delete":
                with self.database() as con:
                    con.execute("DELETE FROM chat_threads WHERE id=?", (thread_id(body.get("thread")),))
            else:
                raise ChatError("Неизвестная команда чата.")
            return self.state()

    def send(self, body, emit):
        rid = body.get("request")
        if not isinstance(rid,str) or not re.fullmatch("[a-f0-9-]{32,40}",rid):
            raise ChatError("Некорректный запрос чата.")
        text = body.get("text")
        if not isinstance(text,str) or not 1 <= len(text.strip()) <= 12000:
            raise ChatError("Введите сообщение до 12 000 символов.")
        question = text.strip()
        tid = thread_id(body["thread"]) if body.get("thread") is not None else None
        generation = Generation()
        with self.lock:
            if self.pending:
                raise ChatError("Уже идёт генерация ответа.")
            key = self.credential()
            if len(key)>=8 and key in question:
                raise ChatError("Не отправляйте API-ключ в чат.")
            with self.database() as con:
                row = con.execute("SELECT model FROM chat_config WHERE id=1").fetchone()
                if not row or body.get("model") != row[0]:
                    raise ChatError("Обновите страницу и проверьте выбранную модель.")
                model = row[0]
                turns = con.execute("""SELECT question,answer FROM chat_turns
                    WHERE thread=? ORDER BY id DESC LIMIT 10""",(tid,)).fetchall()
                if tid and not turns:
                    raise ChatError("Диалог удалён. Начните новый.")
            self.pending[rid] = generation
        try:
            context, size = [], len(question)
            for turn in turns:
                size += len(turn[0])+len(turn[1])
                if size > 24000:
                    break
                context.append(turn)
            messages = [{"role":"system","content":SYSTEM}]
            for q,a in reversed(context):
                messages.extend([{"role":"user","content":q},{"role":"assistant","content":a}])
            messages.append({"role":"user","content":question})
            payload = {"model":model, "messages":messages, "stream":True}
            chunks = []
            for part in cloud_request(key, payload, generation):
                generation.check()
                if not isinstance(part,str):
                    raise ChatError("Выберите модель с текстовым ответом.")
                chunks.append(part)
                emit({"text":part})
            generation.check()
            answer = "".join(chunks).strip()
            if not answer:
                raise ChatError("Модель не вернула текст. Проверьте выбор модели.")
            with self.lock:
                generation.check()
                with self.database() as con:
                    if tid is None:
                        tid = con.execute("INSERT INTO chat_threads(title) VALUES(?)",
                                          (" ".join(question.split())[:72],)).lastrowid
                    con.execute("""INSERT INTO chat_turns(thread,question,answer,model)
                        VALUES(?,?,?,?)""", (tid,question,answer,model))
            emit({"done":True,"thread":tid})
        finally:
            with self.lock:
                self.pending.pop(rid,None)
