# Offline search evaluation

Run these tools only on a private, consistent SQLite backup. They do not start the app or the publishing worker. The inputs and intermediate files include catalogue content. Keep them under the ignored `.audit-local/` directory. Never put a database, service credentials, model or raw query log in Git.

The recorded experiment used Python 3.12.9, SQLite 3.45.3, the app virtual environment for SQLAlchemy and a separate Python with NumPy 2.2.4, ONNX Runtime 1.22.1 and tokenizers 0.21.4. Node 24.9.0 ran an in-memory PostgreSQL instance via [PGlite](https://github.com/electric-sql/pglite). These are evaluation dependencies only. No production package or schema change is required.

## Reproduce from the app directory in PowerShell

Obtain the two public files for the pinned [MiniLM revision](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41). The encoder checks their SHA-256 values. After setup, the evaluation runs without network access. The app interpreter is `.venv/Scripts/python.exe`. The commands use `python` for the separate numerical environment.

```powershell
$run = '.audit-local/pg-replay'
$snapshot = '.audit-local/pg-live-20261212/articles.db'
$initial = 'test-results/catalogue-performance/snapshot-20261207.db'
$model = 'https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41'
New-Item -ItemType Directory -Path $run -ErrorAction Stop
Invoke-WebRequest -Uri "$model/tokenizer.json" -OutFile "$run/tokenizer.json"
Invoke-WebRequest -Uri "$model/onnx/model_quint8_avx2.onnx" -OutFile "$run/model.onnx"
Copy-Item -LiteralPath tools/search_study/check.mjs -Destination $run
npm.cmd install --prefix $run --ignore-scripts --no-audit --no-fund --save-exact '@electric-sql/pglite@0.6.3' '@electric-sql/pglite-pgvector@0.1.3'
.venv/Scripts/python.exe tools/search_study/sample.py $snapshot $run
.venv/Scripts/python.exe tools/search_study/lexical.py $snapshot $run
```

For an exact replay of the incremental build, the first run used the December 7 offline snapshot (SHA-256 `93f23b393aad7d76d3c8349bea8c59ba8cb932ee796faa246615b863b6ef974e`). Skip the next block if the existing `.audit-local/search-timing` directory with its vectors is available and set `$base` to that directory.

```powershell
$base = "$run/initial"
New-Item -ItemType Directory -Path $base -ErrorAction Stop
Copy-Item -LiteralPath "$run/model.onnx","$run/tokenizer.json" -Destination $base
.venv/Scripts/python.exe tools/search_study/sample.py $initial $base
python tools/search_study/encode.py $base
```

```powershell
python tools/search_study/encode.py $run $base
node "$run/check.mjs" $run 1 384 | Set-Content -LiteralPath "$run/pgvector.json" -Encoding utf8
python tools/search_study/score.py $run
python tools/search_study/related.py $snapshot $run
```

The optional second encoder argument reuses vectors only when the model, tokenizer, article ID and input string match. Without it, the encoder rebuilds every vector in ascending ID order. Dynamic quantization depends on batch composition. A clean build, another runtime or another snapshot can change the ranking. For an incremental build the encoder sorts new and changed inputs by character length, then restores ID order. Each query is encoded individually.

## Inspect the outputs

- `sample.json` describes the corpus. `cases.json` contains 400 known-item cases and the fixed prompts in [probes.json](probes.json). The two sets measure different tasks.
- `lexical.json` records ID lists from the actual date and relevance sorts and an offline OR comparison. Its SQLite function checks a frozen set of visible IDs. A live implementation must reapply current visibility, DOI and filter rules.
- `pgvector.json` records the execution plan, extension version, distances and top 50 IDs. `score.py` checks all returned IDs, compares pgvector with NumPy, combines ranks and calculates known-item hits. MRR@10 gives zero to an item absent from the first ten. Paired intervals use 10,000 bootstrap samples with seed 471.
- `pool.json` hides retrieval methods and ranks. Candidate IDs are sorted numerically within each probe. Two separate AI reviewers assessed direct topical relevance from original titles and keywords. Both had to accept the match, including the stated population and outcome. Unclear or partial matches were excluded. Their positive IDs are in [judgments.json](judgments.json) in probe order. If the normalized pool hash differs, the script withholds these scores until the new pool has been reviewed.
- `probes.json` in the run directory records the actual ranked lists. `ranks.json` records the target positions, with zero denoting a miss at ten. `metrics.json` contains the aggregate results. Compare the counts with [results.json](results.json). Treat local timings as indicative only.

The additional `with_summary` labels are from a third AI review of the empty conversational searches in probe order. Each candidate's stored summary was appended to the original title and keywords. This is a sensitivity check with a separate reviewer.

## Recommendation experiment

`related.py` uses the first six targets per topic. It computes article-to-article cosine similarity by exact scan over the normalized matrix and also checks the precomputed pgvector ranking of each research question. It removes self-matches, identical normalized titles and the same nonempty DOI as the seed. The keyword comparator searches tokens from the same title and keywords with FTS5 OR. The hybrid combines that list and the article vector ranking. An extra example, article 17313, does not enter the 24-case sample.

The first three methods produced 157 distinct pairs. A further 43 pairs from the question variant were judged separately, using the same instructions. Two blind AI reviewers selected directly useful follow-up papers based on a common specific research question or closely related task. Shared disease, method or publication type alone was insufficient. [Combined labels](related-judgments.json) refer to the sorted candidate pool in seed order. [Results](related-results.json) include paired bootstrap intervals over seeds for the difference in precision at three, expressed in percentage points.

## Seizure forecasting example

To check the targeted expansion on the same snapshot, use the `allowed` set and BM25 weights from `lexical.py`. Pass the following expression as a bound FTS5 MATCH parameter, remove the LIMIT, then restrict the returned IDs to rows whose `ai_content.study_systems` contains `human`. The four phrases are a post-hoc illustration, excluded from the benchmark.

```text
"seizure prediction" OR "seizure forecasting" OR "predicting seizures" OR "forecasting seizures"
```

See the [study and rollout criteria](../../docs/PGVECTOR_STUDY.md) for scope and limitations.
