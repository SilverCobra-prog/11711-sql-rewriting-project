# SQL rewriting for DuckDB

We train language models to speed up SQL queries while preserving their results.
We use DuckDB query plans, result checks, and execution times as feedback and
compare the learned rewrites with [rule-based optimizations](benchmarks/rule_baselines/v8/).

## Run locally

From the repository root, use [uv](https://docs.astral.sh/uv/) to try a few
rewrites on synthetic data. This runs on CPU and needs no model or API key.

```sh
uv run duckrl/scripts/smoke_test.py
```

The demo prints a query plan and scores each rewrite for correctness and speed.

To benchmark TPC-H queries, install the DuckDB 1.4.3 CLI and run

```sh
python3 scripts/prepare_benchmark_data.py --generate
uv run scripts/benchmark_duckdb.py run --dataset tpch
```

Timings go to `benchmarks/results/`. See the [benchmark guide](benchmarks/BENCHMARKING.md)
for other datasets and the [training guide](duckrl/README.md) for model setup.
