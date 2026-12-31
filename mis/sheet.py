"""The daily sheet as an Excel file, in the same columns and number formats as the office tracker."""

import io

INT = '#,##0_ ;[Red]\\-#,##0\\ '
DEC = '#,##0.00_ ;[Red]\\-#,##0.00\\ '
COLUMNS = [   # heading, key, format, width, totalled
    ("Sr.No.", None, "General", 7, False), ("Scrip", "scrip", "General", 16, False),
    ("Industry", "industry", "General", 29, False), ("Qty", "qty", INT, 14, True), ("Price", "avg", DEC, 11, False),
    ("Invt Value", "cost", INT, 17, True), ("Market Price", "price", DEC, 14, False),
    ("Market Value", "mv", INT, 17, True), ("P&L (INR)", "pnl", INT, 16, True), ("P&L (%)", "pnl_pct", DEC, 10, False),
    ("Target Price", "target", DEC, 14, False), ("Target Value", "tv", INT, 18, True),
    ("Target P&L (INR)", "tpnl", INT, 19, True), ("Target P&L (%)", "tpnl_pct", INT, 15, False),
    ("Type", "type", "General", 8, False)]


def build(rows, as_on, realised):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Portfolio"
    thin = Side(style="thin", color="555555")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)

    def put(r, c, v, fmt="General", bold=False, fill=None, align=None):
        cell = ws.cell(r, c, v)
        if isinstance(v, str):
            cell.data_type = "s"          # text stays text, never a formula
        cell.number_format, cell.border, cell.font = fmt, box, Font(name="Calibri", size=11, bold=bold)
        if fill:
            cell.fill = PatternFill("solid", fgColor=fill)
        if align:
            cell.alignment = Alignment(horizontal=align)

    for c, (head, _, _, width, _) in enumerate(COLUMNS, 1):
        put(1, c, head, bold=True, fill="DCE9F5", align="center")
        ws.column_dimensions[get_column_letter(c)].width = width
    for i, row in enumerate(rows, 1):
        for c, (_, key, fmt, _, _) in enumerate(COLUMNS, 1):
            put(i + 1, c, i if key is None else row[key], fmt)
    end = len(rows) + 2
    t = {key: sum(r[key] for r in rows) for _, key, _, _, total in COLUMNS if total}
    t["scrip"] = "TOTAL"
    if t["cost"]:
        t["pnl_pct"], t["tpnl_pct"] = t["pnl"] / t["cost"] * 100, t["tpnl"] / t["cost"] * 100
    for c, (_, key, fmt, _, _) in enumerate(COLUMNS, 1):
        put(end, c, t.get(key), fmt, bold=True)
    for r, (label, amount) in enumerate((("Unrealized", t["pnl"]), ("Realized", realised)), end + 1):
        put(r, 8, label, bold=True)
        put(r, 9, amount, INT, bold=True)
    ws.cell(end + 4, 2, f"Portfolio as on {as_on}").font = Font(name="Calibri", size=11, bold=True)
    ws.freeze_panes = "C2"
    ws.page_setup.orientation, ws.page_setup.paperSize = "landscape", 9
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def history(rows):
    """The daily log as an Excel file, newest day first."""
    from datetime import datetime
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font

    cols = [("Date", "date", 13), ("Investment Value", "inv", 18), ("Market Value", "mv", 18), ("Unrealised P&L", "unreal", 17),
            ("Realised P&L", "real", 17), ("Total P&L", "total", 17), ("Day's change", "change", 16), ("Day's return %", "ret", 14),
            ("Equity curve", "idx", 13), ("Cash invested", "cash_inv", 17), ("Cash market value", "cash_mv", 18),
            ("F&O invested", "fno_inv", 16), ("F&O market value", "fno_mv", 18), ("Nifty 50", "nifty", 12), ("Nifty 500", "n500", 12),
            ("Recorded by", None, 13)]
    accounts = sorted({a for r in rows for a in r["accounts"] or ()})
    wb = Workbook(write_only=True)                       # keeps memory low on the 1 GB server
    ws = wb.create_sheet("Daily log")
    ws.freeze_panes = "B2"
    heads = [(h, w) for h, _, w in cols] + [(f"{a} {x}", 18) for a in accounts for x in ("invested", "market value")]

    def cell(v, fmt="General", bold=False):
        c = WriteOnlyCell(ws, v)
        c.number_format, c.font = fmt, Font(name="Calibri", size=11, bold=bold)
        return c
    for i, (_, w) in enumerate(heads):
        ws.column_dimensions[chr(65 + i) if i < 26 else "A" + chr(39 + i)].width = w
    ws.append([cell(h, bold=True) for h, _ in heads])
    for r in reversed(rows):
        line = []
        for _, k, _ in cols:
            if k == "date":
                line.append(cell(datetime.strptime(r["date"], "%Y-%m-%d"), "dd-mmm-yyyy"))
            elif k is None:
                line.append(cell("MIS desk" if r["src"] == "desk" else "MTM Sheet"))
            else:
                v = r[k] * 100 if k == "ret" and r[k] is not None else r[k]
                line.append(cell(v, DEC if k in ("ret", "idx", "nifty", "n500") else INT))
        line += [cell(v, INT) for a in accounts for v in ((r["accounts"] or {}).get(a) or (None, None))]
        ws.append(line)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
