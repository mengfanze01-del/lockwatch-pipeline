# -*- coding: utf-8 -*-
"""
LockWatch Phase 0: 从 index.html 的 40 条现网 + weekly_history_items.json 的 198 条
合并产出 data/items.json（全量索引）+ data/daily/YYYY-MM-DD.json（按日分片）。

schema per item:
  id           str   # date + title[:40] 的 sha1 前 10 位
  section_id   str   # "01" .. "09"
  section      str   # "01 今日信息流" 等
  date         str   # "YYYY-MM-DD"
  time_raw     str   # "MM-DD" 或 "MM-DD HH:MM"
  title        str   # 纯文本（HTML decode 后）
  summary      str   # 纯文本
  url          str   # 原文链接（可能为空）
  source       str   # 媒体名
  tags         [str]
  is_core      bool  # 是否"核心要点"
  origin       str   # "weekly_history" | "current_html"
"""
import datetime as dt
import hashlib
import html as html_lib
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML_PATH = ROOT / "index.html"
WEEKLY_JSON = ROOT / "mico_deliverables" / "weekly_history_items.json"
DATA_DIR = ROOT / "data"
DAILY_DIR = DATA_DIR / "daily"

SECTION_TITLE = {
    "01": "01 今日信息流",
    "02": "02 今日泰国锁机",
    "03": "03 小米锁机",
    "04": "04 监管与合规",
    "05": "05 区域市场",
    "06": "06 技术与产品",
    "08": "08 三星专档",
    "09": "09 电动车锁机条线",
}

# 周报第 N 期起始日（用于回修越界日期）
ISSUE_START = {
    n: (dt.date(2026, 6, 22) + dt.timedelta(days=7 * (n - 1))).isoformat()
    for n in range(1, 17)
}
VALID_MIN = "2026-06-22"
VALID_MAX = "2026-11-05"

MOD_SEC_RE = re.compile(
    r'<section class="(?:mod[^"]*)" data-mod="(?P<mod>\d+)"[^>]*>(?P<inner>.*?)</section>',
    re.DOTALL,
)
ROW_RE = re.compile(
    r'<div class="row">\s*'
    r'<div class="r-time">(?P<time>.*?)</div>\s*'
    r'<div class="r-body">\s*'
    r'<div class="r-title"[^>]*>(?P<title>.*?)</div>\s*'
    r'<div class="r-summary"[^>]*>(?P<summary>.*?)</div>\s*'
    r'</div>\s*'
    r'<div class="r-src"(?:\s+data-url="(?P<url>[^"]*)")?>(?P<src>.*?)</div>\s*'
    r'<div class="r-tags">(?P<tags>.*?)</div>\s*'
    r'<div class="r-act">.*?</div>\s*'
    r'</div>',
    re.DOTALL,
)


def strip_tags(s):
    return re.sub(r"<[^>]+>", "", s or "")


def clean(s):
    return html_lib.unescape(strip_tags(s)).strip()


def make_id(date, title):
    key = f"{date}|{title[:40]}".encode("utf-8")
    return hashlib.sha1(key).hexdigest()[:10]


def parse_md_to_date(time_raw):
    m = re.match(r"(\d{2})-(\d{2})", time_raw or "")
    if not m:
        return "2026-01-01"
    return f"2026-{m.group(1)}-{m.group(2)}"


def extract_from_html():
    text = HTML_PATH.read_text(encoding="utf-8")
    out = []
    for sec in MOD_SEC_RE.finditer(text):
        mod_id = sec.group("mod")
        if mod_id not in SECTION_TITLE:
            continue
        for row in ROW_RE.finditer(sec.group("inner")):
            title = clean(row.group("title"))
            summary = clean(row.group("summary"))
            time_raw = (row.group("time") or "").strip()
            if "无新增动态" in title or not title:
                continue
            tags = re.findall(r'<span class="tag">([^<]+)</span>', row.group("tags") or "")
            tags = [html_lib.unescape(t).strip() for t in tags if t.strip() != "今日占位"]
            date = parse_md_to_date(time_raw)
            item = {
                "id": make_id(date, title),
                "section_id": mod_id,
                "section": SECTION_TITLE[mod_id],
                "date": date,
                "time_raw": time_raw,
                "title": title,
                "summary": summary,
                "url": (row.group("url") or "").strip(),
                "source": clean(row.group("src")) or "",
                "tags": tags,
                "is_core": any("核心要点" in t for t in tags),
                "origin": "current_html",
            }
            out.append(item)
    return out


