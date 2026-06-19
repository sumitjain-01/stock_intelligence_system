from app.fetchers.bse_filings import fetch_bse_filings

filings = fetch_bse_filings()

print(f"Found {len(filings)} filings")

for filing in filings[:5]:
    print("------")
    print(filing["SLONGNAME"])
    print(filing["HEADLINE"])
