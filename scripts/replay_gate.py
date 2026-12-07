# -*- coding: utf-8 -*-
"""回放 12-03~12-07 的 raw，对比旧规则与新门槛的入库结果（不写仓库内文件）。"""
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
    admitted = []
    reviewed = []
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
                    admitted.append((d, it["title"]))
                else:
                    totals["review"] += 1
                    reviewed.append((d, it["title"], rel["body_hits"]))
                matched_lines.append(it)
        (tmp / f"{d}.jsonl").write_text(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in matched_lines) + ("\n" if matched_lines else ""),
            encoding="utf-8",
        )

print("=== 回放统计 ===")
for k, v in totals.items():
    print(f"{k}: {v}")
print(f"\n=== 准入 {len(admitted)} 条 ===")
for d, t in admitted:
    print(d, "|", t[:100])
print(f"\n=== 待审 {len(reviewed)} 条 ===")
for d, t, bh in reviewed[:40]:
    print(d, "|", bh, "|", t[:90])
