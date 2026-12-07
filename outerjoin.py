"""Run a finite SQL conformance benchmark or inspect a single semantic witness."""
import argparse
from collections import Counter
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3

from semantics import CONTROLS, catalog, evaluate, fixtures, may_reduce_ab, render, trace


@contextmanager
def connect(backend):
    if backend == 'sqlite':
        with closing(sqlite3.connect(':memory:')) as db:
            yield db, sqlite3.sqlite_version
    else:
        import psycopg
        with psycopg.connect(os.environ.get('OUTERJOIN_DSN', ''), autocommit=True) as db:
            db.execute('SET default_transaction_read_only = on')
            yield db, db.execute('SHOW server_version').fetchone()[0]


def serial_bag(bag):
    return [{'row': list(row), 'copies': n}
            for row, n in sorted(bag.items(), key=lambda item: repr(item[0]))]


def execute(db, sql):
    with closing(db.execute(sql)) as cursor:
        return Counter(tuple(row) for row in cursor.fetchall())


def snapshot_postgres(db, sql):
    """Keep native stage samples. Range-table numbers are local to each stage."""
    stages = {}
    def notice(diag):
        tag = (diag.message_primary or '').strip(': ').lower()
        if tag not in ('rewritten parse tree', 'plan'):
            return
        detail = diag.message_detail or ''
        variables = []
        for node in re.findall(r'\{VAR\s+([^{}]*)\}', detail):
            def field(name):
                m = re.search(r':' + name + r'\s+(\([^)]*\)|-?\d+)', node)
                return m.group(1) if m else None
            variables.append({'varno':field('varno'), 'attno':field('varattno'),
                              'varnullingrels':field('varnullingrels')})
        if variables:
            stages.setdefault(tag, []).extend(variables)
    plan = db.execute('EXPLAIN (VERBOSE, COSTS OFF, FORMAT JSON) ' + sql).fetchone()[0][0]['Plan']
    db.add_notice_handler(notice)
    try:
        with db.transaction():
            db.execute('SET LOCAL client_min_messages = log')
            db.execute('SET LOCAL debug_print_rewritten = on')
            db.execute('SET LOCAL debug_print_plan = on')
            db.execute(sql, prepare=False).fetchall()
    finally:
        db.remove_notice_handler(notice)
    return {'explain':plan, 'native_stage_variables':stages,
            'stage_scope':'Each range-table identifier belongs to its own tree. Internal pass-to-pass identity is unavailable.'}


def bench(db, backend, version):
    controls = Counter({c:0 for c in CONTROLS})
    examples = {}
    qr = catalog()
    inputs = list(fixtures())
    failures = []
    totals = Counter()
    per_shape = {}
    for q in qr:
        hits = Counter()
        for f in inputs:
            expected = evaluate(q, f)
            actual = execute(db, render(q, f))
            totals['base_checks'] += 1
            if actual != expected:
                failures.append(dict(kind='engine_model', case=q.name, fixture=f.name,
                                     expected=serial_bag(expected), actual=serial_bag(actual)))
            if may_reduce_ab(q):
                totals['guarded_checks'] += 1
                reduced = execute(db, render(q, f, True))
                if reduced != actual:
                    failures.append(dict(kind='guarded_rewrite',case=q.name,fixture=f.name,
                                         expected=serial_bag(actual),actual=serial_bag(reduced)))
            for control in CONTROLS:
                if expected != evaluate(q, f, control):
                    controls[control] += 1
                    hits[control] += 1
                    if control not in examples:
                        examples[control] = dict(case=q.name, fixture=f.name)
        per_shape[q.name] = dict(hits)
    return dict(backend=backend, version=version, templates=len(qr), fixtures=len(inputs),
                **totals, discrepancies=len(failures), first_discrepancies=failures[:10],
                control_distinctions=dict(controls), first_control_witness=examples,
                per_template_control_distinctions=per_shape)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('bench','trace','sql','list'))
    parser.add_argument('--backend', choices=('sqlite','postgres'), default='sqlite')
    parser.add_argument('--case', choices=[q.name for q in catalog()], default='nested.all.bag')
    parser.add_argument('--fixture', choices=[f.name for f in fixtures()], default='mixed.stored.empty')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    q = next(q for q in catalog() if q.name == args.case)
    f = next(f for f in fixtures() if f.name == args.fixture)
    code = 0
    if args.action == 'sql':
        output = render(q, f) + ';'
    elif args.action == 'list':
        output = json.dumps({'queries':[x.name for x in catalog()],
                             'fixtures':[x.name for x in fixtures()]}, indent=2)
    else:
        with connect(args.backend) as (db, version):
            if args.action == 'bench':
                result = bench(db, args.backend, version)
                code = int(result['discrepancies'] != 0)
            else:
                expected, actual = evaluate(q, f), execute(db, render(q, f))
                result = trace(q, f)
                result.update(backend=args.backend, version=version, sql=render(q, f),
                              expected=serial_bag(expected), actual=serial_bag(actual))
                if args.backend == 'postgres':
                    result.update(snapshot_postgres(db, render(q, f)))
                code = int(actual != expected)
        output = json.dumps(result, indent=2) 
    if args.output:
        args.output.write_text(output + '\n', encoding='utf-8')
    else:
        print(output)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
