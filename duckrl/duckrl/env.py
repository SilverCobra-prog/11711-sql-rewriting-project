"""DuckDB environment + reward for RL-trained SQL rewriting.

The model sees DuckDB through tools that run on the *dev* database:
    profile_query(sql)  -> operator tree with time %, actual vs estimated rows
    check_results(sql)  -> does it return the same rows as the original on dev?
    submit(sql)         -> final answer, ends the episode

The reward never trusts the dev checks. It re-verifies equivalence on held-out
databases (other seeds, NULLs, duplicates, near-empty tables) and measures
speedup on a separate, larger timing database.

Works with TRL's GRPOTrainer(environment_factory=RewriteEnv) for multi-turn tool
use, and with plain single-turn GRPO via `reward_single` (profile in the prompt).
"""
from __future__ import annotations

import json
import math
import os
import re
import statistics
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import duckdb

# ----------------------------------------------------------------------------
# Configuration (module-level because TRL's environment_factory takes no args)
# ----------------------------------------------------------------------------

@dataclass
class Config:
    sql_wall_budget_s: float | None = None
    lazy_original_analysis: bool = False
    max_cached_databases: int = 0
    stream_results: bool = False
    exact_disk_comparison: bool = False
    allowed_read_directories: list[str] = field(default_factory=list)
    dev_db: str = ""
    timing_db: str = ""
    verify_dbs: list[str] = field(default_factory=list)
    threads: int = 2               # fixed thread count -> comparable timings
    memory_limit: str = "4GB"
    tool_timeout_s: float = 10.0
    verify_timeout_s: float | None = None  # equivalence checks run to completion
    verify_workers: int = 2        # correctness only; timing stays serial
    timing_reps: int = 5           # timed runs per query, original/rewrite interleaved
    neutral_band: float = 0.10     # +-10% counts as "no change"
    max_tool_calls: int = 8
    max_profile_lines: int = 25
    # Reward weights (see score()). Worst equivalent rewrite stays above -1.
    correct_bonus: float = 0.10
    # Defaults keep the original reward. trivial/same_plan penalties make returning the
    # original (or an edit the optimizer undoes) cost something; bonus_requires_benefit pays
    # correct_bonus only when speed leaves the neutral band or the resource term reaches
    # resource_benefit_min, so a no-effect plan change is not preferred over the original.
    trivial_penalty: float = 0.0
    same_plan_penalty: float = 0.0
    iterative_same_plan_penalty: float = 1.0
    bonus_requires_benefit: bool = False
    resource_benefit_min: float = 0.1
    w_speed: float = 0.75
    w_resource: float = 0.15
    orig_timeout_s: float = 300.0
    timeout_factor: float = 3.0    # rewrite deadline = factor * original + slack
    timeout_slack_s: float = 0.5


BAD_OUTPUT_REWARD = -2.0
ITERATIVE_REWARD_SETTINGS = {
    "trivial_penalty": 1.0,
    "same_plan_penalty": 1.0,
    "bonus_requires_benefit": False,
    "resource_benefit_min": 0.1,
}

CFG = Config()
# Optional per-task databases: task_id -> {"dev": path, "timing": path, "verify": [paths]}.
# Tasks not listed use CFG.dev_db / CFG.timing_db / CFG.verify_dbs.
_TASK_DBS: dict[str, dict] = {}
_DB: dict[str, duckdb.DuckDBPyConnection] = {}
_DB_LOCK = threading.Lock()
_TIMING_LOCK = threading.Lock()    # never time two queries at once
_SCORING_LOCK = threading.RLock()  # no verification batch overlaps any scored timing
_ORIG_PLAN: dict[str, str] = {}               # task_id -> plan fingerprint on timing DB
_ORIG_METRICS: dict[str, dict[str, float]] = {}  # task_id -> profiler metrics on timing DB
_PROFILE_DIR = tempfile.mkdtemp(prefix="duckrl_prof_")
_SCORE_CACHE: dict[tuple[str, str, str], tuple[float, str]] = {}


