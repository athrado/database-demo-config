"""Make the sample documents of a config: one PDF per transaction that carries a receipt (doc_id), and one web page
per customer that lists their documents with links.

    python make_documents.py                       # the banking config -> documents_out/banking/
    python make_documents.py --config banking --out documents_out

The files are named like the links in the data: DOC8001.pdf (the transaction's doc_id) and documents-C004.html (the
customer's documents_page_url). Upload the whole folder to the Blob container (see the README, "Hosting the
documents"); the links in the config then work. The links are built from EXT_DATA_DOCS_URL and EXT_DATA_DOCS_SAS
in .env, so set those first, then (re)load the config.

Everything in the documents is fictional and says so. No extra library is needed: the PDFs are written directly.
"""
from __future__ import annotations

import argparse
import html
import sys
from pathlib import Path

import datasets

BANK = "Banca Esempio (fictional demo bank)"
FOOTER = "SAMPLE DOCUMENT - fictional data for demonstration only. Not a real bank document."


# ---------------------------------------------------------------- a tiny PDF writer
ACCENT = (0.15, 0.39, 0.92)                                                  # the blue of the header band when nothing else is asked
GREY = (0.42, 0.45, 0.50)
CATEGORY_COLOURS = {                                                         # one colour per kind of document: PDF header and the dot on the page
    "Transfer receipt": (0.15, 0.39, 0.92), "Card receipt": (0.49, 0.23, 0.93), "F24 receipt": (0.85, 0.47, 0.02),
    "CBILL receipt": (0.05, 0.58, 0.53), "Direct debit notice": (0.09, 0.64, 0.29)}
STATUS_COLOURS = {"completed": (0.09, 0.64, 0.29), "pending": (0.85, 0.47, 0.02)}

# Helvetica character widths (1/1000 em) from space to ~, to right-align, centre and shorten text without a font library
_WIDTHS = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
           556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
           1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
           667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
           333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
           556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]


def _pdf_text(text: str) -> bytes:
    """Escape for a PDF string; the font uses WinAnsi, so euro signs and accents survive."""
    data = str(text).encode("cp1252", errors="replace")
    return data.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def text_width(text: str, size: float, bold: bool = False) -> float:
    """Roughly how wide a text is in points (bold text is about 7% wider)."""
    units = sum(_WIDTHS[ord(c) - 32] if 32 <= ord(c) < 127 else 556 for c in str(text))
    return units * size / 1000 * (1.07 if bold else 1.0)


def _fit(text: str, size: float, bold: bool, room: float) -> str:
    """The text, shortened with ... if it would not fit in `room` points."""
    text = str(text)
    if text_width(text, size, bold) <= room:
        return text
    while text and text_width(text + "...", size, bold) > room:
        text = text[:-1]
    return text + "..."


def _rgb(colour) -> bytes:
    return f"{colour[0]:.3f} {colour[1]:.3f} {colour[2]:.3f}".encode()


def _text(x: float, y: float, size: float, text: str, bold: bool = False, colour=(0, 0, 0), matrix: str | None = None) -> bytes:
    position = matrix or f"{x:.1f} {y:.1f} Td"
    return (b"BT " + _rgb(colour) + b" rg " + (b"/F2 " if bold else b"/F1 ") + f"{size:g} Tf ".encode() + position.encode()
            + b" (" + _pdf_text(text) + b") Tj ET")


def _box(x: float, y: float, w: float, h: float, colour) -> bytes:
    return _rgb(colour) + f" rg {x:.1f} {y:.1f} {w:.1f} {h:.1f} re f".encode()


def _line(x1: float, x2: float, y: float, colour=(0.88, 0.89, 0.91)) -> bytes:
    return _rgb(colour) + f" RG 0.5 w {x1:.1f} {y:.1f} m {x2:.1f} {y:.1f} l S".encode()


