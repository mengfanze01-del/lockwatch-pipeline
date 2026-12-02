# -*- coding: utf-8 -*-
"""
把 candidates/{date}.json 合并到 data/items.json 的全量索引 + data/daily/{date}.json。
候选若 id 已存在则跳过；否则追加，并按 (section_id, date, time_raw) 排序。
"""
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DAILY_DIR = DATA_DIR / "daily"
CAND_DIR = ROOT / "candidates"
ITEMS_PATH = DATA_DIR / "items.json"

SECTION_TITLE = {
    "01": "01 今日信息流", "02": "02 今日泰国锁机", "03": "03 小米锁机",
    "04": "04 监管与合规", "05": "05 区域市场", "06": "06 技术与产品",
    "08": "08 三星专档",   "09": "09 电动车锁机条线",
}


def main(date=None):
    date = date or dt.date.today().isoformat()
    cand_path = CAND_DIR / f"{date}.json"
    if not cand_path.exists():
        print(f"no candidates file: {cand_path}"); return

    cand = json.loads(cand_path.read_text(encoding="utf-8"))
    if not ITEMS_PATH.exists():
        full = {"generated_at": "", "count": 0, "items": []}
    else:
        full = json.loads(ITEMS_PATH.read_text(encoding="utf-8"))

    existing_ids = {it["id"] for it in full.get("items", [])}
    added = []
    for c in cand.get("items", []):
        if c["id"] in existing_ids:
            continue
        it = {
            "id": c["id"],
            "section_id": c["section_id"],
            "section": SECTION_TITLE.get(c["section_id"], ""),
            "date": c["date"],
            "time_raw": c.get("time_raw", c["date"][5:]),
            "title": c["title"],
            "summary": c.get("summary", ""),
            "url": c.get("url", ""),
            "source": c.get("source", ""),
            "tags": [t for t in [c.get("region"), c.get("source_tier")] if t],
            "is_core": False,
            "origin": c.get("origin", "fetcher"),
            "has_numbers": c.get("has_numbers", False),
        }
        full["items"].append(it)
        existing_ids.add(it["id"])
        added.append(it)

    full["items"].sort(key=lambda x: (x["section_id"], 0 if x.get("is_core") else 1, x["date"], x["time_raw"]))
    full["count"] = len(full["items"])
    full["generated_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    ITEMS_PATH.write_text(json.dumps(full, ensure_ascii=False, indent=2), encoding="utf-8")

    # 当日分片覆盖写
    DAILY_DIR.mkdir(parents=True, exist_ok=True)
    day_items = [it for it in full["items"] if it["date"] == date]
    (DAILY_DIR / f"{date}.json").write_text(
        json.dumps({"date": date, "count": len(day_items), "items": day_items}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"=== merge summary ===")
    print(f"candidates : {len(cand.get('items', []))}")
    print(f"newly added: {len(added)}")
    print(f"total now  : {full['count']}")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", type=str, default=None)
    args = ap.parse_args()
    main(date=args.date)
