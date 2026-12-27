"""Outside services, all through Sprites connectors. No provider key ever reaches this code.

Each class takes the gateway base URL that `sprite-env connectors find NAME` reports.
"""
import hashlib
import json
import shutil
import subprocess
import uuid
from pathlib import Path

from .http import HTTPError, request

INDEX, SPACE = "returns-desk", "defects"
PC = {"X-Pinecone-Api-Version": "2026-10"}


def find(name):
    """Gateway URL for a connector this Sprite may use, or None."""
    if not shutil.which("sprite-env"):
        return None
    r = subprocess.run(["sprite-env", "connectors", "find", name], capture_output=True, text=True, timeout=30)
    try:
        d = json.loads(r.stdout)
    except ValueError:
        return None
    return d["connector"]["gateway_base_url"].rstrip("/") if d.get("match") == "connected" else None


class Box:
    """Reads products from an Inbox folder and leaves results beside it. The connector cannot delete."""

    def __init__(self, base):
        self.base, self.ids = base, {}

    def path(self, *names):
        """Folder id for a path such as ("Returns Desk", "Results"), made if missing and then remembered."""
        if names not in self.ids:
            at = "0"
            for n in names:
                at = self.folder(at, n)
            self.ids[names] = at
        return self.ids[names]

    def items(self, folder="0"):
        return request("GET", f"{self.base}/2.0/folders/{folder}/items?fields=name,type,sha1&limit=1000")["entries"]

    def folder(self, parent, name):
        for e in self.items(parent):
            if e["type"] == "folder" and e["name"] == name:
                return e["id"]
        return request("POST", f"{self.base}/2.0/folders", {"name": name, "parent": {"id": parent}})["id"]

    def download(self, file_id):
        return request("GET", f"{self.base}/2.0/files/{file_id}/content", raw=True, timeout=120)

    def upload(self, folder, name, data):
        mark = uuid.uuid4().hex
        attrs = json.dumps({"name": name, "parent": {"id": folder}})
        body = (f'--{mark}\r\nContent-Disposition: form-data; name="attributes"\r\n\r\n{attrs}\r\n'
                f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="upload"\r\n'
                f"Content-Type: application/octet-stream\r\n\r\n").encode() + data + f"\r\n--{mark}--\r\n".encode()
        return request("POST", f"{self.base}/upload/files/content", body,
                       {"Content-Type": f"multipart/form-data; boundary={mark}"}, timeout=120)["entries"][0]["id"]


class Memory:
    """What earlier customers complained about, so the next one knows where to look."""

    def __init__(self, base):
        self.base = base
        self.ns = f"{base}/indexes/{INDEX}/records/namespaces/{SPACE}"

    def setup(self):
        try:
            request("GET", f"{self.base}/indexes/{INDEX}", headers=PC)
        except HTTPError as e:
            if e.status != 404:
                raise
            request("POST", f"{self.base}/indexes/create-for-model", {
                "name": INDEX, "cloud": "aws", "region": "us-east-1",
                "embed": {"model": "multilingual-e5-large", "field_map": {"text": "text"}}}, headers=PC)

    def add(self, product, defects):
        rows = []
        for p in defects:
            d = p["defect"]
            text = f"{d['title']} when someone typed '{d['typed']}' under {d['label']}"
            rows.append(json.dumps({"_id": hashlib.sha256((product + text).encode()).hexdigest()[:32],
                                    "text": text, "product": product}))
        if rows:
            request("POST", f"{self.ns}/upsert", "\n".join(rows).encode(),
                    {**PC, "Content-Type": "application/x-ndjson"})

    def recall(self, about, n=3):
        r = request("POST", f"{self.ns}/search",
                    {"query": {"inputs": {"text": about}, "top_k": n}, "fields": ["text"]}, headers=PC)
        return [h["fields"]["text"][:200] for h in r["result"]["hits"]]


class Voice:
    """Deepgram speech. Every line is made once and kept."""

    def __init__(self, base, folder):
        self.base, self.folder = base, Path(folder)

    def line(self, text, voice):
        f = self.folder / (hashlib.sha256(f"{voice}|{text}".encode()).hexdigest()[:32] + ".mp3")
        if not f.exists():
            data = request("POST", f"{self.base}/v1/speak?model={voice}", {"text": text}, raw=True)
            self.folder.mkdir(parents=True, exist_ok=True)
            f.write_bytes(data)
        return f.read_bytes()
