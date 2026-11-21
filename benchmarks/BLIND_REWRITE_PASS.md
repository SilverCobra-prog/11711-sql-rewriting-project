# SQL-only Bedrock rewrite pass

## Status

The selected model is **Ministral 3 14B**, invoked through Amazon Bedrock in
`us-east-1` using `mistral.ministral-3-14b-instruct`. Its documented 14B parameter
size satisfies the user's maximum of 32B. This experiment is **not NeMo**.

Preparation is complete for **6,369 entries** and **6,235 distinct model
requests**. At the first smoke test, Bedrock rejected `Converse` with
`AccessDeniedException`: the AWS account is currently being verified. The control
plane reported model access as authorized, with agreement, entitlement and region
available; that did not establish that inference was enabled for the account.

Inference subsequently succeeded on November 21, 2026 UTC, and the streaming
rewrite/benchmark pass started. Each candidate is saved before execution.
On November 21 at approximately 07:39 UTC, the sequential scheduler was upgraded
to four concurrent Bedrock requests feeding one DuckDB benchmark worker. The live
[comparison CSV](ministral_14b_blind_pass1.csv) contains attempted entries, and
the [summary](ministral_14b_blind_pass1.summary.json) records completed counts
and its update time. The [status receipt](ministral_14b_blind_pass1.status.json)
preserves the initial access failure and records its resolution. Do not read
the completed original-query baseline as rewrite results.

The initial generation and benchmark queues have now finished. The requested
second generation attempt recovered 66 of the 153 invalid entries; 87 remain
invalid. The [combined CSV](ministral_14b_combined.csv) contains all 6,369 indices:
5,035 successful executions, 1,242 execution errors, 87 generation errors,
3 stops under the newly introduced 4x rule, and 2 earlier one-hour timeouts.
Output verification is running separately and annotates that CSV in place.
See [OUTPUT_EQUIVALENCE.md](OUTPUT_EQUIVALENCE.md) for the exact comparison,
status meanings, cutoff policy, limitations and reproducible commands.

## Model selection

The original request named Mistral NeMo. Bedrock Marketplace lists NeMo Instruct,
but this account's organization policy explicitly denied Marketplace access.
A local 4-bit NeMo download was started as an authorized fallback and then
canceled when the user selected a Bedrock model. No local inference was run.

The user initially selected Mistral Small, then required at most 32B parameters.
The older native Mistral Small 24.02 has no parameter count confirmed in the
primary sources inspected, so it was not invoked. The user then selected
**Ministral 3**, and this pass pins its **14B instruction model**. The code accepts
only models with a recorded, verified parameter count below the 32B limit. It
never switches models automatically after an access or inference error.

Sources:

