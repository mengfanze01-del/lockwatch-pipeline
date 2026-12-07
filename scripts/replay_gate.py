# -*- coding: utf-8 -*-
"""回放 12-03~12-07 的 raw，对比新门槛（title OR body OR comment）的入库结果（不写仓库内文件）。"""
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from matcher import keyword_match, relevance_gate
from pipeline import process

DATES = ["2026-12-03", "2026-12-04", "2026-12-05", "2026-12-06", "2026-12-07"]

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    keyword_match.MATCHED_DIR = tmp
    process.MATCHED_DIR = tmp
    process.CAND_DIR = tmp / "cand"
    keywords = keyword_match.load_keywords()

    totals = Counter()
    hit_in_counter = Counter()
    admitted = []
    for d in DATES:
        in_dir = keyword_match.RAW_DIR / d
        if not in_dir.exists():
            continue
        matched_lines = []
        for jsonl in sorted(in_dir.glob("*.jsonl")):
            if jsonl.name.startswith("_"):
                continue
            for line in jsonl.open("r", encoding="utf-8"):
                it = json.loads(line)
                totals["raw"] += 1
                hit = keyword_match.match_item(it, keywords)
                if not hit:
                    continue
                totals["rule_match"] += 1
                it["match"] = hit
                rel = hit["relevance"]
                if rel["admit"]:
                    totals["admit"] += 1
                    for loc in rel.get("hit_in", []):
                        hit_in_counter[loc] += 1
                    admitted.append((d, rel.get("hit_in", []), it["title"],
                                     rel.get("title_hits", []),
                                     rel.get("body_hits", [])[:3]))
                matched_lines.append(it)
        (tmp / f"{d}.jsonl").write_text(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in matched_lines) + ("\n" if matched_lines else ""),
            encoding="utf-8",
        )

print("=== 回放统计 ===")
for k, v in totals.items():
    print(f"{k}: {v}")
print(f"hit_in 分布: {dict(hit_in_counter)}")
print(f"\n=== 准入 {len(admitted)} 条 ===")
for d, hit_in, t, th, bh in admitted:
    marker = ("T" if "title" in hit_in else " ") + ("B" if "body" in hit_in else " ") + ("C" if "comment" in hit_in else " ")
    print(f"{d} [{marker}] title_hits={th[:2]} body_hits={bh} | {t[:95]}")
