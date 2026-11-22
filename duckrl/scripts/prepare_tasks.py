"""Filter raw queries into a training task file.
Keeps a query only if it is one deterministic SELECT that runs on every DB and is
slow enough on the timing DB for speedups to be measurable above noise.

  python prepare_tasks.py raw.jsonl tasks.jsonl --db-dir ./dbs --min-ms 50
"""
import argparse, json, os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from duckrl import db, env

NONDET = re.compile(r"\b(random|uuid|gen_random_uuid|now|current_timestamp|current_date|setseed)\s*\(|USING\s+SAMPLE|TABLESAMPLE", re.I)

ap = argparse.ArgumentParser()
ap.add_argument("raw"); ap.add_argument("out")
ap.add_argument("--db-dir", default="./dbs"); ap.add_argument("--min-ms", type=float, default=50)
a = ap.parse_args()
paths = db.build_all(a.db_dir)
env.configure(dev_db=paths["dev"], timing_db=paths["timing"], verify_dbs=paths["verify"])

kept = 0
with open(a.raw) as f, open(a.out, "w") as out:
    for line in f:
        t = json.loads(line); sql = t["sql"].strip().rstrip(";")
        cur = env._db(paths["dev"]).cursor()
        try:
            ast = env.parse_select(cur, sql)
        except Exception as e:
            print("skip (not one SELECT):", t["task_id"], e); continue
        mods = [m["type"] for m in ast["statements"][0]["node"]["modifiers"]]
        if NONDET.search(sql) or ("LIMIT_MODIFIER" in mods and "ORDER_MODIFIER" not in mods):
            print("skip (nondeterministic):", t["task_id"]); continue
        try:
            for p in [paths["dev"], paths["timing"]] + paths["verify"]:
                env._run(env._db(p).cursor(), sql, 60)
            ms = 1000 * env._median_time(env._db(paths["timing"]).cursor(), sql, 120)
        except Exception as e:
            print("skip (fails):", t["task_id"], str(e)[:80]); continue
        if ms < a.min_ms:
            print(f"skip (too fast, {ms:.1f} ms):", t["task_id"]); continue
        out.write(json.dumps({"task_id": t["task_id"], "sql": sql}) + "\n"); kept += 1
print(f"kept {kept} tasks -> {a.out}")
