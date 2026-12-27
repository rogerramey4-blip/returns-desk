"""The counter: a public page where anyone can send a customer in, one at a time.

Visitors choose who goes in. They cannot upload files, type text or reach a connector.
"""
import datetime
import hashlib
import json
import os
import re
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import services
from .brain import Brain
from .customers import CUSTOMERS
from .desk import slip_text, visit
from .room import DevRoom, SpriteRoom

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("DESK_DATA", ROOT / "data"))
STATIC = Path(__file__).with_name("static")
SAMPLE = ROOT / "samples" / "craft-fair-tracker.xlsx"
MODEL_VISITS_A_DAY = int(os.environ.get("MODEL_VISITS_A_DAY", "40"))
VISITS_A_DAY = int(os.environ.get("VISITS_A_DAY", "300"))
KEEP = 60
VISITS_AN_HOUR = int(os.environ.get("VISITS_AN_HOUR", "15"))  # per visitor


class Busy(Exception):
    pass


class RoomLock:
    """One user of the fitting room at a time, across the page and the nightly inbox (separate processes)."""

    def __init__(self, path):
        self.path, self.f = path, None

    def acquire(self, wait=False):
        try:
            import fcntl
        except ImportError:  # Windows: each process has its own fitting room
            return True
        self.f = open(self.path, "w")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            return True
        except BlockingIOError:
            self.release()
            return False

    def release(self):
        if self.f:
            self.f.close()
            self.f = None


