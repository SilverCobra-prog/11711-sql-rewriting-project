"""CPU smoke test: build DBs, play scripted episodes, print rewards."""
import sys, time
sys.path.insert(0, sys.argv[1])
from duckrl import db, env

paths = db.build_all("/tmp/duckrl_dbs")
env.configure(dev_db=paths["dev"], timing_db=paths["timing"], verify_dbs=paths["verify"])

ORIG = ("SELECT c_name, (SELECT count(*) FROM orders o WHERE o.o_custkey = c.c_custkey) AS n "
        "FROM customer c WHERE c_acctbal > 9000 OR c_custkey IN "
        "(SELECT o_custkey FROM orders WHERE o_totalprice > 499000)")
CANDIDATES = {
    "unchanged": ORIG,
    "trivial (alias/whitespace)": ORIG.replace(" c ", "   c   "),
    "output alias rename (same plan)": ORIG.replace("SELECT c_name,", "SELECT c_name AS customer_name,", 1),
    "join+groupby (wrong: drops 0-order customers)":
        "SELECT c_name, count(*) AS n FROM customer c JOIN orders o ON o.o_custkey=c.c_custkey "
        "WHERE c_acctbal > 9000 OR c_custkey IN (SELECT o_custkey FROM orders WHERE o_totalprice > 499000) GROUP BY c_custkey, c_name",
    "left join + pre-aggregate (correct)":
        "WITH cnt AS (SELECT o_custkey, count(*) n FROM orders GROUP BY o_custkey) "
        "SELECT c_name, coalesce(cnt.n, 0) AS n FROM customer c LEFT JOIN cnt ON cnt.o_custkey=c.c_custkey "
        "WHERE c_acctbal > 9000 OR c_custkey IN (SELECT o_custkey FROM orders WHERE o_totalprice > 499000)",
    "OR split into UNION (correct)":
        "WITH k AS (SELECT c_custkey FROM customer WHERE c_acctbal > 9000 UNION "
        "SELECT o_custkey FROM orders WHERE o_totalprice > 499000) "
        "SELECT c_name, (SELECT count(*) FROM orders o WHERE o.o_custkey=c.c_custkey) AS n FROM customer c SEMI JOIN k USING (c_custkey)",
    "not a select": "DROP TABLE orders",
    "syntax error": "SELEC c_name FROM customer",
}
e = env.RewriteEnv()
print(e.reset(sql=ORIG, task_id="t1"))
print("\n--- tools ---")
print(e.check_results(CANDIDATES["join+groupby (wrong: drops 0-order customers)"]))
print(e.profile_query(CANDIDATES["left join + pre-aggregate (correct)"]).split("\n")[0])
print("\n--- rewards ---")
for name, sql in CANDIDATES.items():
    t = time.time(); r, why = env.score("t1", ORIG, sql)
    print(f"{r:+.3f}  {name:50s} {why}  ({time.time()-t:.1f}s)")
ORIG2 = ("SELECT o_orderkey FROM orders o WHERE (SELECT count(*) FROM lineitem l "
         "WHERE l.l_orderkey = o.o_orderkey) > 0 AND o_custkey NOT IN (SELECT c_custkey FROM customer WHERE c_acctbal < 0)")
C2 = {
    "EXISTS + NOT IN kept (correct, faster)":
        "SELECT o_orderkey FROM orders o WHERE EXISTS (SELECT 1 FROM lineitem l WHERE l.l_orderkey=o.o_orderkey) "
        "AND o_custkey NOT IN (SELECT c_custkey FROM customer WHERE c_acctbal < 0)",
    "EXISTS + NOT EXISTS (wrong under NULLs)":
        "SELECT o_orderkey FROM orders o WHERE EXISTS (SELECT 1 FROM lineitem l WHERE l.l_orderkey=o.o_orderkey) "
        "AND NOT EXISTS (SELECT 1 FROM customer c WHERE c.c_custkey=o.o_custkey AND c_acctbal < 0)",
}
print()
for name, sql in C2.items():
    t = time.time(); r, why = env.score("t2", ORIG2, sql)
    print(f"{r:+.3f}  {name:50s} {why}  ({time.time()-t:.1f}s)")
print("\nsingle-turn parse:", env.reward_single(
    [[{"role": "assistant", "content": "<think>try</think>Answer: <sql>" + ORIG + "</sql>"}]], [ORIG], ["t1"]))
env.configure(max_completion_tokens=1000)
good = C2["EXISTS + NOT IN kept (correct, faster)"]
msg = [{"role": "assistant", "content": "<sql>" + good + "</sql>"}]
bad = [{"role": "assistant", "content": "<sql>SELEC 1</sql>"}]
print("length penalty (score, 0 tok, 500 tok, 1000 tok, invalid @1000):",
      round(env.score("t2", ORIG2, good)[0], 3),
      [round(x, 3) for x in env.reward_single([msg, msg, msg, bad], [ORIG2] * 4, ["t2"] * 4,
                                             completion_ids=[[], [0] * 500, [0] * 1000, [0] * 1000])])
