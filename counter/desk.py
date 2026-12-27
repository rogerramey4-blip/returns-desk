"""One visit, start to finish: try it, prove it, repair it, prove the repair."""
import sys

from . import brain
from .customers import CUSTOMERS
from .judge import judge, regressions, same

TURNS = 8


def reproduce(room, data, moves, want):
    """Fewest moves that show the defect again on a freshly opened copy, or None.

    Returns (moves, defect as seen on the fresh copy)."""
    for steps in ([moves[-1]], moves):
        room.open(data)
        for cell, text in steps:
            fact = room.act(cell, text)
        found = None if fact.get("error") else judge(fact)
        if found and same(found, want):
            return steps, found
        if len(moves) == 1:
            break
    return None, None


def visit(room, data, who, emit, model=None, gossip=()):
    """Runs one customer. `emit(type, **fields)` receives everything worth showing."""
    customer = CUSTOMERS[who]
    emit("reset", why="A clean computer for the next customer.", seconds=room.reset())
    view = room.open(data)
    game = move = None
    if model:
        # Ask for the first move before saying who is playing, so the page never claims a model that failed.
        try:
            game = model.play(customer, view, gossip, TURNS)
            move = next(game)
        except StopIteration:
            game = model = None
        except Exception as e:
            print("model:", e, file=sys.stderr)
            game = model = None
    emit("enter", who=who, name=customer["name"], tag=customer["tag"], view=view,
         mind="model" if model else "script")
    moves, slips = [], []

    def one(move):
        cell, text, say = move
        if cell is None:
            emit("say", text=say)
            return "Goodbye."
        fact = room.act(cell, text)
        if fact.get("error"):
            emit("say", text=say)
            return brain.aftermath(fact)
        emit("act", say=say, cell=fact["cell"], label=fact["label"], typed=text,
             refused=fact["refused"], shown=fact.get("shown", fact["was_shown"]),
             changes=[{k: c[k] for k in ("cell", "after", "error_after")} for c in fact["changes"]])
        if not fact["refused"]:
            moves.append((fact["cell"], text))
            slip = judge(fact)
            if slip and not any(same(slip, s["defect"]) for s in slips):
                slips.append({"defect": slip, "moves": list(moves)})
                emit("slip", id=len(slips), defect=slip)
        return brain.aftermath(fact)

    if model:
        while True:
            seen = one(move)  # trouble in the fitting room is not the model's fault, so it is not caught here
            try:
                move = game.send(seen)
            except StopIteration:
                break
            except Exception as e:  # the model went away: judge what the customer managed to do
                print("model:", e, file=sys.stderr)
                break
    else:
        for move in customer["script"](view):
            one(move)

    result = {"who": who, "defects": [], "fixed_file": None, "clean": not slips}
    if not slips:
        emit("verdict", text="Nothing to return. The product held up.")
        return result

    # A slip only counts if it happens again on a wiped computer with a fresh copy.
    emit("reset", why="Wiping the computer to check each slip from scratch.", seconds=room.reset())
    proven = []
    for i, s in enumerate(slips, 1):
        steps, seen = reproduce(room, data, s["moves"], s["defect"])
        emit("proof", id=i, ok=steps is not None, steps=[{"cell": c, "type": t} for c, t in steps or []], defect=seen)
        if steps:
            proven.append({"id": i, "defect": seen, "steps": steps})
    if not proven:
        emit("verdict", text="None of it happened twice, so nothing is being returned.")
        return result

    room.open(data)
    original = room.formulas()
    notes = room.fix([p["defect"] for p in proven])
    drift = regressions(original, room.formulas())
    fixed = room.save()
    if not drift:
        emit("reopen", view=room.open(fixed))
    for p in proven:
        note = next(n for n in notes if n["cell"] == p["defect"]["cell"] and n["kind"] == p["defect"]["kind"])
        # Same customer, same moves, on the repaired copy.
        again = retry = None
        if note["done"]:
            room.open(fixed)
            for cell, text in p["steps"]:
                fact = room.act(cell, text)
            again = judge(fact) if not fact.get("error") else p["defect"]
            if not again and p["defect"]["kind"] in ("ignored_text", "error_spread") and p["steps"][-1][1]:
                # Refusing words is half the repair. A plain number in the same cell has to be counted.
                plain = room.act(p["steps"][-1][0], "3")
                if plain.get("error") or plain["refused"] or judge(plain):
                    again = p["defect"]
                    note["note"] += " A plain number there is still not counted, so this needs a person."
            if not fact.get("error"):
                retry = {"cell": fact["cell"], "typed": p["steps"][-1][1], "refused": fact["refused"],
                         "shown": fact.get("shown", fact["was_shown"]),
                         "changes": [{k: c[k] for k in ("cell", "after", "error_after")} for c in fact["changes"]]}
        ok = note["done"] and not again and not drift
        p.update(repair=note["note"], repaired=ok)
        emit("repair", id=p["id"], ok=ok, note=note["note"], retry=retry)
    result["defects"] = proven
    if drift:
        emit("verdict", text="The repair changed results on the original data, so it was thrown away.")
        return result
    good = sum(p["repaired"] for p in proven)
    if good:
        result["fixed_file"] = fixed
    emit("verdict", text=f"{len(proven)} proven, {good} repaired. Original left untouched.")
    return result


def slip_text(product, result):
    """The written report, for the seller."""
    name = CUSTOMERS[result["who"]]["name"]
    out = [f"# Return slip: {product}", "", f"Customer: {name}", ""]
    if not result["defects"]:
        return "\n".join(out + ["No proven defects on this visit.", ""])
    for p in result["defects"]:
        d = p["defect"]
        out += [f"## {d['title']}", "", f"Where: {d['cell']} ({d['label']})", "", "To see it yourself:"]
        out += [f"{i}. In {c}, " + (f"type `{t}`" if t else "clear the cell") for i, (c, t) in enumerate(p["steps"], 1)]
        if d["evidence"]:
            out += ["", "| Result | Before | After |", "|---|---|---|"]
            out += [f"| {e['label'] or e['cell']} | {e['before']} | {e['after']} |" for e in d["evidence"]]
        else:
            out += ["", "No result anywhere in the workbook changed."]
        out += ["", ("Repaired: " if p["repaired"] else "Not repaired: ") + p["repair"], ""]
    return "\n".join(out)
