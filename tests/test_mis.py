"""Run: python3 -m unittest tests.test_mis"""

import io
import os
import tempfile
import unittest

os.environ["MIS_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")

from mis import api, db, history, import_history, ledger, users  # noqa: E402

PW = "test-password-1"


def e(i, kind, date, qty=None, price=0, price2=None, scrip="AAA", account="RID", typ="Cash", account2=None, type2=None):
    return dict(id=i, kind=kind, date=date, qty=qty, price=price, price2=price2, scrip=scrip, account=account, type=typ,
                account2=account2, type2=type2)


class History(unittest.TestCase):
    def setUp(self):
        self.old, db.PATH = db.PATH, os.path.join(tempfile.mkdtemp(), "h.db")
        with db.connect(write=True) as con:
            con.execute("INSERT INTO settings VALUES('start_date','2026-12-29')")
            con.execute("INSERT INTO settings VALUES('excel_realised','1000')")
            con.execute("INSERT INTO stocks(scrip,price) VALUES('AAA',5),('BBB',7)")
            self.add(con, "OPEN", "2026-12-29", 100, 10, 10)
            history.save_closes(con, "^NSEI", {"2026-12-29": 100, "2026-12-30": 101, "2026-12-31": 102})
            history.save_closes(con, "AAA", {"2026-12-29": 11, "2026-12-30": 12})

    def tearDown(self):
        db.PATH = self.old

    def add(self, con, kind, date, qty, price, price2=None, scrip="AAA"):
        con.execute("INSERT INTO entries(kind,date,scrip,account,type,qty,price,price2,by_user,at) VALUES(?,?,?,'RID','Cash',?,?,?,'t','')",
                    (kind, date, scrip, qty, price, price2))

    def rows(self, con):
        history.rebuild(con)
        return history.series(con)

    def test_days_follow_the_entries(self):
        with db.connect(write=True) as con:
            r = self.rows(con)
            self.assertEqual([x["mv"] for x in r], [1100, 1200, 1200])       # no close on the last day: the one before is used
            self.assertEqual([x["total"] for x in r], [1100, 1200, 1200])
            self.assertAlmostEqual(r[1]["ret"], 100 / 1100)
            self.add(con, "BUY", "2026-12-30", 100, 12)                      # money added is not a gain
            r = self.rows(con)
            self.assertEqual((r[1]["inv"], r[1]["mv"], r[1]["change"]), (2200, 2400, 100))
            self.assertAlmostEqual(r[1]["ret"], 100 / 2300)
            self.add(con, "SELL", "2026-12-31", 200, 12)                     # an exit moves P&L from unrealised to realised
            r = self.rows(con)
            self.assertEqual((r[2]["mv"], r[2]["real"], r[2]["change"]), (0, 1200, 0))
            self.assertEqual(r[1]["accounts"], {"RID": [2200, 2400]})
            self.assertEqual(history.years(con, r)[0]["change"], 1200)

    def test_past_days_are_kept_and_corrected(self):
        t = {"2022-03-30": (100, 110, 0), "2022-03-31": (100, 120, 5), "2022-04-01": (200, 190, 30), "2022-04-02": (200, 190, 30),
             "2022-04-04": (200, 195, 30), "2022-04-05": (150, 150, 30), "2022-04-06": (150, 151, 50)}
        exits = [("2022-03-29", 25), ("2022-03-31", 5), ("2022-04-05", 20)]
        rows, frozen = import_history.build(t, {"2022-04-07": (150, 151, (1, 1, 149, 150)), "2022-04-08": (150, 160, (None,) * 4)}, exits,
                                            set(t) - {"2022-04-02"} | {"2022-04-07", "2022-04-08"}, "2026-12-29")
        self.assertEqual([(r[0][5:], r[3]) for r in rows], [("03-30", 25), ("03-31", 30), ("04-01", 30), ("04-04", 30), ("04-05", 50),
                                                           ("04-06", 50), ("04-08", 50)])
        self.assertEqual((frozen, [r[0] for r in rows if r[-1]]), (["2022-04-07"], ["2022-04-01"]))
        with db.connect(write=True) as con:
            con.execute("INSERT INTO daily(date,inv,mv,realised,src) VALUES('2022-04-08',150,160,50,'excel')")
            self.assertEqual([x["src"] for x in self.rows(con)], ["excel", "desk", "desk", "desk"])

    def test_official_prices_win(self):
        real = history.fetch, history.official
        history.fetch = lambda s, since: {"2026-12-29": 11, "2026-12-30": 12.5}
        history.official = lambda d: {**{f"X{i}": 1 for i in range(1000)}, "AAA": 12.75} if d == "2026-12-30" else {}
        try:
            with db.connect(write=True) as con:
                con.execute("INSERT INTO settings VALUES('closes_official','2026-12-29')")
            history.check()
            history._tried = 0
            history.check()                                                  # Yahoo again: must not replace NSE's price
        finally:
            history.fetch, history.official = real
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT close FROM closes WHERE scrip='AAA' AND date='2026-12-30'").fetchone()[0], 12.75)
            self.assertEqual((db.setting(con, "closes_official"), db.setting(con, "history_problem")), ("2026-12-30", ""))
            self.assertEqual(con.execute("SELECT mv FROM daily WHERE date='2026-12-30'").fetchone()[0], 1275)

    def test_check_times(self):
        from datetime import datetime
        def due(now, checked):
            return history._due(datetime.strptime(now, "%Y-%m-%d %H:%M"), checked)
        self.assertTrue(due("2026-12-31 16:01", "2026-12-31 15:00:00"))
        self.assertFalse(due("2026-12-31 18:00", "2026-12-31 16:02:00"))
        self.assertTrue(due("2026-12-31 20:05", "2026-12-31 16:02:00"))
        self.assertFalse(due("2027-01-03 12:00", "2027-01-01 20:02:00"))     # nothing new at the weekend
        self.assertTrue(due("2027-01-02 12:00", "2026-12-31 20:02:00"))


