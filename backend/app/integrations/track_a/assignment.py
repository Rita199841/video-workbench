"""Distinct material allocation. Prefer exact tiers without stranding a later long shot."""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class Clip:
    version: UUID
    asset: UUID
    product: str
    category: str
    ms: int


def assignment(costs: list[dict], columns: list):
    """Rectangular minimum cost matching with one expensive empty choice per row."""
    n = len(costs)
    empty = 1000000
    cols = [None, *columns, *([None] * n)]
    u = [0] * (n + 1)
    v = [0] * len(cols)
    owners = [0] * len(cols)
    parent = owners.copy()
    for i in range(1, n + 1):
        owners[0] = i
        j = 0
        slack = [empty * 4] * len(cols)
        seen = set()
        while owners[j]:
            seen.add(j)
            a = owners[j]
            delta = empty * 4
            for k in range(1, len(cols)):
                if k in seen:
                    continue
                cost = empty if cols[k] is None else costs[a - 1].get(cols[k], empty * 2)
                diff = cost - u[a] - v[k]
                if diff < slack[k]:
                    slack[k] = diff
                    parent[k] = j
                if slack[k] < delta:
                    delta = slack[k]
                    nxt = k
            for k in range(len(cols)):
                if k in seen:
                    u[owners[k]] += delta
                    v[k] -= delta
                else:
                    slack[k] -= delta
            j = nxt
        while j:
            owners[j] = owners[parent[j]]
            j = parent[j]
    match = [None] * n
    for k, a in enumerate(owners[1:], 1):
        if a:
            match[a - 1] = cols[k]
    return match


def allocate(lines, clips, product, fallbacks, common_codes):
    # Group versions by underlying asset, never by filename.
    candidates = []
    costs = []
    for line in lines:
        end = (line.end_ms * 30 + 500) // 1000
        frames = end - (line.start_ms * 30 + 500) // 1000
        need = max(line.need_ms, (frames * 750 + 29) // 30)
        chain = [line.category_code, *fallbacks.get(line.category_code, [])]
        pool = {}
        for c in clips:
            if c.product not in {product, "common"} or c.ms < need or frames < 1:
                continue
            if c.category in chain:
                rank = chain.index(c.category)
            elif c.category in common_codes or (c.product == "common" and product != "common"):
                rank = len(chain)
            else:
                continue
            if c.product != product:
                rank += len(chain) + 1
            if c.asset not in pool or rank < pool[c.asset][0]:
                pool[c.asset] = (rank, c)
        candidates.append(pool)
        costs.append({k: 0 if r == 0 else 10000 + r for k, (r, c) in pool.items()})
    chosen = assignment(costs, list(dict.fromkeys(c.asset for c in clips)))
    ids = []
    for line, key, pool in zip(lines, chosen, candidates, strict=True):
        line.mix_ok = key is not None
        line.substitute = None
        line.longest_ms = max(
            (c.ms for c in clips if c.category == line.category_code and c.product == product),
            default=0,
        )
        if key is None:
            line.match_source = "missing"
            line.reason = f"第 {line.slot} 段缺料。需补充至少 {line.need_ms} 毫秒的不同素材。"
            line.candidates = 0
            ids.append([])
            continue
        rank, pick = pool[key]
        line.match_source = "fallback" if rank else "exact"
        if pick.category != line.category_code:
            line.substitute = pick.category
        line.reason = f"替代匹配 · {pick.product} / {pick.category}" if rank else ""
        compatible = [
            str(c.version) for r, c in pool.values() if r == rank and c.category == pick.category
        ]
        ids.append([str(pick.version), *[v for v in compatible if v != str(pick.version)]])
        line.candidates = len(compatible)
    return ids


def feasible(sets, used):
    """Prune impossible suffixes before enumerating candidate fingerprints."""
    owners = {}

    def place(i, seen):
        for key in sets[i]:
            if key in used or key in seen:
                continue
            seen.add(key)
            if key not in owners or place(owners[key], seen):
                owners[key] = i
                return True
        return False

    return all(place(i, set()) for i in range(len(sets)))