def make_pdf(title: str, subtitle: str, rows: list, footer: str = FOOTER, accent=ACCENT, headline: tuple | None = None,
             badge: tuple | None = None, number: str = "") -> bytes:
    """One A4 page: a coloured header band, an optional summary box (headline = (label, value), badge = (text, colour)),
    the label/value rows in two columns (a row (label, value, True) takes the full width), a footer note and a SAMPLE watermark."""
    right, left = 547.0, 48.0
    ops: list[bytes] = []
    ops.append(_text(0, 0, 96, "SAMPLE", bold=True, colour=(0.94, 0.94, 0.95), matrix="0.8192 0.5736 -0.5736 0.8192 110 250 Tm"))   # behind everything
    ops.append(_box(0, 722, 595, 120, accent))                                                    # header band
    ops.append(_box(0, 718, 595, 4, tuple(c * 0.72 for c in accent)))
    ops.append(_text(left, 812, 10, subtitle, colour=(1, 1, 1)))
    ops.append(_text(left, 766, 27, title, bold=True, colour=(1, 1, 1)))
    if number:
        ops.append(_text(right - text_width("DOCUMENT NO.", 8), 812, 8, "DOCUMENT NO.", colour=(1, 1, 1)))
        ops.append(_text(right - text_width(number, 15, True), 790, 15, number, bold=True, colour=(1, 1, 1)))

    y = 690.0
    if headline:                                                                                  # the summary box: amount and status
        ops.append(_box(left, 596, right - left, 96, (0.955, 0.965, 0.985)))
        ops.append(_box(left, 596, 5, 96, accent))
        ops.append(_text(left + 24, 666, 8.5, str(headline[0]).upper(), colour=GREY))
        ops.append(_text(left + 24, 622, 30, headline[1], bold=True))
        if badge:
            label = str(badge[0]).upper()
            width = text_width(label, 9.5, True) + 26
            ops.append(_box(right - 22 - width, 650, width, 24, badge[1]))
            ops.append(_text(right - 22 - width + 13, 658, 9.5, label, bold=True, colour=(1, 1, 1)))
        y = 560.0

    column_x, column_width = (left, 316.0), 215.0
    pending = None

    def cell(row, x: float, top: float, room: float) -> None:
        ops.append(_text(x, top, 8, str(row[0]).upper(), colour=GREY))
        ops.append(_text(x, top - 16, 11.5, _fit(row[1], 11.5, True, room), bold=True))

    def finish_row(first, second) -> None:
        nonlocal y
        cell(first, column_x[0], y, column_width)
        if second:
            cell(second, column_x[1], y, column_width)
        ops.append(_line(left, right, y - 27))
        y -= 48

    for row in rows[:14]:
        if y < 100:
            break
        if len(row) > 2 and row[2]:                                                               # a wide row: its own line
            if pending:
                finish_row(pending, None)
                pending = None
            cell(row, left, y, right - left)
            ops.append(_line(left, right, y - 27))
            y -= 48
        elif pending is None:
            pending = row
        else:
            finish_row(pending, row)
            pending = None
    if pending:
        finish_row(pending, None)

    ops.append(_line(left, right, 62, accent))
    ops.append(_text((595 - text_width(footer, 8)) / 2, 44, 8, footer, colour=(0.5, 0.52, 0.56)))
    stream = b"\n".join(ops)

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for object_number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{object_number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


# ---------------------------------------------------------------- what goes into a document
def euro(amount, currency="EUR") -> str:
    return f"{currency} {abs(float(amount)):,.2f}"


def build_pdf(tx: dict, data: dict) -> bytes:
    """The receipt of one transaction, from the transaction's own fields."""
    customer = data["customers"].get(tx["customer_id"], {})
    account = data.get("accounts", {}).get(tx.get("account_id"), {})
    payee = tx.get("beneficiary_name") or "(not stated: see the description)"
    category = tx.get("doc_category", "Receipt")
    status = str(tx.get("status", ""))
    rows = [
        ("Document number", tx["doc_id"]),
        ("Reference", tx.get("reference", "")),
        ("Booking date", datasets.day_text(tx.get("booking_date", ""))),       # stored as 2026-10-15, printed as 15 October 2026
        ("Value date", datasets.day_text(tx.get("value_date", ""))),
        ("Payment type", tx.get("payment_type", "")),
        ("Customer", customer.get("name", "")),
        ("Account (IBAN)", account.get("iban", "")),
        ("Beneficiary", payee),
    ]
    if tx.get("beneficiary_iban"):
        rows.append(("Beneficiary IBAN", tx["beneficiary_iban"], True))
    rows.append(("Description (causale)", tx.get("causale", ""), True))
    return make_pdf(category, BANK, rows, accent=CATEGORY_COLOURS.get(category, ACCENT),
                    headline=("Amount", euro(tx.get("amount", 0), tx.get("currency", "EUR"))),
                    badge=(status.capitalize(), STATUS_COLOURS.get(status.lower(), GREY)) if status else None,
                    number=tx["doc_id"])


# ---------------------------------------------------------------- the documents page of one customer
def _hex(colour) -> str:
    return "#%02x%02x%02x" % tuple(round(c * 255) for c in colour)


def customer_page(customer_id: str, customer: dict, transactions: dict) -> str:
    groups: dict[str, list[dict]] = {}
    for tx in transactions.values():
        if tx.get("customer_id") == customer_id and tx.get("doc_id"):
            groups.setdefault(tx.get("doc_category", "Document"), []).append(tx)
    sections, total = "", 0
    for kind, items in sorted(groups.items()):
        total += len(items)
        rows = ""
        for t in sorted(items, key=lambda x: str(x.get("booking_date", "")), reverse=True):      # the newest first
            amount = f'<span class="a">{html.escape(euro(t["amount"], t.get("currency", "EUR")))}</span>' if t.get("amount") not in (None, "") else ""
            rows += (f'<li><a href="{html.escape(t["doc_url"], quote=True)}" target="_blank" rel="noopener">{html.escape(t.get("doc_title") or t["doc_id"])}</a>'
                     f'<span class="d">{html.escape(datasets.day_text(t.get("booking_date", "")))}</span>{amount}</li>')
        dot = _hex(CATEGORY_COLOURS.get(kind, ACCENT))
        sections += (f'<h2><span class="dot" style="background:{dot}"></span>{html.escape(kind)}s <span class="n">{len(items)}</span></h2>'
                     f'<ul style="--c:{dot}">{rows}</ul>')
    name = html.escape(customer.get("name", customer_id))
    initials = html.escape("".join(w[0] for w in str(customer.get("name", customer_id)).split()[:2]).upper() or "?")
    count = f'<span class="total">{total} document{"s" if total != 1 else ""}</span>' if total else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Documents - {name}</title>
<style>
:root{{--bg:#f3f5f9;--card:#fff;--ink:#1f2937;--muted:#6b7280;--line:#e5e7eb;--accent:#2563eb}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0e1117;--card:#161b24;--ink:#e5e7eb;--muted:#9ca3af;--line:#2a2f3a}}}}
*{{box-sizing:border-box}}
body{{font-family:system-ui,Segoe UI,Arial,sans-serif;margin:0;background:var(--bg);color:var(--ink)}}
.wrap{{max-width:760px;margin:0 auto;padding:0 1rem 3rem}}
.hero{{background:linear-gradient(135deg,#1d4ed8,#3b82f6 60%,#60a5fa);color:#fff;margin:0 -1rem 1.5rem;padding:1.6rem 1rem 1.4rem;display:flex;align-items:center;gap:1rem;border-radius:0 0 18px 18px;box-shadow:0 6px 20px rgba(37,99,235,.25)}}
.avatar{{width:52px;height:52px;border-radius:50%;background:rgba(255,255,255,.2);border:2px solid rgba(255,255,255,.55);display:grid;place-items:center;font-weight:700;font-size:1.1rem;flex:none}}
.hero h1{{margin:0;font-size:1.5rem}} .sub{{margin:.15rem 0 0;opacity:.85;font-size:.9rem}}
.total{{margin-left:auto;background:rgba(255,255,255,.18);border-radius:999px;padding:.25rem .8rem;font-size:.85rem;white-space:nowrap}}
h2{{display:flex;align-items:center;gap:.55rem;margin:1.7rem 0 .6rem;font-size:1.05rem}}
.dot{{width:.7rem;height:.7rem;border-radius:50%;flex:none}}
.n{{background:var(--muted);color:#fff;border-radius:999px;padding:0 .5rem;font-size:.75rem;font-weight:600}}
ul{{list-style:none;margin:0;padding:0;background:var(--card);border-radius:12px;box-shadow:0 1px 3px rgba(0,0,0,.08);overflow:hidden;border-left:4px solid var(--c,var(--accent))}}
li{{display:flex;align-items:center;gap:1rem;padding:.8rem 1rem;border-bottom:1px solid var(--line)}}
li:last-child{{border-bottom:0}} li:hover{{background:rgba(59,130,246,.06)}}
li a{{flex:1;color:var(--ink);text-decoration:none;font-weight:600}} li a:hover{{color:var(--accent)}}
li a::before{{content:"PDF";display:inline-block;margin-right:.7rem;padding:.1rem .35rem;border-radius:4px;background:var(--c,var(--accent));color:#fff;font-size:.62rem;font-weight:700;letter-spacing:.04em;vertical-align:middle}}
.d{{color:var(--muted);white-space:nowrap;font-size:.88rem}} .a{{min-width:6.5rem;text-align:right;font-variant-numeric:tabular-nums;font-weight:600;white-space:nowrap}}
p.empty{{background:var(--card);border-radius:12px;padding:1.2rem;color:var(--muted)}}
footer{{margin-top:2.5rem;font-size:.78rem;color:var(--muted);text-align:center}}
@media (max-width:520px){{li{{flex-wrap:wrap;gap:.2rem .8rem}} li a{{flex-basis:100%}} .a{{margin-left:auto}}}}
</style></head><body><div class="wrap">
<div class="hero"><div class="avatar">{initials}</div><div><h1>Your documents</h1><p class="sub">{html.escape(BANK)} &middot; {name}</p></div>{count}</div>
{sections or '<p class="empty">No documents yet.</p>'}
<footer>{html.escape(FOOTER)}</footer>
</div></body></html>
"""


def build_files(data: dict) -> dict[str, tuple[bytes, str]]:
    """Every file of a config's documents, from its data: {file name: (content, content type)}.
    One PDF per transaction that has a doc_id, one page per customer (also without documents). The links on the pages are made
    fresh from the doc_ids, with the container address and token that are set NOW, so a link stored in the table earlier cannot leak in."""
    transactions = {}
    for tid, tx in data.get("transactions", {}).items():
        if tx.get("doc_id"):
            transactions[tid] = {**tx, "doc_url": datasets.resolve_placeholders("{{docs:%s.pdf}}" % tx["doc_id"])}
    files: dict[str, tuple[bytes, str]] = {}
    for tx in transactions.values():
        files[f"{tx['doc_id']}.pdf"] = (build_pdf(tx, data), "application/pdf")
    if transactions:
        for cid, customer in data.get("customers", {}).items():
            files[f"documents-{cid}.html"] = (customer_page(cid, customer, transactions).encode("utf-8"), "text/html; charset=utf-8")
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="banking")
    parser.add_argument("--out", default="documents_out")
    args = parser.parse_args()

    ds = datasets.get_dataset(args.config)
    data = datasets.resolve_placeholders(ds.data)
    files = build_files(data)
    if not files:
        print(f"The {args.config} config has no transactions with a doc_id.")
        return 1
    out = Path(args.out) / args.config
    out.mkdir(parents=True, exist_ok=True)
    for name, (content, _) in files.items():
        (out / name).write_bytes(content)
    pdfs = sum(1 for name in files if name.endswith(".pdf"))
    print(f"Wrote {pdfs} PDFs and {len(files) - pdfs} documents pages to {out}")
    print("Upload that folder to the Blob container, for example:")
    print(f'  az storage blob upload-batch --account-name <account> --destination documents --source "{out}" --overwrite')
    print("Or press Update documents in the app's sidebar (see the README, \"Updating the PDFs\").")
    return 0


if __name__ == "__main__":
    sys.exit(main())
