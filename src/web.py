"""Local dashboard: items to check for penny prices, sorted by likelihood.

Served on localhost with the standard library only. Everything shown comes
from the local database; pictures are either files the user dropped into the
images folder (``<sku>.jpg`` etc.) or an ``image_url`` the user supplied.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
from datetime import datetime
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import catalog, diff_engine
from .alerts import format_cents
from .db import connect, to_iso, utc_now

IMAGE_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".webp": "image/webp", ".gif": "image/gif",
}
LOGO_PATH = Path(__file__).parent / "static" / "logo.png"
_SKU_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def images_dir() -> Path:
    return Path(os.environ.get("PENNYBOT_IMAGES") or "data/images")


def find_local_image(sku: str) -> Path | None:
    """Return the user's photo for a SKU, if one exists in the images folder."""
    if not _SKU_RE.match(sku):
        return None
    for ext in IMAGE_TYPES:
        path = images_dir() / f"{sku}{ext}"
        if path.is_file():
            return path
    return None


def dashboard_rows(
    conn: sqlite3.Connection,
    *,
    store_id: str | None = None,
    zip_code: str | None = None,
    as_of: datetime | None = None,
    static: bool = False,
) -> list[dict]:
    """Tracked items with their current state, most likely penny first.

    With ``static=True`` local pictures are referenced as relative files
    (``images/<sku>.<ext>``) for the exported site instead of the server route.
    """
    rows = []
    for row in diff_engine.tracked_items(conn, store_id=store_id, zip_code=zip_code):
        state = diff_engine.evaluate_tracked(conn, row, as_of)
        regular = row["regular_price_cents"]
        percent_off = None
        if regular and state.price_cents < regular:
            percent_off = round(100 * (1 - state.price_cents / regular))
        if state.stage == diff_engine.PENNY_STAGE:
            status = "verified" if state.verified_penny else "estimated"
        else:
            status = None
        image = None
        local_image = find_local_image(row["sku"])
        if local_image and static:
            image = f"images/{local_image.name}"
        elif local_image:
            image = f"/images/{row['sku']}"
        elif row["image_url"] and row["image_url"].lower().startswith(("http://", "https://")):
            image = row["image_url"]
        rows.append({
            "sku": row["sku"],
            "upc": row["upc"],
            "model_number": row["model_number"],
            "name": row["name"],
            "category": row["category"],
            "store_id": row["store_id"],
            "zip_code": row["zip_code"],
            "price_cents": state.price_cents,
            "regular_price_cents": regular,
            "percent_off": percent_off,
            "stage": state.stage,
            "stage_label": diff_engine.STAGE_LABELS[state.stage],
            "days_on_clearance": state.days_on_clearance,
            "weeks_on_clearance": state.weeks_on_clearance,
            "penny_likelihood": state.penny_likelihood,
            "penny_status": status,
            "available_online": state.available_online,
            "last_observed_at": to_iso(state.last_observed_at),
            "aisle": row["aisle"],
            "bay": row["bay"],
            "image": image,
        })
    rows.sort(key=lambda r: (-r["penny_likelihood"], -r["days_on_clearance"], r["name"]))
    return rows


