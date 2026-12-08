"""Check that GRPO tool rollouts parse each turn's tool calls once (no replay of earlier calls).

TRL 1.18.2 parses a post-tool turn with tokenizer.parse_response(new_ids, prefix=rollout_so_far).
The parser keeps only what follows the last start_anchor in the decoded prefix. This builds a
three-turn episode (check A, check B, submit B) exactly as TRL does, with the training
tokenizer (train_iterative_grpo.iterative_tokenizer) and TRL's tool-suffix construction, and
fails if any turn parses more than its own call. With the old anchor '[/INST]' alone, turn 3
parsed [check A, check B, submit B] and TRL executed all three again.

Needs only transformers (no GPU or torch); downloads the tokenizer files:
    uv run --no-project --with transformers==5.22.2 --with jinja2 python scripts/check_tool_call_parsing.py
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from train_iterative_grpo import iterative_tokenizer, prompt_for  # noqa: E402


def tool_suffix_ids(tok, tool_messages):
    """TRL GRPOTrainer._get_tool_suffix_ids: the tokens the template adds for tool results."""
    calls = [{'type': 'function', 'function': {'name': tool_messages[0]['name'], 'arguments': {}}}]
    dummy = [{'role': 'user', 'content': 'dummy'}, {'role': 'assistant', 'content': '', 'tool_calls': calls}]
    prefix = tok.apply_chat_template(dummy, add_generation_prompt=False, tokenize=True, return_dict=False)
    full = tok.apply_chat_template(dummy + tool_messages, add_generation_prompt=True, tokenize=True, return_dict=False)
    eos = [i for i, t in enumerate(prefix) if t == tok.eos_token_id]
    prefix = prefix[:eos[-1] + 1] if eos else prefix
    assert full[:len(prefix)] == prefix
    return full[len(prefix):]


def main():
    tok = iterative_tokenizer()
    turns = [('check_results', 'SELECT a'), ('check_results', 'SELECT b'), ('submit', 'SELECT b')]
    rollout = tok.apply_chat_template(prompt_for('SELECT 1'), add_generation_prompt=True, tokenize=True, return_dict=False)
    for n, (name, sql) in enumerate(turns, 1):
        new = tok.encode(f'[TOOL_CALLS]{name}[ARGS]{{"sql": "{sql}"}}</s>', add_special_tokens=False)
        parsed = tok.parse_response(new, prefix=rollout)
        calls = [(c['function']['name'], c['function']['arguments'].get('sql')) for c in parsed.get('tool_calls') or []]
        print(f'turn {n}: parsed {calls}')
        if calls != [(name, sql)]:
            raise SystemExit(f'FAIL: turn {n} should parse only {[(name, sql)]}')
        rollout = rollout + new + tool_suffix_ids(tok, [{'role': 'tool', 'name': name, 'content': 'ok'}])
    print('PASS: each turn parses only its own tool call')


if __name__ == '__main__':
    main()
