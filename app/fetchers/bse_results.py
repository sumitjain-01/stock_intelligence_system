import requests
from bs4 import BeautifulSoup


def fetch_bse_results():

    url = "https://www.bseindia.com/corporates/comp_resultsnew.aspx"

    headers = {
        "User-Agent": "Mozilla/5.0"
    }

    results = []

    try:

        response = requests.get(
            url,
            headers=headers,
            timeout=15
        )

        soup = BeautifulSoup(response.text, "html.parser")

        rows = soup.find_all("tr")

        for row in rows:

            text = row.get_text(" ", strip=True)

            if len(text) < 20:
                continue

            results.append({
                "title": text,
                "link": url
            })

    except Exception as e:

        print(f"BSE Results Error: {e}")

    return results