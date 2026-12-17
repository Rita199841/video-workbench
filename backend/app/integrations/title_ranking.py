"""Deterministic, content-first ranking for one authorized project and delivery."""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from itertools import chain, groupby

from .title_generation import PRODUCT_NAMES
from .titles import _keywords, normalize

# Dice on character pairs catches punctuation, casing and small wording edits in
# both English and Chinese. It measures surface similarity, not semantic identity.
_NEAR = 0.80


def _grams(text: str) -> set[str]:
    compact = "".join(re.findall(r"[^\W_]+", normalize(text)))
    if len(compact) < 2:
        return {compact} if compact else set()
    return {compact[i : i + 2] for i in range(len(compact) - 1)}


def _dice(a: set[str], b: set[str]) -> float:
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def similarity(a: str, b: str) -> float:
    return _dice(_grams(a), _grams(b))


def _nearby(queries: set[str], sources: Iterable[str]) -> set[str]:
    """Index the smaller query side, streaming the project's historical texts."""
    if not queries:
        return set()
    signatures = {text: _grams(text) for text in queries}
    counts = Counter(pair for pairs in signatures.values() for pair in pairs)
    index = defaultdict(set)
    for text, pairs in signatures.items():
        # A Dice match needs at least t/(2-t) of the query's pairs even if the
        # other title is shorter. One more than the max missing prefix suffices.
        n = len(pairs)
        prefix = n - int(n * _NEAR / (2 - _NEAR)) + 1
        for pair in sorted(pairs, key=counts.get)[:prefix]:
            index[pair].add(text)
    found = set()
    for source in sources:
        pairs = _grams(source)
        possible = set()
        for pair in pairs:
            if pair in index:
                possible.update(index[pair])
        for text in possible - found:
            if text != source and _dice(signatures[text], pairs) >= _NEAR:
                found.add(text)
        if len(found) == len(queries):
            break
    return found


def similar_warnings(texts: list[str], history_texts: set[str]) -> dict[str, str]:
    """Inputs use the library's normalized keys. Exact repeats have a separate notice."""
    keys = set(texts)
    found = _nearby(keys, keys)
    historical = _nearby(keys - found, history_texts)
    return {
        **dict.fromkeys(found, "与其他候选表述相近。建议换个角度。"),
        **dict.fromkeys(historical, "与历史标题表述相近。请核对后改写。"),
    }


def _performance(row: dict) -> tuple:
    """Compare fields in order, without mixing units. Unknown sorts after known zero."""
    return tuple(-row[k] if row.get(k) is not None else 1 for k in ("gmv", "views", "ctr"))


