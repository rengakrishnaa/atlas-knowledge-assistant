# Enterprise Knowledge Assistant

## Design review 01 · From a business problem to a working system

This is a design draft. The customer and policy below are fictional. The figures are planning assumptions to test, not measurements.

### What must an employee be able to do?

An employee asks “How many leave days can I carry forward?” They need an answer they can verify without reading an entire handbook. HR needs to control which policy is available and who can see it.

The first milestone covers one complete workflow. HR publishes a searchable English PDF, an employee asks a question, and the employee opens the relevant page. A second organization with a different policy lets us test isolation immediately. DOCX, TXT, hybrid search, Slack and ticket creation follow once we can evaluate this workflow.

### How will we know it works?

Use two test organizations. Acme's handbook says 10 days on page 7. Birch's says 5 days on page 3. Add a restricted HR memo to Acme and give it a distinctive phrase.

| Scenario | Observable outcome |
| --- | --- |
| An Acme employee asks about carryover | The answer says 10 days. The citation opens the correct version on page 7 and shows the supporting passage. |
| A Birch employee asks the same question | The answer says 5 days and links to page 3 of Birch's handbook. |
| An employee searches for the restricted phrase | The restricted memo stays out of retrieved results, model input, answers and citations. Opening its source directly is denied. |
| Neither handbook covers relocation | The assistant says it lacks enough evidence. It gives no invented policy or citation. |
| A PDF contains only scanned images | The upload status explains that text extraction failed. The document never becomes searchable. |

Record whether employees reach the correct source and how long it takes with and without the assistant. This measures the business outcome. API latency alone cannot tell us whether employees saved time.

### How much traffic should the design handle?

Assume 1,000 employees, 5 questions per employee per workday and an 8-hour workday.

- Daily questions = 1,000 × 5 = 5,000.
- Average questions per second during work = 5,000 ÷ 28,800 ≈ 0.17.
- A hypothetical peak of 10 times the average gives about 1.7 questions per second.
- At 4 seconds per answer on average, that sustained peak implies about 7 requests in progress on average (arrival rate × time in system).

Start a load test near 2 questions per second and include a burst. Measure time to first token, completion time, errors and provider throttling. These estimates say nothing about upload volume or PDF size. Measure those separately before sizing workers.

### Where does the work happen?

```mermaid
flowchart LR
    U[Browser] --> A[FastAPI]
    A -->|Store original| S[Private file storage]
    A -->|Queue version ID| Q[Task queue]
    Q --> W[Ingestion worker]
    W -->|Read PDF| S
    W -->|Write passages and embeddings| D[(PostgreSQL + pgvector)]
    A -->|Find permitted passages| D
    A -->|Question and permitted excerpts| L[Groq]
    L -->|Draft answer and passage IDs| A
```

**Publishing a document.** FastAPI checks upload permissions, stores the file and records its version. The worker extracts text page by page, splits it into passages and computes embeddings. An embedding is a list of numbers representing the meaning of a passage. The worker marks the version ready once indexing succeeds. The user can check progress while it runs.

**Answering a question.** FastAPI identifies the employee and their organization, computes the question embedding and searches permitted, published passages for similar meaning. The model receives the question and selected evidence. The server checks returned passage IDs against that evidence and builds links from stored metadata. Opening a link checks access again. A valid passage ID proves the passage exists. We must separately check whether it supports the claim.

**External data boundary.** Use synthetic documents for the pilot. Before using customer data, establish which excerpts may leave the organization, which provider is approved and how long data may be retained.

### First decision record

Keep the API and worker in one Python project with separate entry points. A long PDF may take much longer to index than a browser request should wait. A queue lets the worker process it independently and retry after failure. The cost is that we must track job status, handle repeated deliveries and recover jobs that were recorded but never queued.

Start with dense search as the baseline. Save the questions and expected passages before adding BM25 and reranking so we can measure the effect of each change.

### Open review

HR uploads version 2, reducing carryover from 10 days to 5. The worker crashes halfway through indexing. Version 1 is still stored. Decide what employees should see, what fact HR must clarify, and how to test your decision. Then consider what changes if HR explicitly withdraws version 1.
