"""Compare finite-suite prioritizers under the same executed-case budget."""
from collections import Counter
from dataclasses import dataclass
import argparse
import json
from pathlib import Path
import random
from statistics import median

from semantics import CONTROLS, catalog, evaluate, fixtures, joined_rows, may_reduce_ab, render, truth
from outerjoin import connect


@dataclass(frozen=True)
class Candidate:
    features: frozenset
    syntax: tuple
    detects: frozenset
    plan: tuple | None


def plan_shape(node):
    """Ignore costs and aliases; preserve ordered operator and join types."""
    return (node['Node Type'], node.get('Join Type'),
            tuple(plan_shape(child) for child in node.get('Plans', [])))


def candidate(q, f, db=None):
    rows = list(joined_rows(q, f))
    features = {('shape', q.shape), ('view', q.view), ('guard', may_reduce_ab(q))}
    visible = []
    for row in rows:
        state = truth(q.predicate, row)
        features.add(('predicate', state, row.b_origin, row.c_origin))
        if state is True:
            visible.append(row[:4])
    features.add(('result multiplicity', len(visible) != len(set(visible))))
    features.add(('input empty', not rows))
    expected = evaluate(q, f)
    detects = frozenset(c for c in CONTROLS if evaluate(q, f, c) != expected)
    signature = None
    if db is not None:
        plan = db.execute('EXPLAIN (FORMAT JSON, COSTS OFF) ' + render(q, f)).fetchone()[0]
        signature = plan_shape(plan[0]['Plan'])
    return Candidate(frozenset(features), (q.shape, q.predicate, q.view), detects, signature)


def order(pool, strategy, limit):
    if strategy == 'uniform':
        return pool[:limit]
    used = set()
    remaining = list(pool)
    selected = []
    for _ in range(limit):
        def features(i):
            if strategy == 'origins':
                return i.features
            return {i.plan} if strategy == 'plan' else {i.syntax}
        index = max(range(len(remaining)), key=lambda j: len(features(remaining[j]) - used))
        choice = remaining.pop(index)
        used.update(features(choice))
        selected.append(choice)
    return selected


def experiment(seeds=30, pool_size=100, db=None):
    # Freeze the evaluation scope. The selector has no access to control labels.
    methods = ['uniform', 'syntax', 'origins']
    if db is not None:
        methods.append('plan')
    cases = [candidate(q, f, db) for q in catalog() if q.predicate in ('coalesce','either')
             for f in fixtures()]
    budgets = (1,4,8,16)
    if not max(budgets) <= pool_size <= len(cases):
        raise ValueError('pool size must be between 16 and the size of the evaluation set')
    if seeds < 1:
        raise ValueError('seed count must be positive')
    trials = []
    for seed in range(seeds):
        pool = random.Random(seed).sample(cases, pool_size)
        for strategy in methods:
            path = order(pool, strategy, max(budgets))
            for budget in budgets:
                hits = set().union(*(c.detects for c in path[:budget]))
                trials.append(dict(seed=seed,method=strategy,budget=budget,
                                   distinguished=len(hits),controls=sorted(hits)))
    summary = []
    for strategy in methods:
        for budget in budgets:
            scores = [r['distinguished'] for r in trials if r['method']==strategy and r['budget']==budget]
            summary.append(dict(method=strategy,budget=budget,median=median(scores),
                                counts=dict(sorted(Counter(scores).items()))))
    return dict(scope='coalesce and either predicates; synthetic controls only',
                population=len(cases),candidates_per_seed=pool_size,seeds=seeds,
                budget_unit='selected cases; ranking/precomputation time excluded',
                summary=summary,trials=trials)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native-plans', action='store_true', help='Include a PostgreSQL plan-shape baseline')
    parser.add_argument('--seeds',type=int,default=30)
    parser.add_argument('--pool-size',type=int,default=100)
    parser.add_argument('--output',type=Path)
    args = parser.parse_args()
    if args.native_plans:
        with connect('postgres') as (db, version):
            report = experiment(args.seeds, args.pool_size, db)
            report['plan_backend'] = 'PostgreSQL ' + version
    else:
        report = experiment(args.seeds, args.pool_size)
    result = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(result+'\n',encoding='utf-8')
    else:
        print(result)
