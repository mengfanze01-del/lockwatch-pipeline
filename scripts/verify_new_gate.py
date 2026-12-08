# -*- coding: utf-8 -*-
"""验证新门槛（title OR body OR comment 任一命中）：
  A) 用 11 条 backfill 真业务做召回测试；
  B) 用 12-03~12-07 的 2700 条 raw 看噪音是否仍被挡住；
  C) 构造少量合成样本直测 body-only / comment-only 命中逻辑。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from matcher import relevance_gate

print("=== A) 11 条 backfill 真业务召回 ===")
items = json.load(open(ROOT / "data" / "items.json", encoding="utf-8"))["items"]
backfills = [it for it in items if it.get("origin") == "backfill"]
hit, miss = 0, 0
for it in backfills:
    rel = relevance_gate.evaluate(
        it.get("title", ""),
        it.get("summary", ""),
        it.get("comments", ""),
    )
    if rel["admit"]:
        hit += 1
    else:
        miss += 1
    status = "ADMIT" if rel["admit"] else "MISS "
    where = "+".join(rel.get("hit_in", [])) or "-"
    print(f"{status} [{where:>12}] {it['title'][:85]}")
print(f"\n召回: {hit}/{len(backfills)} ({miss} 条未命中)\n")

print("=== B) 12-03~12-07 raw 噪音挡关情况 ===")
RAW = ROOT / "raw"
total = 0
admit = 0
hit_in_counter = {}
admit_samples = []
for date_dir in sorted(RAW.iterdir()):
    if not date_dir.is_dir() or not date_dir.name.startswith("2026-12-"):
        continue
    if date_dir.name < "2026-12-03" or date_dir.name > "2026-12-07":
        continue
    for jsonl in sorted(date_dir.glob("*.jsonl")):
        if jsonl.name.startswith("_"):
            continue
        for line in jsonl.open(encoding="utf-8"):
            it = json.loads(line)
            total += 1
            rel = relevance_gate.evaluate(
                it.get("title", ""),
                it.get("summary", ""),
                it.get("comments", ""),
            )
            if rel["admit"]:
                admit += 1
                for loc in rel["hit_in"]:
                    hit_in_counter[loc] = hit_in_counter.get(loc, 0) + 1
                if len(admit_samples) < 20:
                    admit_samples.append((date_dir.name, rel["hit_in"], it["title"][:90]))
print(f"raw 总数: {total}  准入: {admit}  hit_in: {hit_in_counter}")
for d, where, t in admit_samples:
    print(f"  {d} [{'+'.join(where)}] {t}")

print("\n=== C) 合成样本：body-only / comment-only / 消费电子噪音 ===")
samples = [
    {
        "name": "标题命中（MTN-Mogo smartphone financing）",
        "title": "BoU backs MTN-MOGO partnership for smartphone financing",
        "summary": "",
        "comments": "",
        "expect_admit": True,
    },
    {
        "name": "仅正文命中（标题无业务词、正文有 installment plan）",
        "title": "Smartphone market snapshot in East Africa",
        "summary": "Operators are rolling out installment plan offerings for new handsets.",
        "comments": "",
        "expect_admit": True,
    },
    {
        "name": "仅评论命中（评论里有 IMEI blacklist）",
        "title": "New handset launch in Thailand",
        "summary": "A new phone was launched today.",
        "comments": "User1: Will this be IMEI blacklist protected? User2: Hope so.",
        "expect_admit": True,
    },
    {
        "name": "消费电子噪音（标题含 unlock 但是 bootloader 之外的 unlock 代码）",
        "title": "Galaxy S27 unlock code service",
        "summary": "Service provider offers phone unlock codes.",
        "comments": "",
        "expect_admit": True,
    },
    {
        "name": "三者都无（纯耳机评测）",
        "title": "Best wireless earbuds under Rs 3500",
        "summary": "Sale: budget price. Check our review.",
        "comments": "Nice earbuds.",
        "expect_admit": False,
    },
    {
        "name": "摘要含 block（不应误命中 IMEI block 规则——block 作为裸词不在词表）",
        "title": "Android 18 lock screen upgrade",
        "summary": "New lock screen shortcuts block notifications.",
        "comments": "",
        "expect_admit": False,  # device lock / lock device 都含 device；lock screen 不命中
    },
    {
        "name": "摘要含 credit card（不应误命中——credit 不在词表）",
        "title": "Best Black Friday credit card deals",
        "summary": "Visa and Mastercard partner on Black Friday credit discounts.",
        "comments": "",
        "expect_admit": False,
    },
    {
        "name": "Apple 融资 Restricted Mode（只提 Restricted Mode，无排除语境，应准入）",
        "title": "Apple's Managed Financing Restricted Mode explained",
        "summary": "Missed payments put the iPhone into Restricted Mode until the lender provides a one-time code.",
        "comments": "",
        "expect_admit": True,
    },
    {
        "name": "YouTube 同名 Restricted Mode（排除语境，target 词应被否决）",
        "title": "YouTube Restricted Mode update changes comment visibility",
        "summary": "The new setting rolls out this week.",
        "comments": "",
        "expect_admit": False,
    },
    {
        "name": "Chromebook 同名 Restricted Mode（排除语境，target 词应被否决）",
        "title": "Chromebook Restricted Mode for schools explained",
        "summary": "IT admins can lock down student devices.",
        "comments": "",
        "expect_admit": False,
    },
    {
        "name": "同稿混语境（YouTube 否决 restricted mode，但 managed financing 仍应放行）",
        "title": "Apple Restricted Mode vs YouTube Restricted Mode",
        "summary": "Comparison article; Apple's version ties into managed financing arrears.",
        "comments": "",
        "expect_admit": True,
    },
]
for s in samples:
    rel = relevance_gate.evaluate(s["title"], s["summary"], s["comments"])
    ok = rel["admit"] == s["expect_admit"]
    flag = "OK" if ok else "FAIL"
    where = "+".join(rel["hit_in"]) or "-"
    print(f"  {flag} expect={s['expect_admit']} got={rel['admit']} hit_in={where:>22} | {s['name']}")
    if not ok:
        print(f"      title_hits={rel['title_hits']} body_hits={rel['body_hits']} comment_hits={rel['comment_hits']}")