_CSS = """
:root{--bg:#f4f5f7;--card:#fff;--ink:#1c2024;--muted:#667085;--line:#e3e6ea;
--accent:#f96302;--hot:#d92d20;--warm:#dc6803;--cool:#667085;--ok:#067647;--chip:#f1f3f5}
@media (prefers-color-scheme:dark){:root{--bg:#121416;--card:#1c1f23;--ink:#eceef0;
--muted:#9aa4b2;--line:#2c3138;--hot:#f97066;--warm:#fdb022;--cool:#9aa4b2;--ok:#47cd89;--chip:#272b31}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.wrap{max-width:980px;margin:0 auto;padding:24px 16px 56px}
header{display:flex;gap:14px;align-items:center}
.logo{border-radius:12px;flex:none}
header h1{margin:0;font-size:24px;letter-spacing:-.01em}
header p{margin:4px 0 0;color:var(--muted)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:20px 0}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.tile b{display:block;font-size:24px;font-variant-numeric:tabular-nums}
.tile span{color:var(--muted);font-size:13px}
.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:14px}
.controls input[type=search],.controls select{font:inherit;color:inherit;background:var(--card);
border:1px solid var(--line);border-radius:8px;padding:8px 10px}
.controls input[type=search]{flex:1;min-width:200px}
.controls label{color:var(--muted);display:flex;gap:6px;align-items:center}
.card{display:grid;grid-template-columns:112px 1fr 150px;gap:16px;align-items:center;
background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;margin-bottom:10px}
.card[hidden]{display:none}
.thumb{width:112px;height:112px;border-radius:8px;background:var(--chip);overflow:hidden;
display:flex;flex-direction:column;align-items:center;justify-content:center;color:var(--muted);font-size:12px;gap:4px}
.thumb img{width:100%;height:100%;object-fit:contain;background:#fff}
.thumb svg{width:34px;height:34px;opacity:.6}
.title{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.title h2{margin:0;font-size:17px;line-height:1.3}
.badge{font-size:12px;font-weight:600;padding:2px 8px;border-radius:999px;background:var(--chip);white-space:nowrap}
.badge.penny{background:var(--accent);color:#fff}
.meta{margin:2px 0 8px;color:var(--muted);font-size:13px}
.meta b{color:var(--ink)}.meta a{color:inherit}
.prices{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap;font-variant-numeric:tabular-nums}
.now{font-size:22px;font-weight:700}
.was{color:var(--muted)}
.was s{text-decoration-thickness:1px}
.off{color:var(--ok);font-weight:600}
.facts{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}
.chip{background:var(--chip);border-radius:6px;padding:3px 8px;font-size:13px}
.chip.loc{font-weight:600}
.chip.unknown{color:var(--muted);font-weight:400;font-style:italic}
.score{text-align:right}
.score .num{font-size:30px;font-weight:700;font-variant-numeric:tabular-nums;line-height:1}
.score .lbl{color:var(--muted);font-size:12px;margin:2px 0 6px}
.bar{height:6px;border-radius:3px;background:var(--chip);overflow:hidden}
.bar i{display:block;height:100%;background:currentColor}
.score .note{font-size:12px;font-weight:600;margin-top:6px}
.hot{color:var(--hot)}.warm{color:var(--warm)}.cool{color:var(--cool)}.ok{color:var(--ok)}
.notice{background:var(--chip);border-left:4px solid var(--accent);border-radius:6px;
padding:10px 12px;margin:16px 0 0}
.empty{text-align:center;color:var(--muted);padding:40px 0}
footer{color:var(--muted);font-size:12px;margin-top:24px}
@media (max-width:640px){.card{grid-template-columns:80px 1fr}.thumb{width:80px;height:80px}
.score{grid-column:1/-1;text-align:left}}
"""

_PLACEHOLDER = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" '
    'aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/>'
    '<circle cx="9" cy="10" r="1.6"/><path d="M4 17l5-4 3 2.5 3.5-3.5L20 16"/></svg>'
    "<span>No photo</span>"
)

_JS = """
const q=document.getElementById('q'),cat=document.getElementById('cat'),all=document.getElementById('all');
function apply(){const t=q.value.trim().toLowerCase();let n=0;
document.querySelectorAll('.card').forEach(c=>{
const ok=(!t||c.dataset.search.includes(t))&&(!cat.value||c.dataset.category===cat.value)
&&(all.checked||c.dataset.stage!=='0');c.hidden=!ok;if(ok)n++;});
document.getElementById('empty').hidden=n>0;}
[q,cat,all].forEach(e=>e.addEventListener('input',apply));apply();
document.querySelectorAll('.thumb img').forEach(i=>i.addEventListener('error',()=>{
i.parentNode.innerHTML=document.getElementById('ph').innerHTML;}));
"""


def _band(row: dict) -> str:
    if row["penny_status"] == "verified":
        return "ok"
    if row["penny_likelihood"] >= diff_engine.LIKELY_THRESHOLD:
        return "hot"
    return "warm" if row["penny_likelihood"] >= 40 else "cool"


def _note(row: dict) -> str:
    if row["penny_status"] == "verified":
        return "Verified $0.01"
    if row["penny_status"] == "estimated":
        return "Estimated $0.01 - scan to verify"
    if row["penny_likelihood"] >= diff_engine.LIKELY_THRESHOLD:
        return "Likely to penny soon"
    return "On clearance" if row["stage"] else "Regular price"


