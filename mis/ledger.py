"""
Portfolio maths. Every holding, average and P&L is worked out by replaying the entries, never stored.

Each holding (scrip + account + type) carries two costs:
  cost  carried cost, average method: rollover and move differences stay in it. Used on the MIS sheets.
  lots  what was actually paid, oldest first. Used for FIFO (tax).

Entry kinds, with the meaning of price / price2:
  OPEN  opening balance     price = account's own price, price2 = carried cost
  BUY   purchase            price
  SELL  exit                price
  ROLL  F&O rollover        price = old month sold at, price2 = new month bought at (always full quantity)
  MOVE  F&O to Cash, or to another account: price = sold at, price2 = bought at
"""

from datetime import datetime

ACCOUNTS = ("RID", "BRD", "ITD", "SSPL")
TYPES = ("Cash", "F&O")


class LedgerError(ValueError):
    """An entry that cannot be right; the message is shown to the user."""


def _indian(n):
    """1234567 -> 12,34,567"""
    s = str(n)
    head, tail = s[:-3], s[-3:]
    while head:
        head, tail = head[:-2], head[-2:] + "," + tail
    return tail


def _take(lots, qty):
    """Remove qty from the oldest lots. Returns (cost, whether every lot had a real purchase date)."""
    left, cost, dated = qty, 0.0, True
    while left > 0:
        lot = lots[0]
        n = min(left, lot["qty"])
        cost += n * lot["price"]
        dated = dated and lot["dated"]
        lot["qty"] -= n
        left -= n
        if lot["qty"] == 0:
            lots.pop(0)
    return cost, dated


def compute(entries, averaged=None):
    """Returns (open positions, exits). Pass a list as averaged to collect every purchase of a stock already held."""
    book, exits = {}, []

    def pos(scrip, account, typ):
        return book.setdefault((scrip, account, typ),
                               {"scrip": scrip, "account": account, "type": typ, "qty": 0, "cost": 0.0, "lots": []})

    def add(e, account, typ, qty, price, moved=False):
        """Note an averaging: old and new average of the stock over all accounts, as on the master sheet."""
        held = [p for (s, _, t), p in book.items() if (s, t) == (e["scrip"], typ) and p["qty"]]
        old, cost = sum(p["qty"] for p in held), sum(p["cost"] for p in held)
        if averaged is not None and old:
            averaged.append({"id": e["id"], "date": e["date"], "scrip": e["scrip"], "account": account, "type": typ,
                             "note": "Moved from " + e["type"] if moved else "", "old_qty": old, "old_avg": cost / old,
                             "qty": qty, "price": price, "new_qty": old + qty, "new_avg": (cost + qty * price) / (old + qty)})

    for e in sorted(entries, key=lambda e: (e["date"], e["id"])):
        p, kind = pos(e["scrip"], e["account"], e["type"]), e["kind"]
        if kind in ("OPEN", "BUY"):
            if kind == "BUY":
                add(e, e["account"], e["type"], e["qty"], e["price"])
            p["qty"] += e["qty"]
            p["cost"] += e["qty"] * (e["price2"] if kind == "OPEN" else e["price"])
            p["lots"].append({"qty": e["qty"], "price": e["price"], "date": e["date"], "dated": kind == "BUY",
                              "bought": kind == "BUY"})
            continue

        qty = p["qty"] if kind == "ROLL" else e["qty"]
        if not qty or qty > p["qty"]:
            day = datetime.strptime(e["date"], "%Y-%m-%d").strftime("%-d %b %Y")
            raise LedgerError(f"{e['account']} holds only {_indian(p['qty'])} {e['scrip']} ({e['type']}) on {day}.")
        avg = p["cost"] / p["qty"]

        if kind == "ROLL":
            p["cost"] += qty * (e["price2"] - e["price"])
            p["lots"] = [{"qty": qty, "price": e["price2"], "date": e["date"], "dated": True}]
            continue

        fifo, dated = _take(p["lots"], qty)
        p["qty"] -= qty
        p["cost"] = p["cost"] - avg * qty if p["qty"] else 0.0
        if kind == "SELL":
            exits.append({"id": e["id"], "date": e["date"], "scrip": e["scrip"], "account": e["account"],
                          "type": e["type"], "qty": qty, "price": e["price"],
                          "avg": avg, "pnl": (e["price"] - avg) * qty,
                          "fifo": fifo / qty, "pnl_fifo": e["price"] * qty - fifo, "fifo_dated": dated})
        elif kind == "MOVE":
            if e["type2"] != e["type"]:       # a transfer between accounts does not change the stock's average
                add(e, e["account2"], e["type2"], qty, avg + e["price2"] - e["price"], moved=True)
            q = pos(e["scrip"], e["account2"], e["type2"])
            q["qty"] += qty
            q["cost"] += qty * (avg + e["price2"] - e["price"])
            q["lots"].append({"qty": qty, "price": e["price2"], "date": e["date"], "dated": True})
        else:
            raise LedgerError(f"Unknown entry type {kind}.")
    return [p for p in book.values() if p["qty"]], exits


def value(p, stock):
    """Add prices, P&L and target figures to a holding (or a combined master row)."""
    price, prev, target = stock["price"] or 0, stock["prev"] or stock["price"] or 0, stock["target"] or 0
    cost, mv, tv = p["cost"], p["qty"] * price, p["qty"] * target
    # shares bought on the day of the price gain or lose from their buy price, the rest from the close before
    new = [l for l in p["lots"] if l.get("bought") and l["date"] == stock["price_at"][:10]]
    day = p["qty"] * (price - prev) - sum(l["qty"] * (l["price"] - prev) for l in new)
    return {**{k: v for k, v in p.items() if k != "lots"},
            "industry": stock["industry"], "remark": stock["remark"],
            "avg": cost / p["qty"], "actual": sum(l["qty"] * l["price"] for l in p["lots"]) / p["qty"],
            "price": price, "mv": mv, "pnl": mv - cost, "pnl_pct": (mv / cost - 1) * 100 if cost else 0,
            "day": day, "target": target, "tv": tv,
            "tpnl": tv - cost, "tpnl_pct": (tv / cost - 1) * 100 if cost else 0}


def master(positions):
    """Combine the accounts: one row per scrip and type."""
    rows = {}
    for p in positions:
        m = rows.setdefault((p["scrip"], p["type"]),
                            {"scrip": p["scrip"], "type": p["type"], "qty": 0, "cost": 0.0, "lots": [], "accounts": []})
        m["qty"] += p["qty"]
        m["cost"] += p["cost"]
        m["lots"] += p["lots"]
        m["accounts"].append(p["account"])
    return list(rows.values())
