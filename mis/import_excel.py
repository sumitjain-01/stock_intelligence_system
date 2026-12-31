"""
One-time start: load the office tracker's current holdings as opening balances.

    python3 -m mis.import_excel "Investment Tracker 29th December 2026.xlsx" 2026-12-29

Reads the four account sheets for quantity, price and LAS / Only Cash tag, and the Portfolio sheet for
targets and the carried (master) price. Where the master cost of a stock differs from its accounts, because
of old rollovers or moves, the difference is spread over that stock's accounts by quantity, so the total
always equals the master sheet. Nothing is saved unless the result matches the Excel.
"""

import sys

from mis import db, ledger

LAYOUT = {"RID": (3, 4, 5, 18), "BRD": (3, 4, 5, 18), "ITD": (3, 4, 5, 18), "SSPL": (3, 5, 6, 19)}  # scrip, qty, price, type


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def read(path):
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True)

    ws, stocks = wb["Portfolio"], {}
    for r in range(3, ws.max_row + 1):
        c = lambda col: ws.cell(r, col).value
        if c(3) == "TOTAL":
            total = {"qty": c(5), "cost": c(7), "mv": c(10), "tv": c(15)}
            break
        if c(3) and is_num(c(5)):
            stocks[c(3).strip()] = {"industry": (c(4) or "").strip(), "qty": c(5), "avg": c(6), "price": c(9),
                                    "target": c(14), "remark": (c(21) or "").strip()}

    held = []
    for account, (s, q, p, t) in LAYOUT.items():
        ws = wb[account]
        for r in range(3, ws.max_row + 1):
            if ws.cell(r, s).value == "TOTAL":
                break
            if ws.cell(r, s).value and is_num(ws.cell(r, q).value):
                held.append({"account": account, "scrip": ws.cell(r, s).value.strip(), "qty": ws.cell(r, q).value,
                             "price": ws.cell(r, p).value, "type": ws.cell(r, t).value.strip(),
                             "tag": ws.cell(r, 1).value})

    ws, past = wb["Exited Stocks List"], []
    for r in range(3, ws.max_row + 1):
        c = lambda col: ws.cell(r, col).value
        if c(3) and is_num(c(5)) and c(10):
            past.append((c(10).strftime("%Y-%m-%d"), str(c(3)).strip(), (c(4) or "").strip(), c(5), c(7), c(11), c(13)))
    realised = next(wb["Portfolio"].cell(r, 11).value for r in range(80, 110) if wb["Portfolio"].cell(r, 10).value == "Realized")
    by_account = {}                       # RID shows #REF! and SSPL has none, so those two have no figure
    for account in LAYOUT:
        for r in range(3, 60):
            if wb[account].cell(r, 9).value == "Realized" and is_num(wb[account].cell(r, 10).value):
                by_account[account] = wb[account].cell(r, 10).value
    prev = {row[3]: row[15] for row in wb["Investment Data"].iter_rows(min_row=2, values_only=True) if row[3]}
    return stocks, held, total, past, realised, by_account, prev


def main(path, start):
    stocks, held, total, past, realised, by_account, prev = read(path)
    for scrip, s in stocks.items():
        rows = [h for h in held if h["scrip"] == scrip]
        if sum(h["qty"] for h in rows) != s["qty"]:
            sys.exit(f"{scrip}: the account sheets do not add up to the master quantity. Nothing saved.")
        gap = (s["avg"] * s["qty"] - sum(h["qty"] * h["price"] for h in rows)) / s["qty"]
        for h in rows:
            h["carried"] = h["price"] + gap
    if {h["scrip"] for h in held} != set(stocks):
        sys.exit("The account sheets and the master list different stocks. Nothing saved.")

    with db.connect(write=True) as con:
        if con.execute("SELECT 1 FROM entries").fetchone():
            sys.exit("This database already has entries. Nothing saved.")
        for scrip, s in stocks.items():
            con.execute("INSERT INTO stocks(scrip,industry,target,remark,price,prev,price_at) VALUES(?,?,?,?,?,?,?)",
                        (scrip, s["industry"], s["target"], s["remark"], s["price"], prev.get(scrip) or s["price"], start))
        for h in held:
            if h["qty"] != int(h["qty"]):
                sys.exit(f"{h['scrip']}: quantity is not a whole number. Nothing saved.")
            con.execute("INSERT INTO entries(kind,date,scrip,account,type,qty,price,price2,by_user,at) "
                        "VALUES('OPEN',?,?,?,?,?,?,?,'excel import',?)",
                        (start, h["scrip"], h["account"], h["type"], int(h["qty"]), h["price"], h["carried"], db.now()))
            if h["type"] == "Cash" and h["tag"]:
                con.execute("INSERT INTO tags VALUES(?,?,?,?)", (h["scrip"], h["account"], h["type"], h["tag"].strip()))
        con.executemany("INSERT INTO past_exits(date,scrip,industry,qty,avg,price,pnl) VALUES(?,?,?,?,?,?,?)", past)
        con.executemany("INSERT INTO settings VALUES(?,?)", [("start_date", start), ("excel_realised", str(realised))]
                        + [("excel_realised_" + a, str(v)) for a, v in by_account.items()])

        all_stocks = {s["scrip"]: s for s in db.rows(con, "SELECT * FROM stocks")}
        rows = [ledger.value(m, all_stocks[m["scrip"]]) for m in ledger.master(ledger.compute(db.entries(con))[0])]
        print(f"{'':16}{'Excel':>22}{'MIS desk':>22}")
        for key in ("qty", "cost", "mv", "tv"):
            got = sum(r[key] for r in rows)
            print(f"{key:16}{total[key]:>22,.2f}{got:>22,.2f}")
            if abs(got - total[key]) > 1:
                raise SystemExit(f"{key} does not match the Excel. Nothing saved.")
        db.log(con, "excel import", "opening balances", {"holdings": len(held), "stocks": len(stocks), "past_exits": len(past)})
    print(f"Saved: {len(stocks)} stocks, {len(held)} account holdings, {len(past)} past exits.")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
