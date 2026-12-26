"""Runs a fitting room on this computer, for development and tests.

It picks unused ports and only ever stops the process tree it started itself.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .http import request

ROOT = Path(__file__).resolve().parent.parent


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def office():
    """(soffice, a Python that can import uno)"""
    win = Path(r"C:\Program Files\LibreOffice\program")
    if win.exists():
        return str(win / "soffice.exe"), str(win / "python.exe")
    return os.environ.get("SOFFICE") or shutil.which("soffice") or "soffice", "/usr/bin/python3"


class LocalRoom:
    def __init__(self):
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        soffice, python = office()
        self.log = tempfile.TemporaryFile("w+")
        env = {**os.environ, "ROOM_PORT": str(self.port), "ROOM_UNO_PORT": str(free_port()),
               "SOFFICE": soffice, "PYTHONDONTWRITEBYTECODE": "1"}
        self.proc = subprocess.Popen([python, str(ROOT / "room" / "worker.py")], env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT,
                                     start_new_session=sys.platform != "win32")
        deadline = time.time() + 75
        while time.time() < deadline:
            if self.proc.poll() is not None:
                break
            try:
                if request("GET", self.url + "/health", timeout=2).get("boot"):
                    return
            except Exception:
                time.sleep(0.3)
        self.log.seek(0)
        text = self.log.read()
        self.stop()
        raise RuntimeError("The fitting room did not start:\n" + text[-1500:])

    def stop(self):
        if self.proc.poll() is not None:
            self.log.close()
            return
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True)
        else:
            import signal
            os.killpg(self.proc.pid, signal.SIGKILL)
        self.proc.wait(10)
        self.log.close()
