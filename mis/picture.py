"""
The daily sheet as a picture, drawn on the server for the 4 PM send (mis/evening.py).
Same columns, order and look as the picture the page makes (drawSheet in webapp/public/portfolio.js): change both together.
"""

import io
import os

FONTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "fonts")
K = 2                                     # drawn at double size, so it stays sharp when zoomed on a phone
INK, RED, GREEN, NAVY = "#1A1F1D", "#C62828", "#157A43", "#1F3A5F"
COLUMNS = [   # heading (two lines), key, decimals, red when negative, totalled
    (("Sr.No.",), "no", 0, False, False), (("Scrip",), "scrip", None, False, False), (("Industry",), "industry", None, False, False),
    (("Qty",), "qty", 0, False, True), (("Price",), "avg", 2, False, False), (("Invt", "Value"), "cost", 0, False, True),
    (("Market", "Price"), "price", 2, False, False), (("Market", "Value"), "mv", 0, False, True), (("P&L", "(INR)"), "pnl", 0, True, True),
    (("P&L", "(%)"), "pnl_pct", 2, True, False), (("Target", "Price"), "target", 2, False, False),
    (("Target", "Value"), "tv", 0, False, True), (("Target P&L", "(INR)"), "tpnl", 0, True, True),
    (("Target P&L", "(%)"), "tpnl_pct", 0, True, False), (("Type",), "type", None, False, False)]


def indian(v, d=0):
    """-1234567.891 -> -12,34,567.89"""
    whole, _, frac = f"{abs(v):.{d}f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    while head:
        head, tail = head[:-2], head[-2:] + "," + tail
    out = tail + ("." + frac if frac else "")
    return "-" + out if v < 0 and out.strip("0,.") else out


def total(rows):
    t = {key: sum(r[key] for r in rows) for _, key, _, _, add in COLUMNS if add}
    t["scrip"] = "TOTAL"
    if t["cost"]:
        t["pnl_pct"], t["tpnl_pct"] = t["pnl"] / t["cost"] * 100, (t["tv"] / t["cost"] - 1) * 100
    return t


def draw(rows, title):
    """rows: the master sheet, in the order to show. Returns PNG bytes."""
    from PIL import Image, ImageDraw, ImageFont
    fonts = {}

    def font(bold, size=12):
        if (bold, size) not in fonts:
            fonts[bold, size] = ImageFont.truetype(os.path.join(FONTS, "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"), size * K)
        return fonts[bold, size]

    def cells(r):
        out = []
        for _, key, d, red, _ in COLUMNS:
            v = r.get(key)
            text = "" if v is None else str(v) if d is None else indian(v, d)
            out.append((text, d is not None, red and text.startswith("-")))
        return out

    body = [cells({**r, "no": i}) for i, r in enumerate(rows, 1)]
    foot = cells(total(rows))
    row_h, pad, margin, top, head_h, gap, total_h = (n * K for n in (20, 8, 20, 54, 40, 12, 30))
    widths = [int(max([font(True).getlength(t) for t in head] + [font(True).getlength(foot[i][0])]
                      + [font(i == 1).getlength(r[i][0]) for r in body])) + pad * 2 for i, (head, *_) in enumerate(COLUMNS)]
    inner = sum(widths)
    width, end = inner + margin * 2, top + head_h + len(body) * row_h
    height = end + gap + total_h + margin
    img = Image.new("RGB", (width, height), "#FFFFFF")
    pen = ImageDraw.Draw(img)

    def text(t, x, y, right, colour, bold, size=12):
        pen.text((x, y), t, font=font(bold, size), fill=colour, anchor="rm" if right else "lm")

    def line(cs, y, h, bold):
        x = margin
        for i, (t, number, red) in enumerate(cs):
            text(t, x + widths[i] - pad if number else x + pad, y + h // 2, number, RED if red else INK, bold or i == 1)
            x += widths[i]

    def grid(y, n, h):
        for j in range(1, n):
            pen.line((margin, y + j * h, margin + inner, y + j * h), fill="#A9B4C0", width=K)
        x = margin
        for w in widths[:-1]:
            x += w
            pen.line((x, y, x, y + n * h), fill="#A9B4C0", width=K)

    day = sum(r["day"] for r in rows)
    text(title, margin, top // 2 + 2 * K, False, INK, True, 18)
    text(f"Change today {'-' if round(day) < 0 else ''}₹{indian(abs(round(day)))}", width - margin, top // 2 + 2 * K, True,
         RED if round(day) < 0 else GREEN, True, 14)

    pen.rectangle((margin, top, margin + inner, top + head_h), fill=NAVY)
    x = margin
    for i, (head, _, d, _, _) in enumerate(COLUMNS):
        for n, t in enumerate(head):
            y = top + head_h // 2 + ((8 if n else -8) * K if len(head) > 1 else 0)
            text(t, x + widths[i] - pad if d is not None else x + pad, y, d is not None, "#FFFFFF", True)
        x += widths[i]
    for j, r in enumerate(body):
        y = top + head_h + j * row_h
        if j % 2:
            pen.rectangle((margin, y, margin + inner, y + row_h), fill="#F1F5F9")
        line(r, y, row_h, False)
    y = end + gap
    pen.rectangle((margin, y, margin + inner, y + total_h), fill="#DCE6F1")
    line(foot, y, total_h, True)
    grid(top, 1, head_h)
    grid(top + head_h, len(body), row_h)
    grid(y, 1, total_h)
    pen.rectangle((margin, top, margin + inner, end), outline=NAVY, width=3)
    pen.rectangle((margin, y, margin + inner, y + total_h), outline=NAVY, width=3)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()
