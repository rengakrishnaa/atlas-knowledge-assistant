# Atlas · Enterprise Knowledge Assistant

[Open the public demo](https://atlas-demo-162447781508.asia-south1.run.app) · [Explore the 120-question evaluation](https://atlas-demo-162447781508.asia-south1.run.app/#evaluation)

The public preview runs on Google Cloud Run with 40 synthetic passages. Try the three suggestions for recorded benchmark responses or type another question for live BM25 search. Open a citation to inspect the passage. This isolated service has no access to private documents or model credentials. Chat history stays in the current page until refresh. Use the full application below for authenticated uploads, hybrid retrieval and live generation.

A permission-aware document search and question-answering application. Upload a policy, ask a question, and open the supporting passage and original file. The demo runs locally on a CPU with four synthetic documents. No paid generation API is required.

![Atlas chat and evidence drawer](docs/evidence.png)

## Start with Docker Desktop

From the repository root run

```sh
docker compose up -d --build
docker compose logs -f app
```

Wait for application startup to finish. Open [Atlas](http://127.0.0.1:8080), select **Explore demo workspace** and ask “How many leave days can I carry forward?” Open the citation. The benchmark uses the bundled documents, so create a separate workspace for upload experiments.

The first run downloads Python and Node packages and English BGE and MiniLM weights. With slow model downloads set MODELS=false in a local .env and recreate the app to use lexical retrieval. Previously uploaded files outside the seed workspace need re-ingestion to get embeddings after a lexical-only run. Stop services with `docker compose down`. Named volumes preserve documents and database state. The demo uses known credentials and localhost binding. Keep it private and use synthetic data.

### Generation modes

- **Excerpts** returns a verbatim passage, with source location, or indicates when no matching passage is available. A matching passage can still be irrelevant.
- **Groq** sends the question and up to five authorized passages to the configured model. Copy .env.example to .env, set GROQ_API_KEY and a compatible JSON-mode GROQ_MODEL, then run `docker compose up -d app`. Only use data approved for that provider. Responses with unknown source IDs are rejected. ID validation alone cannot establish factual correctness.
- The label in the top bar shows the configured retrieval and generation modes. Changing DEMO to false hides the demo shortcut but does not remove existing accounts. Start with an empty isolated database and fresh secrets before any shared rollout.

## Architecture

```mermaid
flowchart LR
  Web[React and TypeScript] --> API[FastAPI]
  API -->|original| Files[Local volume or Cloud Storage]
  API -->|queued document version| DB[(PostgreSQL + pgvector)]
  Worker[Ingestion worker] -->|claim job and publish chunks| DB
  Worker --> Files
  API -->|allowed documents| Search[BM25+ and BGE]
  Search --> DB
  Search --> Fusion[Reciprocal rank fusion]
  Fusion --> Rank[MiniLM cross encoder]
  Rank --> Answer[Extract or call Groq]
  Answer --> Check[Validate citation IDs]
  Check --> Web
```

| Area | Implementation |
| --- | --- |
| Authentication | Argon2id, 15-minute JWT, rotating HttpOnly refresh cookie, server-side deactivation and fixed-window rate limits |
| Permissions | Organization and department filters before retrieval, role checks for writes and source authorization on download. Migration 0002 enforces organization policies on documents, chunks, turns, audit and tickets. Identity tables rely on application checks. |
| Ingestion | PDF page, TXT line and DOCX paragraph/table block locations. Character windows with overlap. Up to 10 MB, 500 PDF pages and 5,000 passages per upload. No OCR. |
| Reliability | PostgreSQL-backed queue, 10-minute lease, three attempts, retry UI, atomic version publication, withdrawal and asynchronous file removal |
| Retrieval | FastEmbed ONNX BGE-small-en-v1.5, 384 dimensions, pgvector cosine distance, HNSW index, BM25Plus, rank fusion and MiniLM-L6 reranking |
| UI | Chat threads, source drawer, downloads, feedback, library, member management, audit log and usage metrics |
| Operations | Docker, Alembic, pytest, browser smoke check, GitHub Actions workflow and private Cloud Run Terraform template |

The local API starts an embedded worker. For a distinct worker process disable EMBEDDED_WORKER on the API and start `python -m atlas.ingest` with identical storage, model and database settings. A durable database queue avoids a separate broker for this pilot. SQLAlchemy uses synchronous sessions with regular FastAPI endpoints. React and the API share one origin.

## Verification

### 120-question evaluation dashboard

Open [Evaluation](http://127.0.0.1:8080/#evaluation) as an owner or admin. **Compare** shows the original and optimized retrieval scores side by side. Select **Before · Matched model replay** to use the same model on changed inputs. **Generation fix** compares the optimized run with fresh answers after the evidence check. Select a question to inspect answers, citations and independent claim verdicts. Category buttons update the comparison. Search, sort and outcome filters apply to the question table. Export JSON downloads the selected report or the complete comparison.

In the 120-question synthetic generation rerun, correct abstentions rose from 19/20 to 20/20 while answerable coverage fell from 100/100 to 99/100. Inspect Q022 for a missed booking answer and Q070 for inconsistent judge verdicts on nearly identical answers. Provider limits affected model assignments and the final batch of relevancy scores. The dashboard identifies the 63 individually scored pairs with identical ranked evidence and models. See the [evaluation method](benchmark/README.md) for limitations and reproduction steps.

- [Question bank](benchmark/questions.csv) and [structured dataset](benchmark/dataset.json)
- [Per-question results and source text](benchmark/report.json)
- [Retrieval and generation results with claim audits](benchmark/comparison.json)
- [Method, reproducibility and limitations](benchmark/README.md)

This benchmark uses a separate corpus. Uploading a document or asking a question in your own workspace does not alter the scores. The four-answer faithfulness pilot below is a separate run.

### Local checks

```sh
docker compose exec app python -m atlas.evaluate
docker build --target test -t atlas-test .
docker run --rm atlas-test pytest -q --cov=atlas
```

The default test run isolates SQLite in a temporary directory. For PostgreSQL use a fresh disposable database, preinstall vector, run `alembic upgrade head` using DATABASE_URL and point TEST_DATABASE_URL at the same empty database. Tests populate data and expect an empty database. Never use a production database. See [.github/workflows/ci.yml](.github/workflows/ci.yml) for CI and [scripts/browser_check.py](scripts/browser_check.py) for Chrome or Chromium verification. CI starts with models disabled and tests vector ranking using deterministic stand-ins. Full model inference is checked by the Docker benchmark.

### Retrieval experiment

[Recorded pilot run](docs/pilot-results.jsonl) on 12 answerable and 3 unsupported English questions over seven synthetic passages. Each answerable question has one expected passage identified by a short text fragment.

| Strategy | Correct first | Correct in top five | MRR |
| --- | ---: | ---: | ---: |
| BM25+ | 10/12 | 10/12 | 0.833 |
| Dense | 11/12 | 12/12 | 0.958 |
| Hybrid | 11/12 | 12/12 | 0.958 |
| Hybrid + reranking | 12/12 | 12/12 | 1.000 |

All four modes returned no passages on the three unsupported examples. The initial reranker removed scores below a fixed threshold and missed two valid paraphrases. Using the scores for ordering recovered both. This is a development set used for tuning. It does not measure generated answer quality, load capacity or generalization to customer documents.

## Optional integrations

- **Slack** supports signed slash commands at POST /api/slack. Set SLACK_SECRET and INTEGRATION_ORG using workspace_id from GET /api/me. Provision the member with the slack field TEAM_ID:USER_ID through POST /api/members. Synchronous responses can exceed Slack's deadline during cold starts or slow generation. Use a deferred response worker for production.
- **Jira Cloud** uses JIRA_URL, JIRA_EMAIL, JIRA_TOKEN, JIRA_PROJECT and INTEGRATION_ORG. A ticket action drafts a summary and requires confirmation. Unknown results require manual reconciliation before another submission.
- **Google Drive** supports manual import via `uv run python scripts/drive_import.py FILE_ID --workspace example --email user@example.com --audience General`. Uses Google application-default credentials with read access. The operator selects an audience explicitly. No automatic ACL replication, scheduled sync or deletion propagation.
- **RAGAS / MLflow** uses the same GROQ_API_KEY from .env and a separate JUDGE_MODEL. Use only the original synthetic demo. After starting the Groq-enabled app, run `docker compose build judge` and `docker compose run --rm --no-deps judge --send-synthetic-evidence`. This sends four questions through the app and scores cited answers for faithfulness. It prints answers, excerpts and scores and logs aggregate metrics to mlruns. Provider charges may apply. Faithfulness does not measure whether the answer fully addresses the question.
- **Load testing** uses `uvx locust -f scripts/load.py --host http://127.0.0.1:8080` against an isolated demo. No traffic capacity claims have been made.

## Scope and next steps

This is a locally tested pilot. Integration credentials, hosted deployment, user acceptance and production workload testing remain separate. See [deployment instructions](docs/deploy.md), [system design](docs/01-system-design.md) and [interview walkthrough](docs/interview.md).

The lexical index is rebuilt per request over authorized rows. Benchmark a versioned per-audience index before using a large corpus. Tables use application-managed references, so add database foreign keys and retention jobs before onboarding real customers. Additional roadmap work includes SSO, OCR, answer streaming, automatic document synchronization, distributed tracing, managed task execution and a larger held-out evaluation set. Ticket approval uses explicit API state transitions. There is no autonomous agent.
