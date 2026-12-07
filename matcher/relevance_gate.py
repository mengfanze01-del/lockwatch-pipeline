# -*- coding: utf-8 -*-
"""
业务相关度门槛（intake_gate.business_relevance 的实现）。

背景：品牌×议题规则里 topics 含 launch/unveiled/review 等泛词，任何手机新品都会命中，
导致 fetcher 灌入大量消费电子资讯。这里再加一道独立门槛：

  - 只有 **标题** 命中强业务词才允许直接入库；
  - 标题未命中、仅摘要命中 → 进待审区，不上看板；
  - 词表只收锁机/分期/信贷/设备管理强词，不收 credit / loan / financ / lock 这类裸泛词；
  - ASCII 词用词边界匹配（\\block\\b 不会命中 block/locked/blocking），CJK/泰/阿/印地用子串匹配。
"""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
KW_YAML = ROOT / "configs" / "keywords.yaml"

_ASCII_RE = re.compile(r"^[\x00-\x7f]+$")
_TERMS = None
_COMPILED = None


def _is_ascii(term):
    return bool(_ASCII_RE.match(term))


def _compile(term):
    t = term.strip()
    if _is_ascii(t):
        # 允许词内空格/连字符；两端必须是非字母数字边界
        body = re.escape(t.lower()).replace(r"\ ", r"[\s\-]+")
        return re.compile(r"(?<![a-z0-9])" + body + r"(?![a-z0-9])", re.IGNORECASE)
    return re.compile(re.escape(t), re.IGNORECASE)


def load_terms(path=KW_YAML):
    global _TERMS, _COMPILED
    if _COMPILED is not None and path == KW_YAML:
        return _TERMS
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    block = (cfg.get("business_relevance") or {}).get("terms") or {}
    terms = []
    seen = set()
    for lang, words in block.items():
        for w in words or []:
            if not w or not str(w).strip():
                continue
            key = str(w).strip().lower()
            if key in seen:
                continue
            seen.add(key)
            terms.append(str(w).strip())
    if path == KW_YAML:
        _TERMS = terms
        _COMPILED = [(t, _compile(t)) for t in terms]
    return terms


def hits(text, path=KW_YAML):
    """返回命中的业务强词列表（去重、保持词表顺序）。"""
    if not text:
        return []
    load_terms(path)
    compiled = _COMPILED if path == KW_YAML else [(t, _compile(t)) for t in load_terms(path)]
    out = []
    for term, rx in compiled:
        if rx.search(text):
            out.append(term)
    return out


def evaluate(title, summary=""):
    """返回 {title_hits, body_hits, admit, reason}。

    admit=True 仅当标题命中；body_hits 非空但标题未命中 → 待审。
    """
    title_hits = hits(title or "")
    body_hits = hits(summary or "")
    if title_hits:
        return {"title_hits": title_hits, "body_hits": body_hits, "admit": True, "reason": "title_hit"}
    if body_hits:
        return {"title_hits": [], "body_hits": body_hits, "admit": False, "reason": "body_only_review"}
    return {"title_hits": [], "body_hits": [], "admit": False, "reason": "no_business_term"}
