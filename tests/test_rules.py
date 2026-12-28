"""Rules, model parsing and connectors. No LibreOffice, no network."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from counter import brain, services
from counter.judge import judge, regressions, same

BASE = {"cell": "S!C6", "label": "Qty", "typed": "x", "was": "number", "was_formula": False, "was_shown": "3", "above": "number",
        "column_feeds": 3, "column_feeds_below": 0, "refused": None, "shown": "x", "became": "number",
        "changes": [], "dependents": ["S!F6"], "dependents_in_error": False}
BAD = {"cell": "S!F6", "label": "", "before": "1", "after": "#VALUE!", "error_before": False, "error_after": True}


class Judge(unittest.TestCase):
    def kind(self, **k):
        d = judge({**BASE, **k})
        return d and d["kind"]

    def test_ordinary_edits_are_fine(self):
        self.assertIsNone(self.kind())
        self.assertIsNone(self.kind(became="text", typed="blue"))

    def test_refused_entry_is_never_a_defect(self):
        self.assertIsNone(self.kind(refused="Numbers only", changes=[BAD]))

    def test_kinds(self):
        self.assertEqual(self.kind(changes=[BAD]), "error_spread")
        self.assertEqual(self.kind(was_formula=True), "formula_lost")
        self.assertEqual(self.kind(became="text", typed="about 12"), "ignored_text")
        self.assertEqual(self.kind(became="text", typed="a dozen"), "ignored_text")
        self.assertIsNone(self.kind(became="text", typed="none left"))
        self.assertIsNone(self.kind(became="text", typed="Qty 2026", was="text", above="empty", column_feeds=0,
                                    column_feeds_below=5))  # a renamed heading
        self.assertEqual(self.kind(dependents=[]), "uncounted_row")
        self.assertEqual(self.kind(became="text", typed="12ish", dependents_in_error=True), "error_spread")

    def test_an_error_that_was_already_there_is_not_blamed(self):
        self.assertIsNone(self.kind(changes=[{**BAD, "error_before": True}]))

    def test_number_far_from_a_table_is_not_a_lost_row(self):
        self.assertIsNone(self.kind(dependents=[], above="empty"))
        self.assertIsNone(self.kind(dependents=[], above="formula"))

    def test_one_slip_per_lost_row(self):
        a = {"kind": "uncounted_row", "cell": "S!C13"}
        self.assertTrue(same(a, {"kind": "uncounted_row", "cell": "S!D13"}))
        self.assertFalse(same({"kind": "error_spread", "cell": "S!C6"}, {"kind": "error_spread", "cell": "S!D6"}))

    def test_regressions(self):
        b = {"A": {"shown": "1", "error": 0}, "B": {"shown": "#DIV/0!", "error": 532}}
        self.assertEqual(regressions(b, {"A": {"shown": "1"}, "B": {"shown": ""}}), [])
        self.assertEqual(len(regressions(b, {"A": {"shown": "2"}, "B": {"shown": ""}})), 1)


class Model(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(brain.parse('<think>{"no":1}</think>```json\n{"say":"Hm","cell":"S!B2","type":5}```'),
                         ("S!B2", "5", "Hm"))
        self.assertEqual(brain.parse('{"say":"Bye","leave":true}'), (None, None, "Bye"))
        for bad in ("hello", "{}", '{"say": }'):
            with self.assertRaises((ValueError, KeyError)):
                brain.parse(bad)

    def test_play_recovers_from_a_bad_reply_and_stops(self):
        b = brain.Brain("http://unused", "m")
        replies = iter(["nonsense", '{"say":"a","cell":"S!A1","type":"1"}', '{"say":"bye","leave":true}'])
        b.ask = lambda chat: next(replies)
        g = b.play({"brief": ""}, {"sheets": []}, ["a rumour"], 8)
        self.assertEqual(next(g), ("S!A1", "1", "a"))
        self.assertEqual(g.send("ok")[0], None)
        with self.assertRaises(StopIteration):
            g.send("bye")


class Fake(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *a):
        pass

    def go(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Fake.calls.append((self.command, self.path, dict(self.headers), body))
        out = b"{}"
        if "/items" in self.path:
            out = json.dumps({"entries": [{"type": "folder", "name": "Inbox", "id": "7"}]}).encode()
        elif self.path.endswith("/upload/files/content"):
            out = b'{"entries":[{"id":"99"}]}'
        elif self.path.endswith("/search"):
            out = b'{"result":{"hits":[{"fields":{"text":"old complaint"}}]}}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)
    do_GET = do_POST = go


class Connectors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_no_credentials_are_sent(self):
        Fake.calls.clear()
        box, mem = services.Box(self.base), services.Memory(self.base)
        self.assertEqual(box.folder("0", "Inbox"), "7")
        self.assertEqual(box.upload("7", 'a "b".md', b"\x00\x01"), "99")
        mem.add("p", [{"defect": {"title": "T", "typed": "x", "label": "Qty"}}])
        self.assertEqual(mem.recall("p"), ["old complaint"])
        self.assertEqual(len(Fake.calls), 4)
        for _, _, headers, _ in Fake.calls:
            self.assertFalse({h.lower() for h in headers} & {"authorization", "api-key", "x-api-key"})
        self.assertIn(b"\x00\x01", Fake.calls[1][3])


class Inbox(unittest.TestCase):
    def test_a_brief_outage_is_retried_and_a_long_one_is_reported(self):
        from counter.inbox import patiently
        tries = []

        def shaky():
            tries.append(1)
            if len(tries) < 3:
                raise OSError("not yet")
            return "in"
        self.assertEqual(patiently(shaky, wait=0), "in")
        self.assertEqual(len(tries), 3)
        with self.assertRaises(OSError):
            patiently(lambda: open("no/such/file"), tries=2, wait=0)


if __name__ == "__main__":
    unittest.main()
