# -*- coding: utf-8 -*-
"""
RSS fetcher MVP：从 configs/sources.yaml 读 fetch_type=rss & enabled=true 的源，
用 stdlib 拉取并解析，落 raw/YYYY-MM-DD/{source_id}.jsonl。

依赖：PyYAML（CI 上 pip install；本地也可装）。
MVP 用 stdlib xml.etree 解析 RSS/Atom，不依赖 feedparser，轻量快。
"""
import datetime as dt
import hashlib
import http.client
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    import yaml
except ImportError:
    print("Need PyYAML: pip install PyYAML", file=sys.stderr)
    raise

ROOT = Path(__file__).resolve().parent.parent
SOURCES_YAML = ROOT / "configs" / "sources.yaml"
RAW_DIR = ROOT / "raw"

UA = "LockWatch/0.1 (+https://github.com/mengfanze01-del/lockwatch-pipeline)"
TIMEOUT = 20
SSL_CTX = ssl.create_default_context()


def load_rss_sources():
    cfg = yaml.safe_load(SOURCES_YAML.read_text(encoding="utf-8"))
    out = []
    for s in cfg.get("sources", []):
        if s.get("fetch_type") != "rss" or not s.get("enabled", True):
            continue
        out.append(s)
    return out


def http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=SSL_CTX) as r:
        return r.read()


def parse_feed(body):
    """
    解析 RSS 2.0 / Atom。返回 [{title, link, published, summary}].
    尽量兼容两种 schema。
    """
    text = body.decode("utf-8", errors="replace")
    # 剥掉 BOM
    text = text.lstrip("﻿")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise RuntimeError(f"XML parse: {e}")

    tag = root.tag.lower()
    items = []

    # RSS 2.0
    for item in root.iter():
        t = item.tag.lower()
        if not (t.endswith("}item") or t == "item" or t.endswith("}entry") or t == "entry"):
            continue
        d = {}
        for child in item:
            name = child.tag.lower().split("}", 1)[-1]
            if name == "title":
                d["title"] = (child.text or "").strip()
            elif name == "link":
                # Atom link href="..."; RSS link text
                href = child.attrib.get("href")
                if href:
                    d["link"] = href
                elif child.text:
                    d["link"] = child.text.strip()
            elif name in ("pubdate", "published", "updated", "date"):
                d["published"] = (child.text or "").strip()
            elif name in ("description", "summary", "content"):
                if "summary" not in d:
                    d["summary"] = (child.text or "").strip()
            elif name == "guid":
                d.setdefault("guid", (child.text or "").strip())
        if d.get("title") or d.get("link"):
            items.append(d)
    return items


def canonicalize(url):
    if not url:
        return ""
    url = re.sub(r"\?utm_[^&=]+=[^&]*(&|$)", "", url)
    url = re.sub(r"[?&]utm_[^&=]+=[^&]*", "", url)
    return url.rstrip("?&")


def fetch_one(src):
    url = src["url"]
    sid = src["id"]
    t0 = time.time()
    try:
        body = http_get(url)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ssl.SSLError,
            http.client.HTTPException, ConnectionError) as e:
        return {"source_id": sid, "ok": False, "err": f"http: {e}", "items": []}
    try:
        items = parse_feed(body)
    except Exception as e:
        return {"source_id": sid, "ok": False, "err": f"parse: {e}", "items": []}

    rate = src.get("rate_limit", 50)
    if rate and len(items) > rate:
        items = items[:rate]

    enriched = []
    for it in items:
        link = canonicalize(it.get("link", ""))
        title = it.get("title") or ""
        enriched.append({
            "source_id": sid,
            "source_name": src.get("name", sid),
            "source_region": src.get("region"),
            "source_lang": src.get("lang"),
            "source_tier": src.get("tier"),
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "title": title,
            "url": link,
            "published": it.get("published", ""),
            "summary": it.get("summary", ""),
            "raw_id": hashlib.sha1(f"{sid}|{link or title}".encode("utf-8")).hexdigest()[:12],
        })
    return {"source_id": sid, "ok": True, "items": enriched, "elapsed_ms": int((time.time()-t0)*1000)}


def main(limit=None, date=None):
    date = date or dt.date.today().isoformat()
    out_dir = RAW_DIR / date
    out_dir.mkdir(parents=True, exist_ok=True)

    sources = load_rss_sources()
    if limit:
        sources = sources[:limit]

    total_ok = 0
    total_items = 0
    report = []
    for src in sources:
        res = fetch_one(src)
        if res["ok"]:
            total_ok += 1
            total_items += len(res["items"])
            path = out_dir / f"{res['source_id']}.jsonl"
            with path.open("w", encoding="utf-8") as f:
                for it in res["items"]:
                    f.write(json.dumps(it, ensure_ascii=False) + "\n")
            print(f"[ok] {res['source_id']:35s} items={len(res['items']):3d} elapsed={res['elapsed_ms']}ms")
        else:
            print(f"[err] {res['source_id']:35s} {res['err']}")
        report.append({"source_id": res["source_id"], "ok": res["ok"], "items": len(res.get("items") or []), "err": res.get("err"), "elapsed_ms": res.get("elapsed_ms")})

    (out_dir / "_fetch_report.json").write_text(
        json.dumps({"date": date, "ok": total_ok, "total": len(sources), "items": total_items, "report": report}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n=== rss_fetcher summary ===")
    print(f"sources OK: {total_ok}/{len(sources)}")
    print(f"items fetched: {total_items}")
    print(f"→ {out_dir}/")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="limit sources (MVP smoke test)")
    ap.add_argument("--date", type=str, default=None, help="override date (YYYY-MM-DD)")
    args = ap.parse_args()
    main(limit=args.limit, date=args.date)
