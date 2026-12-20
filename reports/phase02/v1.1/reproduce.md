# Reproducing OntoGraph v1.1 Phase 2 Results

All checks run offline using the locked project virtual environment (`.venv/bin/`).

```bash
# 1. Environment & Phase 1 compatibility check
.venv/bin/ontograph doctor --json
.venv/bin/python eval/validate_reports.py reports/phase01/v1.1

# 2. Static analysis & full test suite (87 Phase 1 + 17 Phase 2 tests)
.venv/bin/ruff check src tests eval benchmarks scripts
.venv/bin/mypy --config-file pyproject.toml
.venv/bin/pytest -q

# 3. Re-run Phase 2 evaluation, benchmarks, log benchmark, feature export & CLI demo
#    (Writes disposable fixtures under /tmp/ontograph_p2_eval and removes them on exit.)
.venv/bin/python scripts/run_phase02_eval.py

# 4. Validate the Phase 2 v1.1 evidence bundle (sealed SHA-256, G1-G preservation, anti-leakage)
.venv/bin/ontograph retrieve-eval reports/phase02/v1.1 --json

# 5. Interactive CLI workflow example
.venv/bin/ontograph index <repo> --no-cochange --cache-dir <cache>
.venv/bin/ontograph retrieve <repo> --query "Payment succeeds but order shows pending" \
  --path backend/late_refund.py --cache-dir <cache> --json
.venv/bin/ontograph retrieve-page <repo> <cursor> --cache-dir <cache> --json
```

Notes:
- Real OSS pilot (`pallets/click`, `expressjs/express`) clones shallowly over Git (`git clone --depth=25`) with zero GitHub API calls. If offline, `run_phase02_eval.py` records `CLONE_FAILED` cleanly and still completes all synthetic, log, feature, and CLI checks.
- Pretrained arms `F` (`blink-code-16M-int8`) and `G` (`bge-small-en-v1.5`) remain `NOT_RUN` unless local weights are provided in a future experiment.
