# Copilot evals

Scripted scenarios run against a **real** model, graded on tool choice,
tool arguments and the final answer (rule checks, with an optional LLM judge).
Used to measure quality before shipping changes; it never runs in the normal
backend suite (`conftest.py` skips everything unless `--run-eval` is passed).

## Configure the model

The eval model comes from the environment, never a saved provider row:

```bash
export PLANE_EVAL_BASE_URL="https://openrouter.ai/api/v1"   # OpenAI-compatible base URL
export PLANE_EVAL_MODEL="anthropic/claude-3.5-sonnet"
export PLANE_EVAL_API_KEY="..."
```

## Run

```bash
cd apps/api
uv run pytest plane/tests/evals --run-eval -s
# or, from the repo root with the local stack sourced:
#   set -a && . ./apps/api/.env && set +a
#   (cd apps/api && uv run pytest plane/tests/evals --run-eval -s)
```

The run prints one `PASS`/`FAIL` line per scenario, then a summary:

```
Copilot eval summary
  model:     anthropic/claude-3.5-sonnet
  scenarios: 31
  passed:    28
  failed:    3
  pass rate: 90.3%
```

Every failure lists the axis (`tool_choice`, `arguments`, `final_answer`) and
why it failed. A JSON report is written to `apps/api/plane/tests/evals/report.json`.

## Gate a nightly run

Set `PLANE_EVAL_MIN_PASS_RATE=0.8` to make the pytest entry fail when the pass
rate drops below that threshold (for CI), or leave it unset to measure only.

## Adding a scenario

Add a `Scenario` to `scenarios.py`: an id, the user prompt, the kind (`read` /
`write`), the expected tool, the expected arguments (literal equality,
`{"contains": x}` substring, or a list for any-of) and optional final-answer
`contains` / `not_contains` checks. The default seed gives every scenario its
own workspace + `SCR` project + `SCR-1`/`SCR-2` work items.
