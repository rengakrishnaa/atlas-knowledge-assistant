# Atlas evaluation method

## Partial answers and judge calibration

Select **Partial answers** to compare the generation-fix run with a replay of
the recovery stage. Check **Partial answer** for Q022 and **Judge disagreement**
for disputed claims. Full answers, partial answers and refusals have separate
counts. Citation recall measures source coverage, not whether every part of
the question was answered.

After the first pass explicitly declines with no citations, Atlas checks for
two to four explicitly separated questions. A second Groq call selects source
indexes for supported parts. Atlas validates the indexes, scope and lexical
overlap before returning the exact excerpts. Missing evidence, an invalid
response or a provider error leaves the refusal in place. This conservative
splitter skips multiline queries and can miss implied follow-ups. An exact quote
proves provenance but does not by itself prove applicability.

The experiment fixes the 120 ranked contexts and first-pass decisions from
the previous generation run. It treats saved refusals as explicit refusals
because the original model JSON was not retained. Only eligible cases receive
another generation call. RAGAS rescored retrieval and the changed response,
preserving identical relevancy inputs. The operational pipeline remains
separate from this replay. Run **Generation fix** from scratch for fresh first
passes when provider capacity permits.

The calibration model receives 12 author-labeled controls without their labels,
plus previously disputed claims, in one request. It uses a second rubric for
paraphrases, numeric implications, scope and conditions. The second opinions
are displayed only if at least 11 controls are correct with no false accepts.
This is a small diagnostic, not a human-validated estimate of judge accuracy.
Only initially flagged claims receive another model opinion. The original scores
remain intact to avoid a one-sided increase. New verbatim excerpts are compared
directly with their cited source text.

With the previous generation comparison published, the app and benchmark
images built, and the Groq key configured, run these from the repository root.

```sh
python benchmark/compare.py --partial --send-synthetic-evidence
python benchmark/compare.py --partial
```

The first command runs and publishes the experiment. The second republishes
saved results offline. Use `--resume` on the first command only after an
interruption with the same data and code. Archive `.data/partial` before a new
experiment. The judge for new relevancy checks is selectable with `--judge`.

## Generation fix and independent claim verification

Choose **Generation fix** on the evaluation dashboard. Before is the archived
optimized retrieval run. After runs the same 120 fixtures through retrieval and
the new generation prompt, with the prior generator assigned by default.
An empty candidate list short-circuits generation. RAGAS recomputes context
precision, context recall and answer relevancy. The average relevancy excludes
refusals. Review coverage first, then compare the subset answered both times
with identical ranked passages, generator and relevancy judge.
Retrieval can vary across runs, including tie ordering. The **Changed context**
filter identifies any difference in the ordered source IDs.

The independent judge is GPT-OSS-120B via Groq. Neither generation model is
allowed to judge its own claims. This is a separate claim audit, distinct from
RAGAS AnswerRelevancy. It receives the question, answer and cited passages.
The reference, uncited retrieval candidates, generator's decision and run label
are withheld. The judge decomposes each answer into claims and supplies the
supporting passage IDs for each. An empty list means unsupported. Atlas validates
the IDs, rejects incomplete batches and caches identical inputs by SHA-256 of
the model, rubric, question, answer and cited evidence. Up to six distinct
questions share one judge call. Identical answers with identical inputs share
one verdict across runs.

- **Faithfulness** is the mean per-answer fraction of supported claims among
  generated responses to answerable questions. A refusal has no claim score.
  A fully supported answer may still omit important information.
- **Citation recall** averages the fraction of expected passages cited across
  all answerable questions, including zero for a refusal.
- The 20 unsupported questions are evaluated separately by abstention. If an
  unsupported question received a cited response, its claims are inspectable
  in the detail dialog but excluded from the answerable averages.

These are model judgments on a synthetic development set. Inspect disputed
claims and their citations before making policy decisions. The judge uses the
same provider as generation and can make correlated errors. It runs offline
from the service's perspective and adds no requests to the interactive API.

After building the app and benchmark images and caching the retrieval models,
run from the repository root with the Groq key configured in Compose.

```sh
python benchmark/compare.py --generation --send-synthetic-evidence
```

Use a fresh `.data/generation` directory for a new experiment. Only use
`--resume` for interrupted runs with the same data, models and code. The
collector, RAGAS scorer and claim verifier save progress independently.
Run `python benchmark/compare.py --generation` to publish from completed
checkpoints without external calls. The publisher verifies all question IDs,
model assignments, claim digests, evidence references and aggregates before
replacing `comparison.json`. The original `report.json` stays unchanged.

