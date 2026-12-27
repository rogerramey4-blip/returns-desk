"""The owner's side: every new workbook in Box "Returns Desk/Inbox" meets every customer.

    python3 -m counter.inbox              look in Box (this is what the nightly automation runs)
    python3 -m counter.inbox my-file.xlsx try one local file and write the results beside it
"""
import json
import sys
import uuid
from pathlib import Path

from .app import DATA, RoomLock, build
from .customers import CUSTOMERS
from .desk import slip_text
from .room import DevRoom
from .services import Box, find


def inspect(desk, data, product):
    """All customers in turn, each one meeting the copy the last one left repaired."""
    slips, current = [], data
    for who in CUSTOMERS:
        vid = uuid.uuid4().hex[:12]
        r = desk.serve(who, current, product, lambda *a, **k: None, vid)
        (desk.visits / f"{vid}.xlsx").unlink(missing_ok=True)  # the public page keeps no private workbook
        slips.append(slip_text(product, r))
        current = r["fixed_file"] or current
        print(f"  {CUSTOMERS[who]['name']}: {len(r['defects'])} proven")
    return "\n".join(slips), (current if current is not data else None)


def main():
    base = None if len(sys.argv) > 1 else find("box")
    if len(sys.argv) < 2 and not base:
        sys.exit("No Box connector is available to this Sprite.")
    DATA.mkdir(parents=True, exist_ok=True)
    lock = RoomLock(DATA / "room.lock")
    lock.acquire(wait=True)  # never while a visitor's customer is in the room
    desk = build()
    desk.memory = None  # faults in private workbooks must not turn up on the public page
    try:
        if len(sys.argv) > 1:
            f = Path(sys.argv[1])
            text, fixed = inspect(desk, f.read_bytes(), f.stem)
            f.with_name(f.stem + " - return slips.md").write_text(text, encoding="utf8")
            if fixed:
                f.with_name(f.stem + " - repaired.xlsx").write_bytes(fixed)
            return
        box = Box(base)
        top = box.folder("0", "Returns Desk")
        inbox, out = box.folder(top, "Inbox"), box.folder(top, "Results")
        seen_file = DATA / "seen.json"
        seen = json.loads(seen_file.read_text()) if seen_file.exists() else []
        for e in box.items(inbox):
            if e["type"] != "file" or not e["name"].lower().endswith(".xlsx") or e["sha1"] in seen:
                continue
            stem = e["name"][:-5]
            print(e["name"])
            text, fixed = inspect(desk, box.download(e["id"]), stem)
            tag = e["sha1"][:6]
            box.upload(out, f"{stem} - return slips {tag}.md", text.encode())
            if fixed:
                box.upload(out, f"{stem} - repaired {tag}.xlsx", fixed)
            seen.append(e["sha1"])
            seen_file.write_text(json.dumps(seen))
    finally:
        if isinstance(desk.room, DevRoom):
            desk.room.stop()
        lock.release()


if __name__ == "__main__":
    main()
