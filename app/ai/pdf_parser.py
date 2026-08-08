"""
pdf_parser.py
-------------
Extracts full text from BSE filing PDFs in original page order.
Uses gpt-4o's large context window — no artificial page/char limits.
"""

import os
import tempfile
import requests
import pdfplumber


BSE_PDF_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.bseindia.com/",
    "Accept":  "application/pdf,*/*",
}

# SEC EDGAR requires a specific User-Agent format
SEC_EDGAR_HEADERS = {
    "User-Agent": "PortfolioRadar sumitsanghavi09@gmail.com",
    "Accept":     "text/html,application/xhtml+xml,application/xml,*/*",
    "Accept-Encoding": "gzip, deflate",
}


def _flush(page) -> None:
    """
    Release a pdfplumber page's parse cache.

    THIS IS THE FIX FOR THE BOT'S MEMORY LEAK. pdfplumber caches every parsed
    object on the Page, and iterating pdf.pages without flushing retains all
    of it. Measured on a 392 KB, 9-page BSE filing: RSS grew 57 MB without
    this call and 1 MB with it. The bot parses filings all day, so that
    compounded into ~650 MB and a daily OOM kill on a 1 GB box.

    Do not remove. flush_cache() is guarded because it does not exist in
    older pdfplumber versions.
    """
    try:
        page.flush_cache()
    except Exception:
        pass


def extract_sec_filing_text(url: str, max_chars: int = 12000) -> str:
    """
    Fetches and extracts text from SEC EDGAR HTML filings (.htm/.html).
    SEC requires a specific User-Agent header — uses SEC_EDGAR_HEADERS.
    Falls back to PDF extraction if URL ends in .pdf.
    """
    if not url or not url.strip():
        return ""

    try:
        print(f"  [SEC] Fetching filing: {url[-70:]}")
        resp = requests.get(url, headers=SEC_EDGAR_HEADERS, timeout=20)
        if resp.status_code != 200:
            print(f"  [SEC] HTTP {resp.status_code}")
            return ""

        content_type = resp.headers.get("Content-Type", "")

        # PDF filing
        if "pdf" in content_type.lower() or url.lower().endswith(".pdf"):
            tmp_path = None
            try:
                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                    tmp.write(resp.content)
                    tmp_path = tmp.name
                with pdfplumber.open(tmp_path) as pdf:
                    texts = []
                    for page in pdf.pages:
                        texts.append(page.extract_text() or "")
                        _flush(page)
                return "\n\n".join(t for t in texts if t.strip())[:max_chars]
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    os.remove(tmp_path)

        # HTML filing (most SEC documents)
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(resp.text, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "header", "ix:header"]):
                tag.decompose()
            text = soup.get_text(separator="\n", strip=True)
            # Collapse excessive blank lines
            import re
            text = re.sub(r"\n{3,}", "\n\n", text)
            print(f"  [SEC] Extracted {len(text)} chars from HTML")
            return text[:max_chars]
        except ImportError:
            import re
            text = re.sub(r"<[^>]+>", " ", resp.text)
            text = re.sub(r"\s+", " ", text).strip()
            return text[:max_chars]

    except Exception as e:
        print(f"  [SEC] Fetch error: {e}")
        return ""


# A financial results table is worth spending extra tokens on; a letterhead
# or signature block is not. Require a row label that only appears in a real
# results statement.
_FIN_ROW_HINTS = (
    "revenue from operations", "revenue front operations",   # common OCR variant
    "total income", "total expenses", "profit before tax",
    "profit for the period", "profit/(loss)", "net profit",
    "earnings per share", "earnings per equity share",
    "total comprehensive income", "ebitda",
)


def _looks_financial(table) -> bool:
    """True if this table is a results statement rather than page furniture."""
    if not table or len(table) < 3:
        return False
    blob = " ".join(
        (cell or "").lower() for row in table[:12] for cell in row
    )
    if not any(h in blob for h in _FIN_ROW_HINTS):
        return False
    # Needs several columns to be worth rendering as a grid — results tables
    # carry current quarter / prior quarter / prior year / YTD side by side.
    widths = [len(r) for r in table if r]
    return bool(widths) and max(widths) >= 3


