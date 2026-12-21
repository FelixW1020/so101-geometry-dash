"""Talk to the iPad test page through its server (tap_page/server.js on port 8765).

set_mode("target", x=0.12, y=0.25) changes what the page shows; Events() reads the touches the
page has reported since it was created, with the touch time on the Mac's clock (`t_mac`, from the
page's clock sync) and the time the Mac received the report (`recv`), both in seconds.
"""

from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
URL = "http://127.0.0.1:8765"
LOG = HERE / "runs" / "tap_events.jsonl"


def set_mode(mode: str, **kw) -> None:
    data = json.dumps({"mode": mode, **kw}).encode()
    urllib.request.urlopen(urllib.request.Request(f"{URL}/state", data=data, method="POST"), timeout=2).read()


def server_up() -> bool:
    try:
        return urllib.request.urlopen(f"{URL}/health", timeout=1).read() == b"ok"
    except OSError:
        return False


class Events:
    """New lines of the page's event log, from the moment this object is made."""

    def __init__(self):
        LOG.parent.mkdir(exist_ok=True)
        LOG.touch()
        self.pos = LOG.stat().st_size
        self.buf = ""

    def poll(self) -> list[dict]:
        with LOG.open("r") as f:
            f.seek(self.pos)
            chunk = f.read()
            self.pos = f.tell()
        self.buf += chunk
        lines = self.buf.split("\n")
        self.buf = lines.pop()
        out = []
        for line in lines:
            if not line.strip():
                continue
            e = json.loads(line)
            e["recv"] = e["recv"] / 1000.0
            if e.get("t_mac") is not None:
                e["t_mac"] = e["t_mac"] / 1000.0
            out.append(e)
        return out

    def wait(self, kinds=("down",), timeout: float = 1.0) -> dict | None:
        end = time.time() + timeout
        while time.time() < end:
            for e in self.poll():
                if e.get("type") in kinds:
                    return e
            time.sleep(0.004)
        return None
