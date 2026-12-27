"""The fitting room: opens one workbook in LibreOffice and does what a customer does to it.

Runs under a Python that has the `uno` module. It holds no credentials and, on Fly, has no
outbound network. It reports facts only; counter/judge.py decides what counts as a defect.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import uno
from com.sun.star.beans import PropertyValue
from com.sun.star.table import CellAddress
from com.sun.star.table.CellContentType import EMPTY, FORMULA, TEXT, VALUE

PORT = int(os.environ.get("ROOM_PORT", "8090"))
UNO_PORT = int(os.environ.get("ROOM_UNO_PORT", str(PORT + 1000)))
HOST = os.environ.get("ROOM_HOST", "127.0.0.1")
SOFFICE = os.environ.get("SOFFICE", "soffice")
MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS, MAX_COLS, MAX_SHEETS = 60, 16, 5
GROW = 20  # rows added when a table is extended
VALUE_FLAGS, FORMULA_FLAG = 1 | 2 | 4, 16


class Refused(Exception):
    """A request the room will not carry out (a caller mistake, not a customer action)."""


def prop(name, value):
    p = PropertyValue()
    p.Name, p.Value = name, value
    return p


def kind(cell):
    return {"EMPTY": "empty", "TEXT": "text", "VALUE": "number", "FORMULA": "formula"}[cell.Type.value]


def col_name(c):
    s = ""
    c += 1
    while c:
        c, r = divmod(c - 1, 26)
        s = chr(65 + r) + s
    return s


def col_index(name):
    n = 0
    for ch in name:
        n = n * 26 + ord(ch) - 64
    return n - 1


class Room:
    def __init__(self):
        self.proc = self.desktop = self.doc = None
        self.dir = tempfile.mkdtemp(prefix="room-")
        self.start_office()

    # --- LibreOffice process -------------------------------------------------
    def start_office(self):
        profile = uno.systemPathToFileUrl(os.path.join(self.dir, "profile"))
        self.proc = subprocess.Popen(
            [SOFFICE, "--headless", "--norestore", "--nologo", "--nodefault",
             f"-env:UserInstallation={profile}",
             f"--accept=socket,host=127.0.0.1,port={UNO_PORT};urp;"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        local = uno.getComponentContext()
        resolver = local.ServiceManager.createInstanceWithContext(
            "com.sun.star.bridge.UnoUrlResolver", local)
        deadline = time.time() + 60
        while True:
            try:
                ctx = resolver.resolve(
                    f"uno:socket,host=127.0.0.1,port={UNO_PORT};urp;StarOffice.ComponentContext")
                break
            except Exception:
                if time.time() > deadline:
                    raise RuntimeError("LibreOffice did not start within 60 seconds")
                time.sleep(0.2)
        self.desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)

    def stop(self):
        try:
            self.close()
            self.desktop.terminate()
        except Exception:
            pass
        try:
            self.proc.wait(10)
        except Exception:
            self.proc.kill()
        shutil.rmtree(self.dir, ignore_errors=True)

    def close(self):
        if self.doc is not None:
            self.doc.close(True)
            self.doc = None

    # --- workbook ------------------------------------------------------------
    def open(self, data):
        if not data.startswith(b"PK"):
            raise Refused("That is not an .xlsx file.")
        self.close()
        path = os.path.join(self.dir, "item.xlsx")
        with open(path, "wb") as f:
            f.write(data)
        # 0 = never run macros, 0 = never update external links
        self.doc = self.desktop.loadComponentFromURL(
            uno.systemPathToFileUrl(path), "_blank", 0,
            (prop("Hidden", True), prop("MacroExecutionMode", 0), prop("UpdateDocMode", 0)))
        if self.doc is None or not self.doc.supportsService("com.sun.star.sheet.SpreadsheetDocument"):
            self.close()
            raise Refused("LibreOffice could not open that workbook.")
        self.doc.calculateAll()
        return self.view()

    def need_doc(self):
        if self.doc is None:
            raise Refused("No workbook is open.")

    def save(self):
        self.need_doc()
        path = os.path.join(self.dir, "out.xlsx")
        self.doc.storeToURL(uno.systemPathToFileUrl(path), (prop("FilterName", "Calc MS Excel 2007 XML"),))
        with open(path, "rb") as f:
            return f.read()

    def sheets(self):
        s = self.doc.Sheets
        return [s.getByIndex(i) for i in range(s.Count)]

    @staticmethod
    def used(sheet):
        cur = sheet.createCursor()
        cur.gotoEndOfUsedArea(False)
        a = cur.RangeAddress
        return a.EndRow, a.EndColumn

    def locate(self, ref):
        m = re.fullmatch(r"(?:'?(.+?)'?!)?\$?([A-Za-z]{1,2})\$?(\d{1,5})", str(ref).strip())
        if not m:
            raise Refused(f"{ref!r} is not a cell.")
        name, col, row = m.group(1), col_index(m.group(2).upper()), int(m.group(3)) - 1
        sheets = self.doc.Sheets
        if name and not sheets.hasByName(name):
            raise Refused(f"There is no sheet called {name!r}.")
        if row < 0 or col > 255:
            raise Refused(f"{ref!r} is outside the sheet.")
        sheet = sheets.getByName(name) if name else sheets.getByIndex(0)
        return sheet, col, row, sheet.getCellByPosition(col, row)

    @staticmethod
    def ref(sheet, c, r):
        return f"{sheet.Name}!{col_name(c)}{r + 1}"

    def ref_of(self, cell):
        a = cell.CellAddress
        return self.ref(self.doc.Sheets.getByIndex(a.Sheet), a.Column, a.Row)

    def label(self, sheet, c, r):
        """What a person would call this cell: the row's first text, and the heading above it."""
        left = ""
        for cc in range(c):
            cell = sheet.getCellByPosition(cc, r)
            if cell.Type == TEXT:
                left = cell.String
                break
        head = ""
        for rr in range(r - 1, -1, -1):
            cell = sheet.getCellByPosition(c, rr)
            if cell.Type == TEXT and sheet.getCellByPosition(c, rr).String.strip():
                head = cell.String
                break
        if head and left:
            return f"{head} ({left})"[:80]
        return (head or left)[:80]

    def formula_cells(self):
        out = {}
        for sheet in self.sheets():
            for rng in sheet.queryContentCells(FORMULA_FLAG):
                a = rng.RangeAddress
                for r in range(a.StartRow, a.EndRow + 1):
                    for c in range(a.StartColumn, a.EndColumn + 1):
                        cell = sheet.getCellByPosition(c, r)
                        out[self.ref(sheet, c, r)] = {
                            "shown": cell.String, "error": cell.getError(), "value": cell.Value}
        return out

    def dependents(self, cell):
        """Formula cells on this sheet that read this cell, directly or through other formulas."""
        found = []
        for rng in cell.queryDependents(True):
            a = rng.RangeAddress
            sheet = self.doc.Sheets.getByIndex(a.Sheet)
            for r in range(a.StartRow, min(a.EndRow, a.StartRow + 200) + 1):
                for c in range(a.StartColumn, a.EndColumn + 1):
                    if sheet.getCellByPosition(c, r).Type == FORMULA:
                        found.append(self.ref(sheet, c, r))
        return found

    def view(self):
        self.need_doc()
        out = []
        for sheet in self.sheets()[:MAX_SHEETS]:
            if not sheet.IsVisible:
                continue
            last_r, last_c = self.used(sheet)
            rows, cols = min(last_r + 4, MAX_ROWS), min(last_c + 1, MAX_COLS)
            cells = {}
            for r in range(rows):
                for c in range(cols):
                    cell = sheet.getCellByPosition(c, r)
                    if cell.Type != EMPTY:
                        cells[f"{col_name(c)}{r + 1}"] = {
                            "shown": cell.String,
                            "kind": kind(cell),
                            "bold": cell.CharWeight > 120}
            out.append({"name": sheet.Name, "rows": rows, "cols": cols, "cells": cells,
                        "widths": [sheet.Columns.getByIndex(c).Width // 26 for c in range(cols)]})
        return {"sheets": out}

    # --- what the customer does ----------------------------------------------
    def refusal(self, sheet, cell, text):
        """Would a spreadsheet program have stopped a person typing this here?

        The scripting API skips protection and validation, so both are applied by hand.
        """
        if sheet.isProtected() and cell.CellProtection.IsLocked:
            return "The cell is locked."
        if text == "":
            return None
        v = cell.Validation
        rule, alert = v.Type.value, v.ErrorAlertStyle.value
        if rule == "ANY" or not v.ShowErrorMessage or alert != "STOP":
            return None
        num = self.as_number(text)
        ok = True
        if rule in ("DECIMAL", "WHOLE", "DATE", "TIME"):
            ok = num is not None and (rule != "WHOLE" or num == int(num))
            if ok:
                try:
                    lo = float(v.getFormula1())
                    hi = float(v.getFormula2() or 0)
                except ValueError:
                    return None  # limits that are formulas are not judged
                ok = {"BETWEEN": lo <= num <= hi, "NOT_BETWEEN": not lo <= num <= hi,
                      "GREATER": num > lo, "GREATER_EQUAL": num >= lo, "LESS": num < lo,
                      "LESS_EQUAL": num <= lo, "EQUAL": num == lo,
                      "NOT_EQUAL": num != lo}.get(v.getOperator().value, True)
        elif rule == "LIST":
            f = v.getFormula1()
            if not f.startswith('"'):
                return None
            allowed = [x.strip().strip('"').lower() for x in re.split('[;,]', f)]
            ok = text.strip().lower() in allowed
        return None if ok else (v.ErrorMessage or "The cell only takes certain values.")

    def as_number(self, text):
        """How the spreadsheet itself reads this text: a number, or None if it stays text."""
        sheet = self.doc.Sheets.getByIndex(0)
        spare = sheet.getCellByPosition(250, 4000)
        spare.FormulaLocal = text
        val = spare.Value if spare.Type == VALUE else None
        spare.clearContents(1023)
        return val

    def act(self, ref, text):
        self.need_doc()
        text = str(text)
        if len(text) > 200:
            raise Refused("Customers may type at most 200 characters.")
        if text.startswith(("=", "+", "@")):
            raise Refused("Customers may not type formulas.")
        sheet, c, r, cell = self.locate(ref)
        if r >= 1000:
            raise Refused(f"{ref!r} is far below the table.")
        fact = {"cell": self.ref(sheet, c, r), "label": self.label(sheet, c, r), "typed": text,
                "was": kind(cell), "was_formula": cell.Type == FORMULA, "was_shown": cell.String,
                "above": self.above(sheet, c, r)}
        fact["column_feeds"] = self.column_feeds(sheet, c, r, -1)
        fact["column_feeds_below"] = self.column_feeds(sheet, c, r, 1)
        why = self.refusal(sheet, cell, text)
        if why:
            return {**fact, "refused": why, "changes": [], "dependents": []}
        before = self.formula_cells()
        cell.FormulaLocal = text
        self.doc.calculateAll()
        after = self.formula_cells()
        changes = []
        for k, b in before.items():
            a = after.get(k)
            if a and (a["shown"], a["error"]) != (b["shown"], b["error"]):
                sh, cc, rr, _ = self.locate(k)
                changes.append({"cell": k, "label": self.label(sh, cc, rr), "before": b["shown"],
                                "after": a["shown"], "error_before": bool(b["error"]),
                                "error_after": bool(a["error"])})
        deps = self.dependents(cell)
        return {**fact, "refused": None, "shown": cell.String,
                "became": kind(cell),
                "changes": changes, "dependents": deps,
                "dependents_in_error": any(after[d]["error"] for d in deps if d in after)}

    def above(self, sheet, c, r):
        if r == 0:
            return "empty"
        return kind(sheet.getCellByPosition(c, r - 1))

    def column_feeds(self, sheet, c, r, step):
        """How many number cells in a row above (-1) or below (1) this one are read by a formula."""
        n = 0
        for i in range(1, 6):
            rr = r + i * step
            if rr < 0:
                break
            cell = sheet.getCellByPosition(c, rr)
            if cell.Type != VALUE:
                break
            if self.dependents(cell):
                n += 1
        return n

    # --- repairs -------------------------------------------------------------
    def fix(self, defects):
        """Apply one repair per defect. Returns what was done, in words, or why it was not."""
        self.need_doc()
        notes, protect = [], False
        order = {"uncounted_row": 0, "error_spread": 1, "ignored_text": 1, "formula_lost": 2}
        for d in sorted(defects, key=lambda d: order.get(d["kind"], 9)):
            sheet, c, r, cell = self.locate(d["cell"])
            if d["kind"] == "uncounted_row":
                note = self.extend_table(sheet, c, r)
            elif d["kind"] == "formula_lost":
                protect, note = True, "Locked every formula cell. Cells you type in stay open."
            elif d["kind"] == "ignored_text" or (d["kind"] == "error_spread" and d["typed"]):
                # Words in a brand new row hide a second fault: a real number there would not be counted either.
                new_row = (r and not self.dependents(cell) and cell.Type == EMPTY
                           and sheet.getCellByPosition(c, r - 1).Type == VALUE)
                longer = self.extend_table(sheet, c, r) if new_row else None
                note = " ".join(filter(None, [self.numbers_only(sheet, c, r), longer]))
            elif d["kind"] == "error_spread":
                note = self.guard_errors(d)
            else:
                note = None
            notes.append({"cell": d["cell"], "kind": d["kind"], "done": note is not None,
                          "note": note or "Needs a person: no safe automatic repair."})
        if protect:
            self.lock_formulas()
        self.doc.calculateAll()
        return {"notes": notes}

    def block(self, sheet, c, r):
        """First and last row of the run of non-heading cells around (c, r) in this column."""
        top = r
        while top > 0 and sheet.getCellByPosition(c, top - 1).Type == VALUE:
            top -= 1
        end = r
        while sheet.getCellByPosition(c, end + 1).Type == VALUE:
            end += 1
        return top, end

    def numbers_only(self, sheet, c, r):
        top, end = self.block(sheet, c, r)
        last_r, _ = self.used(sheet)
        while end < last_r and sheet.getCellByPosition(c, end + 1).Type == EMPTY and self.dependents(
                sheet.getCellByPosition(c, end + 1)):
            end += 1
        rng = sheet.getCellRangeByPosition(c, top, c, end)
        v = rng.Validation
        v.Type = uno.Enum("com.sun.star.sheet.ValidationType", "DECIMAL")
        v.setOperator(uno.Enum("com.sun.star.sheet.ConditionOperator", "BETWEEN"))
        v.setFormula1("-1000000000")
        v.setFormula2("1000000000")
        v.IgnoreBlankCells = True
        v.ShowErrorMessage = True
        v.ErrorAlertStyle = uno.Enum("com.sun.star.sheet.ValidationAlertStyle", "STOP")
        v.ErrorTitle, v.ErrorMessage = "Numbers only", "Please type just a number here, like 12."
        rng.Validation = v
        return f"{col_name(c)}{top + 1}:{col_name(c)}{end + 1} now accepts numbers only, and says so."

    def guard_errors(self, d):
        done = []
        for ref in d["harmed"]:
            _, _, _, cell = self.locate(ref)
            f = cell.Formula
            if cell.Type == FORMULA and not f.upper().startswith("=IFERROR("):
                spare = "0" if self.dependents(cell) else '""'
                cell.Formula = f"=IFERROR({f[1:]};{spare})"
                done.append(ref)
        return f"{', '.join(done)} stays calm when inputs are blank." if done else None

    def extend_table(self, sheet, c, r):
        """Copy row formulas down and stretch every range that stopped at the table's old end."""
        last_filled = r - 1
        _, last_c = self.used(sheet)
        for rr in range(r, r + GROW):
            for cc in range(last_c + 1):
                if sheet.getCellByPosition(cc, rr).Type != EMPTY:
                    return None  # something lives below the table; moving it is not our call
        new_end = last_filled + GROW
        for cc in range(last_c + 1):
            src = sheet.getCellByPosition(cc, last_filled)
            area = sheet.getCellRangeByPosition(cc, last_filled, cc, last_filled).RangeAddress
            for rr in range(r, new_end + 1):
                to = CellAddress()
                to.Sheet, to.Column, to.Row = area.Sheet, cc, rr
                sheet.copyRange(to, area)
                cell = sheet.getCellByPosition(cc, rr)
                if src.Type == FORMULA:
                    cell.Formula = f'=IF({col_name(c)}{rr + 1}="";"";{cell.Formula[1:]})'
                else:
                    cell.clearContents(VALUE_FLAGS)
        # A1:A14 -> A1:A34, only for ranges on this sheet that ended on the old last row
        pat = re.compile(r"((?:\$?(?:'[^']+'|\w+)[.!])?)(\$?[A-Z]{1,2}\$?)(\d+):((?:\$?(?:'[^']+'|\w+)[.!])?)"
                         r"(\$?[A-Z]{1,2}\$?)(\d+)")
        stretched = []
        for ref in self.formula_cells():
            sh, _, _, cell = self.locate(ref)

            def grow(m):
                name = m.group(1).strip("$.!'")
                here = name == sheet.Name if name else sh.Name == sheet.Name
                same_col = m.group(2).strip("$") == m.group(5).strip("$")
                if here and same_col and int(m.group(6)) == last_filled + 1:
                    return f"{m.group(1)}{m.group(2)}{m.group(3)}:{m.group(4)}{m.group(5)}{new_end + 1}"
                return m.group(0)
            new = pat.sub(grow, cell.Formula)
            if new != cell.Formula:
                cell.Formula = new
                stretched.append(ref)
        if not stretched:
            return None
        return f"The table now counts rows down to {new_end + 1}. Updated {', '.join(stretched)}."

    def lock_formulas(self):
        for sheet in self.sheets():
            if sheet.isProtected():
                continue
            p = sheet.CellProtection
            p.IsLocked = False
            sheet.CellProtection = p
            for rng in sheet.queryContentCells(FORMULA_FLAG):
                q = rng.CellProtection
                q.IsLocked = True
                rng.CellProtection = q
            sheet.protect("")  # no password: a guard rail, not a lock-out


ROOM = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body, mime="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_one(self, method):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BYTES:
                return self.reply(413, {"error": "The workbook is too large."})
            raw = self.rfile.read(n)
            route = (method, self.path)
            if route == ("GET", "/health"):
                return self.reply(200, {"ok": True, "boot": BOOT})
            if route == ("POST", "/open"):
                return self.reply(200, ROOM.open(raw))
            if route == ("GET", "/save"):
                return self.reply(200, ROOM.save(), "application/octet-stream")
            if route == ("GET", "/view"):
                return self.reply(200, ROOM.view())
            if route == ("GET", "/formulas"):
                ROOM.need_doc()
                return self.reply(200, ROOM.formula_cells())
            body = json.loads(raw or b"{}")
            if route == ("POST", "/act"):
                return self.reply(200, ROOM.act(body["cell"], body.get("text", "")))
            if route == ("POST", "/fix"):
                return self.reply(200, ROOM.fix(body["defects"]))
            self.reply(404, {"error": "No such route."})
        except Refused as e:
            self.reply(400, {"error": str(e)})
        except Exception as e:
            self.reply(500, {"error": f"{type(e).__name__}: {e}"})

    def do_GET(self):
        self.handle_one("GET")

    def do_POST(self):
        self.handle_one("POST")


BOOT = f"{os.getpid()}-{int(time.time() * 1000)}"

if __name__ == "__main__":
    ROOM = Room()
    try:
        print(f"fitting room ready on {HOST}:{PORT}", flush=True)
        HTTPServer((HOST, PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        ROOM.stop()
        sys.exit(0)
