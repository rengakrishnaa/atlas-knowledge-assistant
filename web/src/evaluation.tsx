import { useEffect, useState, useRef } from "react";
import {
  Download,
  ChevronLeft,
  ChevronRight,
  X,
  ArrowDownWideNarrow,
  Search,
  Check,
  Info,
} from "lucide-react";
import "./evaluation.css";

const retrievalMetrics = [
  [
    "answer_relevancy",
    "Answer relevancy",
    "Similarity between the question and one question generated from the answer. A high score can still hide a factual error.",
  ],
  [
    "context_precision",
    "Context precision",
    "Average precision over ranked passages with exact reference matches. Relevant passages in earlier positions score higher.",
  ],
  [
    "context_recall",
    "Context recall",
    "Share of the required source passages retrieved, counting missing evidence as zero.",
  ],
] as const;
const generationMetrics = [
  retrievalMetrics[0],
  [
    "faithfulness",
    "Faithfulness",
    "Mean fraction of factual claims supported by cited passages. Only generated answers to answerable questions count. Abstentions receive no score.",
  ],
  [
    "citation_recall",
    "Citation recall",
    "Mean share of expected passages actually cited per answerable question. Missed answers receive zero.",
  ],
] as const;
type Metric = (typeof retrievalMetrics | typeof generationMetrics)[number][0];
type Case = {
  id: string;
  kind: string;
  question: string;
  reference: string | null;
  expected: string[];
  answer: string;
  retrieved: string[];
  cited: string[];
  ms: number | null;
  reused?: boolean;
  search_query?: string;
  tokens: number;
  generator: string;
  judge?: string;
  relevancy_batch_size?: number;
  reverse_question?: string;
  mode: string;
  scores: Partial<Record<Metric, number>>;
  audit?: {
    model: string;
    score: number;
    claims: { text: string; evidence: string[]; review?: boolean }[];
  };
};
type Report = {
  created: string;
  judge: string;
  generator: string;
  strictness: number;
  sources: Record<string, string>;
  questions: Case[];
};
type Runs = {
  baseline: Report;
  control: Report;
  optimized: Report;
  generation?: { before: Report; after: Report };
  partial?: {
    after: Report;
    calibration: {
      summary: {
        correct: number;
        total: number;
        false_accepts: number;
        enabled: boolean;
      };
      entries: Record<
        string,
        { question: string; policy: string | string[]; claim: string }
      >;
      verdicts: Record<string, boolean>;
      labels: Record<string, boolean>;
    };
  };
  grounding?: {
    model: string;
    checks: { id: string; mode: string; citations: unknown[] }[];
  }[];
};

function Delta({ before, after }: { before?: number; after?: number }) {
  if (before == null || after == null) return null;
  const d = after - before;
  return (
    <span className={"delta " + (d > 0 ? "gain" : d < 0 ? "loss" : "")}>
      {d > 0 ? "+" : ""}
      {d.toFixed(4)}
    </span>
  );
}

