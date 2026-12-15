# -*- coding: utf-8 -*-
"""
RSS fetcher MVP：从 configs/sources.yaml 读 fetch_type=rss & enabled=true 的源，
用 stdlib 拉取并解析，落 raw/YYYY-MM-DD/{source_id}.jsonl。

依赖：PyYAML（CI 上 pip install；本地也可装）。
MVP 用 stdlib xml.etree 解析 RSS/Atom，不依赖 feedparser，轻量快。
"""
import datetime as dt
import hashlib
import html
import http.client
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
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

UA = "LockWatch/0.2 (+https://github.com/mengfanze01-del/lockwatch-pipeline)"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
ACCEPT = "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.1"
TIMEOUT = 20
SSL_CTX = ssl.create_default_context()
CST = dt.timezone(dt.timedelta(hours=8))  # 不依赖 tzdata，CI 上也可用
MAX_AGE_DAYS = 10  # Google News 等检索源会回吐数年前的旧闻，超窗直接丢弃
HOST_MIN_INTERVAL = 2.5  # 同域请求最小间隔（秒）；reddit 等站点对连续请求直接 429
RETRY_WAITS = (0, 3, 8)  # 各次尝试前等待；首轮用机器人 UA，之后换浏览器 UA
RETRY_CODES = {403, 404, 429, 500, 502, 503, 504}  # 404 也重试：reddit 等站点会用 404 表示拦截
_last_hit = {}


def _throttle(url):
    host = urllib.parse.urlsplit(url).hostname or ""
    prev = _last_hit.get(host)
    if prev is not None:
        wait = HOST_MIN_INTERVAL - (time.time() - prev)
        if wait > 0:
            time.sleep(wait)
    _last_hit[host] = time.time()


def http_get(url, ua=UA, headers=None):
    _throttle(url)
    h = {"User-Agent": ua, "Accept": ACCEPT}
    if headers:
        h.update({str(k): str(v) for k, v in headers.items()})
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=SSL_CTX) as r:
        return r.read()


def fetch_body(url, headers=None):
    """带退避重试的抓取：403/429/5xx 与连接错误重试，后续尝试改用浏览器 UA。"""
    last = None
    for attempt, wait in enumerate(RETRY_WAITS):
        if wait:
            time.sleep(wait)
        try:
            return http_get(url, ua=UA if attempt == 0 else BROWSER_UA, headers=headers)
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in RETRY_CODES:
                raise
        except (urllib.error.URLError, TimeoutError, ssl.SSLError,
                http.client.HTTPException, ConnectionError) as e:
            last = e
    raise last


def load_rss_sources():
    cfg = yaml.safe_load(SOURCES_YAML.read_text(encoding="utf-8"))
    out = []
    for s in cfg.get("sources", []):
        if s.get("fetch_type") != "rss" or not s.get("enabled", True):
            continue
        out.append(s)
    return out


def clean_text(s):
    """摘要去标签：Google News 等聚合源的 description 是 HTML，直接展示会露出源码。"""
    if not s:
        return s
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


_CDATA_SPLIT = re.compile(r"(?s)(<!\[CDATA\[.*?\]\]>)")
_BARE_AMP = re.compile(r"&(?!#[0-9]+;|#[xX][0-9a-fA-F]+;|[A-Za-z_][\w.-]*;)")
_XML_CTRL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


def sanitize_xml(text):
    """
    修复源站的 XML 擦边写法：pymnts 在 media:content 的 url 属性里塞未转义的 &（带 query string 的
    图片地址），expat 直接判 not well-formed，整源当天颗粒无收。这里只做两种最小修复，
    CDATA 段原样保留（其中的 & 本就合法，不能二次转义）。
    """
    text = _XML_CTRL.sub("", text)
    parts = _CDATA_SPLIT.split(text)
    for i in range(0, len(parts), 2):  # 奇数位是 CDATA 段
        parts[i] = _BARE_AMP.sub("&amp;", parts[i])
    return "".join(parts)


