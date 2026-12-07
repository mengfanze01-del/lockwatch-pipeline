# -*- coding: utf-8 -*-
"""
MVP pipeline：读 matched/{date}.jsonl → 去重 + 门槛 + 8 栏映射 → candidates/{date}.json。

MVP 实现：
  - 去重：48h 窗口 + canonical_url + title_hash（SHA1 前 12 位）
  - must_have_numbers：title+summary 里没有数字（金额/比例/时间/数量）→ downgrade（打标，不丢）
  - exclusions：命中"内容农场/无出处"关键词 → 丢弃
  - 8 栏映射：按 brand + 命中词启发式分到 01/02/03/04/05/06/08/09
"""
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path
from collections import defaultdict

try:
    import yaml
except ImportError:
    print("Need PyYAML", file=sys.stderr); raise

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from matcher import relevance_gate

RULES_YAML = ROOT / "configs" / "pipeline_rules.yaml"
MATCHED_DIR = ROOT / "matched"
CAND_DIR = ROOT / "candidates"

NUM_RE = re.compile(r"\d+([.,]\d+)?\s*(%|\$|USD|EUR|RMB|¥|€|£|₹|cr|crore|million|billion|万|亿|元|美元|人民币|卢比)?|\d+\s*(个|家|款|起|%|元|美元|万|亿)")
URL_CANON_RE = re.compile(r"[?&]utm_[^&=]+=[^&]*")


def canonical_url(u):
    if not u:
        return ""
    u = URL_CANON_RE.sub("", u)
    return u.rstrip("?&").lower()


def norm_title_key(t):
    t = re.sub(r"\s+", "", (t or "").lower())
    return hashlib.sha1(t.encode("utf-8")).hexdigest()[:12]


def has_numbers(text):
    return bool(NUM_RE.search(text or ""))


def section_from(it):
    """8 栏映射启发式。"""
    match = it.get("match", {})
    text = f"{it.get('title','')} {it.get('summary','')}".lower()
    region = (it.get("source_region") or "").lower()
    brand_hits = match.get("brand_hits", {})
    topic_hits = [x.lower() for x in match.get("topic_hits", [])]
    sec_hits = [x.lower() for x in match.get("security_hits", [])]

    # 03 小米
    if "xiaomi" in brand_hits:
        return "03"
    # 08 三星
    if "samsung" in brand_hits:
        return "08"
    # 02 泰国
    if region == "th" or re.search(r"thailand|thai|泰国|เสียวหมี่|เสียวมี่", text):
        return "02"
    # 04 监管与合规
    if any(w in text for w in ["regulator", "fcc", "监管", "合规", "ban", "sanction", "fine", "lawsuit", "antitrust"]):
        return "04"
    # 06 技术与产品
    if sec_hits or any(w in text for w in ["tee", "trustzone", "knox", "bootloader", "unlock", "root", "exploit", "cve"]):
        return "06"
    # 09 电动车
    if any(w in text for w in ["e-bike", "ev", "electric motorcycle", "motor lock", "moto", "scooter"]):
        return "09"
    # 05 区域市场
    if region in ("in", "id", "ph", "vn", "mea", "latam", "ru", "eu"):
        return "05"
    # 01 默认信息流
    return "01"


def load_rules():
    return yaml.safe_load(RULES_YAML.read_text(encoding="utf-8"))


