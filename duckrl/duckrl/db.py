"""Build the DuckDB databases used by the environment.

Three roles, deliberately separated:
  * dev      - the database the MODEL sees through its tools (profile, check).
  * verify/* - held-out databases used ONLY by the reward to judge equivalence.
               Different seeds, sizes and injected edge cases (NULLs, duplicate
               rows, empty tables), so passing the dev check is not enough.
  * timing   - a larger database used ONLY by the reward to measure speedup.

Swap `synthetic_schema` for TPC-H / TPC-DS / DSB in real training: on a machine
with internet, `INSTALL tpch; LOAD tpch; CALL dbgen(sf=...)` and then call
`perturb()` on copies to make verify variants.
"""
from __future__ import annotations

import os
import duckdb


def synthetic_schema(con: duckdb.DuckDBPyConnection, scale: int, seed: int) -> None:
    """Small TPC-H-like schema with random data. `scale` = number of customers."""
    con.execute(f"SELECT setseed({(seed % 1000) / 1000})")
    n_c, n_o, n_l = scale, scale * 10, scale * 40
    con.execute(f"""
        CREATE TABLE customer AS
        SELECT i AS c_custkey, 'Customer#' || i AS c_name,
               (random() * 25)::INT AS c_nationkey,
               round(random() * 11000 - 1000, 2) AS c_acctbal,
               ['AUTOMOBILE','BUILDING','FURNITURE','HOUSEHOLD','MACHINERY'][1 + (random()*4.99)::INT] AS c_mktsegment
        FROM range({n_c}) t(i)""")
    con.execute(f"""
        CREATE TABLE orders AS
        SELECT i AS o_orderkey, (random() * {n_c * 1.05})::BIGINT AS o_custkey,
               round(random() * 500000, 2) AS o_totalprice,
               DATE '1992-01-01' + (random() * 2400)::INT AS o_orderdate,
               ['F','O','P'][1 + (random()*2.99)::INT] AS o_orderstatus
        FROM range({n_o}) t(i)""")
    con.execute(f"""
        CREATE TABLE lineitem AS
        SELECT (random() * {n_o})::BIGINT AS l_orderkey, i AS l_linenumber,
               (1 + random() * 49)::INT AS l_quantity,
               round(random() * 100000, 2) AS l_extendedprice,
               round(random() * 0.1, 2) AS l_discount,
               ['A','N','R'][1 + (random()*2.99)::INT] AS l_returnflag
        FROM range({n_l}) t(i)""")
    con.execute("""
        CREATE TABLE nation AS
        SELECT i AS n_nationkey, 'NATION_' || i AS n_name FROM range(25) t(i)""")


def perturb(con: duckdb.DuckDBPyConnection, kind: str) -> None:
    """Edge cases that catch classic unsafe rewrites (NOT IN vs NOT EXISTS,
    DISTINCT vs GROUP BY, outer vs inner join, ...).

    Declared constraints are respected: a NOT NULL column never gets NULLs and a
    table with a PRIMARY KEY or UNIQUE constraint never gets duplicate rows, since
    no valid instance of the schema contains them and a rewrite may rely on them."""
    tables = [r[0] for r in con.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema='main' AND table_type='BASE TABLE'").fetchall()]
    if kind == "nulls":
        for t in tables:
            cols = con.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='main' AND table_name=? AND ordinal_position > 1 "
                "AND is_nullable='YES'", [t]).fetchall()
            for (c,) in cols:  # keep the first (key) column intact
                con.execute(f'UPDATE "{t}" SET "{c}" = NULL WHERE random() < 0.05')
    elif kind == "dups":
        keyed = {r[0] for r in con.execute(
            "SELECT DISTINCT table_name FROM duckdb_constraints() WHERE schema_name='main' "
            "AND constraint_type IN ('PRIMARY KEY', 'UNIQUE')").fetchall()}
        for t in tables:
            if t not in keyed:
                con.execute(f'INSERT INTO "{t}" SELECT * FROM "{t}" USING SAMPLE 5 PERCENT (bernoulli)')
    elif kind == "sparse":
        # Thin every table independently so many parents have no children:
        # exposes inner-vs-outer join and COUNT-vs-0 mistakes.
        for t in tables:
            con.execute(f'DELETE FROM "{t}" WHERE random() < 0.9')