def parse_feed(body):
    """
    解析 RSS 2.0 / Atom。返回 [{title, link, published, summary}].
    尽量兼容两种 schema。
    """
    text = body.decode("utf-8", errors="replace")
    # 剥掉 BOM
    text = text.lstrip("﻿")
    text = sanitize_xml(text)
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
                    d["summary"] = clean_text(child.text or "")
            elif name == "guid":
                d.setdefault("guid", (child.text or "").strip())
        if d.get("title") or d.get("link"):
            items.append(d)
    return items


def parse_published(s):
    """解析 RSS 的 pubDate / Atom published，统一转 CST 日期；解析不了返回 None。"""
    if not s:
        return None
    s = s.strip()
    d = None
    try:
        from email.utils import parsedate_to_datetime
        d = parsedate_to_datetime(s)
    except Exception:
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None
    if d is None:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(CST)


def canonicalize(url):
    if not url:
        return ""
    url = re.sub(r"\?utm_[^&=]+=[^&]*(&|$)", "", url)
    url = re.sub(r"[?&]utm_[^&=]+=[^&]*", "", url)
    return url.rstrip("?&")


def fetch_one(src, ref_date=None):
    url = src["url"]
    sid = src["id"]
    t0 = time.time()
    try:
        body = fetch_body(url, headers=src.get("headers"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ssl.SSLError,
            http.client.HTTPException, ConnectionError) as e:
        return {"source_id": sid, "ok": False, "err": f"http: {e}", "items": []}
    try:
        items = parse_feed(body)
    except Exception as e:
        return {"source_id": sid, "ok": False, "err": f"parse: {e}", "items": []}

    rate = src.get("rate_limit", 50)
    enriched = []
    dropped_old = 0
    for it in items:
        pub = parse_published(it.get("published"))
        if pub and ref_date:
            age = (ref_date - pub.date()).days
            if age > MAX_AGE_DAYS or age < -1:
                dropped_old += 1
                continue
        link = canonicalize(it.get("link", ""))
        title = it.get("title") or ""
        enriched.append({
            "source_id": sid,
            "source_name": src.get("name", sid),
            "source_region": src.get("region"),
            "source_lang": src.get("lang"),
            "source_tier": src.get("tier"),
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "published_date": pub.date().isoformat() if pub else "",
            "title": title,
            "url": link,
            "published": it.get("published", ""),
            "summary": it.get("summary", ""),
            "raw_id": hashlib.sha1(f"{sid}|{link or title}".encode("utf-8")).hexdigest()[:12],
        })
    return {"source_id": sid, "ok": True, "items": enriched, "dropped_old": dropped_old,
            "elapsed_ms": int((time.time()-t0)*1000)}


def main(limit=None, date=None, only=None):
    date = date or dt.date.today().isoformat()
    out_dir = RAW_DIR / date
    out_dir.mkdir(parents=True, exist_ok=True)

    sources = load_rss_sources()
    if only:
        wanted = {x.strip() for x in only.split(",") if x.strip()}
        sources = [s for s in sources if s["id"] in wanted]
    if limit:
        sources = sources[:limit]

    ref_date = dt.date.fromisoformat(date)
    total_ok = 0
    total_items = 0
    report = []
    for src in sources:
        res = fetch_one(src, ref_date=ref_date)
        if res["ok"]:
            total_ok += 1
            total_items += len(res["items"])
            path = out_dir / f"{res['source_id']}.jsonl"
            with path.open("w", encoding="utf-8") as f:
                for it in res["items"]:
                    f.write(json.dumps(it, ensure_ascii=False) + "\n")
            print(f"[ok] {res['source_id']:35s} items={len(res['items']):3d} dropped_old={res.get('dropped_old',0):3d} elapsed={res['elapsed_ms']}ms")
        else:
            print(f"[err] {res['source_id']:35s} {res['err']}")
        report.append({"source_id": res["source_id"], "ok": res["ok"], "items": len(res.get("items") or []), "dropped_old": res.get("dropped_old", 0), "err": res.get("err"), "elapsed_ms": res.get("elapsed_ms")})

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
    ap.add_argument("--only", type=str, default=None, help="comma-separated source ids (补抓单源)")
    args = ap.parse_args()
    main(limit=args.limit, date=args.date, only=args.only)
