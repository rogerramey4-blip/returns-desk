"""Real visits in a real LibreOffice: every slip must be true, and every repair must hold."""
import io
import unittest
from pathlib import Path

from openpyxl import load_workbook

from counter.desk import visit
from counter.room import DevRoom

DATA = (Path(__file__).parent.parent / "samples" / "craft-fair-tracker.xlsx").read_bytes()


class Visits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.room = DevRoom()

    @classmethod
    def tearDownClass(cls):
        cls.room.stop()

    def go(self, who, data=DATA):
        self.events = []
        return visit(self.room, data, who, lambda t, **k: self.events.append({"type": t, **k}))

    def total(self, name="Summary!B3"):
        return self.room.formulas()[name]["shown"]

    def test_pearl(self):
        r = self.go("pearl")
        self.assertEqual([p["defect"]["cell"] for p in r["defects"]], ["Sales!C6", "Sales!D6"])
        self.assertTrue(all(p["repaired"] and len(p["steps"]) == 1 for p in r["defects"]))
        self.assertTrue(all(p["defect"]["evidence"] for p in r["defects"]))
        self.room.open(r["fixed_file"])
        self.assertTrue(self.room.act("Sales!C6", "about 12")["refused"])
        self.assertIsNone(self.room.act("Sales!C6", "15")["refused"])

    def test_gus(self):
        r = self.go("gus")
        self.assertEqual({p["defect"]["kind"] for p in r["defects"]}, {"formula_lost", "error_spread"})
        self.assertTrue(all(p["repaired"] for p in r["defects"]))
        self.room.open(r["fixed_file"])
        self.assertTrue(self.room.act("Sales!F7", "1")["refused"])
        self.assertIsNone(self.room.act("Sales!B7", "Hat")["refused"])

    def test_dex_new_row_is_really_counted_after_repair(self):
        r = self.go("dex")
        self.assertEqual(len(r["defects"]), 1)
        self.assertTrue(r["defects"][0]["repaired"])
        self.room.open(r["fixed_file"])
        self.assertEqual(self.total(), "$1,204.00")
        for cell, v in (("Sales!C13", "10"), ("Sales!D13", "7"), ("Sales!E13", "2")):
            self.room.act(cell, v)
        self.assertEqual(self.total(), "$1,274.00")
        self.assertEqual(self.total("Summary!B4"), "$924.15")
        wb = load_workbook(io.BytesIO(r["fixed_file"]))
        self.assertEqual(wb["Sales"]["D13"].number_format, wb["Sales"]["D12"].number_format)

    def test_ines_finds_nothing_wrong_with_correct_use(self):
        r = self.go("ines")
        self.assertTrue(r["clean"])

    def test_everyone_in_turn_leaves_a_product_nobody_can_break(self):
        data = DATA
        for who in ("pearl", "gus", "dex"):
            data = self.go(who, data)["fixed_file"] or data
        for who in ("pearl", "gus", "dex", "ines"):
            r = self.go(who, data)
            self.assertEqual([p["defect"]["title"] + " " + p["defect"]["cell"] for p in r["defects"]], [], who)

    def test_a_broken_model_falls_back_to_the_script(self):
        class Broke:
            def play(self, *a):
                raise OSError("402")
                yield
        ev = []
        r = visit(self.room, DATA, "dex", lambda t, **k: ev.append({"type": t, **k}), Broke())
        self.assertEqual(next(e["mind"] for e in ev if e["type"] == "enter"), "script")
        self.assertEqual(len(r["defects"]), 1)

    def test_words_in_a_new_row_get_both_repairs(self):
        class Says:
            tokens = 0
            def play(self, *a):
                yield "Sales!C4", "Qty 2026", "Tidier."
                yield "Sales!C13", "about 3", "Three or so."
                yield "Sales!C99999", "5", "Down here."
        ev = []
        r = visit(self.room, DATA, "pearl", lambda t, **k: ev.append({"type": t, **k}), Says())
        self.assertEqual([(d["defect"]["cell"], d["repaired"]) for d in r["defects"]], [("Sales!C13", True)])
        self.room.open(r["fixed_file"])
        self.assertTrue(self.room.act("Sales!C13", "about 3")["refused"])
        self.assertIn("Summary!B5", [c["cell"] for c in self.room.act("Sales!C13", "3")["changes"]])

    def test_wiping_replaces_the_whole_computer(self):
        self.room.open(DATA)
        old = self.room.boot()
        self.room.reset()
        self.assertNotEqual(self.room.boot(), old)
        with self.assertRaises(Exception):
            self.room.formulas()

    def test_formulas_and_other_files_are_turned_away(self):
        self.room.open(DATA)
        self.assertIn("error", self.room.act("Sales!C6", '=WEBSERVICE("http://x")'))
        self.assertIn("error", self.room.act("Nope!C6", "1"))
        with self.assertRaises(Exception):
            self.room.open(b"not a workbook")


if __name__ == "__main__":
    unittest.main()
