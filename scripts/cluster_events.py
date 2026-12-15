# -*- coding: utf-8 -*-
"""
同一事件多源合并：把多家媒体对同一事件的转述折叠成一条「事件卡 + N 家媒体来源」。

背景：垂直信源上线后，一次行业事件会被十几家媒体分别转述（例：Apple Managed Financing
被 60+ 家报道），看板被单事件刷屏，也让读者误判「只有这一件事」。

做法：
  - 只聚实时抓取类条目（fetcher / backfill / llm / search_backfill / agent），
    周报导入与背景资料等历史档不动；
  - 同语种按标题 token 相似度聚类；跨语种（中/俄 vs 英）用「品牌 + 议题概念」锚定，
    把非英文条目并进最近的英文簇；
  - 同簇时间跨度 ≤ WINDOW_DAYS；
  - 代表条目：tier 最高（tier1 优先）→ 摘要最长；date 取簇内最新报道日，
    first_seen 记首发日；其余条目连同 url/source 塞进 also_reported 并移出主列表。

幂等：每次运行先把上一轮的 also_reported 展开回主列表再重新聚类，
所以随时可重跑、可调阈值。
"""
import datetime as dt
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

try:
    import yaml
except ImportError:
    print("Need PyYAML", file=sys.stderr)
    raise

ROOT = Path(__file__).resolve().parent.parent
ITEMS_PATH = ROOT / "data" / "items.json"
KW_YAML = ROOT / "configs" / "keywords.yaml"

LIVE_ORIGINS = {"fetcher", "backfill", "llm", "search_backfill", "agent"}
WINDOW_DAYS = 7          # 同一事件的转述窗口
CLUSTER_DAYS = 45        # 只对最近 45 天的实时条目聚类
SIM_THRESHOLD = 0.42     # 同语种标题相似度阈值（overlap 系数）

SECTION_TITLE = {
    "01": "01 今日信息流", "02": "02 今日泰国锁机", "03": "03 小米锁机",
    "04": "04 监管与合规", "05": "05 区域市场", "06": "06 技术与产品",
    "07": "07 产业事件",   "08": "08 三星专档",   "09": "09 电动车锁机条线",
}

STOP = set("""
a an the of to in on for with and or is are was were be been being if you your yours it its
this that these those as at by from vs what how why when who whom which new now now? can could
will would should may might must not no yes about after before over under more most less least
than then there their they them we our us i he she his her has have had do does did all any
some such only also just but so up out off again very into during per via amid over
""".split())

# 跨语种概念锚点：把中/俄/西/泰的表述映射到同一概念，用于跨语种并簇
CONCEPTS = {
    "financing": [
        "financing", "finance", "installment", "installments", "instalment", "emi", "loan",
        "credit", "hire purchase", "payg", "pay-as-you-go", "subscription",
        "рассрочк", "кредит", "分期", "贷款", "financiamiento", "cuotas", "phần", "ผ่อน",
    ],
    "locking": [
        "lock", "locked", "locking", "block", "blocked", "blocking", "restrict", "restricted",
        "disable", "disabled", "brick", "bricked", "shut down", "shutdown",
        "блокир", "огранич", "锁", "锁定", "禁用", "限制", "bloqueo", "bloquear",
    ],
}


def norm_title(t):
    """剥掉 Google News 常见的「 - 媒体名」尾巴。"""
    t = (t or "").strip()
    return re.sub(r"\s+[-–—]\s+[^-–—]{2,45}$", "", t)


def stem(w):
    if len(w) <= 3:
        return w
    for suf in ("ings", "ing", "ers", "est", "ies", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)]
    return w


def title_tokens(t):
    t = norm_title(t).lower()
    out = set()
    for w in re.split(r"[^0-9a-zÀ-ɏЀ-ӿ]+", t):
        if len(w) < 2 or w in STOP:
            continue
        out.add(stem(w))
    for seg in re.findall(r"[一-鿿]+", t):
        for i in range(len(seg) - 1):
            out.add(seg[i:i + 2])
    return out


def load_brand_terms():
    """{brand_id: [term...]}，全部语种合并，用于跨语种锚定。"""
    cfg = yaml.safe_load(KW_YAML.read_text(encoding="utf-8")) or {}
    out = {}
    for b in cfg.get("brands", []):
        terms = []
        for ts in (b.get("terms") or {}).values():
            terms.extend(ts or [])
        out[b["id"]] = terms
    return out


def brand_of(text, brand_terms):
    low = (text or "").lower()
    hits = set()
    for bid, terms in brand_terms.items():
        for term in terms:
            if term and term.lower() in low:
                hits.add(bid)
                break
    return hits


def concepts_of(text):
    low = (text or "").lower()
    hits = set()
    for name, terms in CONCEPTS.items():
        for term in terms:
            if term in low:
                hits.add(name)
                break
    return hits


