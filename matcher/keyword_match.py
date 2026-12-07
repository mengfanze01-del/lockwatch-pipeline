# -*- coding: utf-8 -*-
"""
MVP matcher：对 raw/{date}/*.jsonl 的每条应用命中规则：
  brand_term AND (topic_term OR security_term)
命中后产出 matched/{date}.jsonl。
7 语种关键词全启用（配置里有多少用多少，MVP 匹配用大小写不敏感 substring）。
"""
import datetime as dt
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

KW_YAML = ROOT / "configs" / "keywords.yaml"
RAW_DIR = ROOT / "raw"
MATCHED_DIR = ROOT / "matched"


def load_keywords():
    cfg = yaml.safe_load(KW_YAML.read_text(encoding="utf-8"))
    brand_terms = {}
    for b in cfg.get("brands", []):
        terms = []
        for lang, words in (b.get("terms") or {}).items():
            terms.extend(w for w in words if w)
        brand_terms[b["id"]] = {"display": b["display"], "terms": terms}

    topic_terms = []
    for section in cfg.get("topics", []):
        if isinstance(section, dict):
            for lang, words in (section.get("terms") or {}).items():
                topic_terms.extend(w for w in words if w)
    # keywords.yaml 里 topics 的层级可能更深，尽力扫
    topic_terms = _walk_strings(cfg.get("topics"))

    security_terms = _walk_strings(cfg.get("security_terms")) + _walk_strings(cfg.get("threat_intel"))
    players_terms = _walk_strings(cfg.get("players"))
    return {
        "brands": brand_terms,
        "topics": _dedup_lower(topic_terms),
        "security": _dedup_lower(security_terms),
        "players": _dedup_lower(players_terms),
    }


def _walk_strings(node):
    out = []
    if isinstance(node, str):
        out.append(node)
    elif isinstance(node, list):
        for x in node:
            out.extend(_walk_strings(x))
    elif isinstance(node, dict):
        for v in node.values():
            out.extend(_walk_strings(v))
    return out


def _dedup_lower(terms):
    seen = set()
    out = []
    for t in terms:
        if not t:
            continue
        key = t.strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(t.strip())
    return out


def find_hits(text, terms):
    text_lower = text.lower()
    hits = []
    for t in terms:
        if t.lower() in text_lower:
            hits.append(t)
    return hits


def match_item(it, kw):
    text = f"{it.get('title','')} {it.get('summary','')}"
    brand_hits = {}
    for brand_id, meta in kw["brands"].items():
        hs = find_hits(text, meta["terms"])
        if hs:
            brand_hits[brand_id] = hs
    if not brand_hits:
        return None
    topic_hits = find_hits(text, kw["topics"])
    security_hits = find_hits(text, kw["security"])
    players_hits = find_hits(text, kw["players"])
    # 规则：brand AND (topic OR security)
    if not (topic_hits or security_hits):
        return None
    # 第二道闸：业务相关度（标题命中才入库，仅摘要命中进待审）
    rel = relevance_gate.evaluate(it.get("title", ""), it.get("summary", ""))
    if rel["reason"] == "no_business_term":
        return None
    return {
        "brand_hits": brand_hits,
        "topic_hits": topic_hits,
        "security_hits": security_hits,
        "players_hits": players_hits,
        "relevance": rel,
    }


def main(date=None):
    date = date or dt.date.today().isoformat()
    in_dir = RAW_DIR / date
    if not in_dir.exists():
        print(f"no raw dir for {date}"); return
    MATCHED_DIR.mkdir(parents=True, exist_ok=True)
    out_path = MATCHED_DIR / f"{date}.jsonl"

    kw = load_keywords()
    print(f"loaded: brands={len(kw['brands'])} topics={len(kw['topics'])} security={len(kw['security'])} players={len(kw['players'])}")

    total = 0
    matched = 0
    body_only = 0
    by_brand = defaultdict(int)
    review_path = MATCHED_DIR / f"{date}.review.jsonl"
    with out_path.open("w", encoding="utf-8") as fout, review_path.open("w", encoding="utf-8") as rout:
        for jsonl in sorted(in_dir.glob("*.jsonl")):
            if jsonl.name.startswith("_"):
                continue
            for line in jsonl.open("r", encoding="utf-8"):
                it = json.loads(line)
                total += 1
                hit = match_item(it, kw)
                if not hit:
                    continue
                # 仅摘要命中的条目不进去重窗口，直接进待审
                if not hit["relevance"]["admit"]:
                    body_only += 1
                    it["match"] = hit
                    rout.write(json.dumps(it, ensure_ascii=False) + "\n")
                    continue
                matched += 1
                for b in hit["brand_hits"]:
                    by_brand[b] += 1
                it["match"] = hit
                fout.write(json.dumps(it, ensure_ascii=False) + "\n")
    if body_only == 0:
        review_path.unlink(missing_ok=True)
    print(f"=== matcher summary ===")
    print(f"total: {total}  matched: {matched}  body_only_review: {body_only}")
    print(f"by brand: {dict(by_brand)}")
    print(f"→ {out_path}")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", type=str, default=None)
    args = ap.parse_args()
    main(date=args.date)