If a provider quota is exhausted, resume with `--remaining-generator` or
`--remaining-judge` followed by an available Groq model ID to override missing
generations or relevancy scores respectively. Keep the generator override on
subsequent resumes. Both overrides preserve saved checkpoints. The dashboard
flags changes by question and excludes them from the matched subset. These
options leave the independent claim judge fixed.

For a small final set of up to 36 unscored answers, `--batch-remaining` with
`--resume --generation --send-synthetic-evidence` requests one reverse question
and noncommittal flag per ID in a single GPT-OSS-120B call. It uses the installed
RAGAS 0.2.15 instruction and examples, followed by RAGAS's per-answer scoring
method with the usual BGE embeddings. Original user questions are withheld
from the reverse-question generator. The input format differs from individual
calls and may influence the scores. Batched rows have a separate filter and
are excluded from the matched comparison.

## Live grounding checks

Run from the repository root after building the app and caching the models. These
checks use the configured Groq key and send synthetic passages to Groq. Each
container uses a fresh SQLite database with demo data and background jobs disabled.
The API ingests the files, runs hybrid retrieval and MiniLM reranking, and records
the answer, citation and token count. A zero token count means no candidates
reached Groq. The hotel workspace is separate from the benchmark workspace.

```powershell
$runs = foreach ($model in "openai/gpt-oss-20b", "qwen/qwen3.8-27b") {
    $lines = docker compose run --rm --no-deps -e DATABASE_URL=sqlite:////tmp/check.db -e DATA_DIR=/tmp -e DEMO=false -e EMBEDDED_WORKER=false -e MODELS=true -e HF_HUB_OFFLINE=1 -e PYTHONPATH=/srv -e GROQ_MODEL=$model app python -u benchmark/check_grounding.py --all
    $result = $lines | Where-Object { $_ -like 'RESULT *' }
    if (!$result) { throw "Incomplete replay for $model" }
    $result.Substring(7) | ConvertFrom-Json
}
ConvertTo-Json -InputObject $runs -Depth 10 | Set-Content benchmark/grounding.json -Encoding utf8NoBOM
python benchmark/compare.py
```

Omit `--all` to check only hotel cases, previously failed unsupported cases and a
supported home internet question. Only full replays can be attached to the
dashboard. The comparison publisher needs the original control and optimized
reports under `.data`. The replay checks API decisions independently of RAGAS.
It does not rescore the 100 answerable questions or replace the historical run.

## Query expansion comparison

The benchmark is a development set. We used its errors to design a small workplace glossary, so the scores below are in-sample. Test against new organizations and independently labeled examples before generalizing.

Atlas keeps the original question for generation. For search, a matching phrase adds up to four vocabulary expansions without changing error codes or injecting policy answers. Both the original and expanded text go through permission-filtered dense and BM25+ search. Reciprocal rank fusion merges the candidate lists. MiniLM reranks using the expanded query. The existing rerank mode remains available for baseline experiments.

The original report stays at report.json. The comparison artifact contains three reports.

- **Baseline** contains the original mixed-model results.
- **Control** replays the original ranked passages with the same Qwen generator and relevancy judge used for changed inputs after optimization.
- **Optimized** reruns retrieval for every question and recomputes both context metrics. It generates and judges new answers only where the ordered context changed. Identical questions and passages reuse the original answer and answer relevancy. Reused records have no new generation latency or tokens. This also leaves the unsupported group unchanged.

The matched replay controls for model selection on the changed inputs. Qwen is both generator and judge for those questions, and reverse-question scoring varies between calls. Check the shared-answer average as well as the overall means because abstentions change the denominator. The flags are review aids, not human labels.

After building the Docker images described below, run `python benchmark/compare.py --send-synthetic-evidence` to run both variants and publish. Archive .data/control and .data/optimized before a new experiment. Use --resume only for an interruption with identical settings. Run `python benchmark/compare.py` to verify and republish saved comparison results without external requests. Never mix checkpoints across datasets, prompt versions or model changes. When a provider limit is reached the run can be resumed once quota is available.

This is a synthetic development benchmark for English policy search. The policies and expected answers were authored for this project. They are not customer data or independently reviewed labels. The report measures the retrieval and generation pipeline on this corpus. It does not establish accuracy for an enterprise deployment.

