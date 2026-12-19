# Interview walkthrough

## Three-minute product demonstration

1. Open the seeded workspace. Ask how much unused leave can be carried forward. Read the response mode in the header. Open the citation and compare it with the original. Explain what has and has not been verified.
2. Ask “What is the relocation benefit?” Show the missing evidence response. Then try an ambiguous question and discuss why a matching excerpt may still be wrong.
3. Create a separate workspace. Upload a text file containing “Employees may carry forward 5 days of unused leave.” Ask the same question. The first workspace still has 10 days. Add an employee in IT and restrict another file to General. Sign in as that employee to check that it disappears.
4. Re-upload the same filename with changed text. Explain why the previous version remains available while the new one is being indexed. To immediately retire a policy, withdraw the old version. No fallback to an archived version occurs on withdrawal.
5. Open Analytics and show the request latency, feedback and token usage. Zero generation tokens are expected in excerpt mode.

## Decisions worth defending

**Why combine search methods?** Exact error codes and paraphrases behave differently. BM25+ uses token statistics. Dense search compares vectors. Reciprocal rank fusion adds 1/(60 + rank) for each result list, avoiding direct comparisons between unrelated scores. A cross-encoder then reads the question and candidate passage together. In the pilot, hybrid tied dense at rank one. Reranking improved rank one at higher latency. A larger held-out corpus might change the choice.

**What if a worker crashes?** Job state is stored with the document version. A lease permits recovery. Before publication a worker checks the attempt number and job state. A stale attempt cannot overwrite a newer attempt. The transaction publishes all chunks together. An upload lost between object storage and database commit can leave an orphan file, so a production rollout needs reconciliation.

**Where is the trust boundary?** JWT identifies the user. Active status and role come from the database. Tenant context is transaction-local. Department restrictions are applied before candidate generation. Unauthorized content should never reach the model. Download authorization runs again. Retrieved text is untrusted. A prompt alone is insufficient protection.

**How do you check a citation?** Inspect the source ID, version, location and passage. The server verifies the returned ID was among the allowed candidates. Human review or an independent evaluation is needed for entailment. A correct ID can accompany an unsupported claim.

**What would fail first at scale?** Rebuilding BM25 over the full authorized set, holding database connections through generation, cold model loads and external rate limits. Profile each stage, then compare caching a versioned authorized index, shortening transactions and introducing bounded worker concurrency. Avoid cache keys that omit permissions or version.

## Practice without copying

| Exercise | Acceptance test |
| --- | --- |
| Trace an upload from the React form through FastAPI to the worker | Identify the exact transaction that switches published versions |
| Implement a document-type filter | Both dense and lexical paths enforce it. A restricted document never appears. |
| Add retrieval latency P95 to Analytics | Verify empty, single and multi-request samples |
| Implement source-aware abstention testing | Include paraphrases and out-of-domain questions containing common terms |
| Design a deferred Slack response | Acknowledge promptly, reject duplicate events and recheck permissions before posting |

Describe your contribution accurately. This implementation was AI-assisted. Separate what you personally tested and can explain from features you have only read about. Avoid claiming a production deployment, customer adoption or independent authorship without evidence.