def load_window(date, hours=48):
    """加载 date 向前 hours 小时内（不含 date 当天）的 matched 作为去重窗口。"""
    d = dt.date.fromisoformat(date)
    days = max(2, hours // 24 + 1)
    out = []
    for i in range(1, days + 1):  # 从昨天开始
        dd = d - dt.timedelta(days=i)
        path = MATCHED_DIR / f"{dd.isoformat()}.jsonl"
        if not path.exists():
            continue
        for line in path.open("r", encoding="utf-8"):
            out.append(json.loads(line))
    return out


def main(date=None):
    date = date or dt.date.today().isoformat()
    path = MATCHED_DIR / f"{date}.jsonl"
    if not path.exists():
        print(f"no matched for {date}"); return

    rules = load_rules()
    exclusions = rules.get("intake_gate", {}).get("exclusions") or []
    exclusion_lower = [e.lower() for e in exclusions if isinstance(e, str)]

    today_items = [json.loads(line) for line in path.open("r", encoding="utf-8")]
    window = load_window(date, hours=48)
    # 去重 key 索引（含 48h 窗口内的早先条目）
    seen_url = set()
    seen_title = set()
    for it in window:
        if it.get("url") != it.get("url"):  # NaN check
            continue
        u = canonical_url(it.get("url"))
        if u:
            seen_url.add(u)
        seen_title.add(norm_title_key(it.get("title", "")))

    out_items = []
    review_items = []
    dropped_dup = 0
    dropped_excl = 0
    dropped_irrelevant = 0
    downgraded = 0
    CAND_DIR.mkdir(parents=True, exist_ok=True)
    report = defaultdict(int)

    for it in today_items:
        text = f"{it.get('title','')} {it.get('summary','')}".lower()

        # exclusion
        if any(e in text for e in exclusion_lower if e):
            dropped_excl += 1
            continue

        # dedupe
        u = canonical_url(it.get("url"))
        tkey = norm_title_key(it.get("title", ""))
        if (u and u in seen_url) or tkey in seen_title:
            dropped_dup += 1
            continue
        if u:
            seen_url.add(u)
        seen_title.add(tkey)

        # 业务相关度门槛：标题命中才直接入库；仅摘要命中 → 待审区
        rel = relevance_gate.evaluate(it.get("title", ""), it.get("summary", ""))
        if not rel["admit"]:
            if rel["reason"] == "body_only_review":
                review_items.append({
                    "title": it.get("title") or "",
                    "summary": (it.get("summary") or "")[:300],
                    "url": it.get("url") or "",
                    "source": it.get("source_name") or it.get("source_id") or "",
                    "date": date,
                    "body_hits": rel["body_hits"],
                })
            else:
                dropped_irrelevant += 1
            continue

        # must_have_numbers
        numbers_ok = has_numbers(text)
        if not numbers_ok:
            downgraded += 1

        section_id = section_from(it)
        cand = {
            "id": hashlib.sha1(f"{date}|{it.get('title','')[:40]}".encode("utf-8")).hexdigest()[:10],
            "section_id": section_id,
            "date": date,
            "time_raw": date[5:],
            "title": it.get("title") or "",
            "summary": it.get("summary") or "",
            "url": it.get("url") or "",
            "source": it.get("source_name") or it.get("source_id") or "",
            "source_tier": it.get("source_tier"),
            "region": it.get("source_region"),
            "lang": it.get("source_lang"),
            "brand_hits": it.get("match", {}).get("brand_hits", {}),
            "has_numbers": numbers_ok,
            "origin": "fetcher",
        }
        out_items.append(cand)
        report[section_id] += 1

    out = {
        "date": date,
        "input": len(today_items),
        "dropped_duplicate": dropped_dup,
        "dropped_exclusion": dropped_excl,
        "dropped_irrelevant": dropped_irrelevant,
        "review_body_only": len(review_items),
        "downgraded_no_numbers": downgraded,
        "accepted": len(out_items),
        "by_section": dict(report),
        "items": out_items,
    }
    out_path = CAND_DIR / f"{date}.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    review_path = CAND_DIR / f"{date}.review.json"
    if review_items:
        review_path.write_text(
            json.dumps({"date": date, "count": len(review_items), "items": review_items},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    elif review_path.exists():
        review_path.unlink()

    print(f"=== pipeline summary ===")
    print(f"input       : {len(today_items)}")
    print(f"dedup dropped: {dropped_dup}")
    print(f"excl dropped : {dropped_excl}")
    print(f"irrelevant   : {dropped_irrelevant} (无业务强词，丢弃)")
    print(f"review       : {len(review_items)} (仅摘要命中，进待审)")
    print(f"downgraded   : {downgraded} (无数字，入库但打标)")
    print(f"accepted     : {len(out_items)}")
    print(f"by section   : {dict(report)}")
    print(f"→ {out_path}")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", type=str, default=None)
    args = ap.parse_args()
    main(date=args.date)