def build_all(out_dir: str, schema=synthetic_schema,
              dev_scale=2_000, timing_scale=60_000) -> dict[str, str | list[str]]:
    os.makedirs(out_dir, exist_ok=True)
    specs = {
        "dev": (dev_scale, 1, None),
        "timing": (timing_scale, 2, None),
        "verify_a": (dev_scale // 2, 11, None),
        "verify_nulls": (dev_scale // 2, 12, "nulls"),
        "verify_dups": (dev_scale // 2, 13, "dups"),
        "verify_sparse": (dev_scale, 14, "sparse"),
    }
    paths = {}
    for name, (scale, seed, kind) in specs.items():
        p = os.path.join(out_dir, f"{name}.duckdb")
        if not os.path.exists(p):
            con = duckdb.connect(p)
            schema(con, scale, seed)
            if kind:
                perturb(con, kind)
            con.close()
        paths[name] = p
    return {"dev": paths["dev"], "timing": paths["timing"],
            "verify": [v for k, v in paths.items() if k.startswith("verify")]}


TPC_GENERATORS = {"tpch": "dbgen", "tpcds": "dsdgen"}
# name -> (scale factor, perturbation seed, perturbation). dev uses the same SF 0.01
# data as the benchmark's local tpch/tpcds databases; timing is 10x larger so that
# original queries take long enough for latency differences to rise above noise.
TPC_SPECS = {
    "dev": (0.01, None, None),
    "timing": (0.1, None, None),
    "verify_a": (0.02, None, None),     # dsdgen crashes below SF 0.01
    "verify_nulls": (0.01, 12, "nulls"),
    "verify_dups": (0.01, 13, "dups"),
    "verify_sparse": (0.01, 14, "sparse"),
}


def build_tpc(out_dir: str, kind: str, specs=TPC_SPECS) -> dict[str, str | list[str]]:
    """dev / timing / verify_* databases for the real TPC-H or TPC-DS schema, generated
    with DuckDB's tpch/tpcds extension. Verify variants use another scale factor, or
    SF 0.01 data perturbed with NULLs, duplicate rows or sparse tables."""
    generator = TPC_GENERATORS[kind]
    os.makedirs(out_dir, exist_ok=True)
    paths = {}
    for name, (sf, seed, perturbation) in specs.items():
        p = os.path.join(out_dir, f"{kind}-{name}.duckdb")
        if not os.path.exists(p):
            part = p + ".part"
            if os.path.exists(part):
                os.remove(part)
            con = duckdb.connect(part)
            con.execute(f"INSTALL {kind}; LOAD {kind}; CALL {generator}(sf={sf})")
            if perturbation:
                con.execute(f"SELECT setseed({seed / 1000})")
                perturb(con, perturbation)
            con.execute("CHECKPOINT")
            con.close()
            os.replace(part, p)
        paths[name] = p
    return {"dev": paths["dev"], "timing": paths["timing"],
            "verify": [v for k, v in paths.items() if k.startswith("verify")]}


def schema_ddl(path: str) -> str:
    """Compact schema text for the prompt."""
    con = duckdb.connect(path, read_only=True)
    rows = con.execute("""
        SELECT table_name, string_agg(column_name || ' ' || data_type, ', ' ORDER BY ordinal_position)
        FROM information_schema.columns WHERE table_schema='main' GROUP BY 1 ORDER BY 1""").fetchall()
    con.close()
    return "\n".join(f"{t}({cols})" for t, cols in rows)