def _card(row: dict) -> str:
    e = escape
    if row["image"]:
        thumb = (f'<img src="{e(row["image"], quote=True)}" alt="{e(row["name"], quote=True)}" '
                 'loading="lazy" referrerpolicy="no-referrer">')
    else:
        thumb = _PLACEHOLDER
    meta = []
    if row["model_number"]:
        lookup = "https://www.homedepot.com/s/" + quote(row["model_number"], safe="")
        meta.append(f'<b>Model# {e(row["model_number"])}</b> '
                    f'(<a href="{e(lookup, quote=True)}" target="_blank" '
                    'rel="noopener noreferrer">look up</a>)')
    meta.append(f"SKU {e(row['sku'])}")
    if row["upc"]:
        meta.append(f"UPC {e(row['upc'])}")
    if row["category"]:
        meta.append(e(row["category"].title()))
    prices = [f'<span class="now">{format_cents(row["price_cents"])}</span>']
    if row["regular_price_cents"]:
        retail = format_cents(row["regular_price_cents"])
        if row["percent_off"]:
            prices.append(f'<span class="was">Retail <s>{retail}</s></span>')
            prices.append(f'<span class="off">{row["percent_off"]}% off</span>')
        else:
            prices.append(f'<span class="was">Retail {retail}</span>')
    else:
        prices.append('<span class="was">Retail price unknown</span>')
    if row["aisle"] or row["bay"]:
        parts = []
        if row["aisle"]:
            parts.append(f"Aisle {e(row['aisle'])}")
        if row["bay"]:
            parts.append(f"Bay {e(row['bay'])}")
        location = f'<span class="chip loc">{" · ".join(parts)}</span>'
    else:
        location = '<span class="chip loc unknown">Aisle/bay not recorded</span>'
    facts = [location]
    if row["stage"]:
        facts.append(f'<span class="chip">{row["weeks_on_clearance"]} wk on clearance</span>')
        if not row["available_online"]:
            facts.append('<span class="chip">Offline</span>')
    facts.append(f'<span class="chip">Seen {e(row["last_observed_at"][:10])}</span>')
    badge_class = "badge penny" if row["stage"] == diff_engine.PENNY_STAGE else "badge"
    band = _band(row)
    search = " ".join(str(row[k] or "") for k in ("name", "sku", "upc", "model_number", "category")).lower()
    return f"""<article class="card" data-stage="{row['stage']}"
 data-category="{e(row['category'] or '', quote=True)}" data-search="{e(search, quote=True)}">
<div class="thumb">{thumb}</div>
<div>
<div class="title"><h2>{e(row['name'])}</h2><span class="{badge_class}">{e(row['stage_label'])}</span></div>
<p class="meta">{' · '.join(meta)}</p>
<div class="prices">{''.join(prices)}</div>
<div class="facts">{''.join(facts)}</div>
</div>
<div class="score {band}">
<div class="num">{row['penny_likelihood']}%</div>
<div class="lbl">penny likelihood</div>
<div class="bar"><i style="width:{row['penny_likelihood']}%"></i></div>
<div class="note">{_note(row)}</div>
</div>
</article>"""


def render_page(
    rows: list[dict],
    store: sqlite3.Row | dict | None = None,
    *,
    generated_at: datetime | None = None,
    notice: str | None = None,
) -> str:
    """Render the dashboard as one self-contained HTML document."""
    notice_html = f'<p class="notice">{escape(notice)}</p>' if notice else ""
    updated = f" Updated {escape(to_iso(generated_at))}." if generated_at else ""
    if store:
        where = (f"{escape(store['name'])} · {escape(store['city'])}, "
                 f"{escape(store['state'])} {escape(store['zip_code'])}")
    else:
        where = "All stores"
    tiles = [
        (sum(r["penny_status"] == "verified" for r in rows), "verified $0.01"),
        (sum(r["penny_status"] == "estimated" for r in rows), "estimated $0.01"),
        (sum(r["penny_status"] is None and r["penny_likelihood"] >= diff_engine.LIKELY_THRESHOLD
             for r in rows), "likely soon"),
        (sum(r["stage"] > 0 for r in rows), "on clearance"),
    ]
    tiles_html = "".join(f'<div class="tile"><b>{n}</b><span>{label}</span></div>'
                         for n, label in tiles)
    categories = sorted({r["category"] for r in rows if r["category"]})
    options = "".join(f'<option value="{escape(c, quote=True)}">{escape(c.title())}</option>'
                      for c in categories)
    cards = "\n".join(_card(r) for r in rows)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PennyBot - items to check</title>
