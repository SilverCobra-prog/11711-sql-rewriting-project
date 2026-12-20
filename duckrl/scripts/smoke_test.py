# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==1.4.3"]
# ///
"""Profile and score example rewrites on synthetic DuckDB data."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duckrl import db, env


CUSTOMER_QUERY = """
    SELECT c_name, (SELECT count(*) FROM orders o WHERE o.o_custkey = c.c_custkey) AS n
    FROM customer c
    WHERE c_acctbal > 9000 OR c_custkey IN (
        SELECT o_custkey FROM orders WHERE o_totalprice > 499000
    )
"""
INNER_JOIN = """
    SELECT c_name, count(*) AS n
    FROM customer c JOIN orders o ON o.o_custkey = c.c_custkey
    WHERE c_acctbal > 9000 OR c_custkey IN (
        SELECT o_custkey FROM orders WHERE o_totalprice > 499000
    )
    GROUP BY c_custkey, c_name
"""
LEFT_JOIN = """
    WITH cnt AS (SELECT o_custkey, count(*) n FROM orders GROUP BY o_custkey)
    SELECT c_name, coalesce(cnt.n, 0) AS n
    FROM customer c LEFT JOIN cnt ON cnt.o_custkey = c.c_custkey
    WHERE c_acctbal > 9000 OR c_custkey IN (
        SELECT o_custkey FROM orders WHERE o_totalprice > 499000
    )
"""
UNION_QUERY = """
    WITH k AS (
        SELECT c_custkey FROM customer WHERE c_acctbal > 9000
        UNION
        SELECT o_custkey FROM orders WHERE o_totalprice > 499000
    )
    SELECT c_name, (SELECT count(*) FROM orders o WHERE o.o_custkey = c.c_custkey) AS n
    FROM customer c SEMI JOIN k USING (c_custkey)
"""
ORDER_QUERY = """
    SELECT o_orderkey FROM orders o
    WHERE (SELECT count(*) FROM lineitem l WHERE l.l_orderkey = o.o_orderkey) > 0
      AND o_custkey NOT IN (SELECT c_custkey FROM customer WHERE c_acctbal < 0)
"""
EXISTS_QUERY = """
    SELECT o_orderkey FROM orders o
    WHERE EXISTS (SELECT 1 FROM lineitem l WHERE l.l_orderkey = o.o_orderkey)
      AND o_custkey NOT IN (SELECT c_custkey FROM customer WHERE c_acctbal < 0)
"""
NOT_EXISTS_QUERY = """
    SELECT o_orderkey FROM orders o
    WHERE EXISTS (SELECT 1 FROM lineitem l WHERE l.l_orderkey = o.o_orderkey)
      AND NOT EXISTS (
          SELECT 1 FROM customer c WHERE c.c_custkey = o.o_custkey AND c_acctbal < 0
      )
"""


def show_rewards(task_id, original, rewrites):
    print(f"\n{task_id} rewrites")
    for name, sql in rewrites.items():
        start = perf_counter()
        reward, reason = env.score(task_id, original, sql)
        print(f"{reward:+.3f}  {name:46s} {reason}  ({perf_counter() - start:.1f}s)")


def run_demo(directory):
    paths = db.build_all(directory)
    env.configure(dev_db=paths["dev"], timing_db=paths["timing"], verify_dbs=paths["verify"])

    episode = env.RewriteEnv()
    print(episode.reset(sql=CUSTOMER_QUERY, task_id="Customer"))
    print("Inner join on the dev database:", episode.check_results(INNER_JOIN))
    print("Left join profile:", episode.profile_query(LEFT_JOIN).splitlines()[0])

    show_rewards("Customer", CUSTOMER_QUERY, {
        "unchanged": CUSTOMER_QUERY,
        "whitespace change": CUSTOMER_QUERY.replace("FROM customer", "FROM   customer"),
        "output alias change": CUSTOMER_QUERY.replace("SELECT c_name,", "SELECT c_name AS customer_name,"),
        "inner join (drops customers without orders)": INNER_JOIN,
        "left join with pre-aggregated counts": LEFT_JOIN,
        "split OR into UNION": UNION_QUERY,
        "non-SELECT statement": "DROP TABLE orders",
        "syntax error": "SELEC c_name FROM customer",
    })
    show_rewards("Order", ORDER_QUERY, {
        "EXISTS with NOT IN": EXISTS_QUERY,
        "EXISTS with NOT EXISTS (unsafe with NULLs)": NOT_EXISTS_QUERY,
    })

    # The same SQL should get the same reward at every completion length.
    good = [{"role": "assistant", "content": f"<sql>{EXISTS_QUERY}</sql>"}]
    bad = [{"role": "assistant", "content": "<sql>SELEC 1</sql>"}]
    rewards = env.reward_single(
        [good, good, good, bad], [ORDER_QUERY] * 4, ["Order"] * 4,
        completion_ids=[[], [0] * 500, [0] * 1000, [0] * 1000],
    )
    print("Rewards for 0, 500, 1000 tokens and invalid SQL:", [round(r, 3) for r in rewards])
    parsed = env.reward_single(
        [[{"role": "assistant", "content": f"Answer: <sql>{CUSTOMER_QUERY}</sql>"}]],
        [CUSTOMER_QUERY], ["Customer"],
    )
    print("Single-turn reward for unchanged SQL:", parsed[0])


if __name__ == "__main__":
    with TemporaryDirectory(prefix="duckrl-") as directory:
        run_demo(directory)