class Evening(unittest.TestCase):
    def test_messages(self):
        from datetime import datetime
        from mis import evening, picture
        self.assertEqual(evening.spot_text(datetime(2026, 12, 30), 62653.2, 25078.65),
                         "Date                - 30th Dec 2026\n\nSeries              -   Spot Rates\n\nBank Nifty      -  62,653\n\n"
                         "Nifty                -  25,079\n\nRatio               -    2.50")
        self.assertEqual([evening.nth(d) for d in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 31)],
                         ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd", "31st"])
        self.assertEqual([picture.indian(-1234567.891, 2), picture.indian(100000), picture.indian(999), picture.indian(-0.2)],
                         ["-12,34,567.89", "1,00,000", "999", "0"])

    def test_mtm(self):
        from datetime import datetime
        from mis import mtm
        now = datetime(2026, 12, 31, 13, 17)
        self.assertEqual(mtm.text(now, [{"type": "F&O", "day": 2462000, "mv": 47e7}, {"type": "Cash", "day": 7000000, "mv": 166e7},
                                        {"type": "Cash", "day": 4000, "mv": 1e7}]),
                         "MTM on 31st Dec 2026 (1:17 PM)\n\nF&O MTM -: 24.62 Lakhs, ↑0.5%\nCASH MTM -: 70.04 Lakhs, ↑0.4%\n_\n"
                         "Total MTM -: 94.66 Lakhs, ↑0.4%")
        self.assertEqual([mtm.line("X", *a) for a in ((-2654000, 160e7), (-81300000, 214e7), (0, 0), (-1, 1e7))],
                         ["X MTM -: (26.54 Lakhs), ↓(0.2%)", "X MTM -: (8.13 Cr), ↓(3.8%)", "X MTM -: 0.00 Lakhs, 0.0%", "X MTM -: 0.00 Lakhs, 0.0%"])

    def test_mtm_loss_format(self):
        from datetime import datetime
        from mis import mtm
        self.assertEqual(mtm.text(datetime(2026, 12, 29, 15, 19), [{"type": "F&O", "day": -5646000, "mv": 46e7},
                                                                   {"type": "Cash", "day": 1699000, "mv": 168e7}]),
                         "MTM on 29th Dec 2026 (3:19 PM)\n\nF&O MTM -: (56.46 Lakhs), ↓(1.2%)\nCASH MTM -: 16.99 Lakhs, ↑0.1%\n_\n"
                         "Total MTM -: (39.47 Lakhs), ↓(0.2%)")

    def test_order_once_a_day_and_holidays(self):
        from datetime import datetime
        from app.fetchers import heatmap
        from mis import evening
        old, sent, fail, day = db.PATH, [], {"spot"}, [db.today()]
        db.PATH = os.path.join(tempfile.mkdtemp(), "e.db")
        with db.connect(write=True) as con:
            con.execute("INSERT INTO settings VALUES('discord_webhook','https://discord.com/api/webhooks/1/x')")
        keep = evening._sheet, evening._spot, evening._heatmap, evening.index, evening.datetime, heatmap.INDIA_HOLIDAYS

        def part(name):
            return lambda url, now: "no" if name in fail else sent.append(name) or ""

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 31, 16, 0, tzinfo=tz)
        evening._sheet, evening._spot, evening._heatmap = map(part, evening.PARTS)
        evening.index, evening.datetime = (lambda s: (1, day[0])), Clock
        try:
            day[0] = "2026-12-30"                        # Nifty did not trade today
            evening.run()
            heatmap.INDIA_HOLIDAYS, day[0] = {"2026-12-31"}, "2026-12-31"
            evening.run()
            self.assertEqual(sent, [])
            heatmap.INDIA_HOLIDAYS = set()
            with self.assertRaises(RuntimeError):
                evening.run()
            self.assertEqual(sent, ["sheet", "heatmap"])
            fail.clear()
            evening.run()
            evening.run()
            self.assertEqual(sent, ["sheet", "heatmap", "spot"])      # only the missing part, and only once
        finally:
            evening._sheet, evening._spot, evening._heatmap, evening.index, evening.datetime, heatmap.INDIA_HOLIDAYS = keep
            db.PATH = old


