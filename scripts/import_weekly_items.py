# -*- coding: utf-8 -*-
"""
导入周报结构化条目到 data/items.json。
- window=in_window  -> origin="weekly"（正常展示、计入统计）
- window=background -> origin="weekly_background"（默认隐藏、不计入统计）
- 去重：title 归一化 hash 相同，或相似度 >=0.85 且日期相差 <=2 天则跳过
"""
import datetime as dt
import difflib
import hashlib
import json
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ITEMS_PATH = ROOT / "data" / "items.json"

SECTION_TITLE = {
    "01": "01 今日信息流", "02": "02 今日泰国锁机", "03": "03 小米锁机",
    "04": "04 监管与合规", "05": "05 区域市场", "06": "06 技术与产品",
    "07": "07 产业事件",   "08": "08 三星专档",   "09": "09 电动车锁机条线",
}


def norm(title):
    t = unicodedata.normalize("NFKC", title or "").lower()
    return re.sub(r"[^0-9a-z一-鿿]", "", t)


def title_hash(title):
    return hashlib.md5(norm(title).encode("utf-8")).hexdigest()[:10]


def parse_date(s):
    try:
        return date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def main(src_path):
    src = json.loads(Path(src_path).read_text(encoding="utf-8"))
    weekly = src.get("items", [])
    full = json.loads(ITEMS_PATH.read_text(encoding="utf-8"))
    items = full["items"]

    existing_ids = {it["id"] for it in items}
    # 去重只比对看板可见的既有条目；legacy_mock/smoke_test/fetcher_noise 永不展示，
    # 隐藏行不能挡掉本次正式入库的可见内容。
    hidden = {"legacy_mock", "smoke_test", "fetcher_noise"}
    shown = [it for it in items if it.get("origin") not in hidden]
    existing_hashes = {title_hash(it["title"]) for it in shown}

    added, skipped = [], []
    for w in weekly:
        h = title_hash(w["title"])
        d = parse_date(w.get("date"))
        nw = norm(w["title"])
        dup = h in existing_hashes
        if not dup and d is not None:
            for c in shown:
                dc = parse_date(c.get("date"))
                if dc is None or abs((d - dc).days) > 2:
                    continue
                if difflib.SequenceMatcher(None, nw, norm(c["title"])).ratio() >= 0.85:
                    dup = True
                    break
        if dup:
            skipped.append(w["title"])
            continue

        iid = h
        n = 1
        while iid in existing_ids:
            n += 1
            iid = hashlib.md5(f"{norm(w['title'])}#{n}".encode("utf-8")).hexdigest()[:10]

        origin = "weekly" if w.get("window") == "in_window" else "weekly_background"
        it = {
            "id": iid,
            "section_id": w["section"],
            "section": SECTION_TITLE.get(w["section"], ""),
            "date": w["date"],
            "time_raw": w["date"][5:],
            "title": w["title"],
            "summary": w.get("summary", ""),
            "url": w.get("url", ""),
            "source": w.get("source", ""),
            "tags": w.get("keywords", []),
            "is_core": False,
            "origin": origin,
            "source_issue": w.get("source_issue", ""),
        }
        items.append(it)
        shown.append(it)
        existing_ids.add(iid)
        existing_hashes.add(h)
        added.append(it)

    items.sort(key=lambda x: (x["section_id"], 0 if x.get("is_core") else 1, x["date"], x["time_raw"]))
    full["items"] = items
    full["count"] = len(items)
    full["generated_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    ITEMS_PATH.write_text(json.dumps(full, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"weekly total : {len(weekly)}")
    print(f"added        : {len(added)}  (in_window {sum(1 for a in added if a['origin']=='weekly')}, background {sum(1 for a in added if a['origin']=='weekly_background')})")
    print(f"skipped dup  : {len(skipped)}")
    print(f"items now    : {full['count']}")


if __name__ == "__main__":
    main(sys.argv[1])
