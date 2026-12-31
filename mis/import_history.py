"""
Load the past daily values from the office MTM workbook. Safe to run again with a newer copy: it replaces the Excel days.

    python3 -m mis.import_history "MTM Sheet.xlsx"

Data Sheet            the total portfolio, from 18 March 2020
Cash_FNO_Summary_Log  the cash and F&O split, and the total for days the Data Sheet does not have

What is corrected (everything else is loaded as it is):
  * only trading days are kept, and a day on which the sheet's prices did not move at all is left out
  * realised P&L: up to March 2022 the sheet shows one day's exits, not the running total, and later some exits were
    booked days late. The exits recorded in the desk give the right date; the total stays at the sheet's own figure.
"""

import json
import sys
from datetime import datetime

from mis import db, history

# On this day holdings with an old loss were added to the sheet. It is not a market loss, so the return skips it.
JOINED = "2022-04-01"


def _numbers(*v):
    return all(isinstance(x, (int, float)) for x in v)


def read(path):
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True, read_only=True)
    total, split = {}, {}
    for d, inv, mv, un, real, tot in wb["Data Sheet"].iter_rows(min_row=3, max_col=6, values_only=True):
        if isinstance(d, datetime) and _numbers(inv, mv, un, real, tot):
            if abs(mv - inv - un) > 2 or abs(un + real - tot) > 2:
                sys.exit(f"Data Sheet, {d:%d %b %Y}: the row does not add up. Nothing saved.")
            total[d.strftime("%Y-%m-%d")] = (inv, mv, real)
    for r in wb["Cash_FNO_Summary_Log"].iter_rows(min_row=2, max_col=11, values_only=True):
        d, (ci, cm, _, fi, fm, _, ti, tm, _) = r[0], r[2:11]
        if isinstance(d, datetime) and _numbers(ti, tm):
            whole = _numbers(ci, cm, fi, fm) and abs(ci + fi - ti) < 2 and abs(cm + fm - tm) < 2
            split[d.strftime("%Y-%m-%d")] = (ti, tm, (ci, cm, fi, fm) if whole else (None,) * 4)
    return total, split


def build(total, split, exits, trading, before):
    """Returns the rows to store. exits: [(date, pnl)], trading: set of dates, before: the first day the desk itself records."""
    def booked(day):
        return sum(p for d, p in exits if d <= day)

    # the sheet's running total and the dated exits differ by a fixed amount from some day on: keep the sheet's figure
    running = [d for d in sorted(total) if d >= JOINED]
    fixed = total[running[-1]][2] - booked(running[-1]) if running else 0
    since = next((d for d in running if abs(total[d][2] - booked(d) - fixed) < 1e5), "9999") if fixed else "9999"
    out, last, frozen = [], None, []
    for d in sorted({*total, *split}):
        if d not in trading or d >= before:
            continue
        inv, mv = total[d][:2] if d in total else split[d][:2]
        if last == (inv, mv):
            frozen.append(d)
            continue
        last = (inv, mv)
        out.append((d, inv, mv, booked(d) + (fixed if d >= since else 0), *(split[d][2] if d in split else (None,) * 4), int(d == JOINED)))
    return out, frozen


def main(path):
    total, split = read(path)
    first = min(total)
    index = {s: history.fetch(s, first) for s in history.INDEXES}
    if any(len(v) < 1000 for v in index.values()):
        sys.exit("Yahoo did not give the Nifty history. Nothing saved, try again later.")
    trading = {d for v in index.values() for d in v if d < db.today()}
    with db.connect(write=True) as con:
        start = db.setting(con, "start_date")
        exits = [(r["date"], r["pnl"]) for r in con.execute("SELECT date, pnl FROM past_exits")]
        rows, frozen = build(total, split, exits, trading, start)
        con.execute("DELETE FROM daily WHERE src='excel'")
        con.executemany("INSERT INTO daily(date,inv,mv,realised,cash_inv,cash_mv,fno_inv,fno_mv,skip,src) VALUES(?,?,?,?,?,?,?,?,?,'excel')", rows)
        for s, closes in index.items():
            history.save_closes(con, s, {d: c for d, c in closes.items() if d < db.today()})

        def nice(d):
            return datetime.strptime(d, "%Y-%m-%d").strftime("%-d %b %Y")
        end = rows[-1][0]
        notes = [f"Past values come from the MTM Sheet ({nice(rows[0][0])} to {nice(end)}). From {nice(start)} the desk records every trading day itself."]
        if [d for d in trading if end < d < start]:
            notes.append(f"There is no record between {nice(end)} and {nice(start)}, so the lines join those two days directly.")
        if any(r[-1] for r in rows):
            notes.append(f"On {nice(JOINED)} holdings with an old loss were added to the sheet. The P&L curve shows that step. The return leaves it out.")
        con.execute("INSERT OR REPLACE INTO settings VALUES('history_notes',?)", (json.dumps(notes),))
        db.log(con, "excel import", "past daily values", f"{len(rows)} days, {rows[0][0]} to {end}")
    print(f"Saved {len(rows)} trading days, {rows[0][0]} to {end}. Cash and F&O split on {sum(r[4] is not None for r in rows)} days.")
    print(f"Left out because the prices had not moved: {', '.join(frozen) or 'none'}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
