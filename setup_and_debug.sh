#!/bin/bash
# Run this script from your project root:
# cd ~/Downloads/stock_intelligence_system
# bash setup_and_debug.sh

echo "======================================"
echo "Step 1: Installing missing packages"
echo "======================================"

pip3 install apscheduler requests feedparser beautifulsoup4 pandas pdfplumber python-dotenv aiohttp

echo ""
echo "======================================"
echo "Step 2: Testing BSE APIs"
echo "======================================"

python3 - << 'PYEOF2'
import requests
import time
from datetime import datetime, timedelta

today   = datetime.today()
from_dmy = (today - timedelta(days=7)).strftime("%d/%m/%Y")
to_dmy   = today.strftime("%d/%m/%Y")

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-site",
})

print("Warming up BSE session...")
session.get("https://www.bseindia.com", timeout=15)
time.sleep(1)

tests = [
    ("Corp Actions - ex_dt DD/MM/YYYY",
     "https://api.bseindia.com/BseIndiaAPI/api/CorporateAction/w",
     {"strType":"C","scripcode":"","industry":"","ex_dt":from_dmy,"rec_dt":"","types":""},
     "https://www.bseindia.com/corporates/corporates_act"),

    ("Corp Actions - no date params",
     "https://api.bseindia.com/BseIndiaAPI/api/CorporateAction/w",
     {"strType":"C","scripcode":"","industry":"","ex_dt":"","rec_dt":"","types":""},
     "https://www.bseindia.com/corporates/corporates_act"),

    ("Financial Results - FinancialResults4",
     "https://api.bseindia.com/BseIndiaAPI/api/FinancialResults4/w",
     {"pageno":"1","strtype":"C","period":"Q","scripcode":"","industry":"","submitType":""},
     "https://www.bseindia.com/corporates/comp_resultsnew"),

    ("Financial Results - with dates",
     "https://api.bseindia.com/BseIndiaAPI/api/FinancialResults4/w",
     {"pageno":"1","strtype":"C","period":"Q","scripcode":"","fromdate":from_dmy,"todate":to_dmy},
     "https://www.bseindia.com/corporates/comp_resultsnew"),

    ("BSE Filings - AnnSubCategoryGetData (should work)",
     "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w",
     {"pageno":1,"strCat":"-1","strPrevDate":"","strScrip":"","strSearch":"P","strToDate":"","strType":"C","subcategory":"-1"},
     "https://www.bseindia.com/corporates/ann.html"),
]

print(f"\n{'ENDPOINT':<45} {'HTTP':>6} {'JSON':>6} {'ROWS':>6}")
print("-" * 70)

for name, url, params, referer in tests:
    try:
        session.headers.update({"Referer": referer, "Origin": "https://www.bseindia.com"})
        session.get(referer, timeout=8)
        time.sleep(0.4)
        r = session.get(url, params=params, timeout=12)
        try:
            data = r.json()
            rows = len(data.get("Table", data.get("Table1", data.get("data", []))))
            print(f"{name:<45} {r.status_code:>6} {'YES':>6} {rows:>6}")
        except:
            preview = r.text[:60].replace('\n','')
            print(f"{name:<45} {r.status_code:>6} {'NO':>6} {'0':>6}  ← {preview}")
    except Exception as e:
        print(f"{name:<45} {'ERR':>6} {'NO':>6} {'0':>6}  ← {str(e)[:40]}")
    time.sleep(0.5)

PYEOF2
