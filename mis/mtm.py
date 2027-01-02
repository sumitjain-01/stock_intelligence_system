"""
Today's MTM (change since yesterday's close) to the MTM Discord channel, every 30 minutes from 9:30 AM, the last at 4 PM.
Run by the systemd timer stockbot-mtm through run_briefing.py. The channel is the setting mtm_webhook (a secret).
Same sums as the office MTM workbook: change x quantity, and % of the market value now. Look at it without sending:
python3 -m mis.mtm
"""

import time
from datetime import datetime

from mis import db, evening, send


def line(name, day, value):
    """Losses in brackets, as the office writes them: (56.46 Lakhs), ↓(1.2%)"""
    lakhs = abs(day) / 1e5
    amount = f"{lakhs / 100:.2f} Cr" if lakhs >= 100 else f"{lakhs:.2f} Lakhs"
    pct = f"{abs(day) / value * 100 if value else 0:.1f}%"
    if amount == "0.00 Lakhs":
        return f"{name} MTM -: {amount}, {pct}"
    return f"{name} MTM -: ({amount}), ↓({pct})" if day < 0 else f"{name} MTM -: {amount}, ↑{pct}"


def totals(held):
    day, value = {"F&O": 0, "Cash": 0}, {"F&O": 0, "Cash": 0}
    for p in held:
        day[p["type"]] += p["day"]
        value[p["type"]] += p["mv"]
    return day, value


def live(held, stocks):
    """For the page: the MTM of the newest trading day, from the prices saved last. A stock not traded that day has none."""
    newest = max((stocks[p["scrip"]]["price_at"] for p in held), default="")
    if not newest:
        return None
    held = [p if stocks[p["scrip"]]["price_at"][:10] == newest[:10] else {**p, "day": 0} for p in held]
    day, value = totals(held)
    return {"at": newest, "text": text(datetime.fromisoformat(newest), held),
            "parts": [{"name": n, "day": d, "value": v} for n, d, v in
                      (("F&O", day["F&O"], value["F&O"]), ("Cash", day["Cash"], value["Cash"]),
                       ("Total", sum(day.values()), sum(value.values())))]}


def text(now, held):
    day, value = totals(held)
    return (f"MTM on {evening.nth(now.day)} {now:%b %Y} ({now:%-I:%M %p})\n\n{line('F&O', day['F&O'], value['F&O'])}\n"
            f"{line('CASH', day['Cash'], value['Cash'])}\n_\n{line('Total', sum(day.values()), sum(value.values()))}")


def run():
    now = datetime.now(db.IST)
    if evening.market_open(now):
        post(now)


def post(now, waits=(0, 10, 30), **fresh):
    """Send it with prices fetched now. Returns the message; raises RuntimeError when it did not go."""
    with db.connect() as con:
        url = db.setting(con, "mtm_webhook")
    if not send.WEBHOOK.fullmatch(url):
        raise RuntimeError("the MTM Discord channel is not connected")
    message = text(now, evening.fresh(now, **{"wait": 20, **fresh})[0])
    for wait in waits:
        time.sleep(wait)
        try:
            bad = evening.post_text(url, message)
        except Exception as e:                           # may have arrived: never send it twice. The address is in str(e)
            bad = f"could not confirm with Discord ({type(e).__name__})"
            break
        if not bad:
            break
    print(f"[mtm] {bad or 'sent'}")
    if bad:
        raise RuntimeError(bad)
    return message


if __name__ == "__main__":
    at = datetime.now(db.IST)
    print(text(at, evening.fresh(at, wait=5)[0]))