def configure(**kw) -> None:
    for k, v in kw.items():
        setattr(CFG, k, v)


def configure_iterative_reward(penalty: float | None = None) -> None:
    """Set the shared no-effect penalty, preserving it across episode/worker resets.

    ``penalty`` is a nonnegative magnitude: 0.5 means a reward of -0.5.
    The default remains -1 for historical iterative runs.
    """
    value = CFG.iterative_same_plan_penalty if penalty is None else float(penalty)
    if not math.isfinite(value) or value < 0:
        raise ValueError('Iterative same-plan penalty must be finite and nonnegative')
    if CFG.trivial_penalty != value or CFG.same_plan_penalty != value:
        _SCORE_CACHE.clear()  # Cached scores must not cross reward configurations.
    configure(**{**ITERATIVE_REWARD_SETTINGS, 'iterative_same_plan_penalty': value,
                 'trivial_penalty': value, 'same_plan_penalty': value})


def register_task_dbs(task_id: str, dev: str, timing: str, verify: list[str]) -> None:
    """Score `task_id` against its own schema's databases instead of the defaults."""
    _TASK_DBS[str(task_id)] = {"dev": dev, "timing": timing, "verify": list(verify)}


def task_dbs(task_id: str) -> dict:
    return _TASK_DBS.get(str(task_id)) or {
        "dev": CFG.dev_db, "timing": CFG.timing_db, "verify": list(CFG.verify_dbs)}


def _db(path: str) -> duckdb.DuckDBPyConnection:
    """One read-only, sandboxed connection per database file; callers use cursors."""
    with _DB_LOCK:
        if path not in _DB:
            if CFG.max_cached_databases and len(_DB) >= CFG.max_cached_databases:
                oldest = next(iter(_DB))
                _DB.pop(oldest).close()
            con = duckdb.connect(path, read_only=True, config={
                "threads": CFG.threads, "memory_limit": CFG.memory_limit})
            # Only the profiler may write files, and only here; then lock down.
            allowed = [_PROFILE_DIR + '/'] + CFG.allowed_read_directories
            con.execute('SET allowed_directories=[' + ','.join("'" + p.replace("'", "''") + "'" for p in allowed) + ']')
            con.execute("SET enable_external_access=false")  # cannot be re-enabled
            _DB[path] = con
        return _DB[path]


# ----------------------------------------------------------------------------
# SQL helpers
# ----------------------------------------------------------------------------

