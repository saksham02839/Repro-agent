# Evaluation metrics (deterministic, LLM_MODE=off)

Generated: 2026-11-30 12:04:30.032629+00:00

| Metric | Value |
|--------|-------|
| reproduce rate | 100% |
| minimize ratio | 29.0% |
| bisect accuracy | 100% |
| fix/revert verified | True |
| abstention correct | True |
| final status | revert_verified |
| culprit | 79d47e60745203c110f6761a5aeca4d50e04f9e8 |
| minimized repro | 66 bytes |

Note: the LLM layer is not exercised in this deterministic run. Re-run with recorded cassettes (`make record-cassettes`) and `LLM_MODE=replay` to measure the model-backed metrics.
