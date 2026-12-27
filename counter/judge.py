"""Decides what counts as a defect. Plain rules over facts from the fitting room; no model here.

A customer can complain about anything. Only these rules can print a return slip.
"""
import re

TITLES = {
    "error_spread": "One entry broke the results",
    "ignored_text": "Accepted an entry, then ignored it",
    "uncounted_row": "A new row was left out of the totals",
    "formula_lost": "Typing here destroyed a formula",
}


WORDS = r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|dozen|hundred)\b"


def has_number(text):
    return bool(re.search(r"\d|" + WORDS, text, re.I))


def judge(fact):
    """One customer action in, one defect (or None) out."""
    if fact["refused"]:
        return None  # the product stopped them, which is what it should do
    broke = [c for c in fact["changes"] if c["error_after"] and not c["error_before"]]
    moved = [c for c in fact["changes"] if not c["error_after"]]
    kind = None
    if fact["was_formula"] and fact["became"] != "formula":
        kind, harmed = "formula_lost", broke or moved
    elif broke or (fact["became"] == "text" and fact["dependents_in_error"]):
        # the second half catches a bad entry whose damage was hidden by an earlier one;
        # replaying it alone on a fresh copy then shows exactly what it does
        kind, harmed = "error_spread", broke
    elif (fact["became"] == "text" and has_number(fact["typed"]) and (fact["above"] == "number" or fact["was"] != "text")
          and fact["column_feeds"] + fact["column_feeds_below"] >= 2):
        # not a renamed heading: the numbers above are used by formulas; this one reads as words, so it is skipped
        kind, harmed = "ignored_text", moved
    elif (fact["became"] == "number" and fact["above"] == "number" and fact["column_feeds"] >= 2
          and not fact["dependents"] and not fact["changes"]):
        kind, harmed = "uncounted_row", []
    if not kind:
        return None
    return {"kind": kind, "title": TITLES[kind], "cell": fact["cell"], "label": fact["label"],
            "typed": fact["typed"], "shown": fact["shown"],
            "harmed": [h["cell"] for h in harmed],
            "evidence": [{k: h[k] for k in ("cell", "label", "before", "after")} for h in harmed[:8]]}


def column(cell):
    return re.sub(r"\d+$", "", cell)


def same(a, b):
    """Two slips for the same underlying fault: same rule, same column (same sheet for a lost row)."""
    where = (lambda c: c.split("!")[0]) if a["kind"] == "uncounted_row" else column
    return a["kind"] == b["kind"] and where(a["cell"]) == where(b["cell"])


def regressions(before, after):
    """Results that changed on the seller's own data because of a repair. Should be empty."""
    return [{"cell": k, "before": b["shown"], "after": after.get(k, {}).get("shown", "(gone)")}
            for k, b in before.items() if not b["error"] and after.get(k, {}).get("shown") != b["shown"]]