function format(v?: number, digits = 3) {
  return v == null ? "—" : v.toFixed(digits);
}
function mean(rows: Case[], k: Metric) {
  const vals = rows.flatMap((r) => r.scores[k] ?? []);
  return {
    n: vals.length,
    value: vals.length
      ? vals.reduce((a, b) => a + b, 0) / vals.length
      : undefined,
  };
}
function outcome(r: Case) {
  if (!r.expected.length)
    return r.mode === "abstained" ? "Correct abstention" : "Unexpected answer";
  if (r.mode === "abstained") return "Missed answer";
  if (r.mode === "partial") return "Partial answer";
  if ((r.scores.faithfulness ?? 1) < 1) return "Unsupported claim";
  if ((r.scores.context_recall ?? 0) < 1) return "Missing evidence";
  if (r.expected.some((k) => !r.cited.includes(k))) return "Check citations";
  if ((r.scores.answer_relevancy ?? 0) < 0.75) return "Low relevancy";
  if ((r.scores.context_precision ?? 0) < 1) return "Check ranking";
  return "Answered";
}
function flagged(r: Case) {
  return !["Answered", "Correct abstention"].includes(outcome(r));
}
function download(report: Report | Runs) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(
    new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }),
  );
  a.download = "atlas-evaluation.json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function Claims({ row, sources }: { row: Case; sources: Report["sources"] }) {
  if (!row.audit) return null;
  return (
    <details className="ev-claims" open={row.audit.score < 1}>
      <summary>
        Claim verification ·{" "}
        {row.audit.claims.filter((c) => c.evidence.length).length}/
        {row.audit.claims.length} supported
      </summary>
      <div className="ev-meta">{row.audit.model} · Cited passages only</div>
      {row.audit.claims.map((claim, i) => (
        <div className="passage" key={i}>
          <b>{claim.text}</b>
          {!claim.evidence.length && (
            <p className="ev-miss">
              First check · Unsupported
              {claim.review !== undefined &&
                (claim.review
                  ? " · Second review · Supported"
                  : " · Second review · Unsupported")}
            </p>
          )}
          {claim.evidence.map((id) => (
            <p key={id}>
              {id} · {sources[id]}
            </p>
          ))}
        </div>
      ))}
    </details>
  );
}
function Evidence({
  row,
  generation,
  previous,
  sources,
  close,
}: {
  row: Case;
  generation: boolean;
  previous?: Case;
  sources: Report["sources"];
  close: () => void;
}) {
  const metrics = generation ? generationMetrics : retrievalMetrics;
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    ref.current?.showModal();
  }, []);
  return (
    <dialog
      ref={ref}
      className="evidence"
      onCancel={close}
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div>
        <div className="ev-flex">
          <b>
            {row.id} · {row.kind}
          </b>
          <button aria-label="Close details" onClick={close}>
            <X />
          </button>
        </div>
        <h2>{row.question}</h2>
        {previous && (
          <>
            <h3>Search expansion</h3>
            <p>
              {row.search_query === row.question
                ? "Original wording"
                : row.search_query?.slice(row.question.length + 3)}
            </p>
            <h3>Before</h3>
            <p>{previous.answer}</p>
            <Claims row={previous} sources={sources} />
            <div className="ev-meta">
              {generation && (
                <>
                  Generator · {previous.generator}{" "}
                  {previous.judge && " · Relevancy judge · " + previous.judge}
                  <br />
                  Cited · {previous.cited.join(" · ") || "None"}
                  <br />
                </>
              )}
              Ranked passages · {previous.retrieved.join(" → ") || "None"}
            </div>
            <h3>Before → after</h3>
          </>
        )}
        <div className="ev-scores">
          {metrics.map(([k, label]) => (
            <div key={k}>
              {label}
              {previous && <div>{format(previous.scores[k])} →</div>}
              <strong>{format(row.scores[k])}</strong>
            </div>
          ))}
        </div>
        <h3>{previous ? "After" : "Atlas answer"}</h3>
        <p>{row.answer}</p>
        <Claims row={row} sources={sources} />
        <div className="ev-meta">
          {row.reused
            ? "Reused identical input"
            : (row.ms != null ? row.ms + " ms · " : "") +
              row.tokens +
              " generation tokens"}{" "}
          · {row.cited.length} citations
          <br />
          {row.tokens || row.reused
            ? "Generator · " + row.generator
            : "No generation call"}
          {row.judge && (
            <>
              <br />
              Judge · {row.judge}
              {row.relevancy_batch_size && (
                <>
                  <br />
                  Reverse question · Batch of {row.relevancy_batch_size} ·{" "}
                  {row.reverse_question}
                </>
              )}
            </>
          )}
        </div>
        <h3>Reference evidence</h3>
        <p>
          {row.reference ??
            "No supporting policy. Atlas should decline to answer."}
        </p>
        {row.expected
          .filter((k) => !row.retrieved.includes(k))
          .map((k) => (
            <p key={k} className="ev-miss">
              Missing · {k}
            </p>
          ))}
        <h3>Retrieved passages · {row.retrieved.length}</h3>
        {row.retrieved.map((id, i) => (
          <div className="passage" key={id}>
            <b>
              #{i + 1} · {id.replace(":", " · Line ")}
            </b>
            {row.expected.includes(id) && <em>Expected</em>}
            {row.cited.includes(id) && <em>Cited</em>}
            <p>{sources[id]}</p>
          </div>
        ))}
      </div>
    </dialog>
  );
}
export function Evaluation({ api }: { api: (path: string) => Promise<Runs> }) {
  const [runs, set] = useState<Runs>(),
    [view, V] = useState<
      "compare" | "baseline" | "optimized" | "generation" | "partial"
    >("compare"),
    [matched, M] = useState(false),
    [error, fail] = useState(""),
    [kind, K] = useState("All"),
    [query, Q] = useState(""),
    [filter, F] = useState("All outcomes"),
    [sort, S] = useState("id"),
    [page, P] = useState(0),
    [selected, open] = useState<Case>();
  useEffect(() => {
    api("evaluation?compare=true")
      .then(set)
      .catch((e) => fail(e.message));
  }, [api]);
  if (!runs) return <p>{error || "Loading evaluation…"}</p>;
  const partial = view === "partial";
  const calibration = runs.partial?.calibration;
  const generation = view === "generation" || partial;
  const comparing = view === "compare" || generation;
  const metrics = generation ? generationMetrics : retrievalMetrics;
  const data = partial
    ? runs.partial!.after
    : generation
      ? runs.generation!.after
      : view === "baseline"
        ? runs.baseline
        : runs.optimized;
  const before = partial
    ? runs.generation!.after
    : generation
      ? runs.generation!.before
      : matched
        ? runs.control
        : runs.baseline;
  const byId = new Map(before.questions.map((r) => [r.id, r]));
  const changed = (r: Case) =>
    generation
      ? r.retrieved.join("|") !== byId.get(r.id)!.retrieved.join("|")
      : r.reused === false;
  const improved = (r: Case) =>
    retrievalMetrics
      .slice(1)
      .some(
        ([key]) => (r.scores[key] ?? 0) > (byId.get(r.id)?.scores[key] ?? 0),
      );
  const regressed = (r: Case) =>
    retrievalMetrics
      .slice(1)
      .some(
        ([key]) => (r.scores[key] ?? 0) < (byId.get(r.id)?.scores[key] ?? 0),
      );
  const all = data.questions,
    types = [...new Set(all.map((r) => r.kind))],
    cases = all.filter((r) => kind === "All" || r.kind === kind);
  const unknown = cases.filter((r) => !r.expected.length);
  const priorCases = cases.map((r) => byId.get(r.id)!);
  const paired = cases.filter(
    (r) =>
      r.scores.answer_relevancy != null &&
      byId.get(r.id)?.scores.answer_relevancy != null,
  );
  const generatorChanged = (r: Case) =>
    r.generator !== byId.get(r.id)!.generator;
  const judgeChanged = (r: Case) =>
    !!r.judge && r.judge !== byId.get(r.id)!.judge;
  const matchedAnswers = paired.filter(
    (r) =>
      !changed(r) &&
      !generatorChanged(r) &&
      !judgeChanged(r) &&
      !r.relevancy_batch_size,
  );
  const answerable = cases.filter((r) => r.expected.length);
  const answered = (r: Case) => r.expected.length > 0 && r.mode !== "abstained";
  const worsened = (r: Case) =>
    (r.scores.faithfulness ?? 1) < (byId.get(r.id)?.scores.faithfulness ?? 0);
  const checks: Record<string, (r: Case) => boolean> = {
    "Missed answer": (r) => outcome(r) === "Missed answer",
    "Unsupported claim": (r) => (r.scores.faithfulness ?? 1) < 1,
    "Lower faithfulness": worsened,
    "Changed context": changed,
    "Generator changed": generatorChanged,
    "Relevancy judge changed": judgeChanged,
    "Batched relevancy": (r) => !!r.relevancy_batch_size,
  };
  if (partial) {
    checks["Partial answer"] = (r) => r.mode === "partial";
    checks["Judge disagreement"] = (r) =>
      !!r.audit?.claims.some((c) => c.review === true);
  }
  const auditFilters = partial
    ? ["Partial answer", "Missed answer", "Judge disagreement"]
    : Object.keys(checks);
  const priorUnknown = priorCases.filter(
    (r) => !r.expected.length && r.mode === "abstained",
  ).length;
  const refused = unknown.filter((r) => r.mode === "abstained").length;
  const rows = cases.filter(
    (r) =>
      (filter === "All outcomes" ||
        checks[filter]?.(r) ||
        (filter === "Better retrieval" && improved(r)) ||
        (filter === "Worse retrieval" && regressed(r)) ||
        (filter === "Needs review" ? flagged(r) : outcome(r) === filter)) &&
      [r.id, r.question, r.answer, ...r.expected]
        .join(" ")
        .toLowerCase()
        .includes(query.toLowerCase()),
  );
  if (sort !== "id")
    rows.sort(
      (a, b) =>
        (a.scores[sort as Metric] ?? 2) - (b.scores[sort as Metric] ?? 2),
    );
  const size = 10,
    start = page * size;
  return (
    <div className="ev">
      <div className="ev-flex">
        <div>
          <b>Synthetic benchmark · {all.length} questions</b>
          <p>
            {new Date(data.created).toLocaleDateString(undefined, {
              year: "numeric",
              month: "short",
              day: "numeric",
            })}{" "}
            · {data.generator.split(", ").length} generation models · RAGAS
            0.2.15
          </p>
        </div>
        <button
          className="outline"
          onClick={() => download(comparing ? runs : data)}
        >
          <Download />
          Export JSON
        </button>
      </div>
      <div className="ev-switch">
        <div>
          {(["compare", "baseline", "optimized"] as const).map((name, i) => (
            <button
              key={name}
              aria-pressed={view === name}
              onClick={() => {
                V(name);
                S("id");
                P(0);
                F("All outcomes");
                Q("");
              }}
            >
              {["Compare", "Before", "After"][i]}
            </button>
          ))}
        </div>
        {runs.generation && (
          <button
            aria-pressed={view === "generation"}
            onClick={() => {
              V("generation");
              P(0);
              Q("");
              S("id");
              F("All outcomes");
              K("All");
            }}
          >
            Generation fix
          </button>
        )}
        {runs.partial && (
          <button
            aria-pressed={partial}
            onClick={() => {
              V("partial");
              P(0);
              Q("");
              S("id");
              F("All outcomes");
              K("All");
            }}
          >
            Partial answers
          </button>
        )}
        {view === "compare" && (
          <select
            aria-label="Comparison baseline"
            value={matched ? "control" : "baseline"}
            onChange={(e) => M(e.target.value === "control")}
          >
            <option value="baseline">Before · Original run</option>
            <option value="control">Before · Matched model replay</option>
          </select>
        )}
      </div>
      <div className="ev-tabs">
        {["All", ...types].map((t) => (
          <button
            key={t}
            aria-pressed={kind === t}
            onClick={() => {
              K(t);
              P(0);
              F("All outcomes");
              Q("");
            }}
          >
            {t}{" "}
            <span>
              {t === "All"
                ? all.length
                : all.filter((r) => r.kind === t).length}
            </span>
          </button>
        ))}
      </div>
      <div className="ev-grid">
        {metrics.map(([k, label, info]) => {
          const { value, n } = mean(cases, k);
          const prior = mean(priorCases, k);
          return (
            <div key={k}>
              <div className="ev-flex">
                {label}
                <span title={info}>
                  <Info />
                </span>
              </div>
              <strong className={comparing ? "compare-value" : ""}>
                {comparing && <small>{format(prior.value, 4)} → </small>}
                {format(value, comparing ? 4 : 3)}
              </strong>
              <div className="ev-track">
                <div style={{ width: Math.max(0, (value ?? 0) * 100) + "%" }} />
              </div>
              <div className="ev-meta">
                {comparing && <Delta before={prior.value} after={value} />}
                {comparing && prior.n !== n ? prior.n + " → " : ""}
                {n} scored
              </div>
            </div>
          );
        })}
        <div>
          <div className="ev-flex">
            Correct abstentions
            <Check />
          </div>
          <strong>
            {comparing && unknown.length > 0 && (
              <small>{priorUnknown} → </small>
            )}
            {unknown.length ? refused + " / " + unknown.length : "—"}
          </strong>
          <div className="ev-track">
            <div
              style={{
                width:
                  (unknown.length ? (refused / unknown.length) * 100 : 0) + "%",
              }}
            />
          </div>
          <div className="ev-meta">Unsupported questions</div>
        </div>
      </div>
      {generation && (
        <div className="ev-summary ev-audit">
          <h3>
            Answerable questions · {priorCases.filter(answered).length} →{" "}
            {cases.filter(answered).length} of {answerable.length} answered
          </h3>
          <div>
            {auditFilters.map((name) => (
              <button
                key={name}
                aria-pressed={filter === name}
                onClick={() => {
                  P(0);
                  Q("");
                  F(filter === name ? "All outcomes" : name);
                }}
              >
                <b>{cases.filter(checks[name]).length}</b>
                {name}
              </button>
            ))}
          </div>
          {partial && calibration ? (
            <>
              <p>
                {answerable.filter((r) => r.mode === "groq").length} full ·{" "}
                {answerable.filter((r) => r.mode === "partial").length} partial
                · {answerable.filter((r) => r.mode === "abstained").length}{" "}
                missed. Replay uses the prior ranked passages and first-pass
                decisions. Only eligible refusals received a new Groq call.
                Partial answers are checked verbatim against their cited
                passages.
              </p>
              <details>
                <summary>
                  Judge calibration · {calibration.summary.correct}/
                  {calibration.summary.total} controls correct ·{" "}
                  {calibration.summary.false_accepts} false accepts
                </summary>
                <p>
                  The same independent model applied a second rubric to flagged
                  claims and blinded, author-labeled controls.{" "}
                  {calibration.summary.enabled
                    ? "Disagreements are shown for human review. Original faithfulness scores are preserved."
                    : "Controls failed. Second opinions are disabled."}
                </p>
                {Object.entries(calibration.labels).map(([id, label]) => {
                  const entry = calibration.entries[id];
                  return (
                    <div className="passage" key={id}>
                      <b>{entry.question}</b>
                      <p>{entry.policy}</p>
                      <p>Claim · {entry.claim}</p>
                      <p>
                        Expected · {label ? "Supported" : "Unsupported"} · Judge
                        ·{" "}
                        {calibration.verdicts[id] ? "Supported" : "Unsupported"}
                      </p>
                    </div>
                  );
                })}
              </details>
            </>
          ) : (
            <p>
              Before uses the optimized retrieval run. After uses fresh answers.{" "}
              {all.some((r) => generatorChanged(r) || judgeChanged(r)) &&
                "Some questions used different models. "}
              GPT-OSS-120B checks claims against cited passages only. Review
              flagged claims in context. Abstentions are excluded from
              faithfulness and relevancy.
            </p>
          )}
          {!partial && matchedAnswers.length > 0 && (
            <p>
              Answered both times with identical ranked passages, generator and
              individual relevancy scoring by the same judge ·{" "}
              {matchedAnswers.length} questions
              {generationMetrics.slice(0, 2).map(([key, name]) => (
                <span key={key}>
                  {" "}
                  · {name}{" "}
                  {format(
                    mean(
                      matchedAnswers.map((r) => byId.get(r.id)!),
                      key,
                    ).value,
                    4,
                  )}
                  {" → "}
                  {format(mean(matchedAnswers, key).value, 4)}
                </span>
              ))}
            </p>
          )}
        </div>
      )}
      {view === "compare" && (
        <div className="ev-summary">
          <div>
            {(
              [
                "Changed context",
                "Better retrieval",
                "Worse retrieval",
              ] as const
            ).map((name, i) => (
              <button
                key={name}
                aria-pressed={filter === name}
                onClick={() => {
                  P(0);
                  Q("");
                  F(filter === name ? "All outcomes" : name);
                }}
              >
                <b>{cases.filter([changed, improved, regressed][i]).length}</b>{" "}
                {name}
              </button>
            ))}
          </div>
          <p>
            {matched
              ? "Changed inputs replayed with Qwen on both sides."
              : "Original answers used mixed models. Select matched replay to control for this."}{" "}
            Identical inputs reuse saved answers and relevancy scores.{" "}
            {paired.length > 0 && (
              <>
                Relevancy on {paired.length} shared answers ·{" "}
                {format(
                  mean(
                    paired.map((r) => byId.get(r.id)!),
                    "answer_relevancy",
                  ).value,
                )}{" "}
                → {format(mean(paired, "answer_relevancy").value)}.
              </>
            )}
          </p>
        </div>
      )}
      {view === "compare" && runs.grounding?.length && (
        <details>
          <summary>After the generation fix · Unsupported questions</summary>
          <p>
            Separate API replay across all categories. The retrieval comparison
            above retains the original answers, including the unrelated home
            internet citation for the mobile subscription question (Q110).
          </p>
          {runs.grounding.map(({ model, checks }) => {
            const rows = checks.filter((r) => r.id.startsWith("Q"));
            const missed = rows.filter(
              (r) => r.mode !== "abstained" || r.citations.length > 0,
            );
            return (
              <p key={model}>
                <b>{model}</b> · {rows.length - missed.length} / {rows.length}{" "}
                abstained without citations
                {missed.length > 0 &&
                  " · Review " + missed.map((r) => r.id).join(", ")}
              </p>
            );
          })}
        </details>
      )}
      <details>
        <summary>How to read these results</summary>
        <p>
          These scores cover the selected category in a separate synthetic
          corpus. Question search and outcome filters affect only the table. A
          dash means the metric does not apply.
        </p>
        {metrics.map(([k, label, desc]) => (
          <p key={k}>
            <b>{label}. </b>
            {desc}
          </p>
        ))}
        <p>
          Generation · {data.generator}
          <br />
          Relevancy judge · {data.judge}
          <br />
          Model assignments are shown per question. This is a mixed run, not a
          head-to-head model comparison.
        </p>
        <p>
          RAGAS 0.2.15 · BGE-small · {data.strictness} reverse question per
          supported answer. Review flags include relevancy below 0.75, imperfect
          ranking or recall, a missing expected citation, or an unexpected
          answer or refusal. Flags are prompts for human review.
          {generation &&
            " Faithfulness is a separate claim audit. Unsupported claims are flagged for review."}
        </p>
      </details>
      {kind === "All" && (
        <div className="ev-breakdown">
          <div className="ev-flex">
            <h3>Performance by question type</h3>
            <span className="ev-meta">Mean score</span>
          </div>
          <div className="ev-chart">
            {metrics.map(([key, name]) => (
              <div key={key}>
                <b>{name}</b>
                {types
                  .filter((t) => t !== "Unsupported")
                  .map((t) => {
                    const avg = mean(
                      all.filter((r) => r.kind === t),
                      key,
                    );
                    return (
                      <button
                        title={avg.n + " scored · View " + t}
                        key={t}
                        onClick={() => {
                          K(t);
                          P(0);
                          F("All outcomes");
                          Q("");
                        }}
                      >
                        <span>{t}</span>
                        <div className="ev-track">
                          <div
                            style={{
                              width: Math.max(0, avg.value ?? 0) * 100 + "%",
                            }}
                          />
                        </div>
                        {format(avg.value)}
                      </button>
                    );
                  })}
              </div>
            ))}
          </div>
        </div>
      )}
      <div className="ev-flex">
        <h3>Question review</h3>
        <button
          className="ev-warning"
          onClick={() => {
            P(0);
            F(filter === "Needs review" ? "All outcomes" : "Needs review");
          }}
        >
          {filter === "Needs review"
            ? "Show all outcomes"
            : cases.filter(flagged).length + " need review"}
        </button>
      </div>
      <div className="ev-controls">
        <label>
          <Search />
          <input
            aria-label="Search questions"
            placeholder="Search questions or sources"
            value={query}
            onChange={(e) => {
              Q(e.target.value);
              P(0);
            }}
          />
        </label>
        <select
          aria-label="Outcome"
          value={filter}
          onChange={(e) => {
            F(e.target.value);
            P(0);
          }}
        >
          {[
            ...new Set([
              "All outcomes",
              "Needs review",
              ...(generation
                ? auditFilters
                : comparing
                  ? ["Changed context", "Better retrieval", "Worse retrieval"]
                  : []),
              ...new Set(all.map(outcome)),
            ]),
          ].map((x) => (
            <option key={x}>{x}</option>
          ))}
        </select>
        <label>
          <ArrowDownWideNarrow />
          <select
            aria-label="Sort questions"
            value={sort}
            onChange={(e) => {
              S(e.target.value);
              P(0);
            }}
          >
            <option value="id">Question order</option>
            {metrics.map(([k, name]) => (
              <option key={k} value={k}>
                Lowest {name.toLowerCase()}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="ev-table">
        <div className="ev-line ev-heading">
          <span>Question</span>
          <span>Relevancy</span>
          <span>{generation ? "Faithfulness" : "Precision"}</span>
          <span>{generation ? "Citations" : "Recall"}</span>
          <span>Outcome</span>
        </div>
        {rows.slice(start, start + size).map((r) => (
          <button className="ev-line" key={r.id} onClick={() => open(r)}>
            <div>
              <div className="ev-meta">
                {r.id} · {r.kind}
                {comparing && changed(r) && " · Updated"}
              </div>
              {r.question}
            </div>
            {metrics.map(([k, name]) => (
              <div key={k} className="ev-num" title={name}>
                {format(r.scores[k])}
                {comparing && r.scores[k] !== byId.get(r.id)?.scores[k] && (
                  <div className="ev-meta">
                    was {format(byId.get(r.id)?.scores[k])}
                  </div>
                )}
              </div>
            ))}
            <div className="ev-flex">
              <em className={flagged(r) ? "ev-warning" : ""}>{outcome(r)}</em>
              <ChevronRight />
            </div>
          </button>
        ))}
        {!rows.length && <p>No questions match your filters.</p>}
      </div>
      <div className="ev-pages">
        {rows.length ? start + 1 : 0}–{Math.min(start + size, rows.length)} of{" "}
        {rows.length}
        <button
          aria-label="Previous page"
          disabled={!page}
          onClick={() => P(page - 1)}
        >
          <ChevronLeft />
        </button>
        <button
          aria-label="Next page"
          disabled={start + size >= rows.length}
          onClick={() => P(page + 1)}
        >
          <ChevronRight />
        </button>
      </div>
      {selected && (
        <Evidence
          generation={generation}
          row={selected}
          previous={comparing ? byId.get(selected.id) : undefined}
          sources={data.sources}
          close={() => open(undefined)}
        />
      )}
    </div>
  );
}
