# Reproduce the Phase 8 comparison
Use an empty directory. Copy the evidence directory there. Keep the evidence folder unchanged and copy run.py and tasks.txt into a new folder named repeat for your own output. Preserve LF line endings in tasks.txt. Obtain the following GitHub source archives and extract to sibling directories without Git history.

- OntoGraph-main from https://github.com/itslokeshx/OntoGraph at cd61c4af6077f2c5291b79530c8d47a017c9ac65
- django-5.2 from https://github.com/django/django at 9e7cc2b628fe8fd3895986af9b7fc9525034c1b0

Use Linux with Python 3.12 and uv. No model-provider calls are needed. Use a fresh dcache for each independent cold run.

```bash
mkdir repeat
cp evidence/{run.py,tasks.txt} repeat/
uv venv --python 3.12 .qa
uv pip install --python .qa/bin/python -r evidence/requirements.txt ./OntoGraph-main
.qa/bin/ontograph index django-5.2 --pack-cas --cache-dir "$PWD/dcache" --json > repeat/index.json &&
OPENBLAS_NUM_THREADS=1 .qa/bin/python repeat/run.py > repeat/log.txt
```

The generated raw JSON contains full ranked paths and timing samples. In results.csv, ranks start at one, zero means absent. Lines lists all definitions with the target symbol name. Source-location labels were authored for this evaluation. See the Phase 9 report for limits.