class Desk:
    def __init__(self, room, model=None, memory=None, voice=None, box=None):
        self.room, self.model, self.memory, self.voice, self.box = room, model, memory, voice, box
        self.lock, self.live, self.seen = threading.Lock(), {}, {}
        self.room_lock = RoomLock(DATA / "room.lock")
        self.visits = DATA / "visits"
        self.visits.mkdir(parents=True, exist_ok=True)
        self.first_view = None
        try:
            self.first_view = room.open(SAMPLE.read_bytes())
        except Exception as e:  # the page still works without a preview
            print("preview:", e, file=sys.stderr)

    def spend(self, kind, limit):
        """Counts today's use. False when the day's allowance is gone."""
        f = DATA / "today.json"
        day = datetime.date.today().isoformat()
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            d = {}
        if d.get("day") != day:
            d = {"day": day}
        if d.get(kind, 0) >= limit:
            return False
        d[kind] = d.get(kind, 0) + 1
        tmp = f.with_suffix(".new")
        tmp.write_text(json.dumps(d))
        tmp.replace(f)
        return True

    def pace(self, visitor):
        """A limit for each visitor, so one person cannot use up everyone's day. Kept in memory only."""
        now, key = time.time(), hashlib.sha256(visitor.encode()).digest()[:8]
        self.seen = {k: v for k, v in ((k, [t for t in v if now - t < 3600]) for k, v in self.seen.items()) if v}
        if len(self.seen.get(key, [])) >= VISITS_AN_HOUR:
            raise Busy("You have sent in a lot of customers this hour. Earlier visits are still here to watch.")
        self.seen.setdefault(key, []).append(now)

    def running(self):
        live = self.live
        return live["id"] if live and not live["done"] else None

    def start(self, who, visitor=""):
        if not self.lock.acquire(blocking=False):
            raise Busy("Someone is already in the fitting room. Watch them, or wait a moment.")
        try:
            if not self.room_lock.acquire():
                raise Busy("The desk is checking the night's deliveries. Please try again in a few minutes.")
            if visitor:
                self.pace(visitor)
            if not self.spend("visits", VISITS_A_DAY):
                raise Busy("The desk has closed for the day. Past visits are still here to watch.")
            vid = uuid.uuid4().hex[:12]
            self.live = {"id": vid, "who": who, "started": time.time(), "done": False, "events": []}
            threading.Thread(target=self.run, args=(self.live, SAMPLE.read_bytes(), SAMPLE.stem), daemon=True).start()
            return vid
        except BaseException:
            self.room_lock.release()
            self.lock.release()
            raise

    def run(self, rec, data, product):
        t0 = time.time()

        def emit(kind, **f):
            rec["events"].append({"type": kind, "t": round(time.time() - t0, 2), **f})
        try:
            result = self.serve(rec["who"], data, product, emit, rec["id"])
            if self.box and result["defects"]:
                self.file(rec, result, product, emit)
        except Exception as e:
            traceback.print_exc()
            emit("trouble", text=f"The visit stopped early ({type(e).__name__}). Nothing was recorded as a defect.")
        finally:
            rec["done"] = True
            try:
                (self.visits / f"{rec['id']}.json").write_text(json.dumps(rec), encoding="utf8")
                for old in sorted(self.visits.glob("*.json"), key=lambda p: p.stat().st_mtime)[:-KEEP]:
                    old.unlink()
                    old.with_suffix(".xlsx").unlink(missing_ok=True)
            except OSError as e:
                print("saving the visit:", e, file=sys.stderr)
            finally:
                self.room_lock.release()
                self.lock.release()

    def file(self, rec, result, product, emit):
        """Puts the slip and the repaired copy in the owner's Box. The visit counts even if Box is down."""
        try:
            out = self.box.path("Returns Desk", "Visits")
            name = f"{time.strftime('%Y-%m-%d %H%M', time.gmtime(rec['started']))} {CUSTOMERS[rec['who']]['name']} {rec['id'][:4]}"
            self.box.upload(out, f"{name} - return slip.md", slip_text(product, result).encode())
            if result["fixed_file"]:
                self.box.upload(out, f"{name} - repaired.xlsx", result["fixed_file"])
            emit("box", folder="Returns Desk/Visits", name=name, fixed=bool(result["fixed_file"]))
        except Exception as e:
            print("box:", e, file=sys.stderr)

    def serve(self, who, data, product, emit, vid):
        """One customer, plus memory before and after. Shared by the page and the owner's inbox."""
        gossip, model = [], None
        if self.model and self.spend("model", MODEL_VISITS_A_DAY):
            model = self.model
            if self.memory:
                try:
                    gossip = self.memory.recall(product.replace("-", " "))
                except Exception as e:
                    print("memory:", e, file=sys.stderr)
                if gossip:
                    emit("gossip", lines=gossip)
        before = model.tokens if model else 0
        result = visit(self.room, data, who, emit, model, gossip)
        if model:
            emit("tokens", used=model.tokens - before)
        if result["fixed_file"]:
            (self.visits / f"{vid}.xlsx").write_bytes(result["fixed_file"])
            emit("file", href=f"/api/visits/{vid}/fixed.xlsx")
        if self.memory and result["defects"]:
            try:
                self.memory.add(product, result["defects"])
            except Exception as e:
                print("memory:", e, file=sys.stderr)
        return result

    def get(self, vid):
        if self.live.get("id") == vid:
            return self.live
        f = self.visits / f"{vid}.json"
        return json.loads(f.read_text(encoding="utf8")) if f.exists() else None

    def past(self):
        out = []
        for f in sorted(self.visits.glob("*.json"), key=lambda p: -p.stat().st_mtime)[:12]:
            try:
                d = json.loads(f.read_text(encoding="utf8"))
            except (OSError, ValueError):  # half written, or just tidied away
                continue
            ev = d["events"]
            out.append({"id": d["id"], "who": d["who"], "started": d["started"],
                        "slips": sum(e["type"] == "proof" and e["ok"] for e in ev),
                        "stopped": any(e["type"] == "trouble" for e in ev),
                        "mind": next((e["mind"] for e in ev if e["type"] == "enter"), "script")})
        return out