def overlap(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def cluster_day_gap(d1, d2):
    return abs((dt.date.fromisoformat(d1) - dt.date.fromisoformat(d2)).days)


def flatten(items):
    """展开上一轮合并结果，恢复成扁平条目。"""
    out = []
    for it in items:
        main = {k: v for k, v in it.items() if k not in ("also_reported", "report_count", "first_seen")}
        out.append(main)
        for sub in it.get("also_reported") or []:
            if isinstance(sub, dict) and sub.get("id"):
                out.append({k: v for k, v in sub.items() if k not in ("also_reported", "report_count", "first_seen")})
    return out


def main(dry_run=False):
    data = json.loads(ITEMS_PATH.read_text(encoding="utf-8"))
    items = flatten(data.get("items", []))
    brand_terms = load_brand_terms()

    today = max((it.get("date") for it in items if it.get("date")), default="2026-12-13")
    cutoff = (dt.date.fromisoformat(today) - dt.timedelta(days=CLUSTER_DAYS)).isoformat()

    pool, keep = [], []
    for it in items:
        if it.get("origin") in LIVE_ORIGINS and (it.get("date") or "") >= cutoff:
            pool.append(it)
        else:
            keep.append(it)

    # 同一稿子在 Google News 上会有多个跳转链，URL 不同但「同源 + 同标题 + 同日」是同一条
    seen, deduped = set(), []
    for it in pool:
        key = (it.get("source") or "", norm_title(it.get("title", "")).lower(), it.get("date") or "")
        if key in seen:
            continue
        seen.add(key)
        deduped.append(it)
    pool = deduped

    for it in pool:
        text = f"{it.get('title','')} {it.get('summary','')}"
        it["_tok"] = title_tokens(it.get("title", ""))
        it["_brands"] = brand_of(text, brand_terms)
        it["_concepts"] = concepts_of(text)

    pool.sort(key=lambda x: (x.get("date") or "", x.get("id") or ""))
    clusters = []  # [{members:[...], tok:set, brands:set, concepts:set}]

    for it in pool:
        best, best_score = None, 0.0
        for cl in clusters:
            if not cl["members"]:
                continue
            # 时间窗
            if cluster_day_gap(it["date"], cl["members"][0]["date"]) > WINDOW_DAYS:
                continue
            # 品牌冲突（两边都有品牌且不相交）直接否决
            if it["_brands"] and cl["brands"] and not (it["_brands"] & cl["brands"]):
                continue
            score = overlap(it["_tok"], cl["tok"])
            # 跨语种：token 无交集时用「同品牌 + 概念重合 ≥2」兜底
            if score < SIM_THRESHOLD and (it["_brands"] & cl["brands"]) and len(it["_concepts"] & cl["concepts"]) >= 2:
                score = max(score, SIM_THRESHOLD)
            if score >= SIM_THRESHOLD and score > best_score:
                best, best_score = cl, score
        if best:
            best["members"].append(it)
            best["tok"] |= it["_tok"]
            best["brands"] |= it["_brands"]
            best["concepts"] |= it["_concepts"]
        else:
            clusters.append({
                "members": [it], "tok": set(it["_tok"]),
                "brands": set(it["_brands"]), "concepts": set(it["_concepts"]),
            })

    merged_items, merged_events, absorbed = [], 0, 0
    for cl in clusters:
        members = cl["members"]
        if len(members) == 1:
            merged_items.append({k: v for k, v in members[0].items() if not k.startswith("_")})
            continue
        members.sort(key=lambda x: (
            x.get("source_tier") if isinstance(x.get("source_tier"), int) else 9,
            -len(x.get("summary") or ""),
        ))
        head = dict(members[0])
        # 栏目按全体成员多数票归属：单条媒体的措辞（如 unlock）不该把整件事挪栏
        votes = defaultdict(int)
        for m in members:
            votes[m.get("section_id")] += 1
        head["section_id"] = max(votes.items(), key=lambda kv: (kv[1], kv[0] == members[0].get("section_id")))[0]
        head["section"] = SECTION_TITLE.get(head["section_id"], head.get("section", ""))
        dates = sorted(m["date"] for m in members if m.get("date"))
        head["date"] = dates[-1] if dates else head.get("date")
        head["first_seen"] = dates[0] if dates else head.get("date")
        head["time_raw"] = (head["date"] or "")[5:]
        head["also_reported"] = [
            {k: v for k, v in m.items() if not k.startswith("_")} for m in members[1:]
        ]
        head["report_count"] = len(members)
        merged_items.append({k: v for k, v in head.items() if not k.startswith("_")})
        merged_events += 1
        absorbed += len(members) - 1

    out_items = keep + merged_items
    out_items.sort(key=lambda x: (x["section_id"], 0 if x.get("is_core") else 1, x["date"], x.get("time_raw", "")))

    print("=== cluster_events ===")
    print(f"live pool      : {len(pool)}")
    print(f"events merged  : {merged_events}")
    print(f"items absorbed : {absorbed}")
    print(f"total {len(items)} -> {len(out_items)}")

    if dry_run:
        for cl in clusters:
            if len(cl["members"]) > 1:
                print(f"\n[{len(cl['members'])} 家] {norm_title(cl['members'][0].get('title',''))[:70]}")
                for m in cl["members"]:
                    print(f"   - {m['date']} {m.get('source','')[:28]:28s} {norm_title(m.get('title',''))[:64]}")
        return

    data["items"] = out_items
    data["count"] = len(out_items)
    data["generated_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    ITEMS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    # 当日分片：只重写受聚类影响的日期，其余历史分片保持原样
    daily_dir = ROOT / "data" / "daily"
    daily_dir.mkdir(parents=True, exist_ok=True)
    orig_by_day = defaultdict(list)
    for it in items:
        orig_by_day[it["date"]].append(it)
    new_by_day = defaultdict(list)
    for it in out_items:
        new_by_day[it["date"]].append(it)
    touched = 0
    def _clean(seq):
        return json.dumps(
            [{k: v for k, v in it.items() if not k.startswith("_")} for it in (seq or [])],
            sort_keys=True, ensure_ascii=False,
        )
    for d, its in new_by_day.items():
        if _clean(orig_by_day.get(d)) == _clean(its):
            continue
        (daily_dir / f"{d}.json").write_text(
            json.dumps({"date": d, "count": len(its), "items": its}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        touched += 1
    print(f"daily shards rewritten: {touched}")
    print(f"→ {ITEMS_PATH}")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    main(dry_run=args.dry_run)
