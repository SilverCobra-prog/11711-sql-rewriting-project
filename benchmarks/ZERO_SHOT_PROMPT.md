# Exact zero-shot SQL rewrite prompt

This is the user-message content used by the Qwen3.5-9B Colab run. Replace
`{{INPUT_SQL}}` with the complete frozen SQL input. No examples are supplied.

```text
Optimize the following SQL for DuckDB execution efficiency.
Preserve its complete results: duplicate rows, NULL behavior, output columns and
types, multiple result sets, and ordering where specified. Do not assume any
schema constraints, indexes, row counts, statistics, or data distribution beyond
what the SQL itself states. Do not change file paths or add limits or filters
that alter the results. Return only the complete rewritten SQL, without Markdown
or explanation. Use only read-only SELECT/WITH or EXPLAIN statements.
You have no tools, examples, execution feedback, or additional database context.

<sql>
{{INPUT_SQL}}
</sql>
```

The message ends at `</sql>` with no trailing newline. The blank line before
`<sql>` is intentional: the instruction ends with a newline and the wrapper
adds another. There is one user message and no separately supplied system
message, schema, statistics, query plan, benchmark timing, reference output,
execution feedback, tools or repair loop. The model tokenizer applies its own
chat template with `add_generation_prompt=True` and `enable_thinking=False`.

## Source and settings

- Canonical instruction: [`INSTRUCTION` in `blind_rewrite_pass.py`](../scripts/blind_rewrite_pass.py).
- Message wrapper: [`request_for` in `sagemaker_zero_shot.py`](../scripts/sagemaker_zero_shot.py).
- Active generation: [`colab_zero_shot.py`](../scripts/colab_zero_shot.py).
- vLLM continuation: [`colab_vllm_zero_shot.py`](../scripts/colab_vllm_zero_shot.py),
  using the same rendered chat template with up to four concurrent requests.
- Model: `Qwen/Qwen3.5-9B`, revision `c202236235762e1c871ad0ccb60c8ee5ba337b9a`.
- Precision: bitsandbytes NF4 with double quantization, FP16 compute.
- Decoding: greedy (`do_sample=False`), random seed 0; at most 8,192 output tokens.
- Context budget: 32,768 tokens. Complete prompts are checked; SQL is not truncated.
- Selection: only 1,121 frozen test cases (550 ID + 571 OOD), 1,114 unique prompts.
- Each unique prompt gets at most one attempted response; duplicate prompts share it.
- Existing candidates are retained regardless of parsing, equivalence or runtime outcome.
- Benchmarking and output-equivalence checks happen afterward and never feed back into generation.

Kernel acceleration and batching change the serving implementation, not this
prompt or the number of candidates requested per input. Runtime variants are
recorded in each response's session metadata.

Instruction SHA-256 (UTF-8, including its final newline):

`0b120d80025597994f396eed8705df58311f734dfbae837574720a9d82fa743a`
