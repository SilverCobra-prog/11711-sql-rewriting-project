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
from dataclasses import dataclass, field

import duckdb

# ----------------------------------------------------------------------------
# Configuration (module-level because TRL's environment_factory takes no args)
# ----------------------------------------------------------------------------

@dataclass
class Config:
    dev_db: str = ""
    timing_db: str = ""
    verify_dbs: list[str] = field(default_factory=list)
    threads: int = 2               # fixed thread count -> comparable timings
    memory_limit: str = "4GB"
    tool_timeout_s: float = 10.0
    verify_timeout_s: float = 20.0
    timing_reps: int = 5
    neutral_band: float = 0.10     # +-10% counts as "no change"
    max_tool_calls: int = 8
    max_profile_lines: int = 25


CFG = Config()
_DB: dict[str, duckdb.DuckDBPyConnection] = {}
_DB_LOCK = threading.Lock()
_TIMING_LOCK = threading.Lock()    # never time two queries at once
_ORIG_TIME: dict[str, float] = {}
_PROFILE_DIR = tempfile.mkdtemp(prefix="duckrl_prof_")
_SCORE_CACHE: dict[tuple[str, str], tuple[float, str]] = {}


def configure(**kw) -> None:
    for k, v in kw.items():
        setattr(CFG, k, v)


def _db(path: str) -> duckdb.DuckDBPyConnection:
    """One read-only, sandboxed connection per database file; callers use cursors."""
    with _DB_LOCK:
        if path not in _DB:
            con = duckdb.connect(path, read_only=True, config={
                "threads": CFG.threads, "memory_limit": CFG.memory_limit})
            # Only the profiler may write files, and only here; then lock down.
            con.execute(f"SET allowed_directories=['{_PROFILE_DIR}/']")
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


def _run(cur, sql: str, timeout: float):
    timer = threading.Timer(timeout, cur.interrupt)
    timer.start()
    try:
        t0 = time.perf_counter()
        rows = cur.execute(sql).fetchall()
        return rows, time.perf_counter() - t0
    finally:
        timer.cancel()


def _norm(v):
    if isinstance(v, float):
        return float(f"{v:.6g}")       # tolerate float summation-order noise
    return v


def compare(cur, original: str, rewrite: str, ordered: bool, timeout: float):
    """Returns (status, detail). status in {match, mismatch, orig_error, rew_error}."""
    try:
        a, _ = _run(cur, original, timeout)
    except duckdb.Error as e:
        return "orig_error", str(e)[:200]
    try:
        b, _ = _run(cur, rewrite, timeout)
    except duckdb.InterruptException:
        return "rew_error", "timeout"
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


def profile(cur, sql: str, timeout: float, max_lines: int) -> str:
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
            return summarize_profile(json.load(f), max_lines)
    finally:
        os.remove(path)


# ----------------------------------------------------------------------------
# Reward
# ----------------------------------------------------------------------------

def _median_time(cur, sql: str, timeout: float) -> float:
    with _TIMING_LOCK:
        _run(cur, sql, timeout)                                    # warm-up
        return statistics.median(_run(cur, sql, timeout)[1] for _ in range(CFG.timing_reps))


def speed_reward(s: float, band: float) -> float:
    """Continuous: 0 inside +-band, then tanh of the log-speedup beyond the band.
    2x faster -> ~+0.6, 2x slower -> ~-0.6, bounded in (-1, 1)."""
    l = math.log(s)
    b = math.log(1 + band)
    excess = math.copysign(max(0.0, abs(l) - b), l)
    return math.tanh(excess / math.log(2))


def score(task_id: str, original: str, rewrite: str | None) -> tuple[float, str]:
    """Gated reward:
        no submission / not a single SELECT / doesn't bind -> -1
        wrong on any held-out DB                            -> -1
        textually different but same AST (trivial)          ->  0
        equivalent                                          -> speed_reward(S) in (-1, 1)
        rewrite times out on timing DB                      -> -1
    Returning the original query unchanged scores 0: a safe fallback."""
    if not rewrite or not rewrite.strip():
        return -1.0, "no_submission"
    rewrite = rewrite.strip().rstrip(";")
    key = (task_id, rewrite)
    if key in _SCORE_CACHE:
        return _SCORE_CACHE[key]

    def done(r, why):
        _SCORE_CACHE[key] = (r, why)
        return r, why

    cur = _db(CFG.dev_db).cursor()
    try:
        ast_r = parse_select(cur, rewrite)
        ast_o = parse_select(cur, original)
        cur.execute(f"EXPLAIN {rewrite}")
    except (ValueError, duckdb.Error) as e:
        return done(-1.0, f"invalid: {str(e)[:80]}")

    ordered = is_ordered(ast_o)
    for path in [CFG.dev_db] + list(CFG.verify_dbs):
        status, detail = compare(_db(path).cursor(), original, rewrite, ordered, CFG.verify_timeout_s)
        if status in ("mismatch", "rew_error"):
            return done(-1.0, f"not_equivalent@{os.path.basename(path)}: {detail[:80]}")

    if _strip_locations(ast_r) == _strip_locations(ast_o):
        return done(0.0, "trivial")

    tcur = _db(CFG.timing_db).cursor()
    if task_id not in _ORIG_TIME:
        _ORIG_TIME[task_id] = _median_time(tcur, original, 300)
    t_o = _ORIG_TIME[task_id]
    try:
        t_r = _median_time(tcur, rewrite, 3 * t_o + 0.5)
    except duckdb.InterruptException:
        return done(-1.0, "timeout")
    s = t_o / max(t_r, 1e-6)
    return done(speed_reward(s, CFG.neutral_band), f"speedup={s:.2f}x")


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
        self._cur = _db(CFG.dev_db).cursor()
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
        status, detail = compare(self._cur, self.original, sql, ordered, CFG.tool_timeout_s)
        return {"match": "MATCH", "mismatch": "MISMATCH", "rew_error": "ERROR",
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


def reward_env(environments, **kwargs) -> list[float]:
    out = []
    for env in environments:
        if env.submitted is None:
            env.reward, env.outcome = -1.0, "no_submission"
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


def reward_single(completions, sql, task_id, **kwargs) -> list[float]:
    return [score(str(t), o, extract_sql(_text(c)))[0]
            for c, o, t in zip(completions, sql, task_id)]


def original_profile(sql: str) -> str:
    return profile(_db(CFG.dev_db).cursor(), sql, CFG.tool_timeout_s, CFG.max_profile_lines)
