"""Talks to the fitting room, and wipes it between customers."""
import time

from .http import HTTPError, request

API = "https://api.sprites.dev/v1"


class Room:
    """`reset` puts the room back to its clean state and returns when it answers again."""

    def __init__(self, url):
        self.url = url.rstrip("/")

    def call(self, method, path, body=None, raw=False):
        return request(method, self.url + path, body, raw=raw, timeout=90)

    def boot(self):
        return self.call("GET", "/health")["boot"]

    def open(self, data):
        return self.call("POST", "/open", data)

    def act(self, cell, text):
        try:
            return self.call("POST", "/act", {"cell": cell, "text": text})
        except HTTPError as e:
            if e.status == 400:  # the customer asked for something impossible
                import json
                return {"error": json.loads(e.body)["error"]}
            raise

    def fix(self, defects):
        return self.call("POST", "/fix", {"defects": defects})["notes"]

    def formulas(self):
        return self.call("GET", "/formulas")

    def save(self):
        return self.call("GET", "/save", raw=True)

    def reset(self):
        raise NotImplementedError


class SpriteRoom(Room):
    """The real one: restores the fitting-room Sprite to its clean checkpoint.

    `token` is a child token for that one Sprite. Fly requires it to hold `restore`,
    `services` and `automations`. Direct exec and read are refused, but someone holding it could define a
    service there, so treat it as control of the fitting room. It works on no other Sprite.
    """

    def __init__(self, url, sprite, checkpoint, token):
        super().__init__(url)
        self.sprite, self.checkpoint, self.token = sprite, checkpoint, token

    def reset(self):
        old = self.boot()
        t = time.time()
        out = request("POST", f"{API}/sprites/{self.sprite}/checkpoints/{self.checkpoint}/restore",
                      headers={"Authorization": f"Bearer {self.token}",
                               "Sprites-Api-Version": "2026-12-01"}, raw=True, timeout=120)
        if b'"type":"error"' in out.replace(b" ", b""):  # errors arrive inside a 200 stream
            raise RuntimeError("Restore failed: " + out.decode("utf-8", "replace")[-300:])
        while time.time() - t < 90:
            try:
                if self.boot() != old:
                    return round(time.time() - t, 1)
            except Exception:
                pass
            time.sleep(0.4)
        raise RuntimeError("The fitting room did not come back after a restore.")


class DevRoom(Room):
    """On a laptop: stops LibreOffice and starts it again with an empty profile."""

    def __init__(self):
        from .roomproc import LocalRoom
        self.make = LocalRoom
        self.proc = LocalRoom()
        super().__init__(self.proc.url)

    def reset(self):
        t = time.time()
        self.proc.stop()
        self.proc = self.make()
        self.url = self.proc.url
        return round(time.time() - t, 1)

    def stop(self):
        self.proc.stop()