def parse_select(cur, sql: str) -> dict:
    """Return the AST of a single SELECT, or raise ValueError.
    json_serialize_sql only accepts SELECT, so SET/PRAGMA/COPY/DDL are rejected."""
    ast = json.loads(cur.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    if ast.get("error"):
        raise ValueError(ast.get("error_message", "not a SELECT statement"))
    if len(ast["statements"]) != 1:
        raise ValueError("submit exactly one SELECT statement")
    return ast


def _strip_locations(x):
    if isinstance(x, dict):
        return {k: _strip_locations(v) for k, v in x.items() if not k.startswith("query_location")}
    if isinstance(x, list):
        return [_strip_locations(v) for v in x]
    return x


def is_ordered(ast: dict) -> bool:
    return any(m["type"] == "ORDER_MODIFIER" for m in ast["statements"][0]["node"]["modifiers"])


def _run(cur, sql: str, timeout: float | None):
    timer = threading.Timer(timeout, cur.interrupt) if timeout is not None else None
    if timer is not None:
        timer.start()
    try:
        t0 = time.perf_counter()
        cur.execute(sql)
        if CFG.stream_results:
            while cur.fetchmany(10000):
                pass
            rows = []
        else:
            rows = cur.fetchall()
        return rows, time.perf_counter() - t0
    finally:
        if timer is not None:
            timer.cancel()


def _norm(v):
    """A hashable, comparable form of one result value. DuckDB returns LIST/ARRAY as list,
    STRUCT/MAP as dict, which Counter cannot hash; they become tagged tuples, recursively."""
    if isinstance(v, float):
        return float(f"{v:.6g}")       # tolerate float summation-order noise
    if isinstance(v, (list, tuple)):
        return ("__list__",) + tuple(_norm(x) for x in v)
    if isinstance(v, dict):
        return ("__dict__",) + tuple((k, _norm(x)) for k, x in v.items())
    if isinstance(v, (set, frozenset)):
        return ("__set__",) + tuple(sorted((_norm(x) for x in v), key=repr))
    try:
        hash(v)
    except TypeError:                  # any other unhashable value: compare by repr
        return ("__repr__", repr(v))
    return v


def compare(cur, original: str, rewrite: str, ordered: bool, timeout: float | None):
    if CFG.exact_disk_comparison:
        from result_equivalence import compare_results
        with tempfile.TemporaryDirectory(prefix='golden-grpo-equivalence-') as directory:
            result = compare_results(cur, original, rewrite, directory,
                execution_limit_ms=None if timeout is None else timeout * 1000)
        status = result['equivalence_status']
        if result.get('execution_timed_out'):
            return 'rew_timeout', result['equivalence_reason']
        return ('match' if status == 'equivalent' else 'mismatch' if status == 'different' else 'rew_error',
                result['equivalence_reason'])
    """Returns (status, detail). status in {match, mismatch, orig_error, rew_error}."""
    try:
        a, _ = _run(cur, original, timeout)
    except duckdb.Error as e:
        return "orig_error", str(e)[:200]
    try:
        b, _ = _run(cur, rewrite, timeout)
    except duckdb.InterruptException:
        return "rew_timeout", "timeout"
    except duckdb.Error as e:
        return "rew_error", str(e)[:200]
    a = [tuple(map(_norm, r)) for r in a]
    b = [tuple(map(_norm, r)) for r in b]
    if a and b and len(a[0]) != len(b[0]):
        return "mismatch", f"column count differs: original {len(a[0])}, yours {len(b[0])}"
    if ordered:
        if a == b:
            return "match", f"{len(a)} rows, same order"
        if Counter(a) == Counter(b):
            return "mismatch", "same rows but different order (original has ORDER BY)"
    elif Counter(a) == Counter(b):
        return "match", f"{len(a)} rows"
    ca, cb = Counter(a), Counter(b)
    only_a, only_b = list((ca - cb).elements())[:2], list((cb - ca).elements())[:2]
    return "mismatch", (f"original {len(a)} rows, yours {len(b)} rows; "
                        f"only in original: {only_a}; only in yours: {only_b}")


# ----------------------------------------------------------------------------
# Profiling
# ----------------------------------------------------------------------------

_INFO_KEYS = ("Table", "Join Type", "Conditions", "Filters", "Groups", "Aggregates")


def _fmt_rows(n):
    n = float(n)
    return f"{n/1e6:.1f}M" if n >= 1e6 else f"{n/1e3:.1f}K" if n >= 1e3 else f"{int(n)}"


def _op_time(op: dict) -> float:
    # DuckDB >= 1.1 uses operator_timing; older releases used timing.
    return op.get("operator_timing", op.get("timing", 0.0)) or 0.0


def summarize_profile(prof: dict, max_lines: int) -> str:
    # DuckDB >= 1.1: root node with "children"; older: list under "operator".
    roots = prof.get("operator", prof.get("children", []))
    sum_time = 0.0

    def walk(op):
        nonlocal sum_time
        sum_time += _op_time(op)
        for c in op.get("children", []):
            walk(c)
    for op in roots:
        walk(op)
    total = max(sum_time, 1e-9)
    lines = []

    def emit(op, depth):
        if len(lines) >= max_lines:
            return
        name = op.get("operator_name") or op.get("name", "?")
        if name not in ("RESULT_COLLECTOR",):
            info = op.get("extra_info", {})
            bits = []
            for k in _INFO_KEYS:
                if k in info:
                    v = info[k]
                    v = ", ".join(v) if isinstance(v, list) else str(v)
                    bits.append(f"{k}: {v[:80]}")
            est = info.get("Estimated Cardinality")
            rows = op.get("operator_cardinality", op.get("intermediate_rows", 0))
            card = f"rows={_fmt_rows(rows)}" + (f" est={_fmt_rows(est)}" if est else "")
            pct = 100 * _op_time(op) / total
            flag = ""
            if est and rows and (float(est) / rows > 10 or rows / max(float(est), 1) > 10):
                flag = "  <-- misestimate"
            lines.append(f"{'  ' * depth}{name} [{pct:4.1f}% time, {card}]"
                         + (f" {{{'; '.join(bits)}}}" if bits else "") + flag)
            depth += 1
        for c in op.get("children", []):
            emit(c, depth)
    for op in roots:
        emit(op, 0)
    q = prof.get("query", {})
    latency = prof.get("latency", q.get("total_time", 0)) or 0
    scanned = prof.get("cumulative_rows_scanned", q.get("total_rows_scanned", 0)) or 0
    peak = prof.get("system_peak_buffer_memory", prof.get("system", {}).get("peak_buffer_memory", 0)) or 0
    head = (f"latency={latency*1000:.1f} ms, rows_scanned={_fmt_rows(scanned)}, "
            f"peak_mem={int(peak)//1024} KB")
    return head + "\n" + "\n".join(lines)


def profile_json(cur, sql: str, timeout: float) -> dict:
    """Run `sql` once with DuckDB's JSON profiler and return the raw profile."""
    fd, path = tempfile.mkstemp(suffix=".json", dir=_PROFILE_DIR)
    os.close(fd)
    try:
        cur.execute("PRAGMA enable_profiling='json'")
        cur.execute(f"SET profiling_output='{path}'")
        try:
            _run(cur, sql, timeout)
        finally:
            cur.execute("PRAGMA disable_profiling")
        with open(path) as f:
            return json.load(f)
    finally:
        os.remove(path)


def profile(cur, sql: str, timeout: float, max_lines: int) -> str:
    return summarize_profile(profile_json(cur, sql, timeout), max_lines)


# A quoted SQL string literal (kept as is), or a qualified name such as x.g or
# timing.main.t.g (reduced to its last part).
_QUALIFIED_NAME = re.compile(r"'(?:[^']|'')*'|\b(?:[A-Za-z_][\w$]*\.)+([A-Za-z_][\w$]*)\b")


def _unqualify(text: str) -> str:
    """Drop table/alias qualifiers from column references, outside string literals."""
    return _QUALIFIED_NAME.sub(lambda m: m.group(1) or m.group(0), text)


def plan_fingerprint(cur, sql: str) -> str:
    """Physical plan (EXPLAIN) reduced to what SPA compares: operator types, tables,
    filters, join types/conditions, groups and aggregates. Estimated cardinalities
    and PROJECTION labels are dropped, and column references lose their table/alias
    qualifiers, so alias-only edits share a fingerprint. (DuckDB prints some
    operators' expressions with the query's own alias, e.g. ORDER BY "x.g" versus
    "timing.main.t.g", so without that an alias rename looked like a new plan and
    escaped same_plan_penalty.) Scanned table names are kept."""
    rows = cur.execute("EXPLAIN (FORMAT JSON) " + sql).fetchall()
    plan = json.loads(next(v for k, v in rows if k == "physical_plan"))

    def norm(node):
        name = node.get("name", "")
        info = {k: v for k, v in node.get("extra_info", {}).items()
                if k != "Estimated Cardinality" and not (k == "Projections" and name == "PROJECTION")}
        return [name, info, [norm(c) for c in node.get("children", [])]]
    return _unqualify(json.dumps([norm(n) for n in plan], sort_keys=True))


# Profiler fields used as resource terms, with a floor so zero values stay finite.
_RESOURCE_FIELDS = {
    "rows_scanned": ("cumulative_rows_scanned", 1.0),
    "cpu_time": ("cpu_time", 1e-4),
    "peak_memory": ("system_peak_buffer_memory", 1024.0),
}


def resource_metrics(prof: dict) -> dict[str, float]:
    return {name: max(float(prof.get(key) or 0.0), floor)
            for name, (key, floor) in _RESOURCE_FIELDS.items()}


# ----------------------------------------------------------------------------
# Reward
# ----------------------------------------------------------------------------

class _RewriteTimeout(Exception):
    pass


def _paired_times(cur, original: str, rewrite: str) -> tuple[float, float]:
    """Median latency of the original and the rewrite, timed in alternating order
    (O R, R O, O R, ...) after one warm-up each, so drift in machine load affects
    both queries alike. Raises _RewriteTimeout if the rewrite misses its deadline."""
    with _TIMING_LOCK:
        _, warm = _run(cur, original, CFG.orig_timeout_s)
        deadline = CFG.timeout_factor * warm + CFG.timeout_slack_s
        try:
            _run(cur, rewrite, deadline)
            t_o, t_r = [], []
            for i in range(CFG.timing_reps):
                order = [(original, t_o, CFG.orig_timeout_s), (rewrite, t_r, deadline)]
                for sql, out, limit in (reversed(order) if i % 2 else order):
                    out.append(_run(cur, sql, limit)[1])
        except duckdb.InterruptException:
            raise _RewriteTimeout from None
    return statistics.median(t_o), statistics.median(t_r)


def speed_reward(s: float, band: float) -> float:
    """Continuous: 0 inside +-band, then tanh of the log-speedup beyond the band.
    2x faster -> ~+0.70, 2x slower -> ~-0.70, 10x faster -> ~+1.0; bounded in (-1, 1)."""
    l = math.log(s)
    b = math.log(1 + band)
    excess = math.copysign(max(0.0, abs(l) - b), l)
    return math.tanh(excess / math.log(2))


def resource_reward(orig: dict[str, float], rew: dict[str, float]) -> float:
    """Mean over profiler metrics of clip(log2(orig / rewrite), -1, 1):
    +1 for a 2x reduction, -1 for a 2x increase, 0 for no change."""
    terms = [max(-1.0, min(1.0, math.log2(orig[k] / rew[k]))) for k in _RESOURCE_FIELDS]
    return sum(terms) / len(terms)


def _verify_rewrite(task_id, original, rewrite):
    """Return ASTs or a failure; this phase never benchmarks or profiles."""
    dbs = task_dbs(task_id)
    try:
        with _db(dbs['dev']).cursor() as cur:
            ast_r, ast_o = parse_select(cur, rewrite), parse_select(cur, original)
            cur.execute(f'EXPLAIN {rewrite}')
    except (ValueError, duckdb.Error) as error:
        return None, (BAD_OUTPUT_REWARD, f'invalid: {str(error)[:80]}')
    if CFG.trivial_penalty and _strip_locations(ast_r) == _strip_locations(ast_o):
        return None, (-CFG.trivial_penalty, 'trivial_ast')
    ordered = is_ordered(ast_o)
    for path in [dbs['dev']] + dbs['verify']:
        with _db(path).cursor() as cur:
            status, detail = compare(cur, original, rewrite, ordered, CFG.verify_timeout_s)
        if status != 'match':
            reason = 'not_equivalent' if status == 'mismatch' else 'verification_error'
            return None, (BAD_OUTPUT_REWARD, f'{reason}@{os.path.basename(path)}: {detail[:80]}')
    return (task_id, original, rewrite, ast_o, ast_r), None


def score(task_id: str, original: str, rewrite: str | None) -> tuple[float, str]:
    with _SCORING_LOCK:
        return _score(task_id, original, rewrite)


def score_batch(candidates, workers=None):
    """Verify distinct candidates concurrently, wait for all workers, then time serially.

    candidates contains (task_id, original_sql, candidate_sql); result order is retained.
    """
    candidates = [(str(t), o, r.strip().rstrip(';') if r else r) for t, o, r in candidates]
    with _SCORING_LOCK:
        pending = list(dict.fromkeys(c for c in candidates if c[2] and c not in _SCORE_CACHE))
        with ThreadPoolExecutor(max_workers=workers or CFG.verify_workers) as pool:
            verified = list(pool.map(lambda c: _verify_rewrite(*c), pending))
        # Executor shutdown is the barrier: no correctness worker remains active here.
        checks = dict(zip(pending, verified))
        return [_score(*c, verified=checks.get(c)) for c in candidates]


def _score(task_id: str, original: str, rewrite: str | None, verified=None) -> tuple[float, str]:
    """Gated reward in [-2, 1]:
        no submission / not one SELECT / doesn't bind / timeout -> -2
        wrong result on the dev DB or any held-out DB           -> -2
        same AST as the original (cosmetic edit)                ->  0
        same physical plan as the original on the timing DB     ->  0
        otherwise: correct_bonus + w_speed * speed_reward(S)
                   + w_resource * resource_reward(rows scanned, CPU time, peak memory)
                   (with bonus_requires_benefit, correct_bonus only if speed_reward > 0
                    or resource_reward >= resource_benefit_min)
    The worst equivalent rewrite (0.10 - 0.75 - 0.15 = -0.80) stays above every
    failure, and returning the original unchanged scores 0. Completion length,
    generation duration and equivalence-check duration do not affect reward."""
    if not rewrite or not rewrite.strip():
        return BAD_OUTPUT_REWARD, "no_submission"
    rewrite = rewrite.strip().rstrip(";")
    key = (task_id, original, rewrite)
    if key in _SCORE_CACHE:
        return _SCORE_CACHE[key]

    def done(r, why):
        _SCORE_CACHE[key] = (r, why)
        return r, why

    proof, failure = verified if verified is not None else _verify_rewrite(task_id, original, rewrite)
    if failure:
        return done(*failure)
    if proof[:3] != (task_id, original, rewrite):
        raise ValueError('Verification proof belongs to another candidate')
    ast_o, ast_r = proof[3:]
    dbs = task_dbs(task_id)

    if _strip_locations(ast_r) == _strip_locations(ast_o):
        return done(0.0 - CFG.trivial_penalty, "trivial_ast")

    tcur = _db(dbs["timing"]).cursor()
    if task_id not in _ORIG_PLAN:
        _ORIG_PLAN[task_id] = plan_fingerprint(tcur, original)
    if plan_fingerprint(tcur, rewrite) == _ORIG_PLAN[task_id]:
        return done(0.0 - CFG.same_plan_penalty, "same_plan")

    try:
        t_o, t_r = _paired_times(tcur, original, rewrite)
        with _TIMING_LOCK:   # cpu_time is sensitive to concurrent load
            if task_id not in _ORIG_METRICS:
                _ORIG_METRICS[task_id] = resource_metrics(
                    profile_json(tcur, original, CFG.orig_timeout_s))
            m_r = resource_metrics(profile_json(
                tcur, rewrite, CFG.timeout_factor * t_o + CFG.timeout_slack_s))
    except (_RewriteTimeout, duckdb.InterruptException):
        return done(BAD_OUTPUT_REWARD, "timeout")

    s = t_o / max(t_r, 1e-6)
    sp = speed_reward(s, CFG.neutral_band)
    res = resource_reward(_ORIG_METRICS[task_id], m_r)
    benefit = sp > 0 or res >= CFG.resource_benefit_min
    bonus = CFG.correct_bonus if benefit or not CFG.bonus_requires_benefit else 0.0
    r = bonus + CFG.w_speed * sp + CFG.w_resource * res
    return done(r, f"speedup={s:.2f}x speed={sp:+.2f} resource={res:+.2f}")


# ----------------------------------------------------------------------------
# TRL environment (multi-turn tool use)
# ----------------------------------------------------------------------------

class RewriteEnv:
    """Pass the class to GRPOTrainer(environment_factory=RewriteEnv).
    Dataset rows need columns: prompt, sql (original query), task_id."""

    def __init__(self):
        self.reward = 0.0
        self.outcome = ""

    def reset(self, **kwargs) -> str | None:
        self.original = kwargs["sql"]
        self.task_id = str(kwargs["task_id"])
        self.submitted = None
        self.calls = 0
        self.reward, self.outcome = 0.0, ""
        self._cur = _db(task_dbs(self.task_id)["dev"]).cursor()
        prof = profile(self._cur, self.original, CFG.tool_timeout_s, CFG.max_profile_lines)
        return "Profile of the ORIGINAL query on the dev database:\n" + prof

    def _guard(self, sql: str):
        if self.submitted is not None:
            raise ValueError("Episode over: you already submitted.")
        self.calls += 1
        if self.calls > CFG.max_tool_calls:
            raise ValueError("Tool budget exhausted. Call submit now.")
        parse_select(self._cur, sql)

    def profile_query(self, sql: str) -> str:
        """
        Run a candidate SELECT on the dev database with DuckDB's profiler and return
        the physical plan with per-operator time share and actual vs estimated rows.

        Args:
            sql: A single SELECT statement to profile.

        Returns:
            Latency and the annotated operator tree.
        """
        self._guard(sql)
        try:
            return profile(self._cur, sql, CFG.tool_timeout_s, CFG.max_profile_lines)
        except duckdb.InterruptException:
            return f"TIMEOUT after {CFG.tool_timeout_s}s"
        except duckdb.Error as e:
            return f"ERROR: {str(e)[:300]}"

    def check_results(self, sql: str) -> str:
        """
        Check whether a candidate SELECT returns the same rows as the original query
        on the dev database. A match here is necessary but not sufficient: the final
        answer is also checked on other data.

        Args:
            sql: A single SELECT statement to compare against the original.

        Returns:
            MATCH or MISMATCH with a short explanation.
        """
        self._guard(sql)
        ordered = is_ordered(parse_select(self._cur, self.original))
        status, detail = compare(self._cur, self.original, sql, ordered, CFG.verify_timeout_s)
        if status == 'rew_timeout' and getattr(self, 'terminate_on_verification_timeout', False):
            self.submitted = sql
            self.reward, self.outcome = BAD_OUTPUT_REWARD, 'verification_timeout'
            self._verification_timed_out = True
            return "Verification timed out. Episode closed with a -2 reward; no further rewrites."
        return {"match": "MATCH", "mismatch": "MISMATCH", "rew_error": "ERROR", "rew_timeout": "ERROR",
                "orig_error": "ERROR (original)"}[status] + f": {detail}"

    def submit(self, sql: str) -> str:
        """
        Submit the final rewritten query. Ends the episode. Submit the original query
        unchanged if no safe improvement was found.

        Args:
            sql: The final rewritten SELECT statement.

        Returns:
            Confirmation.
        """
        if self.submitted is not None:
            raise ValueError("Episode over: you already submitted.")
        self.submitted = sql
        self.reward, self.outcome = score(self.task_id, self.original, sql)
        return "Submitted."


class IterativeRewriteEnv(RewriteEnv):
    """Three candidate revisions with original EXPLAIN ANALYZE held in context.

    Each episode may inspect at most three distinct SQL candidates using
    ``profile_query`` and ``check_results``. Those calls provide feedback only;
    the GRPO reward is computed once, for the final submitted SQL against the
    original query. Dataset rows must include ``sql``, ``task_id`` and
    ``explain_analyze``.
    """

    terminate_on_verification_timeout = True
    max_rewrite_attempts = 3
    max_candidate_tool_calls = 6

    def reset(self, **kwargs) -> str:
        configure_iterative_reward()
        self._verification_timed_out = False
        self.original = kwargs["sql"]
        self.task_id = str(kwargs["task_id"])
        self.analysis = str(kwargs.get("explain_analyze", "")).strip()
        if not self.analysis and CFG.lazy_original_analysis:
            from grpo_explain import analyze, bounded
            with _db(task_dbs(self.task_id)['dev']).cursor() as cursor:
                self.analysis = bounded(analyze(cursor, self.original, CFG.orig_timeout_s))
        if not self.analysis:
            raise ValueError("Iterative GRPO requires original EXPLAIN ANALYZE context")
        self.submitted = None
        self.calls = 0
        self.reward, self.outcome = 0.0, ""
        self._candidate_sql = set()
        self._cur = _db(task_dbs(self.task_id)["dev"]).cursor()
        return "Original query EXPLAIN ANALYZE (fixed context):\n" + self.analysis

    def _guard(self, sql: str):
        if self.submitted is not None:
            raise ValueError("Episode over: you already submitted.")
        candidate = sql.strip().rstrip(";").strip()
        if candidate not in self._candidate_sql:
            if len(self._candidate_sql) >= self.max_rewrite_attempts:
                raise ValueError("Three rewrite attempts used. Submit one inspected candidate now.")
            self._candidate_sql.add(candidate)
        if self.calls >= self.max_candidate_tool_calls:
            raise ValueError("Candidate inspection budget exhausted. Call submit now.")
        super()._guard(sql)

    def submit(self, sql: str) -> str:
        """Submit the final inspected SELECT; only this submission is rewarded.

        Args:
            sql: The final rewritten SELECT, or the original SQL.

        Returns:
            Submission confirmation.
        """
        if self.submitted is not None:
            raise ValueError("Episode over: you already submitted.")
        candidate = sql.strip().rstrip(";").strip()
        original = self.original.strip().rstrip(";").strip()
        if candidate != original and candidate not in self._candidate_sql:
            self.submitted = sql
            self.reward, self.outcome = BAD_OUTPUT_REWARD, "uninspected_submission"
            return "Rejected: final SQL was not inspected. Episode closed with a -2 reward."
        return super().submit(sql)


def reward_env(environments, **kwargs) -> list[float]:
    out = []
    for env in environments:
        if env.submitted is None:
            env.reward, env.outcome = BAD_OUTPUT_REWARD, "no_submission"
        out.append(env.reward)
    return out


# ----------------------------------------------------------------------------
# Single-turn mode (profile given in the prompt; answer in <sql>...</sql>)
# ----------------------------------------------------------------------------

_SQL_RE = re.compile(r"<sql>(.*?)</sql>", re.S | re.I)


def extract_sql(text: str) -> str | None:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    m = _SQL_RE.findall(text)
    return m[-1].strip() if m else None


def _text(completion) -> str:
    if isinstance(completion, str):
        return completion
    return "".join(m.get("content") or "" for m in completion if m.get("role") == "assistant")


def reward_single(completions, sql, task_id, completion_ids=None, **kwargs) -> list[float]:
    """Score SQL correctness, speed and resources, independently of completion length.

    completion_ids is accepted for TRL compatibility and does not alter reward.
    """
    return [score(str(t), o, extract_sql(_text(c)))[0]
            for c, o, t in zip(completions, sql, task_id)]


def original_profile(sql: str) -> str:
    return profile(_db(CFG.dev_db).cursor(), sql, CFG.tool_timeout_s, CFG.max_profile_lines)