- [Ministral 3 14B model documentation](https://docs.mistral.ai/models/ministral-3-14b-25-12)
- [Bedrock Mistral models](https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards-mistral-ai.html)
- [Bedrock Marketplace model compatibility](https://docs.aws.amazon.com/bedrock/latest/userguide/bedrock-marketplace-model-reference.html)

The full Bedrock model list and model-availability operation were inspected.
No SageMaker endpoint, imported model, Marketplace subscription, or new hosting
resource was created. AWS CLI sign-in was refreshed with the user's approval;
the inference code uses the normal SDK credential chain, never embedded keys.

## Population and inputs

The pass uses the active [catalog](catalog.jsonl), preserving stable query indices:

| Dataset | Original entries |
| --- | ---: |
| DSB | 37 |
| DuckDB benchmarks | 500 |
| Effi-SQL | 300 |
| JOB / IMDb | 113 |
| SQLStorm | 4,998 |
| TPC-DS | 99 |
| TPC-H | 22 |
| Total originals | 6,069 |

The 300 Effi-SQL references are additional, separately labeled inputs, giving
6,369 executions. They are treated as independent SQL inputs, never supplied as
paired answers for an original query. MusicBrainz and the two `too_long` cases,
indices 1683 and 3571, remain excluded.

The input is the SQL actually intended for baseline execution: DSB templates
are instantiated and existing, checksum-guarded DuckDB compatibility edits are
applied before model generation. Machine-specific fixture path localization is
deferred until execution. Existing database files and setup plans remain entirely
outside the model request.

Exact duplicate request bodies share one response. Every query index still gets
its own rewrite mapping and benchmark outcome. This avoids 134 redundant model
requests without selecting among alternative candidates.

## What the model sees

The model receives one user message containing the fixed instruction below,
followed by the input SQL inside `<sql>` tags. It receives **no supplementary
schema, indexes, constraints, row counts, data samples, statistics, plans,
profiles, prior errors, prior timings, examples, or tools**. Information already
written in the query itself remains visible. The model still has its pretrained
SQL knowledge; "blind" describes the absence of additional database context.

```text
Optimize the following SQL for DuckDB execution efficiency.
Preserve its complete results: duplicate rows, NULL behavior, output columns and
types, multiple result sets, and ordering where specified. Do not assume any
schema constraints, indexes, row counts, statistics, or data distribution beyond
what the SQL itself states. Do not change file paths or add limits or filters
that alter the results. Return only the complete rewritten SQL, without Markdown
or explanation. Use only read-only SELECT/WITH or EXPLAIN statements.
You have no tools, examples, execution feedback, or additional database context.
```

The prepared `requests.jsonl` contains the exact request bodies. Dataset names,
query IDs, database paths and fixture plans are kept in the separate internal
input manifest, not interpolated into the messages. Both files are checksummed.

## Generation settings and handling

- Bedrock Runtime `Converse`, one candidate per unique request.
- Temperature `0.0`, explicit maximum output of `8,192` tokens.
- No tools, retrieval, multi-turn repair, candidate ranking, or database feedback.
- SDK adaptive retries for transient transport/service failures, up to five total
  attempts; authorization failures are not retried or worked around.
- Full successful response objects, token usage, stop reasons, model IDs and
  generation wall time are stored separately from query execution measurements.
- A complete surrounding Markdown SQL fence can be removed. No semantic repair
  is applied to the model output. Empty, truncated, non-read-only or unparseable
  responses are marked invalid rather than replaced with the original query.
- When the original parses, the rewrite must preserve the number and types of
  result-producing statements. An original SELECT cannot be replaced with an
  EXPLAIN result and called a faster execution.
- Input SQL is never silently truncated. Context-length rejection is recorded
  per request. The largest prepared input is 376,695 characters, so some inputs
  may encounter the model/provider's context or output limits.

No correctness or execution feedback returns to the model, including after a
candidate fails. Exact response files are reused on resume; generation settings
and prepared-input hashes are checked before reusing them.

## Benchmarking immediately after each rewrite

`stream_blind_rewrites.py` requests exactly one candidate for a distinct input,
with up to four requests in flight. Each generation worker immediately saves the
raw response and per-index SQL file. The main thread benchmarks ready candidates
one at a time, while generation continues ahead. Execution order can therefore
differ from index order; stable query indices still identify every result.
Exact duplicate inputs share the candidate but each index is benchmarked
separately. Each valid candidate runs against the
same database and fixture setup as its indexed baseline,
using pinned **DuckDB 1.4.3** and the existing read-only/external-access controls.
The rewrite's path is outside the compatibility map, so there is no automatic
post-generation SQL fix. Failed generations are reported as generation errors,
without a fabricated query runtime.

The rewritten SQL is stored verbatim at
`benchmarks/results/ministral-14b-blind-pass1/sql/<query_index padded to six digits>.sql`.
The comparison CSV also contains the full `input_sql`, `rewritten_sql`, and
`rewritten_sql_path`. It is appended and flushed after each initial attempt;
retry results replace the corresponding deferred row. An append-only attempt
journal preserves both attempts and rebuilds the CSV on resume. Prepared inputs,
response checksums, runner code, baseline, and budgets must match on resume.
The explicit scheduling upgrade archived previous runner metadata under each
run's `history/` directory, retaining the same model, prompts, source SQL,
database setup, profiler and budgets. Completed journal entries are skipped.
An interrupted attempt without a completed journal entry is rerun from its
cached candidate; its earlier diagnostics remain in its unique attempt folder.

The execution policy is one DuckDB worker, automatic engine threads, practically
unbounded memory/spill, one execution without warmup. Untouched candidates get a
five-minute case budget. Timed-out candidates move behind all untouched candidates
and get one final one-hour retry. Each attempt has a unique directory and retains
its partial diagnostics if interrupted.

The user subsequently added an execution-only deadline of **4 times a successful
original query's recorded `execution_ms`**. This is now enforced before the older
case deadlines; a `regression_limit` result is terminal and never requeued.
Startup, fixture setup and diagnostic collection are excluded from this new
clock. Rows without a successful, finite, positive original execution time keep
the existing case deadlines. Earlier measurements are retained as historical
observations; they were not retroactively run under this new rule.

The existing profiler saves full DuckDB profiles, logical/optimized/physical
plans, logs, schema/settings context, CPU utilization and time, memory samples,
OS disk read/write bytes, and execution/total case time. Resource sampling is
every 250 ms plus statement endpoints. See [BENCHMARKING.md](BENCHMARKING.md) for
scope, units and missing-metric behavior.

The comparison CSV keeps **generation latency**, **baseline execution time**, and
**rewrite execution time** separate, with resource metrics and outcome/error
columns. Generation and SQL execution are not added together as query latency.

## Correctness and interpretation

The original first pass did **not** compare result contents. Read-only parsing and
successful execution do not prove that a rewrite preserves results. Every row
therefore records `equivalence_status=not_checked` and
`optimization_verified=false`. A baseline/rewrite latency ratio is produced only
when both executions succeeded, and is an **unverified timing comparison**, not
a proven optimization win. The baseline is an existing one-sample profiled run;
cache state and timing noise are not controlled through repeated paired trials.

The user subsequently requested explicit output checking. A separate verifier
now marks the combined CSV as `equivalent`, `different`, or `not_verified` on
the loaded test data; it does not modify, discard or regenerate SQL. Initial
first-pass records retain their historical `not_checked` status. Detailed rules
are in [OUTPUT_EQUIVALENCE.md](OUTPUT_EQUIVALENCE.md). Repeated paired performance
trials and broader correctness evidence are still needed before treating a
latency ratio as a reliable optimization reward. `optimization_verified` remains
false: a matching output on one dataset is not a universal semantic proof.

## Reproduce or resume

Prepare a fresh directory once:

```sh
uv run scripts/blind_rewrite_pass.py prepare
```

Run or resume the streaming pass with the selected model:

```sh
uv run scripts/stream_blind_rewrites.py --generation-workers 4 \
  --model-id mistral.ministral-3-14b-instruct --region us-east-1
```

For a smoke test, select a separate benchmark directory and CSV:

```sh
uv run scripts/stream_blind_rewrites.py --limit 3 \
  --work-dir benchmarks/results/ministral-14b-blind-pass1-smoke \
  --output benchmarks/ministral_14b_blind_smoke.csv
```

Repeat the same streaming command to resume. It reuses existing responses and
skips completed executions; a timeout retries only after all first attempts.
No failed query is sent back for a second rewrite. Each command runs from the
repository root. The older `benchmark_blind_rewrites.py` remains available for
benchmarking a complete, already-generated response set separately.

The scheduling upgrade was performed once with `--generation-workers 4
--upgrade-runner`; normal resumes use the command above. SIGINT/SIGTERM now
request a graceful stop: finish the current benchmark, persist in-flight model
responses, and cancel queued requests. The next run resumes from saved records.
Generation still receives no benchmark feedback. Concurrent network requests
and local parsing run alongside the one SQL worker; these remain single-sample
profiled measurements rather than controlled repeated performance trials.

Local artifacts:

- `benchmarks/results/ministral-14b-blind-pass1/`: prepared requests, internal
  input/task mapping, raw responses, per-index SQL files and generation journal.
- `benchmarks/results/ministral-14b-blind-pass1-stream/`: attempt journal,
  full profiling/resource sidecars and live progress.
- `benchmarks/ministral_14b_blind_pass1.csv`: live comparison export, including
  full rewritten SQL and per-query resource metrics.
- [ministral_14b_blind_pass1.status.json](ministral_14b_blind_pass1.status.json):
  public receipt of model selection, the initial blocker and its resolution.

Large local artifacts are Git-ignored. Source code, this methodology, the public
status receipt, completed original-query baseline CSVs and compact summaries are
tracked. Credentials, authentication caches and model weights are never committed.

## User-requested retry of invalid generations

After the complete initial generation pass, 153 indexed entries (152 distinct
requests) had invalid or incomplete model outputs. The user requested another
attempt and DuckDB benchmarking. `retry_failed_rewrites.py` selects only those
entries, leaving all initial responses, SQL and measurements untouched. It uses
the same Ministral 3 14B model and SQL-only instruction at temperature 0.2, with
the same 8,192-token output budget, to permit sampling variation on this second
attempt. No prior errors, outputs or timing feedback enter the request. Eleven
initial responses reached the output limit; [AWS documents an 8K maximum output
for this model](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-mistral-ai-ministral-14b-3-0.html),
so this retry does not raise that limit. It may still fail on very long SQL.

Run or resume:

```sh
uv run scripts/retry_failed_rewrites.py
```

Four generation workers save responses and per-index SQL beneath
`benchmarks/results/ministral-14b-retry1/`. The retry runner waits until the initial
benchmark queue reports completion before starting its one SQL benchmark worker.
It reuses the same databases, DuckDB version, profiling and 5-minute/1-hour
execution policy. An expired AWS session requires renewed browser sign-in;
`retry-progress.json` reports a blocked state rather than successful generation.

The retry-only measurements are written to `benchmarks/ministral_14b_retry1.csv`.
`benchmarks/ministral_14b_combined.csv` then covers every initial query index,
combining the existing measurements with retry outcomes for initial generation
failures. It is not a fresh rerun of the 6,216 already-generated queries. Added
columns record `rewrite_attempt`, initial request key, generation/execution
status, and error, so a second attempt cannot be mistaken for a single-pass win.
Both source result files remain available. Semantic equivalence is still not
checked by the generation/benchmark runner itself. The subsequent output pass
adds comparison labels to the combined CSV without altering its timing values.

## Inference cost accounting

`ministral_14b_cost.json` records input/output token totals separately for the
first pass and retry pass, summed from each distinct saved response's Bedrock
`usage` object. Invalid model outputs with a response are included. Duplicate
query indices sharing a response are not billed again in this calculation.
The estimate multiplies those counts by the [published Bedrock rates](https://aws.amazon.com/bedrock/pricing/)
for Ministral 14B in `us-east-1`: $0.20 per million input and output tokens,
checked November 21, 2026. It is a usage estimate before credits/taxes, not a
finalized AWS invoice. SQL benchmarking and output comparison run locally;
no AWS compute endpoint was created for them.
