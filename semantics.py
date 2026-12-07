"""Small executable specification for two nested SQL left joins on nullable integers."""
from collections import Counter
from dataclasses import dataclass
from itertools import product
from typing import NamedTuple


class Entry(NamedTuple):
    key: int | None
    value: int | None


@dataclass(frozen=True)
class Fixture:
    name: str
    a: tuple
    b: tuple
    c: tuple


# Hand-picked relation bags, deliberately including identical rows.
BAGS = {
    'empty': (),
    'one': (Entry(1, 9),),
    'stored': (Entry(1, None),),
    'other': (Entry(2, 3),),
    'nullkey': (Entry(None, 9),),
    'dup': (Entry(1, 9), Entry(1, 9)),
    'mixed': (Entry(1, None), Entry(2, 3), Entry(None, 9)),
}
LEFT = {'empty': (), 'one': (1,), 'unmatched': (3,), 'dup': (1, 1),
        'mixed': (1, 2, None)}
SHAPES = ('chain', 'nested')
PREDICATES = {
    'all': '1 = 1', 'b_null': 'x.bv IS NULL', 'b_nine': 'x.bv = 9',
    'tag_exists': 'x.tag IS NOT NULL', 'c_null': 'x.cv IS NULL',
    'coalesce': 'COALESCE(x.bv, 9) = 9', 'c_nine': 'x.cv = 9',
    'either': '(x.bv = 9 OR x.cv IS NULL)',
}
VIEWS = ('bag', 'distinct', 'counts')
CONTROLS = ('drop_unmatched', 'null_keys_match', 'tag_leaks', 'collapse_bag')


@dataclass(frozen=True)
class Query:
    shape: str
    predicate: str
    view: str

    @property
    def name(self):
        return '.'.join((self.shape, self.predicate, self.view))


def catalog():
    return [Query(*args) for args in product(SHAPES, PREDICATES, VIEWS)]


def fixtures():
    for (an, a), (bn, b), (cn, c) in product(LEFT.items(), BAGS.items(), BAGS.items()):
        yield Fixture('.'.join((an, bn, cn)), a, b, c)


class Joined(NamedTuple):
    ak: int | None
    bv: int | None
    tag: int | None
    cv: int | None
    b_origin: str
    c_origin: str


def truth(predicate, row):
    """Return SQL TRUE, FALSE or UNKNOWN (None). WHERE keeps only TRUE."""
    def nine(x):
        return None if x is None else x == 9
    if predicate == 'either':
        return True if row.cv is None else nine(row.bv)
    return {
        'all': True, 'b_null': row.bv is None, 'b_nine': nine(row.bv),
        'tag_exists': row.tag is not None, 'c_null': row.cv is None,
        'coalesce': row.bv is None or row.bv == 9, 'c_nine': nine(row.cv),
    }[predicate]


def joined_rows(query, db, control=None):
    def matches(left, right):
        if control == 'null_keys_match':
            return left == right
        return left is not None and right is not None and left == right

    def c_matches(b):
        if b is None:
            key = None
        else:
            key = b.key
        return [c for c in db.c if matches(key, c.key)]

    def emit(ak, b, c, c_join):
        bv = None if b is None else b.value
        cv = None if c is None else c.value
        tag = 42 if b is not None or control == 'tag_leaks' else None
        bo = 'pad:AB' if b is None else ('stored:B' if bv is None else 'value:B')
        co = 'pad:' + c_join if c is None else ('stored:C' if cv is None else 'value:C')
        return Joined(ak, bv, tag, cv, bo, co)

    for ak in db.a:
        bs = [b for b in db.b if matches(ak, b.key)]
        if not bs and control == 'drop_unmatched':
            continue
        if query.shape == 'nested' and not bs:
            # A LEFT JOIN (B LEFT JOIN C) pads the entire right subtree at AB.
            yield emit(ak, None, None, 'AB')
        else:
            for b in bs or [None]:
                for c in c_matches(b) or [None]:
                    yield emit(ak, b, c, 'BC')


def evaluate(query, fixture, control=None):
    rows = [r[:4] for r in joined_rows(query, fixture, control)
            if truth(query.predicate, r) is True]
    if query.view == 'counts':
        rows = [(len(rows), sum(r[1] is not None for r in rows),
                 sum(r[2] is not None for r in rows), sum(r[3] is not None for r in rows))]
    if query.view == 'distinct' or control == 'collapse_bag':
        rows = set(rows)
    return Counter(rows)


def may_reduce_ab(query):
    """In this fragment BC equality is null-rejecting. An unmatched A feeds
    all-NULL B/C values into WHERE in either association of the join."""
    padded = Joined(0, None, None, None, 'pad:AB', 'pad:AB')
    return truth(query.predicate, padded) is not True


def trace(query, db):
    records = []
    for r in joined_rows(query, db):
        records.append(dict(values=r[:4], b_origin=r.b_origin, c_origin=r.c_origin,
                            predicate_truth=truth(query.predicate, r)))
    return {'case': query.name, 'fixture': db.name,
            'model_can_replace_AB_with_inner': may_reduce_ab(query),
            'output_columns': ['ak','bv','tag','cv'], 'before_where': records}


def _relation(name, columns, rows):
    def literal(value):
        return 'CAST(NULL AS INTEGER)' if value is None else str(int(value))
    if rows:
        body = 'VALUES ' + ', '.join('(' + ', '.join(map(literal, row)) + ')' for row in rows)
    else:
        body = 'SELECT ' + ', '.join('CAST(NULL AS INTEGER)' for _ in columns) + ' WHERE 1=0'
    return name + '(' + ','.join(columns) + ') AS (' + body + ')'


def render(query, db, reduce_ab=False):
    sources = [_relation('a', ['k'], [(k,) for k in db.a]),
               _relation('b', ['k','v'], db.b), _relation('c', ['k','v'], db.c)]
    ab = 'INNER JOIN' if reduce_ab else 'LEFT JOIN'
    b = '(SELECT k, v, 42 AS tag FROM b) AS d'
    if query.shape == 'chain':
        source = f'(a {ab} {b} ON a.k = d.k) LEFT JOIN c ON d.k = c.k'
    else:
        source = f'a {ab} ({b} LEFT JOIN c ON d.k = c.k) ON a.k = d.k'
    inner = f'SELECT a.k AS ak, d.v AS bv, d.tag AS tag, c.v AS cv FROM {source}'
    output = {
        'bag':'ak, bv, tag, cv', 'distinct':'DISTINCT ak, bv, tag, cv',
        'counts':'COUNT(*), COUNT(bv), COUNT(tag), COUNT(cv)',
    }[query.view]
    return 'WITH ' + ',\n'.join(sources) + f'\nSELECT {output} FROM ({inner}) AS x\nWHERE ' + PREDICATES[query.predicate]