def rank_history(
    history: list[dict],
    evidence: list[str],
    points: list[dict],
    product: str,
    uses: dict[str, int],
    limit: int = 5,
) -> list[dict]:
    """Return PR-5-compatible matches. The caller already scoped external product IDs."""
    if limit <= 0:
        return []
    frequency = Counter(normalize(row["title"]) for row in history)
    point_terms = set()
    sources = list(evidence)
    for point in points:
        point_terms.update(_keywords(point["text"]))
        sources.append(f"{point['source']} · {point['quote']}")
    segments = defaultdict(list)
    for i, text in enumerate(sources):
        for word in _keywords(text):
            segments[word].append(i)
    product_terms = _keywords(product) | _keywords(PRODUCT_NAMES.get(product, ""))
    ranked = []
    for row in history:
        key = normalize(row["title"])
        if not key:
            continue
        words = _keywords(key)
        hits = defaultdict(list)
        for word in words:
            for i in segments.get(word, ()):
                hits[i].append(word)
        best = max(hits, key=lambda i: (len(hits[i]), -i), default=None)
        keywords = sorted(hits[best]) if best is not None else []
        benefits = words & point_terms
        product_hit = bool(product_terms & (words | _keywords(" ".join(row["hashtags"]))))
        exact = bool(product) and normalize(row.get("product_id", "")) == normalize(product)
        # No amount of historical GMV can outrank evidence. Product specificity,
        # prior selections and text saturation also precede performance ties.
        score = (
            -len(keywords),
            -len(benefits),
            -int(product_hit),
            -int(exact),
            uses.get(key, 0),
            frequency[key],
            _performance(row),
            row["title_id"],
            row["id"],
        )
        ranked.append((score, row, key, keywords, best))
    ranked.sort(key=lambda item: item[0])

    chosen, seen, signatures = [], set(), []
    families = set()
    # Diversity can break ties on relevance, never displace a stronger match.
    for _, group in groupby(ranked, key=lambda item: item[0][:4]):
        tied = list(group)
        # Keep similar historical works retrievable, but first offer a varied set.
        for diversify, allow_near in ((True, False), (False, False), (False, True)):
            for score, row, key, keywords, best in tied:
                family = row["hook_family"]
                if key in seen or (diversify and family in families):
                    continue
                pairs = _grams(key)
                if not allow_near and any(_dice(pairs, old) >= _NEAR for old in signatures):
                    continue
                seen.add(key)
                signatures.append(pairs)
                families.add(family)
                reason = (
                    f"命中关键词“{'、'.join(keywords[:5])[:80]}”。"
                    if keywords
                    else "未命中片段关键词。请人工核对内容。"
                )
                if score[1]:
                    reason += "与提取要点有交集。"
                if score[2]:
                    reason += "商品词匹配。"
                reason += "兼顾类型与复用次数。同等条件参考历史 GMV、播放量和 CTR。"
                chosen.append(
                    {
                        "reference_id": row["id"],
                        "title": row["title"],
                        "hook_family": family,
                        "hashtags": row["hashtags"][:8],
                        "reason": reason,
                        "evidence": sources[best] if best is not None else "",
                    }
                )
                if len(chosen) == limit:
                    return chosen
    return chosen


def choose(
    pool: list[dict],
    references: list[dict],
    history_texts: set[str],
    seen: set[str],
    uses: dict[str, int],
    limit: int = 5,
    rotation: int = 0,
) -> list[dict]:
    """Pick distinct evidenced angles. Seen includes earlier outputs of this batch."""
    if not pool or limit <= 0:
        return []
    available = {normalize(r["title"]) for r in pool} - history_texts - seen
    available -= _nearby(available, chain(history_texts, seen))
    refs = [
        (i, ref, _keywords(ref["title"])) for i, ref in enumerate(references) if ref.get("evidence")
    ]
    choices = []
    for i, row in enumerate(pool):
        text = normalize(row["title"])
        if text not in available:
            continue
        point = row["point"]
        terms = _keywords(point["text"])
        family = row["hook_family"]
        # Cite only work matching the actual point. Family alone is insufficient.
        options = [
            (ref["hook_family"] != family, -len(hits), rank, ref["reference_id"])
            for rank, ref, words in refs
            if (hits := words & terms)
        ]
        ref = min(options) if options else None
        quality = (
            uses.get(text, 0),
            row["template_id"].startswith("builtin-"),
            ref is None,
            ref,
            (i - rotation) % len(pool),
        )
        dimensions = (family, point["slot"], point["kind"], row["template_id"])
        choices.append((quality, dimensions, row, ref, _grams(text)))

    selected = []
    covered = set()
    while choices and len(selected) < limit:

        def priority(choice):
            quality, dimensions, *_ = choice
            repeated = tuple(pair in covered for pair in enumerate(dimensions))
            return (*repeated, quality)

        _, dimensions, row, ref, pairs = min(choices, key=priority)
        covered.update(enumerate(dimensions))
        angle = normalize(row["point"]["text"])
        reason = row["reason"].rstrip("。") + "。"
        if ref:
            reason += "参考作品命中此片段要点。"
        else:
            reason += "未找到匹配此要点的历史参考。"
        selected.append(
            {
                **row,
                "reference_id": ref[-1] if ref else None,
                "reason": reason,
            }
        )
        # Never spend another slot paraphrasing the very same point.
        choices = [
            choice
            for choice in choices
            if normalize(choice[2]["point"]["text"]) != angle and _dice(choice[4], pairs) < _NEAR
        ]
    return selected
