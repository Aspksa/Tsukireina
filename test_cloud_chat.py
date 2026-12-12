"""Cloud.ru contract tests, always offline."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import cloud_chat as chat


class ChatTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "atlas.sqlite3"
        app.init_db(self.db)
        self.service = self.restart()
        self.secret = "unit-test-only"
        self.model = "test/text"
        self.params = {"key": self.secret, "model": self.model}
        self.body = {"request": "a"*32, "text": "Вопрос", "model": self.model}
        mock = patch.object(chat.http.client, "HTTPSConnection")
        self.https = mock.start()
        self.addCleanup(mock.stop)
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.response.getheader.return_value = "application/json"
        self.response.read.return_value = b'{"choices":[{"message":{"content":"OK"}}]}'

    def restart(self):
        return chat.CloudChat(lambda: app.database(self.db), self.root)

    def test_credentials_and_models(self):
        self.assertFalse(self.service.state()["configured"])
        self.response.read.return_value = b'{"data":[{"id":"test/text"},{"id":"test/text"},{"id":"bad id"}]}'
        result = self.service.action("models", self.params)
        self.https.assert_called_with("foundation-models.api.cloud.ru", timeout=20)
        self.conn.request.assert_called_once_with("GET", "/v1/models", headers={
            "Authorization": "Bearer " + self.secret, "Accept": "application/json"})
        self.assertEqual(result["models"], [self.model])
        self.assertFalse(self.service.state()["configured"])
        state = self.service.action("configure", self.params)
        self.assertNotIn(self.secret, json.dumps(state))
        self.assertTrue(state["configured"])
        self.assertFalse(self.restart().state()["configured"])
        self.assertFalse(self.service.key_file.exists())
        with self.assertRaises(chat.ChatError):
            self.service.send(dict(self.body, text=self.secret), print)
        with self.assertRaises(chat.ChatError):
            self.service.action("configure", dict(self.params, model=self.secret))
        with app.database(self.db) as con:
            self.assertNotIn(self.secret, "\n".join(con.iterdump()))
        self.assertFalse(self.service.action("disconnect", {})["configured"])

    def test_stream_and_context(self):
        self.service.action("configure", self.params)
        self.response.getheader.return_value = "text/event-stream; charset=utf-8"
        self.response.readline.side_effect = [
            b': ping\n', b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n',
            b'data: {"choices":[{"delta":{"content":"Hello "}}]}\n',
            b'data: {"choices":[{"delta":{"content":"world"}}]}\n',
            b'data: {"choices":[]}\n', b'data: [DONE]\n']
        events = []
        self.service.send(self.body, events.append)
        self.assertEqual(events, [{"text":"Hello "},{"text":"world"},{"done":True,"thread":1}])
        self.assertEqual(self.conn.request.call_args.args, ("POST","/v1/chat/completions"))
        self.response.getheader.return_value = "application/json"
        self.service.send(dict(self.body, thread=1, text="Дальше"), events.append)
        sent = json.loads(self.conn.request.call_args.kwargs["body"])
        self.assertTrue(sent["stream"])
        self.assertEqual(sent["model"], self.model)
        self.assertEqual([x["content"] for x in sent["messages"][1:]], ["Вопрос","Hello world","Дальше"])
        self.service.send(dict(self.body, text="Другой чат"), events.append)
        self.assertEqual(len(json.loads(self.conn.request.call_args.kwargs["body"])["messages"]), 2)
        self.assertEqual(len(self.restart().state()["threads"]), 2)
        self.service.action("delete", {"thread":1})
        self.assertEqual(self.service.action("history", {"thread":1})["turns"], [])
        self.assertEqual(self.service.state()["threads"][0]["title"], "Другой чат")

    def test_history_pages_and_context_limit(self):
        self.service.action("configure", self.params)
        for i in range(32):
            self.service.send(dict(self.body, thread=1 if i else None, text=str(i)), lambda e: None)
        messages = json.loads(self.conn.request.call_args.kwargs["body"])["messages"]
        self.assertEqual(len(messages), 22)
        self.assertEqual(messages[1]["content"], "21")
        recent = self.service.action("history", {"thread":1})
        self.assertTrue(recent["more"])
        older = self.service.action("history", {"thread":1, "before": recent["turns"][0]["id"]})
        self.assertEqual([t["question"] for t in older["turns"]], ["0","1"])
        self.assertFalse(older["more"])

    def test_stop_and_network_errors(self):
        self.service.action("configure", self.params)
        def interrupt(event):
            self.assertTrue(self.service.action("stop", self.body)["stopped"])
        with self.assertRaisesRegex(chat.ChatError, "остановлен"):
            self.service.send(self.body, interrupt)
        self.conn.sock.shutdown.assert_called_once()
        self.assertFalse(self.service.pending)
        self.response.status = 401
        self.response.read.return_value = self.secret.encode()
        with self.assertRaisesRegex(chat.ChatError, "401") as error:
            self.service.send(self.body, print)
        self.assertNotIn(self.secret, str(error.exception))
        self.response.status = 200
        self.response.getheader.return_value = "text/event-stream"
        self.response.readline.side_effect = [b'data: {"choices":[{"delta":{"content":"partial"}}]}\n', b'']
        with self.assertRaisesRegex(chat.ChatError, "прервал"):
            self.service.send(self.body, lambda e: None)
        self.assertEqual(self.service.state()["threads"], [])

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_windows_remember_and_remove(self):
        self.service.action("configure", dict(self.params, remember=True))
        self.assertNotIn(self.secret.encode(), self.service.key_file.read_bytes())
        fresh = self.restart()
        self.assertEqual(fresh.credential(), self.secret)
        fresh.action("disconnect", {})
        self.assertFalse(fresh.key_file.exists())
        self.assertFalse(self.restart().state()["configured"])