def _table_to_markdown(table) -> str:
    """
    Render a table as a markdown grid.

    Why this exists: extract_text() flattens a results statement into a
    stream of numbers with the columns lost, which is why the system prompt
    carries so many rules about garbled figures. A markdown grid keeps
    current-quarter, prior-quarter and prior-year figures in their own
    columns, so the model reads them positionally instead of guessing.
    """
    rows = [[(c or "").replace("\n", " ").strip() for c in row] for row in table if row]
    rows = [r for r in rows if any(c for c in r)]
    if len(rows) < 2:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |",
           "|" + "---|" * width]
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(out)


def extract_pdf_text(pdf_url: str, max_chars: int = 25000) -> str:
    """
    Downloads a PDF from BSE and extracts full text in original page order.

    Parameters
    ----------
    pdf_url   : full URL to the PDF
    max_chars : character limit (default 25000 — covers most BSE result PDFs fully)

    Returns
    -------
    Full extracted text string, or "" on failure.
    """

    if not pdf_url or not pdf_url.strip():
        return ""

    tmp_path = None

    try:
        # ── Download PDF ─────────────────────────
        print(f"  [PDF] Downloading: {pdf_url[-60:]}")

        response = requests.get(
            pdf_url,
            headers=BSE_PDF_HEADERS,
            timeout=30,
            stream=True,
        )

        if response.status_code != 200:
            print(f"  [PDF] HTTP {response.status_code} — skipping")
            return ""

        # Check it's actually a PDF (BSE sometimes returns HTML error page)
        content_type = response.headers.get("Content-Type", "")
        if "html" in content_type.lower():
            print(f"  [PDF] Got HTML not PDF — BSE may have blocked")
            return ""

        # ── Save to temp file ────────────────────
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(response.content)
            tmp_path = tmp.name

        # ── Extract all pages in original order ──
        with pdfplumber.open(tmp_path) as pdf:
            total_pages = len(pdf.pages)
            print(f"  [PDF] {total_pages} pages — extracting full text")

            page_texts = []
            chars = 0
            md_tables = 0
            for i, page in enumerate(pdf.pages):
                text = page.extract_text() or ""
                if text.strip():
                    page_texts.append(f"--- Page {i+1} ---\n{text}")
                    chars += len(text)

                # Markdown ONLY for financial results tables. Measured on a
                # real filing: rendering every table as markdown cost +68%
                # tokens, most of it wasted on page furniture. Restricting it
                # to results statements buys the column structure that
                # actually matters for reading figures correctly, at a
                # fraction of the tokens — most filings (dividends, board
                # meetings, director changes) carry no such table and are
                # untouched.
                try:
                    for tb in (page.extract_tables() or []):
                        if not _looks_financial(tb):
                            continue
                        md = _table_to_markdown(tb)
                        if md:
                            page_texts.append(
                                f"--- Page {i+1} · financial table (markdown) ---\n{md}")
                            chars += len(md)
                            md_tables += 1
                except Exception as e:
                    print(f"  [PDF] table extract failed on page {i+1}: {e}")

                _flush(page)   # see _flush: this is the memory leak fix
                # The result is truncated to max_chars anyway, so parsing
                # further pages costs memory and time for text we discard.
                # A 200-page annual report used to be parsed in full to keep
                # the first 25k characters.
                if chars >= max_chars:
                    if i + 1 < total_pages:
                        print(f"  [PDF] Stopping at page {i+1}/{total_pages} "
                              f"— already have {chars} chars")
                    break

            full_text = "\n\n".join(page_texts)

        char_count = len(full_text)
        extra = f", {md_tables} financial table(s) as markdown" if md_tables else ""
        print(f"  [PDF] Extracted {char_count} chars from {total_pages} pages{extra}")

        if char_count > max_chars:
            print(f"  [PDF] Truncating to {max_chars} chars")

        return full_text[:max_chars]

    except Exception as e:
        print(f"  [PDF] Error: {e}")
        return ""

    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
