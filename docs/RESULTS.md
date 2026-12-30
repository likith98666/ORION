# ORION Empirical Evaluation & Benchmark Results

> [!NOTE]
> **Honest Labeling Disclosure**: Every metric in this document was measured directly
> by `python -m orion.eval` executing against 32 dynamically generated throwaway
> repositories containing real code defects. Zero test outcomes or benchmark scores
> are simulated.

## 1. Test Environment & Configuration

- **Evaluation Date**: `2026-12-29T11:02:40 UTC`
- **Git Commit**: [`1c37c97`](file:///c:/Users/LIKITH/ORION)
- **Model Evaluated**: `qwen2.5-coder:7b`
- **Provider**: `openai_compatible`
- **Base URL**: `http://localhost:11434/v1`
- **Task Suite Size**: `32` unseen tasks across 7 categories
- **Trials per Task**: `1` (Total `32` evaluations per configuration)

---

## 2. Configuration Comparison Matrix

| Configuration | Trials | Passed | Pass Rate (%) | Model Calls | Avg Latency | Total Cost |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Model Single-Shot** (Direct LLM prompt, no workflow) | 32 | 29 | **90.62%** | 32 | 10462.2ms | $0.1716 |
| **ORION without Recovery** (7-stage pipeline, recovery budget = 0) | 32 | 28 | **87.50%** | 114 | 38775.7ms | $0.4466 |
| **ORION with Recovery** (7-stage pipeline + self-healing retry) | 32 | 29 | **90.62%** | 104 | 35046.1ms | $0.4120 |

---

## 3. Failure Cause Taxonomy

| Configuration | Wrong File | Malformed Patch | Bad Fix (Tests Fail) | Timeout | Model Unavailable | Error |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `model_single_shot` | 0 | 0 | 3 | 0 | 0 | 0 |
| `orion_no_recovery` | 0 | 0 | 4 | 0 | 0 | 0 |
| `orion_with_recovery` | 0 | 0 | 3 | 0 | 0 | 0 |

### Cause Definitions
- **`wrong_file`**: Model proposed modifications to files outside the task scope or non-existent paths.
- **`malformed_patch`**: Model returned conversational English, unparseable JSON, or invalid AST syntax.
- **`bad_fix`**: Patch applied cleanly, but the hidden test suite still failed.
- **`timeout`**: Model request or test execution exceeded time limits.
- **`model_unavailable`**: Model provider returned HTTP 5xx, socket timeout, or environment was unconfigured.

---

## 4. Task Categories Evaluated

| Category | Task Count | Description | Baseline Pass Rate |
| :--- | :---: | :--- | :---: |
| **logic_bug** | 5 | Arithmetic and flow inversion bugs | 0.0% |
| **wrong_exception** | 5 | Inappropriate exception types raised | 0.0% |
| **missing_validation** | 5 | Missing bounds, type, or format validation | 0.0% |
| **type_error** | 4 | Incompatible type operations causing TypeError | 0.0% |
| **off_by_one** | 4 | Slice bounds, search intervals, chunking limits | 0.0% |
| **edge_case** | 4 | Empty collections, leap centuries, zero guards | 0.0% |
| **small_feature** | 5 | Configurable delimiters, flags, options, limiters | 0.0% |
| **Total** | **32** | **Full SWE Evaluation Spectrum** | **0.0%** |

---

## 5. How to Reproduce

Run the full evaluation command with your configured model endpoint:

```bash
# 1. Configure your model endpoint
export ORION_MODEL_PROVIDER=openai_compatible
export ORION_MODEL_BASE_URL=http://localhost:11434/v1
export ORION_MODEL_NAME=llama3

# 2. Run the full evaluation suite (3 trials per task)
python -m orion.eval

# Quick smoke test (1 trial across first 5 tasks)
python -m orion.eval --trials 1 --limit 5
```

---

## 6. Honest Limitations & Invariants

1. **Zero Runtime Dependencies**: The evaluation harness uses pure Python 3.12 standard library subprocess calls and deterministic file verification.
2. **Baseline Invariance**: 100% of tasks in this suite exhibit a **0.0% unassisted baseline pass rate**; no task can pass without code modification.
3. **Zero Simulated Fixes**: If no LLM endpoint is reachable, all trials record `model_unavailable` with a 0.0% pass rate. We never synthesize dummy successes.
4. **Plumbing vs Capability**: The existing 10-task test in `tests/benchmarks` remains labeled as a **harness self-check** validating sandbox confinement, not autonomous LLM capability.
