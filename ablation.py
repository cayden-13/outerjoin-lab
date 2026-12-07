"""From outerjoin-lab at d77db53: python /path/to/ablation.py.

Post-hoc check on the original synthetic pool. No database connection needed.
"""
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path.cwd()))
from selection import candidate, order
from semantics import catalog, fixtures


def drop_origin_labels(c):
    # (predicate, truth, B origin, C origin) becomes (predicate, truth).
    flags = frozenset(f[:2] if f[0] == "predicate" else f for f in c.features)
    return replace(c, features=flags)


def scores(path, budget):
    return len(set().union(*(c.detects for c in path[:budget])))


def main():
    cases = [candidate(q, f) for q in catalog() if q.predicate in ("coalesce", "either")
             for f in fixtures()]
    assert len(cases) == 2940
    original = json.loads(Path("selection-results.json").read_text())
    archived = {(r["seed"], r["budget"]): r["distinguished"]
                for r in original["trials"] if r["method"] == "origins"}
    rows = []
    for seed in range(30):
        pool = random.Random(seed).sample(cases, 100)
        full = order(pool, "origins", 16)
        reduced = order([drop_origin_labels(c) for c in pool], "origins", 16)
        for budget in (1, 4, 8, 16):
            full_score = scores(full, budget)
            assert full_score == archived[seed, budget]
            rows.append((budget, seed, full_score, scores(reduced, budget)))
    print("budget  all4_full  all4_ablated  paired_wins_ties_losses")
    for budget in (1, 4, 8, 16):
        pair = [(a, b) for n, _, a, b in rows if n == budget]
        signs = Counter((a > b) - (a < b) for a, b in pair)
        print(budget, sum(a == 4 for a, _ in pair), sum(b == 4 for _, b in pair),
              (signs[1], signs[0], signs[-1]))


if __name__ == "__main__":
    main()
