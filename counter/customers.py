"""The queue. Each customer has a character for the model, and a short script for when it is off."""
import re


def _inputs(view):
    """Number cells under a heading, as (sheet, column, first row, last row)."""
    out = []
    for s in view["sheets"]:
        cols = {}
        for ref, c in s["cells"].items():
            m = re.fullmatch(r"([A-Z]+)(\d+)", ref)
            if c["kind"] == "number":
                cols.setdefault(m[1], []).append(int(m[2]))
        for col, rows in cols.items():
            rows.sort()
            if len(rows) >= 3 and rows[-1] - rows[0] == len(rows) - 1:
                head = s["cells"].get(f"{col}{rows[0] - 1}", {}).get("shown", "")
                out.append((s["name"], col, rows[0], rows[-1], head))
    return out


def _tables(view):
    cols = [i for i in _inputs(view) if not re.search(r"date|day|when", i[4], re.I)]
    return cols or _inputs(view)


def _kind(view, kind):
    return [(s["name"], ref) for s in view["sheets"] for ref, c in s["cells"].items() if c["kind"] == kind]


def pearl(view):
    said = ["I don't remember exactly, dear. About twelve.", "And I'd have asked about twelve for it."]
    for (sheet, col, a, b, head), say in zip(_tables(view), said):
        yield f"{sheet}!{col}{a + 1}", "about 12", say
    yield None, None, "It was fine until I answered its questions."


def gus(view):
    forms = _kind(view, "formula")
    if forms:
        sheet, ref = forms[len(forms) // 3]
        yield f"{sheet}!{ref}", "100", "That number's wrong. I'll just put the right one in myself."
    lone = [x for x in _kind(view, "number") if not any(
        x[0] == s and re.match(rf"{c}\d", x[1]) for s, c, *_ in _inputs(view))]
    for sheet, ref in lone[:1]:
        yield f"{sheet}!{ref}", "", "First thing I do is empty out somebody else's numbers."
    yield None, None, "I'd like to speak to whoever made this."


def dex(view):
    by_sheet = {}
    for sheet, col, a, b, head in _inputs(view):
        by_sheet.setdefault((sheet, b), []).append((col, head))
    for (sheet, b), cols in list(by_sheet.items())[:1]:
        for i, (col, head) in enumerate(cols):
            text = "12/20/2026" if re.search(r"date|day|when", head, re.I) else str(5 + i)
            yield f"{sheet}!{col}{b + 1}", text, ["New sale, next empty row.", "Tab.", "Tab.", "Done."][min(i, 3)]
    yield None, None, "Cool, it's all in there. Right?"


def ines(view):
    for sheet, col, a, b, head in _tables(view)[:1]:
        yield f"{sheet}!{col}{a}", "2", "I'm changing one number to see if the total follows."
    yield None, None, "I always check the arithmetic. Always."


CUSTOMERS = {
    "pearl": {"name": "Pearl", "tag": "types the way she talks", "script": pearl, "voice": "aura-2-cora-en",
              "brief": "You are Pearl, 81, warm and chatty. You sell knitting at church fairs. You type "
                       "numbers the way you would say them out loud: 'about 12', 'a dozen', '15 or so', "
                       "'$4 each'. You never notice error messages at first."},
    "gus": {"name": "Gus", "tag": "knows better than the formula", "script": gus, "voice": "aura-2-zeus-en",
            "brief": "You are Gus, a retired contractor who trusts his own arithmetic over any computer. "
                     "You empty cells that hold other people's numbers, and you type over totals you "
                     "disagree with. You are gruff but not cruel."},
    "dex": {"name": "Dex", "tag": "has forty seconds", "script": dex, "voice": "aura-2-arcas-en",
            "brief": "You are Dex, between two customers at your own market stall. You add new sales on "
                     "the next empty row, filling each column quickly, and never read instructions."},
    "ines": {"name": "Ines", "tag": "checks the arithmetic", "script": ines, "voice": "aura-2-thalia-en",
             "brief": "You are Ines, a careful bookkeeper. You change one ordinary number at a time to "
                      "see whether the totals follow. You add a row and check that it was counted."},
}