def load_weekly():
    items = json.loads(WEEKLY_JSON.read_text(encoding="utf-8"))
    out = []
    for it in items:
        mod_full = it["mod"]
        mod_id = mod_full.split(" ")[0]
        if mod_id not in SECTION_TITLE:
            continue
        date = it["date"]
        # 回修越界日期
        if date < VALID_MIN or date > VALID_MAX:
            m = re.match(r"第(\d+)期", it.get("section", ""))
            if m:
                n = int(m.group(1))
                if n in ISSUE_START:
                    date = ISSUE_START[n]
        title = (it.get("title") or "").strip()
        summary = (it.get("summary") or "").strip()
        # 国名/短标题拼接 summary 首句
        FLAG_RE = re.compile(r"^(🇨🇳|🇮🇳|🇰🇪|🇳🇬|🇮🇩|🇹🇭|🇵🇭|🇻🇳|🇧🇷|🇲🇽|🇿🇦|🇦🇪|🇪🇺|🇺🇸|🇯🇵|🇧🇩|🇵🇰|🇲🇦|🇷🇺|🇲🇾|🇨🇴|🇻🇪|🇪🇬|🇹🇷|🇦🇷|🇵🇪|🇬🇭|🇹🇿|🇺🇬|🇷🇼|🇿🇼|🇨🇭|🇩🇪|🇫🇷|🇮🇹|🇪🇸|🇬🇧|🇰🇷|🇸🇬|🇸🇦|🇶🇦|🇨🇱|🇺🇾|🇵🇾|🇧🇴|🇪🇨)")
        if (FLAG_RE.match(title) and len(title) <= 20) or len(title) <= 10:
            first = re.split(r"[。！\!；;]", summary, maxsplit=1)[0].strip()
            if len(first) > 80:
                first = first[:80].rstrip() + "…"
            if first:
                title = f"{title} | {first}"
        time_raw = (it.get("time_raw") or "").strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}$", time_raw):
            time_raw = time_raw[5:]
        elif not time_raw:
            time_raw = date[5:]
        tags = it.get("tags") or []
        item = {
            "id": make_id(date, title),
            "section_id": mod_id,
            "section": SECTION_TITLE[mod_id],
            "date": date,
            "time_raw": time_raw,
            "title": title,
            "summary": summary,
            "url": (it.get("url") or "").strip(),
            "source": (it.get("source") or "").strip(),
            "tags": tags,
            "is_core": any("核心要点" in t for t in tags),
            "origin": "weekly_history",
        }
        out.append(item)
    return out


def merge_dedup(current, weekly):
    """
    HTML 里的 238 条已经是 weekly history + current 合并后的结果（见 build_history.py 的 build_section_rows）。
    所以主路径是 current（HTML 抽取 → 238 条），weekly 仅做 enrichment：
    - 若 HTML 条目缺 url 但 weekly 有，回补 url
    - 若 HTML 条目缺 source 但 weekly 有，回补 source
    匹配 key 用 (date, title[:30] 归一后)。weekly 里 HTML 没匹配上的不额外补入，
    避免因 build_history 的"国名拼 summary 首句"导致 title 前缀对不齐而重复计。
    """
    def norm_key(d, t):
        tnorm = re.sub(r"\s+", "", t[:30])
        return (d, tnorm)

    weekly_index = {}
    for it in weekly:
        weekly_index[norm_key(it["date"], it["title"])] = it

    enriched = 0
    out = []
    for it in current:
        w = weekly_index.get(norm_key(it["date"], it["title"]))
        if w:
            if not it.get("url") and w.get("url"):
                it["url"] = w["url"]
            if not it.get("source") and w.get("source"):
                it["source"] = w["source"]
            enriched += 1
        out.append(it)
    print(f"[merge] weekly 匹配上并回补字段: {enriched}/{len(weekly)}")
    return out


def sort_items(items):
    return sorted(
        items,
        key=lambda x: (x["section_id"], 0 if x["is_core"] else 1, x["date"], x["time_raw"]),
        reverse=False,
    )


def main():
    DAILY_DIR.mkdir(parents=True, exist_ok=True)
    current = extract_from_html()
    weekly = load_weekly()
    merged = merge_dedup(current, weekly)

    # 全量索引
    full = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "count": len(merged),
        "items": sort_items(merged),
    }
    (DATA_DIR / "items.json").write_text(
        json.dumps(full, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 按日分片
    by_day = defaultdict(list)
    for it in merged:
        by_day[it["date"]].append(it)
    for date, items in by_day.items():
        out = {
            "date": date,
            "count": len(items),
            "items": sorted(items, key=lambda x: (x["section_id"], x["time_raw"])),
        }
        (DAILY_DIR / f"{date}.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # 栏目分布
    by_sec = defaultdict(int)
    for it in merged:
        by_sec[it["section_id"]] += 1
    print(f"=== Phase 0 extract_items ===")
    print(f"current_html : {len(current)}")
    print(f"weekly_history: {len(weekly)}")
    print(f"merged       : {len(merged)} (after dedup)")
    print(f"daily files  : {len(by_day)}")
    print(f"by section   :")
    for k in sorted(SECTION_TITLE):
        print(f"  {SECTION_TITLE[k]}: {by_sec.get(k,0)}")
    print(f"→ {DATA_DIR/'items.json'}")
    print(f"→ {DAILY_DIR}/ ({len(by_day)} files)")


if __name__ == "__main__":
    main()