def build():
    """Connects to whatever is available. Without Fly it runs entirely on this computer."""
    if os.environ.get("ROOM_URL"):
        token = Path(os.environ["RESET_TOKEN_FILE"]).read_text().strip()
        room = SpriteRoom(os.environ["ROOM_URL"], os.environ["ROOM_SPRITE"], os.environ["ROOM_CHECKPOINT"], token)
    else:
        room = DevRoom()
    llm = services.find(os.environ.get("MODEL_CONNECTOR", "ollama"))
    pine, dg, box = services.find("pinecone"), services.find("deepgram"), services.find("box")
    name = os.environ.get("MODEL_NAME")
    memory = services.Memory(pine) if pine else None
    if memory:
        try:
            memory.setup()
        except Exception as e:
            print("memory is off:", e, file=sys.stderr)
            memory = None
    return Desk(room, Brain(llm, name, os.environ.get("MODEL_PATH", "/v1/chat/completions")) if llm and name else None,
                memory, services.Voice(dg, DATA / "voice") if dg else None,
                services.Box(box) if box else None)


class Handler(BaseHTTPRequestHandler):
    desk = None
    timeout = 15  # drops connections that never finish asking
    server_version, sys_version = "ReturnsDesk", ""

    def log_message(self, *a):
        pass

    def reply(self, code, body, mime="application/json", **extra):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for k, v in extra.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        d, path = self.desk, self.path.split("?")[0]
        if path == "/":
            return self.reply(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8",
                              Content_Security_Policy="default-src 'self'; style-src 'self' 'unsafe-inline'; "
                              "script-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")
        if path == "/api/desk":
            return self.reply(200, {
                "customers": [{"id": k, "name": c["name"], "tag": c["tag"]} for k, c in CUSTOMERS.items()],
                "view": d.first_view, "on_fly": isinstance(d.room, SpriteRoom),
                "past": d.past(), "voice": bool(d.voice), "box": bool(d.box),
                "live": d.running(),
                "model": d.model.model if d.model else None})
        if path == "/sample.xlsx":
            return self.reply(200, SAMPLE.read_bytes(), "application/octet-stream",
                              Content_Disposition=f'attachment; filename="{SAMPLE.name}"')
        m = re.fullmatch(r"/api/visits/([0-9a-f]{12})(/fixed\.xlsx|/voice/\d{1,3})?", path)
        rec = m and d.get(m[1])
        if not rec:
            return self.reply(404, {"error": "Not found."})
        if not m[2]:
            return self.reply(200, rec)
        if m[2] == "/fixed.xlsx":
            f = d.visits / f"{m[1]}.xlsx"
            if f.exists():
                return self.reply(200, f.read_bytes(), "application/octet-stream",
                                  Content_Disposition='attachment; filename="repaired.xlsx"')
        elif d.voice:  # only lines a customer really said can be spoken
            i = int(m[2].split("/")[-1])
            ev = rec["events"][i] if i < len(rec["events"]) else {}
            text = ev.get("say") or (ev.get("text") if ev.get("type") == "say" else None)
            if text:
                try:
                    return self.reply(200, d.voice.line(text, CUSTOMERS[rec["who"]]["voice"]), "audio/mpeg")
                except Exception as e:
                    print("voice:", e, file=sys.stderr)
        self.reply(404, {"error": "Not found."})

    def do_POST(self):
        m = re.fullmatch(r"/api/send/(\w+)", self.path)
        if not m or m[1] not in CUSTOMERS:
            return self.reply(404, {"error": "No such customer."})
        try:
            self.reply(202, {"id": self.desk.start(m[1], self.headers.get("Fly-Client-IP", ""))})
        except Busy as e:
            self.reply(409, {"error": str(e), "live": self.desk.running()})


def main():
    Handler.desk = build()
    port = int(os.environ.get("PORT", "0"))
    srv = ThreadingHTTPServer((os.environ.get("HOST", "127.0.0.1"), port), Handler)
    print(f"The Returns Desk is open: http://127.0.0.1:{srv.server_address[1]}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if isinstance(Handler.desk.room, DevRoom):
            Handler.desk.room.stop()


if __name__ == "__main__":
    main()