<link rel="icon" type="image/png" href="logo.png"><link rel="apple-touch-icon" href="logo.png"><style>{_CSS}</style></head>
<body><div class="wrap">
<header><img class="logo" src="logo.png" alt="PennyBot logo" width="52" height="52">
<div><h1>Items to check for penny prices</h1><p>{where} · sorted by penny likelihood</p></div></header>
{notice_html}
<div class="tiles">{tiles_html}</div>
<div class="controls">
<input id="q" type="search" placeholder="Search name, model, SKU or UPC" aria-label="Search">
<select id="cat" aria-label="Category"><option value="">All categories</option>{options}</select>
<label><input id="all" type="checkbox"> Show regular-price items</label>
</div>
<main>{cards}</main>
<p id="empty" class="empty" hidden>No items match. Run <code>python -m src.cli seed</code> or
import a CSV to add some.</p>
<footer>Likelihood is a local estimate from the markdown stage, weeks on clearance and online
availability. Only a register scan or receipt confirms a $0.01 price.{updated}</footer>
</div>
<template id="ph">{_PLACEHOLDER}</template>
<script>{_JS}</script></body></html>"""


def export_site(
    conn: sqlite3.Connection,
    out_dir: str | Path,
    *,
    store_id: str = catalog.STORE_ID,
    notice: str | None = None,
    as_of: datetime | None = None,
) -> Path:
    """Write the dashboard as static files (for GitHub Pages or any file host)."""
    out = Path(out_dir)
    (out / "images").mkdir(parents=True, exist_ok=True)
    as_of = as_of or utc_now()
    rows = dashboard_rows(conn, store_id=store_id, as_of=as_of, static=True)
    for row in rows:
        local_image = find_local_image(row["sku"])
        if local_image:
            shutil.copyfile(local_image, out / "images" / local_image.name)
    page = render_page(rows, catalog.get_store(conn, store_id), generated_at=as_of, notice=notice)
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / "items.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    shutil.copyfile(LOGO_PATH, out / "logo.png")
    (out / ".nojekyll").write_text("")
    return out / "index.html"


def make_server(db_path: str | None, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 (http.server naming)
            url = urlparse(self.path)
            params = parse_qs(url.query)
            store_id = params.get("store_id", [None])[0]
            zip_code = params.get("zip", [None])[0]
            if url.path.startswith("/images/"):
                path = find_local_image(url.path[len("/images/"):])
                if path is None:
                    self._send(404, "text/plain; charset=utf-8", b"not found")
                else:
                    self._send(200, IMAGE_TYPES[path.suffix.lower()], path.read_bytes())
                return
            if url.path == "/logo.png":
                self._send(200, "image/png", LOGO_PATH.read_bytes())
                return
            if url.path not in ("/", "/api/items"):
                self._send(404, "text/plain; charset=utf-8", b"not found")
                return
            conn = connect(db_path)
            try:
                rows = dashboard_rows(conn, store_id=store_id, zip_code=zip_code)
                if url.path == "/api/items":
                    self._send(200, "application/json", json.dumps(rows).encode())
                    return
                store = None
                if not zip_code:
                    store = catalog.get_store(conn, store_id or catalog.STORE_ID)
                self._send(200, "text/html; charset=utf-8", render_page(rows, store).encode())
            finally:
                conn.close()

        def log_message(self, *args) -> None:
            pass

    return ThreadingHTTPServer((host, port), Handler)


def serve(db_path: str | None, host: str = "127.0.0.1", port: int = 8765) -> None:
    server = make_server(db_path, host, port)
    print(f"PennyBot dashboard: http://{host}:{server.server_address[1]}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
