"""Speedup arithmetic (SPD-002): the combination of items that reaches a target with the least
overshoot, fewer items on ties. Plain integer DP; never the LLM."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SpeedupPlan:
    items: dict[int, int]  # item size in minutes -> how many to use (only non-zero)
    total: int  # minutes the items add up to
    overshoot: int  # total - needed
    count: int  # number of items


def plan_speedups(inventory: dict[int, int], needed: int) -> SpeedupPlan | None:
    """Least-overshoot, then fewest-items combination of the inventory with total >= needed.

    `inventory` maps item size (minutes) to how many are held. Returns None when the whole
    inventory cannot reach `needed`. needed <= 0 needs nothing: an empty plan.
    """
    if needed <= 0:
        return SpeedupPlan({}, 0, 0, 0)
    sizes = {int(s): int(n) for s, n in inventory.items() if int(s) > 0 and int(n) > 0}
    if not sizes or sum(s * n for s, n in sizes.items()) < needed:
        return None
    # An optimal plan has no removable item, so its overshoot is below its smallest item.
    limit = needed + max(sizes) - 1
    # Binary splitting turns "up to n of this item" into 0/1 pieces of 1, 2, 4, ... items.
    pieces: list[tuple[int, int]] = []  # (item size, items in the piece)
    for size, n in sorted(sizes.items()):
        k = 1
        while n > 0:
            take = min(k, n)
            pieces.append((size, take))
            n -= take
            k *= 2
    inf = 10 ** 9
    dp = [inf] * (limit + 1)  # dp[s] = fewest items summing to exactly s
    dp[0] = 0
    took: list[bytearray] = []
    for size, cnt in pieces:
        weight = size * cnt
        flag = bytearray(limit + 1)
        for s in range(limit, weight - 1, -1):
            cand = dp[s - weight] + cnt
            if cand < dp[s]:
                dp[s] = cand
                flag[s] = 1
        took.append(flag)
    best = next((s for s in range(needed, limit + 1) if dp[s] < inf), None)
    if best is None:
        return None
    used: dict[int, int] = {}
    s = best
    for idx in range(len(pieces) - 1, -1, -1):
        if took[idx][s]:
            size, cnt = pieces[idx]
            used[size] = used.get(size, 0) + cnt
            s -= size * cnt
    items = dict(sorted(used.items()))
    count = sum(items.values())
    return SpeedupPlan(items, best, best - needed, count)