class Maths(unittest.TestCase):
    def test_average_and_fifo_exit(self):
        pos, ex = ledger.compute([e(1, "BUY", "2026-01-01", 1000, 200), e(2, "BUY", "2026-01-02", 1000, 300),
                                  e(3, "SELL", "2026-01-03", 1000, 320)])
        self.assertAlmostEqual(ex[0]["pnl"], 70000)
        self.assertAlmostEqual(ex[0]["pnl_fifo"], 120000)
        self.assertAlmostEqual(pos[0]["cost"], 250000)
        self.assertEqual([(l["qty"], l["price"]) for l in pos[0]["lots"]], [(1000, 300)])

    def test_rollover(self):
        for new, want in ((1192, 1252), (1172, 1232)):       # contango raises the buy price, backwardation lowers it
            pos, ex = ledger.compute([e(1, "BUY", "2026-01-01", 1500, 1240, typ="F&O"),
                                      e(2, "ROLL", "2026-01-28", None, 1180, new, typ="F&O")])
            self.assertAlmostEqual(pos[0]["cost"] / pos[0]["qty"], want)
            self.assertEqual(ex, [])

    def test_move_keeps_old_loss(self):
        pos, _ = ledger.compute([e(1, "BUY", "2026-01-01", 4000, 310, account="SSPL", typ="F&O"),
                                 e(2, "MOVE", "2026-01-05", 4000, 268.2, 267.9, account="SSPL", typ="F&O", account2="RID", type2="Cash")])
        self.assertEqual((pos[0]["account"], pos[0]["type"], pos[0]["lots"][0]["price"]), ("RID", "Cash", 267.9))
        self.assertAlmostEqual(pos[0]["cost"] / 4000, 309.7)

    def test_backdated_entries_use_date_order(self):
        pos, ex = ledger.compute([e(1, "BUY", "2026-01-01", 10, 100), e(2, "SELL", "2026-01-10", 10, 150),
                                  e(3, "BUY", "2026-01-05", 10, 200)])
        self.assertAlmostEqual(ex[0]["pnl"], 0)
        self.assertEqual(pos[0]["qty"], 10)

    def test_cannot_sell_more_than_held(self):
        with self.assertRaises(ledger.LedgerError):
            ledger.compute([e(1, "BUY", "2026-01-01", 10, 100), e(2, "SELL", "2026-01-02", 11, 100)])

    def test_opening_balance_and_master(self):
        pos, ex = ledger.compute([e(1, "OPEN", "2026-01-01", 100, 50, 60), e(2, "OPEN", "2026-01-01", 300, 40, 50, account="BRD"),
                                  e(3, "SELL", "2026-01-02", 50, 70)])
        self.assertAlmostEqual(ex[0]["pnl"], 500)
        self.assertFalse(ex[0]["fifo_dated"])
        m = ledger.master(pos)
        self.assertEqual((len(m), m[0]["qty"], m[0]["cost"]), (1, 350, 18000))

    def test_averaging_list(self):
        def e(i, kind, **k):
            return {"id": i, "kind": kind, "date": f"2026-01-{i:02}", "scrip": "AAA", "account": "RID", "type": "Cash",
                    "price2": None, "account2": None, "type2": None, **k}
        got = []
        ledger.compute([e(1, "OPEN", qty=100, price=9, price2=10), e(2, "BUY", qty=100, price=20, account="BRD"),
                        e(3, "SELL", qty=100, price=30), e(4, "BUY", qty=100, price=40),
                        e(5, "BUY", qty=50, price=50, type="F&O"),                     # first F&O buy: not an averaging
                        e(6, "MOVE", qty=50, price=52, price2=53, type="F&O", account2="ITD", type2="Cash"),
                        e(7, "MOVE", qty=50, price=60, price2=60, account2="BRD", type2="Cash")], got)
        self.assertEqual([(a["id"], a["account"], a["old_qty"], a["old_avg"], a["price"], a["new_qty"], a["new_avg"]) for a in got],
                         [(2, "BRD", 100, 10, 20, 200, 15), (4, "RID", 100, 20, 40, 200, 30), (6, "ITD", 200, 30, 51, 250, 34.2)])


