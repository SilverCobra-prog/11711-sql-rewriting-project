"""Run a trajectory's SQL work in an interruptible CPU process.

Only time spent waiting for reset/tools/reward RPCs counts against the budget.
The worker stays alive between calls, so model generation is never charged.
Killing this CPU worker bounds DuckDB, Python encoding, and SQLite work alike.
"""
from dataclasses import asdict
import multiprocessing as mp
import queue
import threading
import time
import tempfile
from pathlib import Path

from . import env


def _worker_main(connection, config, workspace):
    tempfile.tempdir = workspace
    env._PROFILE_DIR = str(Path(workspace) / "profiles")
    Path(env._PROFILE_DIR).mkdir()
    env.configure(**config)
    episode = env.IterativeRewriteEnv()
    try:
        while True:
            request = connection.recv()
            if request is None:
                return
            name, arguments, databases = request
            if databases is not None:
                env.register_task_dbs(str(arguments['task_id']), databases['dev'],
                                      databases['timing'], databases['verify'])
            error = None
            try:
                result = getattr(episode, name)(**arguments)
            except Exception as exc:
                result = None
                error = f'{type(exc).__name__}: {exc}'
            state = {key: getattr(episode, key) for key in
                     ('original', 'task_id', 'submitted', 'reward', 'outcome',
                      'calls', '_candidate_sql', '_verification_timed_out')
                     if hasattr(episode, key)}
            connection.send((result, state, error))
    except (EOFError, BrokenPipeError):
        pass
    finally:
        connection.close()


class SQLBudgetedIterativeRewriteEnv:
    """The iterative environment with one cumulative SQL wall-clock budget."""

    def __init__(self):
        self._process = None
        self._connection = None
        self._workspace = None
        self._sql_wall_used_s = 0.0
        self._verification_timed_out = False
        self.submitted = None
        self.reward, self.outcome = 0.0, ''
        self._candidate_sql = set()

    def _shutdown(self):
        process, connection = self._process, self._connection
        self._process = self._connection = None
        if process is not None:
            if process.is_alive():
                process.kill()
            process.join(timeout=2)
            process.close()
        if connection is not None:
            connection.close()
        if self._workspace is not None:
            self._workspace.cleanup()
            self._workspace = None

    def _expire(self, arguments):
        self._shutdown()
        self.submitted = arguments.get('sql', self.original)
        if 'sql' in arguments:
            self._candidate_sql.add(arguments['sql'].strip().rstrip(';').strip())
        self.reward, self.outcome = env.BAD_OUTPUT_REWARD, 'sql_wall_timeout'
        self._verification_timed_out = True
        return 'SQL wall-clock budget exhausted. Episode closed with a -2 reward; no further rewrites.'

    def _rpc(self, name, arguments, databases=None):
        if self._verification_timed_out:
            raise ValueError('Episode over: SQL budget or verification timeout.')
        remaining = self._sql_wall_budget_s - self._sql_wall_used_s
        if remaining <= 0:
            return self._expire(arguments)
        started = time.monotonic()
        try:
            if self._process is None:
                context = mp.get_context('spawn')  # Never fork a CUDA worker.
                parent, child = context.Pipe()
                self._connection = parent
                self._workspace = tempfile.TemporaryDirectory(prefix="grpo-sql-worker-")
                self._process = context.Process(target=_worker_main,
                    args=(child, asdict(env.CFG), self._workspace.name), daemon=True)
                self._process.start()
                child.close()
            # Bound pipe transfer too: a child hung during startup must not block
            # a large request in send(), or a partial response in recv().
            replies = queue.Queue(maxsize=1)
            connection = self._connection
            def exchange():
                try:
                    connection.send((name, arguments, databases))
                    replies.put((None, connection.recv()))
                except Exception as exc:
                    replies.put((exc, None))
            threading.Thread(target=exchange, daemon=True).start()
            remaining -= time.monotonic() - started
            if remaining <= 0:
                return self._expire(arguments)
            try:
                transport_error, reply = replies.get(timeout=remaining)
            except queue.Empty:
                return self._expire(arguments)
            if transport_error is not None:
                self._shutdown()
                raise transport_error
            result, state, error = reply
            if time.monotonic() - started >= self._sql_wall_budget_s - self._sql_wall_used_s:
                return self._expire(arguments)
            self.__dict__.update(state)
            if error is not None:
                raise ValueError(error)
            return result
        except (EOFError, BrokenPipeError, OSError):
            self._shutdown()
            raise
        finally:
            self._sql_wall_used_s += time.monotonic() - started

    def reset(self, **kwargs) -> str:
        self.original = kwargs['sql']
        self.task_id = str(kwargs['task_id'])
        self.submitted = None
        self.reward, self.outcome = 0.0, ''
        self._candidate_sql = set()
        self._verification_timed_out = False
        self._sql_wall_used_s = 0.0
        self._sql_wall_budget_s = env.CFG.sql_wall_budget_s
        if self._sql_wall_budget_s is None or self._sql_wall_budget_s <= 0:
            raise ValueError('SQL wall-clock budget must be positive')
        return self._rpc('reset', kwargs, env.task_dbs(self.task_id))

    def profile_query(self, sql: str) -> str:
        """Profile a candidate SELECT on the dev database.

        Args:
            sql: A single SELECT statement to profile.

        Returns:
            Latency and the annotated operator tree.
        """
        return self._rpc('profile_query', {'sql': sql})

    def check_results(self, sql: str) -> str:
        """Check a candidate's results against the original on the dev database.

        Args:
            sql: A single SELECT statement to compare against the original.

        Returns:
            MATCH, MISMATCH, or an error explanation.
        """
        return self._rpc('check_results', {'sql': sql})

    def submit(self, sql: str) -> str:
        """Submit and score the final inspected SELECT, ending the episode.

        Args:
            sql: The final rewritten SELECT, or the original SQL.

        Returns:
            Submission confirmation.
        """
        return self._rpc('submit', {'sql': sql})
