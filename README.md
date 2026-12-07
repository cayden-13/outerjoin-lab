# OuterJoin Lab

A runnable research prototype for SQL outer-join correctness. Given a query template and three small relation bags, it computes the expected answer, traces the origin of nullable values and runs the generated SQL on SQLite or PostgreSQL. The question behind the project is whether the source of a NULL helps decide which optimizer regression tests to run first.

## Run the demo

From the repository root, with Python 3.10 or newer:

```sh
python3 -m unittest -v
python3 outerjoin.py trace --case nested.all.bag --fixture mixed.stored.empty
python3 outerjoin.py sql --case nested.all.bag --fixture mixed.stored.empty
python3 outerjoin.py bench --output my-sqlite.json
python3 selection.py --output my-selection.json
```

In the demo, the left keys are 1, 2 and NULL. The middle table has one row with key 1 and a stored NULL payload. The final table is empty. The key 1 matches, so its projected right-side marker stays 42. The other two rows receive a padded NULL marker. The same payload value appears in all three output rows, with two different origins. The trace shows those origins alongside the concrete answer.

## Run the PostgreSQL experiment

Use a local PostgreSQL test instance and a role that can connect to the specified database. The runner uses read-only SQL and embeds its input relations in each query. The shipped diagnostic was recorded on PostgreSQL 16.2, which exposes the native debug fields used here. Other releases can change those fields. The benchmark uses a normal PostgreSQL connection.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install 'psycopg[binary]>=3.1,<4'
export OUTERJOIN_DSN='host=localhost port=5432 dbname=postgres'
python outerjoin.py bench --backend postgres --output my-postgres.json
python outerjoin.py trace --backend postgres --output my-trace.json
python selection.py --native-plans --output my-selection-with-plans.json
```

Choose connection settings appropriate for your local installation. Libpq can read a local password file. Native tracing enables session-local diagnostic messages for one read-only statement. A deployment that restricts these settings can still run the benchmark. The demo does not require a GPU, external data, or an LLM.

## What is implemented

| File | Purpose |
|---|---|
| `semantics.py` | Independent bag semantics, SQL three-valued filter evaluation, source tags, left-to-inner guard, SQL renderer and finite input catalogue. |
| `outerjoin.py` | CLI, engine adapters, result comparison, EXPLAIN JSON and native rewrite/plan snapshots. A discrepancy yields exit code 1. |
| `selection.py` | Paired-seed comparison of uniform sampling, syntax coverage, semantic-origin coverage, and optionally physical-plan shape coverage. |
| `test_outerjoin.py` | Nine unit tests with hand-calculated answers, including stored NULL, empty aggregation and duplicate multiplicity. |
| `postgres-results.json`, `sqlite-results.json` | Versioned full-suite summaries with per-template counts and first distinguishing examples. |
| `native-trace.json` | One complete example with SQL, expected and observed bags, model origin tags, physical plan and native diagnostic samples. |
| `selection-results.json` | Full 30-seed paired pilot, per-trial outcomes and distributions for all four policies. |

## Design and evidence

Two join associations, eight predicates and three result views give 48 templates. Five left relation bags and seven choices for each right relation give 245 inputs. The views preserve duplicates, remove duplicates, or expose them through counts. For the supported fragment, AB can be reduced to an inner join when evaluating the final filter on the padded right side cannot yield TRUE. The BC equality is null-rejecting and every supported filter reads only B/C. Extending either assumption requires revisiting the guard.

On PostgreSQL 16.2 and SQLite 3.53.1, each engine agreed with the model for all 11,760 template/input combinations. A further 4,410 eligible left-to-inner rewrites preserved each engine's answer. The control experiment deliberately changes four behaviors in the Python model: drop unmatched rows, match NULL keys, leak the projected tag through padding, or collapse duplicate output. The finite suite distinguished all four. These are synthetic controls.

| Selected cases per seed | Uniform | Syntax | Plan shape | NULL origins |
|---:|---:|---:|---:|---:|
| 1 | 2 | 2 | 2 | 3 |
| 4 | 2.5 | 2 | 3 | 3 |
| 8 | 3 | 3 | 3 | 4 |
| 16 | 4 | 4 | 4 | 4 |

Cells report the median number of four synthetic controls distinguished across seeds 0–29. Every seed draws the same pool of 100 cases for all four methods from 2,940 cases with the COALESCE or disjunction predicate. Budget counts selected executions; it excludes obtaining plans, evaluating candidate features and ranking. Plan shape uses the ordered tree of operator and join types. The origin policy greedily covers model features. At 16 selections, both the origin and plan policies distinguish all four controls for 27 of 30 seeds.

The trace records native `varnullingrels` samples from two PostgreSQL stages. Relation identifiers live in each stage's own range table. Changed or empty annotations alone do not establish an invalid optimization. Intermediate pass attribution, equal-wall-clock evaluation, an independent regression set and an external review of the reference model are open work.

## References

- [PostgreSQL table expressions](https://www.postgresql.org/docs/16/queries-table-expressions.html)
- [PostgreSQL optimizer notes](https://github.com/postgres/postgres/blob/REL_16_STABLE/src/backend/optimizer/README)
- [Ba and Rigger, Differential Query Plan testing](https://doi.org/10.1145/3654991)
- [Liu et al., Semantic Conformance Testing](https://doi.org/10.14778/3712221.3712247)