class Api(unittest.TestCase):
    def setUp(self):
        if os.path.exists(db.PATH):
            os.remove(db.PATH)
        users._fails.clear()
        with db.connect(write=True) as con:
            for name, role in (("boss", "viewer"), ("ed", "editor"), ("adm", "admin")):
                users.create(con, name, role, PW, must_change=False)
            con.execute("INSERT INTO settings VALUES('start_date','2025-12-31')")
        self.t = {n: api.handle("POST", "login", {"user": n, "password": PW}, "")[1]["token"] for n in ("boss", "ed", "adm")}

    def post(self, who, path, **b):
        return api.handle("POST", path, b, self.t.get(who, ""))

    def get(self, who, path="state"):
        return api.handle("GET", path, {}, self.t.get(who, ""))

    def buy(self, who="ed", **kw):
        return self.post(who, "entry", **{**dict(kind="BUY", date="2026-01-05", scrip="aaa", account="RID", type="Cash", qty=10,
                                                price=100, target=300, industry="IT", name="Aaa Ltd", tag="LAS"), **kw})

    def test_nothing_without_login(self):
        for path in ("state", "daily.xlsx", "users", "audit", "past_exits", "me"):
            self.assertEqual(self.get("nobody", path)[0], 401)
        self.assertEqual(self.buy("nobody")[0], 401)

    def test_one_login_opens_the_news_pages(self):
        import http.client
        import json
        import threading
        from http.server import ThreadingHTTPServer
        from webapp import server
        srv = ThreadingHTTPServer(("127.0.0.1", 0), type("Quiet", (server.Handler,), {"log_message": lambda *a: None}))
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        def ask(path, who=None, body=None, auth=None):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_port)
            h = {"Content-Type": "application/json"}
            if who or auth:
                h["Authorization"] = auth or "Bearer " + self.t[who]
            c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), h)
            r = c.getresponse()
            r.read()
            c.close()
            return r.status
        try:
            for path in server.STATIC:                       # the pages open for anyone, and hold no data
                self.assertEqual(ask(path), 200)
            for path in ("/api/summary", "/api/alerts", "/api/watchlist", "/api/costs", "/heatmaps/india_2026-01-01.png"):
                self.assertEqual(ask(path), 401)
                self.assertEqual(ask(path, auth="Bearer wrong"), 401)
                self.assertEqual(ask(path, auth="Basic eDp5"), 401)
            self.assertEqual(ask("/api/watchlist", "boss"), 200)
            change = ("/api/watchlist/add", "/api/watchlist/remove", "/api/costs/fixed", "/api/heatmaps/generate")
            for path in change:
                self.assertEqual(ask(path, body={}), 401)
                self.assertEqual(ask(path, "boss", {}), 403)
            self.assertEqual(ask("/api/heatmaps/generate", "ed", {"region": "none"}), 400)      # let in, nothing started
            self.post("adm", "user_add", name="new1", role="editor", password=PW)
            self.t["new1"] = api.handle("POST", "login", {"user": "new1", "password": PW}, "")[1]["token"]
            self.assertEqual(ask("/api/watchlist", "new1"), 401)       # must choose an own password first
            self.post("adm", "user_edit", name="boss", active=False)
            self.assertEqual(ask("/api/watchlist", "boss"), 401)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_permissions(self):
        self.assertEqual(self.buy("boss")[0], 403)
        for path in ("edit", "delete", "stock", "preview", "user_add", "user_edit"):
            self.assertEqual(self.post("boss", path)[0], 403)
        self.assertEqual(self.post("ed", "user_add", name="x1", role="admin", password=PW)[0], 403)
        self.assertEqual(self.get("ed", "audit")[0], 403)
        self.assertEqual(self.get("boss")[0], 200)

    def test_buy_updates_all_sheets(self):
        code, out = self.buy()
        self.assertEqual((code, out["watch"]), (200, {"name": "Aaa Ltd", "symbol": "AAA"}))
        self.assertNotIn("watch", self.buy(account="BRD", price=200)[1])
        s = self.get("boss")[1]
        self.assertEqual(len(s["positions"]), 2)
        self.assertEqual((s["master"][0]["qty"], s["master"][0]["avg"]), (20, 150))
        self.assertEqual(s["positions"][0]["tag"], "LAS")

    def test_bad_entries_refused(self):
        self.buy()
        for kw in (dict(qty=0), dict(qty=1.5), dict(qty=-5), dict(price="nan"), dict(price="inf"), dict(price=None),
                   dict(date="2025-12-31"), dict(date="2999-01-01"), dict(date="05-01-2026"), dict(account="XYZ"),
                   dict(scrip="<b>x"), dict(kind="OPEN"), dict(kind="SELL", qty=11), dict(kind="ROLL", price2=5),
                   dict(kind="MOVE", price2=5, account2="RID", type2="Cash"), dict(scrip="NEW", name="")):
            self.assertEqual(self.buy(**kw)[0], 400, kw)
        self.assertEqual(len(self.get("ed")[1]["entries"]), 1)

    def test_preview_saves_nothing(self):
        self.buy()
        out = self.post("ed", "preview", kind="SELL", date="2026-01-06", scrip="AAA", account="RID", type="Cash", qty=4, price=120)[1]
        self.assertEqual((out["before"]["qty"], out["after"]["qty"], out["exit"]["pnl"]), (10, 6, 80))
        self.assertEqual(len(self.get("ed")[1]["entries"]), 1)

    def test_delete(self):
        self.buy()
        self.buy(kind="SELL", date="2026-01-06", qty=10, price=120)
        first, second = [x["id"] for x in self.get("ed")[1]["entries"]]
        self.assertEqual(self.post("ed", "delete", id=first)[0], 400)
        self.assertEqual(self.post("ed", "delete", id=second)[0], 200)
        self.assertEqual(self.post("ed", "delete", id=first)[0], 200)
        self.assertEqual(self.get("ed")[1]["positions"], [])
        self.assertEqual(sum(a["action"] == "delete entry" for a in self.get("adm", "audit")[1]), 2)

    def test_edit(self):
        self.buy()
        self.buy(kind="SELL", date="2026-01-06", qty=4, price=120)
        buy, sell = [dict(x) for x in self.get("ed")[1]["entries"]]
        edit = lambda who, e, what="entry", **kw: self.post(who, "edit", **{**e, "what": what, **kw})
        self.assertEqual(edit("ed", buy, price=110, account="RID")[0], 200)
        self.assertEqual(self.get("ed")[1]["exits"][0]["pnl"], 40)
        for kw in (dict(qty=3), dict(account="BRD"), dict(date="2026-01-07"), dict(price=0), dict(date="2025-01-01")):
            self.assertEqual(edit("ed", buy, **kw)[0], 400, kw)          # would leave the exit without shares, or invalid
        self.assertEqual(self.get("ed")[1]["entries"][0]["price"], 110)
        self.assertEqual(edit("ed", sell, qty=10, kind="BUY", scrip="ZZZ")[0], 200)
        s = self.get("ed")[1]
        self.assertEqual((s["entries"][1]["kind"], s["entries"][1]["scrip"], s["positions"]), ("SELL", "AAA", []))
        with db.connect(write=True) as con:
            con.execute("INSERT INTO entries(kind,date,scrip,account,type,qty,price,price2,by_user,at) "
                        "VALUES('OPEN','2025-12-31','AAA','ITD','Cash',5,10,12,'x','x')")
            con.execute("INSERT INTO past_exits VALUES(1,'2024-01-01','OLD','IT',10,5,6,10)")
            con.execute("INSERT INTO past_averages VALUES(1,'','OLD','','',10,10,10,20,20,15)")
            con.execute("INSERT INTO past_averages VALUES(2,'','OLD','','Shifted from F&O',10,10,1,20,11,10.2)")
        opening = next(e for e in self.get("ed")[1]["entries"] if e["kind"] == "OPEN")
        self.assertEqual(edit("ed", opening, price2=13)[0], 400)
        self.assertEqual(edit("adm", opening, price2=13)[0], 200)
        self.assertEqual(self.get("ed")[1]["master"][0]["avg"], 13)
        self.assertEqual(self.post("ed", "edit", what="exit", id=1, date="2024-01-02", qty=10, avg=5, price=8)[0], 200)
        self.assertEqual(self.get("ed", "past_exits")[1][0]["pnl"], 30)
        self.assertEqual(self.post("ed", "edit", what="average", id=1, date="2024-02-01", old_qty=10, old_avg=10, qty=30, price=20)[0], 200)
        self.assertEqual(self.post("ed", "edit", what="average", id=2, date="2024-03-01")[0], 200)
        self.assertEqual([(a["date"], a["new_qty"], a["new_avg"]) for a in self.get("ed", "past_averages")[1]],
                         [("2024-03-01", 11, 10.2), ("2024-02-01", 40, 17.5)])
        self.assertEqual(self.post("ed", "edit", what="users", id=1)[0], 400)
        s = self.get("boss")[1]
        self.assertEqual({k: v["user"] for k, v in s["edited"].items()},
                         {f"entry:{buy['id']}": "ed", f"entry:{sell['id']}": "ed", f"entry:{opening['id']}": "adm",
                          "exit:1": "ed", "average:1": "ed", "average:2": "ed"})
        self.assertEqual(edit("adm", buy, price=111)[0], 200)       # a colleague edits it next: added by ed, edited by adm
        s = self.get("boss")[1]
        self.assertEqual((s["entries"][1]["by_user"], s["edited"][f"entry:{buy['id']}"]["user"]), ("ed", "adm"))

    def test_change_today_for_shares_bought_today(self):
        self.buy(qty=10, price=100)                                       # an older holding
        self.buy(qty=5, price=108, date=db.today())
        with db.connect(write=True) as con:
            con.execute("UPDATE stocks SET price=110, prev=104, price_at=?", (db.today() + " 15:30",))
        s = self.get("boss")[1]
        self.assertEqual((s["master"][0]["day"], s["mtm"]["parts"][2]["day"]), (10 * 6 + 5 * 2, 70))
        with db.connect(write=True) as con:
            con.execute("UPDATE stocks SET price_at='2099-01-01 15:30'")          # the next day they count like the rest
        self.assertEqual(self.get("boss")[1]["master"][0]["day"], 90)

    def test_mtm_page_and_send(self):
        from unittest import mock
        from mis import evening, prices, send
        self.assertIsNone(self.get("boss")[1]["mtm"])
        self.buy()
        self.buy(scrip="bbb", type="F&O", name="Bbb Ltd")
        today = db.today()
        with db.connect(write=True) as con:
            con.execute("UPDATE stocks SET price=110, prev=100, price_at=? WHERE scrip='AAA'", (today + " 10:00",))
            con.execute("UPDATE stocks SET price=90, prev=100, price_at='2026-01-01 15:30' WHERE scrip='BBB'")
        self.assertEqual([(p["name"], p["day"]) for p in self.get("boss")[1]["mtm"]["parts"]],
                         [("F&O", 0), ("Cash", 100), ("Total", 100)])          # BBB did not trade on the newest day
        with db.connect(write=True) as con:
            con.execute("UPDATE stocks SET price_at=? WHERE scrip='BBB'", (today + " 10:00",))
        hook = "https://discord.com/api/webhooks/2/secret"
        with mock.patch.object(send.requests, "post") as post, mock.patch.object(prices, "_run"), \
                mock.patch.object(evening, "index", return_value=(1, today)) as nifty:
            post.return_value.status_code = 204
            self.assertEqual([self.post("nobody", "send_mtm")[0], self.post("boss", "send_mtm")[0]], [401, 403])
            self.assertEqual(self.post("ed", "send_mtm")[0], 502)                # channel not connected
            post.assert_not_called()
            with db.connect(write=True) as con:
                con.execute("INSERT INTO settings VALUES('mtm_webhook',?)", (hook,))
            self.assertNotIn(hook, str(self.get("adm")))
            code, out = self.post("ed", "send_mtm")
            self.assertEqual((code, post.call_args[0][0], post.call_args[1]["json"]["content"]), (200, hook, out["text"]))
            post.side_effect = send.requests.ConnectionError(hook)
            code, out = self.post("ed", "send_mtm")
            self.assertEqual((code, "secret" in str(out)), (502, False))
            self.assertEqual(post.call_count, 2)                                 # never repeated when unsure
            nifty.return_value = (1, "2026-01-01")
            self.assertEqual(self.post("ed", "send_mtm")[0], 400)
            self.assertEqual(post.call_count, 2)

    def test_send_picture(self):
        import base64
        from unittest import mock
        from mis import send
        png, hook = base64.b64encode(b"\x89PNG\r\n\x1a\nabc").decode(), "https://discord.com/api/webhooks/123/SECRET-x"
        go = lambda who="ed", **kw: self.post(who, "send", **{**dict(to=["discord"], image=png, message="hello"), **kw})
        with mock.patch.object(send.requests, "post") as post:
            post.return_value.status_code = 200
            self.assertEqual(go()[0], 400)                                   # not connected yet
            with db.connect(write=True) as con:
                con.execute("INSERT INTO settings VALUES('discord_webhook',?)", (hook,))
            self.assertEqual([go("nobody")[0], go("boss")[0], go(to=["telegram"])[0], go(to=[])[0], go(image="eA==")[0]],
                             [401, 403, 400, 400, 400])
            post.assert_not_called()
            self.assertEqual(go(), (200, {"ok": True, "msg": "Sent to Discord."}))
            self.assertIn("files", post.call_args_list[0].kwargs)
            self.assertEqual(post.call_args_list[1].kwargs["json"]["content"], "hello")
            post.side_effect = send.requests.ConnectionError(hook)
            code, out = go()
        self.assertEqual(code, 502)
        self.assertEqual(self.get("ed")[1]["send_to"], ["discord"])
        with db.connect(write=True) as con:
            con.execute("INSERT INTO settings VALUES('telegram_chat','-100123')")
        from app.telegram import bot_sender
        with mock.patch.object(bot_sender, "BOT_TOKEN", ""):
            self.assertEqual(self.get("ed")[1]["send_to"], ["discord"])
        with mock.patch.object(bot_sender, "BOT_TOKEN", "x"), mock.patch.object(bot_sender, "telegram_request") as tg:
            tg.return_value.status_code = 200
            self.assertEqual(self.get("ed")[1]["send_to"], ["discord", "telegram"])
            self.assertEqual(go(to=["telegram"]), (200, {"ok": True, "msg": "Sent to Telegram."}))
            self.assertEqual(tg.call_args.kwargs["data"], {"chat_id": "-100123", "caption": "hello"})
        self.assertNotIn("SECRET", str(out) + str(self.get("ed")) + str(self.get("adm", "audit")))

    def test_dividends(self):
        base = dict(scrip="aaa", account="RID", type="Cash", qty=1000, dps=20, date="2026-04-01")
        add = lambda who="ed", **kw: self.post(who, "dividend", **{**base, **kw})
        self.assertEqual([add("nobody")[0], add("boss")[0], add(date="")[0], add(tds=20001)[0], add(account="JID")[0], add(dps=0)[0],
                          self.get("nobody", "dividends")[0]], [401, 403, 400, 400, 400, 400, 401])
        add(); add(date="", record_date="2026-03-31"); add(qty=500); add(type="F&O (Rollover)"); add(tds=0)
        rows = {r["id"]: r for r in self.get("boss", "dividends")[1]}
        self.assertEqual([(r["fy"], r["gross"], r["tds"]) for _, r in sorted(rows.items())],
                         [(2027, 20000, 2000), (2026, 20000, 2000), (2027, 10000, 0), (2027, 20000, 0), (2027, 20000, 0)])
        first = min(rows)
        self.assertEqual(self.post("ed", "edit", **{**rows[first], "what": "dividend", "qty": 2000, "tds": 4000})[0], 200)
        self.assertEqual(self.get("ed")[1]["edited"][f"dividend:{first}"]["user"], "ed")
        self.assertEqual(self.post("boss", "delete", what="dividend", id=first)[0], 403)
        self.assertEqual(self.post("ed", "delete", what="dividend", id=first)[0], 200)
        self.assertEqual(self.post("ed", "edit", **{**rows[first], "what": "dividend"})[0], 400)
        self.assertNotIn(first, [r["id"] for r in self.get("ed", "dividends")[1]])
        with db.connect(write=True) as con:                      # old Excel row: no dates, TDS not recorded, closed account
            i = con.execute("INSERT INTO dividends(fy,record_date,date,scrip,account,type,qty,dps,gross,by_user,at) "
                            "VALUES(2022,'','','BBB','JID','F&O',100,5,500,'Excel','x')").lastrowid
        old = next(r for r in self.get("ed", "dividends")[1] if r["id"] == i)
        self.assertEqual(self.post("ed", "edit", **{**old, "what": "dividend", "dps": 6})[0], 200)
        new = next(r for r in self.get("ed", "dividends")[1] if r["id"] == i)
        self.assertEqual((new["fy"], new["gross"], new["tds"], new["account"]), (2022, 600, None, "JID"))

    def test_dividend_amount_from_nse_text(self):
        from mis.auto_dividends import amount, parse_nse
        for text, want in (("Interim Dividend - Rs 6/- Per Share", 6), ("Interim Dividend - Re 1 Per Share", 1),
                           ("Dividend - Rs 2 Per Share & Special Dividend Re 0.75 Per Share", 2.75),
                           ("Special Dividend - Rs 1.50 Per Share/ Interim Dividend - Rs 1.50 Per Share", 3),
                           ("Annual General Meeting/Dividend - Rs 2.50 Per Share", 2.5), ("Dividend - 20%", None),
                           ("Dividend Rs 10 Per Share (Including Special Dividend Of Rs 4)", None),
                           ("Dividend - Rs 5 Per Share/Bonus 1:1", 5)):
            self.assertEqual(amount(text), want, text)
        row = lambda **k: {"symbol": "AAA", "subject": "Dividend - Rs 2 Per Share", "exDate": "11-Sep-2026", "recDate": "12-Sep-2026", **k}
        got = parse_nse([row(), row(series="RR"), row(subject="Special Dividend - Rs 3 Per Share"), row(symbol="ZZZ"),
                         row(exDate="01-Oct-2026", subject="Distribution - Rs 3 Per Unit As Dividend")], {"AAA"})
        self.assertEqual({k: (v["dps"], v["record"]) for k, v in got.items()}, {("AAA", "2026-09-11"): (5, "2026-09-12")})

    def test_automatic_dividends(self):
        from mis import auto_dividends as ad
        def event(scrip, ex, dps):
            with db.connect(write=True) as con:
                con.execute("INSERT OR REPLACE INTO dividend_events(scrip,ex_date,record_date,dps,subject,seen) VALUES(?,?,?,?,'t','x')", (scrip, ex, ex, dps))
                return ad.sync(con)
        rows = lambda: {(r["account"], r["type"]): (r["qty"], r["gross"], r["tds"]) for r in self.get("ed", "dividends")[1]}
        self.buy(qty=1000); self.buy(qty=500, date="2026-01-10"); self.buy(qty=300, account="SSPL", type="F&O")
        self.assertEqual(event("AAA", "2026-01-10", 20), 2)        # bought on the ex-date does not count
        self.assertEqual(rows(), {("RID", "Cash"): (1000, 20000, 2000), ("SSPL", "F&O (Rollover)"): (300, 6000, 0)})
        with db.connect(write=True) as con:
            self.assertEqual(ad.sync(con), 0)                      # running again adds nothing
        self.buy(qty=200, date="2026-01-08")                       # a trade entered late corrects it
        self.assertEqual(rows()[("RID", "Cash")], (1200, 24000, 2400))
        late = next(e for e in self.get("ed")[1]["entries"] if e["date"] == "2026-01-08")
        sold = self.post("ed", "entry", kind="SELL", date="2026-01-10", scrip="AAA", account="SSPL", type="F&O", qty=300, price=100)
        self.assertEqual((sold[0], rows()[("SSPL", "F&O (Rollover)")][0]), (200, 300))       # sold on the ex-date still gets it
        d = {r["account"]: r for r in self.get("ed", "dividends")[1]}
        self.post("ed", "edit", **{**d["RID"], "what": "dividend", "date": "2026-01-25"})     # a person's change is kept
        self.post("ed", "delete", what="dividend", id=d["SSPL"]["id"])
        self.post("ed", "delete", id=late["id"])
        self.assertEqual(rows(), {("RID", "Cash"): (1200, 24000, 2400)})
        event("AAA", "2099-01-01", 5); event("AAA", "2026-01-20", None)                      # not due yet, amount not clear
        self.post("ed", "dividend", scrip="AAA", account="RID", type="Cash", qty=1500, dps=7, date="2026-02-20")
        self.assertEqual(event("AAA", "2026-02-01", 7), 0)         # already typed by hand
        self.assertEqual(len(rows()), 1)
        with db.connect(write=True) as con:                        # nothing is entered for days before the opening balance
            con.execute("INSERT OR REPLACE INTO settings VALUES('start_date','2026-03-01')")
        self.assertEqual(event("AAA", "2026-03-01", 9), 0)
        self.assertEqual(self.post("boss", "dividend_check")[0], 403)

    def test_lockout(self):
        for _ in range(5):
            self.assertEqual(api.handle("POST", "login", {"user": "ed", "password": "wrong"}, "")[0], 401)
        self.assertEqual(api.handle("POST", "login", {"user": "ed", "password": PW}, "")[0], 429)
        self.assertEqual(api.handle("POST", "login", {"user": "boss", "password": PW}, "")[0], 200)

    def test_new_user_must_change_password_and_can_be_blocked(self):
        self.post("adm", "user_add", name="Neha", role="viewer", password=PW)
        self.t["neha"] = api.handle("POST", "login", {"user": "neha", "password": PW}, "")[1]["token"]
        self.assertEqual(self.get("neha", "me")[1]["must_change"], 1)
        self.assertEqual(self.get("neha")[0], 403)
        self.assertEqual(self.post("neha", "password", old=PW, new="short")[0], 400)
        self.assertEqual(self.post("neha", "password", old=PW, new="another-password")[0], 200)
        self.assertEqual(self.get("neha")[0], 401)
        self.t["neha"] = api.handle("POST", "login", {"user": "neha", "password": "another-password"}, "")[1]["token"]
        self.assertEqual(self.get("neha")[0], 200)
        self.post("adm", "user_edit", name="neha", active=False)
        self.assertEqual(self.get("neha")[0], 401)
        self.assertEqual(self.post("adm", "user_edit", name="adm", active=False)[0], 400)

    def test_daily_sheet(self):
        self.buy()
        self.buy(scrip="BBB", name="Bbb", price=50)
        with db.connect(write=True) as con:
            con.executemany("INSERT INTO settings VALUES(?,?)", [("excel_realised", "5000"), ("excel_realised_BRD", "700")])
        self.assertEqual(self.post("ed", "entry", kind="SELL", date="2026-01-06", scrip="AAA", account="RID", type="Cash",
                                   qty=4, price=110)[0], 200)
        self.assertEqual(self.get("boss")[1]["excel_realised_by"], {"BRD": 700.0})
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(self.get("boss", "daily.xlsx")[1])).active
        self.assertEqual([ws.cell(4, c).value for c in (2, 4, 6)], ["TOTAL", 16, 1100])
        self.assertEqual([ws.cell(6, c).value for c in (8, 9)], ["Realized", 5040])
        self.assertEqual(ws.max_column, 15)


if __name__ == "__main__":
    unittest.main()
