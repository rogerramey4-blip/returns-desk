"""The public page's server, with the real fitting room behind it."""
import json
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from counter import app
from counter.http import HTTPError, request
from counter.room import DevRoom


class Page(unittest.TestCase):
    def test_a_visit_through_the_front_door(self):
        with tempfile.TemporaryDirectory() as tmp:
            app.DATA, room = Path(tmp), DevRoom()
            app.Handler.desk = app.Desk(room)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            try:
                vid = request("POST", base + "/api/send/dex")["id"]
                with self.assertRaises(HTTPError) as busy:
                    request("POST", base + "/api/send/gus")
                self.assertEqual(busy.exception.status, 409)
                for _ in range(120):
                    rec = request("GET", f"{base}/api/visits/{vid}")
                    if rec["done"]:
                        break
                    time.sleep(0.25)
                kinds = [e["type"] for e in rec["events"]]
                self.assertIn("repair", kinds)
                self.assertEqual(kinds[-1], "file")
                self.assertTrue(request("GET", base + rec["events"][-1]["href"], raw=True).startswith(b"PK"))
                time.sleep(0.2)
                self.assertEqual(request("GET", base + "/api/desk")["past"][0]["slips"], 1)
                for bad in ("/api/visits/../../x", "/data/today.json", "/api/visits/000000000000"):
                    with self.assertRaises(HTTPError):
                        request("GET", base + bad)
                app.VISITS_A_DAY = 1
                with self.assertRaises(HTTPError):
                    request("POST", base + "/api/send/dex")
            finally:
                srv.shutdown()
                srv.server_close()
                room.stop()


if __name__ == "__main__":
    unittest.main()
