# The Returns Desk

**Difficult customers try to break your spreadsheet before real ones ask for a refund.**

I sell spreadsheet templates. They work when I use them, because I know how. This agent sends in people who don't:
Pearl types "about 12" where a number goes, Gus types over totals he disagrees with, Dex adds one more row than I planned for, and Ines checks the arithmetic.

When a customer breaks something, the desk:

1. **Proves it.** It wipes the computer, opens a fresh copy and repeats the fewest moves that cause the fault. If it doesn't happen again, it is dropped.
2. **Repairs a copy.** It locks formulas, limits number columns to numbers, and stretches totals over new rows.
3. **Proves the repair.** The same moves are tried on the repaired copy, a plain number has to be counted where words were refused, and every result on the original data must be unchanged. The original file is never touched.

**[Send a customer in](https://returns-counter-cam5c.sprites.app)** (no sign-in needed). Built for Fly.io Hack-mas 2026.

**Status, December 26, 2026:** both Sprites are running and the desk is open to the public. `gemma4:31b` plays all four customers through the Ollama connector, at about 9,000 tokens a visit. A reset takes about 4 seconds. Box is connected: it supplies the owner's workbooks and receives every slip and repaired copy. The Pinecone and Deepgram code is written but has not yet been used against the live services.

## Why it needs Sprites

| Piece | What it does here |
|---|---|
| Checkpoint and restore | The fitting room returns to a clean checkpoint before each customer and before faults are checked, so nothing one customer did can affect the next, or the checks |
| Egress policy | The Sprite that opens workbooks has no way out to the internet |
| Internal service grant | Only the counter can reach the fitting room |
| Scoped token | The counter's one Fly token works on that one Sprite only. Direct exec and read are refused. Resetting also requires permission to manage services, so whoever held the token could take over the fitting room, which has no keys and no internet |
| Connectors | Box, Pinecone, Deepgram and the model are called through the gateway. Their keys are on neither Sprite |

```
 returns-counter                        fitting-room (no keys, no internet)
 web page, customers, judge.py  ──────► room/worker.py + LibreOffice
 connectors: model, Box, Pinecone,      opens the workbook, types, reports facts
 Deepgram                       restore ► back to checkpoint "clean"
```

Learned while building: a token with only the `restore` action gets a plain `403 Forbidden` from the restore endpoint. A restore also replaces services and automations, so the token needs `restore`, `services` and `automations`.

## The owner works from Box

```
Returns Desk/
  Inbox/    drop a workbook here; all four customers visit overnight
  Results/  the return slips and a repaired copy come back here
  Visits/   slips and repaired copies from the public page
```

Your original stays in the Inbox untouched. The Box connector cannot delete, so the desk can't lose a file. Private workbooks never appear on the public page.

## The model does not decide what is broken

A language model plays the customer. It can say a sentence and touch one cell, and it can't type formulas. `counter/judge.py` decides what counts as a fault, using four fixed rules:

- one entry turned results into errors
- a number was accepted as text and skipped by the totals
- a new row was left out of the totals
- typing destroyed a formula

With no model connected, if the model fails at the start, or once the daily allowance is used, customers follow a short script. The page says which one you are watching. Each visitor can send in 15 customers an hour; the whole desk takes 300 a day, 40 of them played by the model.

## Try it on your own computer

You need Python 3.10+ and LibreOffice.

```bash
python -m counter.app                    # opens the desk with the sample product
python -m counter.inbox my-template.xlsx # all four customers, your file, results saved beside it
python -m unittest discover -s tests -t . # needs openpyxl
```

On your own computer, a reset restarts LibreOffice with an empty profile instead of restoring a Sprite.

## Run it on Fly

1. In the dashboard, under Sprites → Connectors, add Box, Pinecone, Deepgram and a model. Limit each to the name prefix `returns-counter`.
2. Run `fly auth login`, then `bash deploy/up.sh room` and `bash deploy/up.sh counter`. The first ends with a timed reset test.
3. Put workbooks in the Box folder `Returns Desk/Inbox`. `python3 -m counter.inbox` tests new ones and writes slips and repaired copies to `Returns Desk/Results`.

## Limits

- It finds four kinds of fault. It does not check whether a formula is the right formula.
- It types into cells. It does not paste blocks, sort, filter or click buttons, and macros never run.
- LibreOffice is not Excel. Some workbooks behave differently there.
- If something sits directly below a table, extending it is left to a person.
- The sample product's four faults were planted for the demo.