## Data

Five short documents contain eight passages each. The names are People, Workplace, Finance, IT and Support. A label such as Workplace:5 identifies the fifth line of the Workplace document.

| Group | Questions | Reference evidence |
| --- | ---: | --- |
| Direct | 40 | One explicit policy |
| Scenario | 40 | One policy phrased as an employee situation |
| Multi-source | 20 | Two passages, sometimes from the same document |
| Unsupported | 20 | No applicable passage, expect abstention |

The 80 single-source items are pairs about the same facts. The dataset has 120 distinct questions but only 40 independent source passages. Unsupported items include misleading overlaps such as a domestic hotel limit alongside a question about international travel. Each reference text is the complete supporting passage or pair, so it may contain more details than a concise answer needs.

## Execution

The collector uses Atlas text splitting, the BGE encoder, BM25+, reciprocal rank fusion, MiniLM reranking and the normal Groq generation function. It records up to five ranked passages before the model selects citations. Questions are independent. It uses an isolated SQLite database with exact dense similarity in Python. The production PostgreSQL HNSW index, HTTP transport, authentication and tenant isolation are outside this experiment. The local app account and chat history are untouched.

RAGAS 0.2.15 scores the following metrics.

- **Answer relevancy** uses AnswerRelevancy with one reverse-generated question and BGE-small-en-v1.5. This is a lower-cost setting than three reverse questions and can be noisy. The score compares the original and reconstructed questions and can be zero for answers the judge regards as noncommittal. Only generated responses to answerable questions enter the mean. Inspect false abstentions beside it. It does not prove correctness or completeness.
- **Context precision** uses NonLLMContextPrecisionWithReference with ExactMatch against all labeled passages. For each matching rank, calculate precision through that rank and average over matching ranks. A correct first passage can score 1 even when later passages are irrelevant. This is ranked average precision, distinct from the fraction of returned passages that are relevant.
- **Context recall** uses NonLLMContextRecall with ExactMatch against the reference passages. One of two required passages gives 0.5. Precision can be high even when recall is low. If nothing is retrieved for an answerable question both metrics are assigned zero. All 100 answerable questions count for retrieval, including refusals.
- **Abstention** is measured separately on the 20 unsupported prompts. It counts Atlas's abstained response mode. An abstention can be caused by empty retrieval or by the generation and citation guard. The table also flags refusals on answerable prompts.

Scores are macro averages per question. The earlier four-question faithfulness check is not included. Model outputs vary across runs. Generation token counts exclude judge calls. Timing includes retrieval and the successful generation attempt, excluding outer retry waits and queue time. It is not a production latency benchmark.

## Model assignments in the published run

Groq's separate daily quotas affected both models. GPT-OSS 20B handled 93 answerable cases. Qwen 3.8 27B handled Q038, Q076, Q093 and Q097–Q100, plus the unsupported group when a passage was available. No generation call was made for cases with zero tokens. The generator field records the configured model even for those cases.

GPT-OSS 120B generated the reverse question for 87 responses. Qwen handled Q090–Q100 after the judge limit was reached. Five of those 11 had the same generator and judge. Model, question type and difficulty are confounded. Do not use the aggregate to compare providers. Context precision and recall used only the labels and the ranked passages, independent of these model assignments.

## Reproduction

Use the project root, a running Docker engine, a populated GROQ_API_KEY in .env, the configured models and Python 3.12. Running the following command consumes Groq quota for generation and judging.

```sh
python benchmark/run.py --send-synthetic-evidence
```

The runner first rebuilds the dataset from corpus.txt and extra.txt. Collection and scoring use the local Docker images atlas-app and atlas-judge. Successful per-case JSON checkpoints live under .data/benchmark. After an interruption, repeat the command with --resume using the same prompts, model settings and code. For a new experiment, archive that directory first. Use a separate checkout for model comparisons. No service restart is needed when the local bind mount is active. Refresh the Evaluation tab after publishing.

Scoring logs aggregate metrics and the full benchmark artifact to the local MLflow experiment named Atlas retrieval benchmark. The publisher checks the labels, case IDs, citation membership, metric denominators, aggregate values and both retrieval scores against an independent calculation before replacing benchmark/report.json. Run python benchmark/publish.py to repeat this validation without contacting Groq. The dashboard is read-only for workspace owners and admins. It serves the same synthetic artifact for every workspace. Never publish private workspace data there.
