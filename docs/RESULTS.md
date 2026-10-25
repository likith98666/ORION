# ORION Empirical Evaluation & Benchmark Results

> [!NOTE]
> **Results pending: no real model run yet.**  
> No external or local model endpoint was active during this checkpoint.  
> Per the standing honest evaluation rules, no simulated fixes or fake pass rates are recorded.

---

## How to Reproduce

Configure your OpenAI-compatible model endpoint and run the evaluation suite:

```bash
# 1. Configure your model endpoint
export ORION_MODEL_PROVIDER=openai_compatible
export ORION_MODEL_BASE_URL=http://localhost:11434/v1
export ORION_MODEL_NAME=llama3
export ORION_MODEL_API_KEY=your_key_if_required

# 2. Run smoke evaluation (1 trial across first 6 tasks)
python -m orion.eval --trials 1 --limit 6

# 3. Run the full evaluation suite (3 trials per task across all 32 tasks)
python -m orion.eval
```

---

## Suite Architecture & Methodology

- **32 Unseen Tasks**: 7 categories (`logic_bug`, `wrong_exception`, `missing_validation`, `type_error`, `off_by_one`, `edge_case`, `small_feature`).
- **Unassisted Baseline Defect Rate**: 0.0% (all 32 tasks fail before fix).
- **Configurations Compared**:
  - `model_single_shot`: Direct prompt to LLM, no SWE workflow.
  - `orion_no_recovery`: Full 7-stage workflow without recovery budget.
  - `orion_with_recovery`: Full 7-stage workflow with iterative recovery.
