"""Builds the demo product: a craft-fair profit tracker with four planted, very ordinary bugs.

Planted: totals stop at the last filled row; nothing stops text in number columns; formulas are
not locked; the average divides by a cell the seller tells you to clear.
"""
import datetime
import pathlib

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

wb = Workbook()
s = wb.active
s.title = "Sales"
s["A1"] = "Craft Fair Profit Tracker"
s["A1"].font = Font(bold=True, size=16)
s["A2"] = "Type each sale on its own row. The Summary sheet does the rest."
heads = ["Date", "Item", "Qty", "Price each", "Cost each", "Sales", "Profit"]
fill = PatternFill("solid", fgColor="1F4E46")
for i, h in enumerate(heads, 1):
    c = s.cell(4, i, h)
    c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF"), fill, Alignment(horizontal="center")
rows = [(5, "Wool scarf", 4, 28, 9.5), (5, "Beeswax candle", 12, 14, 4.25), (5, "Felt ornament", 30, 6, 1.1),
        (6, "Wool scarf", 3, 28, 9.5), (6, "Mug, blue glaze", 7, 24, 8), (12, "Felt ornament", 41, 6, 1.1),
        (12, "Beeswax candle", 9, 14, 4.25), (13, "Mug, blue glaze", 5, 24, 8)]
for r, (d, item, q, p, k) in enumerate(rows, 5):
    s.cell(r, 1, datetime.date(2026, 12, d)).number_format = "mmm d"
    s.cell(r, 2, item)
    s.cell(r, 3, q)
    s.cell(r, 4, p).number_format = "$#,##0.00"
    s.cell(r, 5, k).number_format = "$#,##0.00"
    s.cell(r, 6, f"=C{r}*D{r}").number_format = "$#,##0.00"
    s.cell(r, 7, f"=F{r}-C{r}*E{r}").number_format = "$#,##0.00"
end = 4 + len(rows)
for col, w in zip("ABCDEFG", (10, 22, 8, 12, 12, 13, 13)):
    s.column_dimensions[col].width = w

m = wb.create_sheet("Summary")
m["A1"] = "Season summary"
m["A1"].font = Font(bold=True, size=16)
items = [("Total sales", f"=SUM(Sales!F5:F{end})", "$#,##0.00"),
         ("Total profit", f"=SUM(Sales!G5:G{end})", "$#,##0.00"),
         ("Items sold", f"=SUM(Sales!C5:C{end})", "0"),
         ("Profit margin", "=B4/B3", "0.0%"),
         ("Fair days (clear this and type yours)", 4, "0"),
         ("Average sales per day", "=B3/B7", "$#,##0.00")]
for r, (label, v, fmt) in enumerate(items, 3):
    m.cell(r, 1, label)
    m.cell(r, 2, v).number_format = fmt
m.column_dimensions["A"].width, m.column_dimensions["B"].width = 38, 16
out = pathlib.Path(__file__).with_name("craft-fair-tracker.xlsx")
wb.save(out)
print(out.name)
