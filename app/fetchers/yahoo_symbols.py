"""
yahoo_symbols.py
----------------
One place that turns a global watchlist entry (ticker + exchange) into the
Yahoo Finance symbols to try. Used by the heatmap and the movers alert.

Why: a bare foreign ticker can silently resolve to a DIFFERENT company on Yahoo
(DNL -> a WisdomTree ETF, KTN -> a bond trust, PDN -> an Invesco ETF, EFR -> a
floating-rate fund). The exchange column decides the suffix, so adding a stock
from the dashboard prices the right company with no code change.
"""

# exchange -> Yahoo suffixes to try, in order ("" = no suffix, i.e. US listing)
EXCHANGE_SUFFIXES = {
    "NYSE": ("",), "NASDAQ": ("",),
    "TSX": (".TO", ".V"),        # Toronto, then TSX Venture (many small miners are on the Venture board)
    "ASX": (".AX",),
    "LSE": (".L",),
    "XETR": (".DE",),
    "HKEX": (".HK",),
    "TSE": (".T",),
    "EURONEXT": (".PA",),
    "BME": (".MC",),
}
ALLOWED_EXCHANGES = tuple(EXCHANGE_SUFFIXES)

# Special cases that the exchange rule cannot express. An empty list = skip.
OVERRIDES = {
    "BP.": ["BP"],        # watchlist stores "BP." ; Yahoo ticker is the NYSE ADR "BP"
    "ENI": ["E"],         # Eni's NYSE ADR
    "HSCEI": [],          # an index, not a stock
}


def yahoo_candidates(symbol: str, exchange: str = "") -> list:
    sym = (symbol or "").strip()
    if not sym:
        return []
    if sym.upper() in OVERRIDES:
        return list(OVERRIDES[sym.upper()])
    sufs = EXCHANGE_SUFFIXES.get((exchange or "").strip().upper())
    if sufs is None:                      # exchange unknown/blank: assume a US ticker
        return [sym]
    out = []
    for s in sufs:
        base = sym.zfill(4) if s == ".HK" and sym.isdigit() else sym   # Yahoo wants 0386.HK
        out.append(base + s)
    return out
