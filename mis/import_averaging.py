"""
One-time: load the old records on the office tracker's Averaging sheet.

    python3 -m mis.import_averaging "Investment Tracker 29th December 2026.xlsx"

The sheet is a stack of blocks: the holding, each purchase, then the new total. Every total is recalculated and
must match the Excel, or nothing is saved. Repeated blocks are loaded once. A purchase without a date stays undated.
"""

import sys

from mis import db

WORDS = ("Exited", "Addition")


def read(ws):
    blocks, cur = [], None
    for r in range(4, ws.max_row + 1):
        a, _, c, d, e, f = (ws.cell(r, i).value for i in range(1, 7))
        c = c.strip() if isinstance(c, str) else c
        if c and c not in WORDS and (not cur or c != cur["scrip"]):
            cur = {"scrip": c, "rows": []}
            blocks.append(cur)
        if cur:
            cur["rows"].append((r, a, c, d, e, f))

    out, seen = [], set()
    for b in blocks:
        def save(date, tag, note, oq, oa, q, p, nq, na):
            rec = (date, b["scrip"], tag, note, oq, oa, q, p, nq, na)
            if rec not in seen:
                seen.add(rec)
                out.append(rec)

        lines = b["rows"]
        tag = next((a for _, a, *_ in lines if a in ("LAS", "Only Cash", "F&O", "MTF")), "")
        if any(isinstance(a, str) and a.startswith("Shifting") for _, a, *_ in lines):
            _, _, _, oq, oa, _ = lines[0]
            bought = next(x for x in lines if x[1] == "Bought in Cash")
            new = next(x for x in lines if x[1] == "New Price")
            save("", "Cash", "Shifted from F&O", oq, oa, new[3] - oq, bought[4], new[3], new[4])
            continue
        qty = cost = 0
        for r, a, c, d, e, f in lines:
            if c == "Exited":
                cost -= cost / qty * d
                qty -= d
            elif d and e and f and (not c or (qty == d and abs(cost - f) < 1)):       # a total row
                if qty != d or abs(cost - f) > 1:
                    sys.exit(f"Row {r}, {b['scrip']}: total does not match ({qty} / {cost:.2f}). Nothing saved.")
            elif c and d and e:
                if qty:
                    save(a.strftime("%Y-%m-%d") if hasattr(a, "strftime") else "", tag,
                         a if isinstance(a, str) and a.startswith("Rights") else "",
                         qty, cost / qty, d, e, qty + d, (cost + d * e) / (qty + d))
                qty, cost = qty + d, cost + d * e
    return out


def main(path):
    from openpyxl import load_workbook
    recs = read(load_workbook(path, data_only=True)["Averaging"])
    with db.connect(write=True) as con:
        if con.execute("SELECT 1 FROM past_averages").fetchone():
            sys.exit("The old averaging records are already loaded. Nothing saved.")
        con.executemany("INSERT INTO past_averages(date,scrip,tag,note,old_qty,old_avg,qty,price,new_qty,new_avg) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)", recs)
        db.log(con, "excel import", "old averaging records", {"records": len(recs)})
    print(f"Saved: {len(recs)} averagings, {len({r[1] for r in recs})} stocks, {sum(not r[0] for r in recs)} without a date.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
