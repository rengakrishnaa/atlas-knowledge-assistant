import { useState, useEffect, useRef, FormEvent } from "react";
import { createRoot } from "react-dom/client";
import {
  Layers,
  ArrowUp,
  ArrowRight,
  Plus,
  MessageSquare,
  Library,
  ChartNoAxesColumn,
  Users,
  LogOut,
  FileText,
  Upload,
  Trash2,
  ThumbsUp,
  ThumbsDown,
  X,
  Search,
  Menu,
  Download,
  ChevronRight,
  RotateCcw,
  Ticket,
  Copy,
  ShieldCheck,
  ClipboardCheck,
  BookOpen,
  Clock3,
} from "lucide-react";
import "@fontsource-variable/inter";
import "./style.css";
import { Evaluation } from "./evaluation";

type User = {
  email: string;
  role: string;
  dept: string;
  id: string;
  active: boolean;
  workspace: string;
  models: boolean;
  groq: boolean;
  jira: boolean;
};
type Doc = {
  id: string;
  name: string;
  state: string;
  dept: string;
  version: number;
  active: boolean;
  count: number;
  error: string;
  created: number;
};
type Ref = {
  id: string;
  doc: string;
  name: string;
  page: number;
  version: number;
  text: string;
};
type Turn = {
  id: string;
  thread: string;
  question: string;
  answer: string;
  refs: Ref[];
  rating: number;
  stats: { ms: number; mode: string; tokens: number; trace_id?:string };
};
type Metrics = {
  input_tokens:number;
  output_tokens:number;
  cached_tokens:number;
  calls:number;
  cost_usd:number|null;
  unpriced:number;
  priced:number;
  latencies: Record<string,{n:number;p50:number;p95:number}>;
  questions: number;
  tokens: number;
  p95: number;
  helpful: number;
  unanswered: number;
  audit: { id: string; actor: string; action: string; created: number }[];
};
function Monitoring({data,refresh}:{data:Metrics;refresh:()=>void}) {
  const labels:Record<string,string>={ms:"Answer total", retrieval_ms:"Retrieval",embedding_ms:"Embedding",rerank_ms:"Reranking",generation_ms:"Generation",primary_ms:"Primary call",recovery_ms:"Recovery call"};
  const rows=Object.entries(data.latencies);
  const scale=Math.max(1,...rows.map(([,v])=>v.p95));
  const known=data.input_tokens+data.output_tokens;
  const number=(n:number)=>n.toLocaleString();
  const money=data.cost_usd==null?"Unavailable":data.cost_usd===0?"$0.00":data.cost_usd<0.000001?"< $0.000001":"$"+data.cost_usd.toFixed(6);
  return <div className="monitor">
    <div className="monitor-head"><p>Retained conversations in this workspace</p><button className="outline" onClick={refresh}><RotateCcw/> Refresh</button></div>
    <div className="monitor-kpis">
      <div>Questions<strong>{number(data.questions)}</strong><small>{data.unanswered} unanswered · {data.helpful} helpful</small></div>
      <div>Answer p95<strong>{data.questions?number(data.p95)+" ms":"—"}</strong><small>95th percentile</small></div>
      <div>Total tokens<strong>{number(data.tokens)}</strong><small>{data.calls} recorded model calls</small></div>
      <div>Estimated cost · USD<strong>{money}</strong><small>{data.priced} priced turns · {data.unpriced} unpriced</small></div>
    </div>
    <div className="monitor-panel">
      <h3>Latency by stage</h3>
      {rows.length ? <><div className="timing"><b>Stage</b><b>Turns</b><b>p50</b><b>p95</b></div>
      {rows.map(([key,v])=><div key={key} className="timing">
        <div>{labels[key] || key}<i style={{width:100*v.p95/scale+"%"}}/></div>
        <div>{v.n}</div><div>{number(v.p50)} ms</div><div>{number(v.p95)} ms</div>
      </div>)}</>:<p>Ask a question to collect timings.</p>}
      <p>Retrieval includes embedding and reranking. Generation includes both model calls. Each row counts only turns with that measurement.</p>
    </div>
    <div className="monitor-panel">
      <h3>Token usage</h3>
      <div className="token-track"><i style={{width:(known?100*data.input_tokens/known:0)+"%"}}/><i style={{width:(known?100*data.output_tokens/known:0)+"%"}}/></div>
      <div className="token-key"><b>Input · {number(data.input_tokens)}</b><b>Output · {number(data.output_tokens)}</b></div>
      <p>{number(data.cached_tokens)} cached input tokens. {number(Math.max(0,data.tokens-known))} tokens without a breakdown. Cost estimates exclude unpriced turns and use the configured rates at request time.</p>
    </div>
  </div>
}
let token = "",
  refresh: Promise<void> | null = null;
async function api(
  path: string,
  method = "GET",
  body?: unknown,
  retry = true,
): Promise<any> {
  const form = body instanceof FormData;
  const r = await fetch("/api/" + path, {
    method,
    headers: {
      "X-Atlas": "1",
      ...(token ? { Authorization: "Bearer " + token } : {}),
      ...(!form && body ? { "Content-Type": "application/json" } : {}),
    },
    body: form ? body : JSON.stringify(body),
  });
  if (r.status === 401 && retry && !path.startsWith("auth/")) {
    refresh ??= api("auth/refresh", "POST")
      .then((v) => {
        token = v.token;
      })
      .finally(() => (refresh = null));
    await refresh;
    return api(path, method, body, false);
  }
  if (!r.ok) {
    const e = await r.json().catch(() => ({}));
    throw Error(
      typeof e.detail === "string"
        ? e.detail
        : e.detail?.[0]?.msg || "Request failed (" + r.status + ")",
    );
  }
  return r.headers.get("content-type")?.includes("octet-stream")
    ? r.blob()
    : r.json();
}
const date = (t: number) =>
  new Date(t * 1000).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
const demo = {
  email: "demo@acme.test",
  password: "atlas-demo-2026",
  slug: "acme",
};
function Brand() {
  return (
    <div className="brand">
      <i>
        <Layers />
      </i>
      Atlas
    </div>
  );
}
function App() {
  const [me, M] = useState<User>(),
    [ready, R] = useState(false),
    [demoOn, D] = useState(false),
    [register, B] = useState(false),
    [error, E] = useState(""),
    [loading, L] = useState(false);
  async function sign(data: object, action: string) {
    L(true);
    E("");
    try {
      token = (await api("auth/" + action, "POST", data)).token;
      M(await api("me"));
    } catch (e) {
      E((e as Error).message);
    } finally {
      L(false);
      R(true);
    }
  }
  useEffect(() => {
    api("health").then((v) => {
      if(v.showcase) {
        M({email:"Guest visitor",role:"visitor",dept:"Demo",workspace:"Atlas demo",id:"guest",active:true,models:false,groq:false,jira:false});
        R(true);
      } else {
        D(v.demo);
        sign({}, "refresh").then(() => E(""));
      }
    }).catch(()=>{E("Could not reach Atlas. Refresh to retry.");R(true)});
  }, []);
  if (!ready) return <div className="center">Opening Atlas…</div>;
  if (me)
    return (
      <Workspace
        me={me}
        exit={async () => {
          await api("auth/logout", "POST");
          token = "";
          M(undefined);
        }}
      />
    );
  return (
    <div className="center">
      <form
        className="login"
        onSubmit={(e) => {
          e.preventDefault();
          sign(
            Object.fromEntries(new FormData(e.currentTarget)),
            register ? "register" : "login",
          );
        }}
      >
        <Brand />
        <h1>{register ? "Create a workspace" : "Welcome back"}</h1>
        <p>Search your team’s documents and check every source.</p>
        <label>
          Workspace ID
          <input
            name="slug"
            pattern="[a-z0-9\-]{2,50}"
            placeholder="acme"
            required
          />
        </label>
        <label>
          Work email
          <input
            name="email"
            type="email"
            placeholder="you@company.com"
            required
          />
        </label>
        <label>
          Password
          <input
            name="password"
            type="password"
            minLength={10}
            required
            placeholder="At least 10 characters"
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <button disabled={loading} className="primary">
          {register ? "Create workspace" : "Sign in"} <ArrowRight />
        </button>
        {demoOn && (
          <button
            type="button"
            className="outline"
            disabled={loading}
            onClick={() => sign(demo, "login")}
          >
            Explore demo workspace
          </button>
        )}
        <button type="button" onClick={() => B(!register)}>
          {register ? "Already a member? Sign in" : "Create a workspace"}
        </button>
      </form>
    </div>
  );
}
function Workspace({ me, exit }: { me: User; exit: () => void }) {
  const visitor=me.role==="visitor";
  const admin = ["admin", "owner"].includes(me.role);
  const [tab, T] = useState(
      (visitor || admin) && location.hash === "#evaluation" ? "Evaluation" : "Assistant",
    ),
    [docs, D] = useState<Doc[]>([]),
    [history, H] = useState<Turn[]>([]),
    [thread, I] = useState(""),
    [q, Q] = useState(""),
    [busy, B] = useState(""),
    [notice, N] = useState(""),
    [ref, F] = useState<Ref>(),
    [menu, U] = useState(false),
    [search, S] = useState(""),
    [dept, P] = useState("All"),
    [members, A] = useState<User[]>([]),
    [metrics, G] = useState<Metrics>();
  const bottom = useRef<HTMLDivElement>(null),
    upload = useRef<HTMLInputElement>(null);
  const writer = !visitor && me.role !== "employee";
  const turns = history.filter((t) => t.thread === thread).reverse();
  const threads = [...new Set(history.map((t) => t.thread))];
  const nav = [
    ["Assistant", MessageSquare],
    ["Library", Library],
    ...(visitor ? [["Evaluation", ClipboardCheck]]:[]),
    ...(admin
      ? [
          ["Members", Users],
          ["Analytics", ChartNoAxesColumn],
          ["Evaluation", ClipboardCheck],
        ]
      : []),
  ] as [string, typeof Users][];
  const load = async () => {
    D(await api("documents"));
    if (!visitor) H(await api("history"));
    if (tab === "Members") A(await api("members"));
    if (tab === "Analytics") G(await api("metrics"));
  };
  async function run(fn: () => Promise<void>) {
    N("");
    try {
      await fn();
    } catch (e) {
      N((e as Error).message);
    }
  }
  useEffect(() => {
    run(load);
  }, [tab]);
  useEffect(() => {
    if (docs.some((d) => ["queued", "processing"].includes(d.state))) {
      const id = setTimeout(() => run(load), 1500);
      return () => clearTimeout(id);
    }
  }, [docs]);
  useEffect(() => {
    bottom.current?.scrollIntoView();
  }, [thread, turns.length, busy]);
  function go(name: string, id = "") {
    window.history.replaceState(
      null,
      "",
      name === "Evaluation" ? "#evaluation" : location.pathname,
    );
    T(name);
    I(id);
    F(undefined);
    U(false);
    N("");
  }
  async function ask(question: string) {
    if (!question.trim() || busy) return;
    B(question);
    Q("");
    F(undefined);
    await run(async () => {
      const t = await api("ask", "POST", { question, thread: thread || null });
      I(t.thread);
      H((old) => [t, ...old]);
    });
    B("");
  }
  async function download(id: string, name: string) {
    const href = URL.createObjectURL(await api("documents/" + id));
    const a = document.createElement("a");
    a.href = href;
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(href), 5000);
  }
  function add(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    run(async () => {
      await api("members", "POST", Object.fromEntries(new FormData(form)));
      form.reset();
      await load();
    });
  }
  return (
    <div className="shell">
      {menu && <div className="shade" onClick={() => U(false)} />}
      <aside className={menu ? "open" : ""}>
        <Brand />
        <button className="primary" onClick={() => go("Assistant")}>
          <Plus /> New chat
        </button>
        <small>Workspace</small>
        {nav.map(([name, Icon]) => (
          <button
            key={name}
            className={tab === name ? "selected" : ""}
            onClick={() => go(name)}
          >
            <Icon />
            {name}
            {name === "Library" && (
              <em>{docs.filter((d) => d.active).length}</em>
            )}
          </button>
        ))}
        <small>Recent chats</small>
        <div className="recent">
          {threads.length === 0 && <p>Questions you ask will appear here.</p>}
          {threads.map((id) => (
            <button key={id} onClick={() => go("Assistant", id)}>
              <Clock3 />
              <span>
                {history.filter((t) => t.thread === id).at(-1)?.question}
              </span>
            </button>
          ))}
        </div>
        <div className="person">
          <b>{me.email[0].toUpperCase()}</b>
          <div>
            <span>{me.email}</span>
            <p>
              {me.role} · {me.dept}
            </p>
          </div>
          {!visitor && <button title="Sign out" onClick={exit}>
            <LogOut />
          </button>}
        </div>
      </aside>
      <main>
        <header>
          <button className="mobile" onClick={() => U(true)}>
            <Menu />
          </button>
          <strong>{me.workspace}</strong>
          <ChevronRight />
          {tab}
          <div className="pill">
            <span />
            {me.models ? "Hybrid" : "BM25"} · {me.groq ? "Groq" : "Excerpts"}
          </div>
          {thread && (
            <button
              title="Delete chat"
              onClick={() =>
                confirm("Delete this chat?") &&
                run(async () => {
                  if(visitor) H((old)=>old.filter((turn)=>turn.thread!==thread));
                  else await api("history/" + thread, "DELETE");
                  go("Assistant");
                  await load();
                })
              }
            >
              <Trash2 />
            </button>
          )}
        </header>
        {notice && (
          <div role="alert">
            {notice}
            <button onClick={() => N("")}>
              <X />
            </button>
          </div>
        )}
        {tab === "Assistant" ? (
          <div className="chat">
            <div className="timeline">
              <section>
                {!thread && !busy && (
                  <div className="intro">
                    <i>
                      <Layers />
                    </i>
                    <h1>What would you like to know?</h1>
                    <p>
                      {visitor ? "Explore 40 synthetic policies. Try a recorded answer below or type your own question to search the documents." : docs.some((d) => d.active)
                        ? "Ask a question and trace the answer back to your team’s documents."
                        : "Add your first document to start asking questions."}
                    </p>
                    {docs.some((d) => d.active) ? (
                      <div className="suggestions">
                        {(visitor ? [
                          "How many unused leave days can I carry forward and when must I submit the balance?",
                          "Where can I reserve a conference room for next week and how late can I check in?",
                          "What is the maximum hotel reimbursement for international travel?"
                        ] : me.email === demo.email
                          ? [
                              "How many leave days can I carry forward?",
                              "How do I reset my VPN access?",
                              "When should I submit travel expenses?",
                            ]
                          : docs
                              .filter((d) => d.active)
                              .slice(0, 3)
                              .map((d) => "What does " + d.name + " cover?")
                        ).map((v, i) => (
                          <button key={v} onClick={() => ask(v)}>
                            {i === 0 ? (
                              <BookOpen />
                            ) : i === 1 ? (
                              <ShieldCheck />
                            ) : (
                              <FileText />
                            )}
                            {v}
                            <ArrowRight />
                          </button>
                        ))}
                      </div>
                    ) : (
                      <button className="primary" onClick={() => go("Library")}>
                        <Library />
                        Open library
                      </button>
                    )}
                  </div>
                )}
                {turns.map((t) => (
                  <article key={t.id}>
                    <div className="query">{t.question}</div>
                    <strong>
                      <i>
                        <Layers />
                      </i>
                      {t.stats.mode === "recorded" ? "Recorded benchmark answer" : t.stats.mode === "excerpt" ? "Source excerpt" : "Atlas"}
                    </strong>
                    <p>{t.answer}</p>
                    {t.refs.map((r) => (
                      <button className="cite" key={r.id} onClick={() => F(r)}>
                        <FileText />
                        {r.name} · {locationLabel(r)} <ChevronRight />
                      </button>
                    ))}
                    <div className="tools">
                      <button
                        title="Copy answer"
                        onClick={() => navigator.clipboard.writeText(t.answer)}
                      >
                        <Copy />
                      </button>
                      {!visitor && [1, -1].map((n) => (
                        <button
                          key={n}
                          title={n === 1 ? "Helpful" : "Unhelpful"}
                          className={t.rating === n ? "selected" : ""}
                          onClick={() =>
                            run(async () => {
                              await api(
                                "feedback/" +
                                  t.id +
                                  "?rating=" +
                                  (t.rating === n ? 0 : n),
                                "POST",
                              );
                              await load();
                            })
                          }
                        >
                          {n === 1 ? <ThumbsUp /> : <ThumbsDown />}
                        </button>
                      ))}
                      <button title="Ask again" onClick={() => ask(t.question)}>
                        <RotateCcw />
                      </button>
                      {me.jira && (
                        <button
                          title="Draft support ticket"
                          onClick={() =>
                            run(async () => {
                              const summary = prompt(
                                "Review ticket summary",
                                t.question,
                              );
                              if (!summary) return;
                              const d = await api("tickets", "POST", {
                                summary,
                              });
                              if (confirm("Create Jira task? " + summary))
                                N(
                                  "Ticket status · " +
                                    (
                                      await api(
                                        "tickets/" + d.id + "/confirm",
                                        "POST",
                                      )
                                    ).state,
                                );
                            })
                          }
                        >
                          <Ticket />
                        </button>
                      )}
                      {t.stats.ms} ms · {t.stats.tokens} tokens
                      {t.stats.trace_id && <button title="Copy trace ID" onClick={()=>navigator.clipboard.writeText(t.stats.trace_id!)}>Trace · {t.stats.trace_id.slice(0,8)}</button>}
                    </div>
                  </article>
                ))}
                {busy && (
                  <>
                    <div className="query">{busy}</div>
                    <p>Checking sources…</p>
                  </>
                )}
                <div ref={bottom} />
              </section>
            </div>
            <section className="composer">
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  ask(q);
                }}
              >
                <Search />
                <input
                  aria-label="Question"
                  disabled={!!busy}
                  value={q}
                  maxLength={1500}
                  onChange={(e) => Q(e.target.value)}
                  placeholder="Ask your knowledge base…"
                />
                <button className="primary" disabled={!q.trim() || !!busy}>
                  <ArrowUp />
                </button>
              </form>
              <p>{visitor ? "Public demo · Use sample questions only. History clears on refresh." : "Check the sources before relying on an answer."}</p>
            </section>
          </div>
        ) : (
          <div className="scroll">
            <section className="page">
              <h1>{tab}</h1>
              {tab === "Evaluation" && (admin || visitor) && <Evaluation api={api} />}
              {tab === "Library" && (
                <>
                  <p>
                    {visitor ? "Download the sample policies used in this demo." : "Upload a file with the same name to publish a new version."}
                  </p>
                  <div className="row">
                    <input
                      placeholder="Search documents"
                      value={search}
                      onChange={(e) => S(e.target.value)}
                    />
                    {writer && (
                      <>
                        <select
                          aria-label="Audience"
                          value={dept}
                          onChange={(e) => P(e.target.value)}
                        >
                          <option value="All">Everyone</option>
                          <option>{me.dept}</option>
                        </select>
                        <button
                          className="primary"
                          onClick={() => upload.current?.click()}
                        >
                          <Upload />
                          Upload
                        </button>
                        <input
                          hidden
                          type="file"
                          multiple
                          accept=".txt,.pdf,.docx"
                          ref={upload}
                          onChange={(e) => {
                            const files = Array.from(e.target.files || []);
                            e.target.value = "";
                            run(async () => {
                              for (const f of files) {
                                const b = new FormData();
                                b.append("file", f);
                                b.append("dept", dept);
                                await api("documents", "POST", b);
                                await load();
                              }
                            });
                          }}
                        />
                      </>
                    )}
                  </div>
                  <p>PDF, DOCX or TXT · 10 MB per file</p>
                  {docs
                    .filter((d) =>
                      d.name.toLowerCase().includes(search.toLowerCase()),
                    )
                    .map((d) => (
                      <div className="item" key={d.id}>
                        <FileText />
                        <div>
                          <strong>{d.name}</strong>
                          <p>
                            v{d.version} · {d.dept} · {d.count} passages ·{" "}
                            {date(d.created)} {d.error}
                          </p>
                        </div>
                        <em>
                          {d.active
                            ? "Published"
                            : d.state === "ready"
                              ? "Archived"
                              : d.state}
                        </em>
                        <button
                          title="Download"
                          onClick={() => run(() => download(d.id, d.name))}
                        >
                          <Download />
                        </button>
                        {admin && (
                          <>
                            {d.state === "failed" && (
                              <button
                                onClick={() =>
                                  run(async () => {
                                    await api(
                                      "documents/" + d.id + "/retry",
                                      "POST",
                                    );
                                    await load();
                                  })
                                }
                              >
                                Retry
                              </button>
                            )}
                            <button
                              title="Remove"
                              onClick={() =>
                                confirm(
                                  "Remove this version and associated answers?",
                                ) &&
                                run(async () => {
                                  await api("documents/" + d.id, "DELETE");
                                  await load();
                                })
                              }
                            >
                              <Trash2 />
                            </button>
                          </>
                        )}
                      </div>
                    ))}
                </>
              )}
              {tab === "Members" && (
                <>
                  <p>Provision access for a teammate.</p>
                  <form className="row" onSubmit={add}>
                    <input
                      required
                      type="email"
                      name="email"
                      placeholder="Email"
                    />
                    <input
                      required
                      minLength={10}
                      type="password"
                      name="password"
                      placeholder="Initial password"
                    />
                    <input name="dept" required placeholder="Department" />
                    <select name="role">
                      <option>employee</option>
                      <option>contributor</option>
                      {me.role === "owner" && <option>admin</option>}
                    </select>
                    <button className="primary">Add member</button>
                  </form>
                  {members.map((m) => (
                    <div className="item" key={m.id}>
                      <Users />
                      <div>
                        {m.email}
                        <p>
                          {m.role} · {m.dept}
                        </p>
                      </div>
                      {m.role !== "owner" && (
                        <button
                          onClick={() =>
                            run(async () => {
                              await api("members/" + m.id + "/toggle", "POST");
                              await load();
                            })
                          }
                        >
                          {m.active ? "Disable" : "Enable"}
                        </button>
                      )}
                    </div>
                  ))}
                </>
              )}
              {tab === "Analytics" && metrics && (
                <>
                  <Monitoring data={metrics} refresh={()=>run(load)}/>
                  <h3>Audit log</h3>
                  {metrics.audit.map((a) => (
                    <div key={a.id} className="item">
                      <ShieldCheck />
                      <div>
                        {a.action}
                        <p>{a.actor}</p>
                      </div>
                      {date(a.created)}
                    </div>
                  ))}
                </>
              )}
            </section>
          </div>
        )}
      </main>
      {ref && (
        <>
          <div className="shade" onClick={() => F(undefined)} />
          <div className="drawer">
            <button aria-label="Close" onClick={() => F(undefined)}>
              <X />
            </button>
            <small>Source evidence</small>
            <h2>{ref.name}</h2>
            <p>
              Version {ref.version} · {locationLabel(ref)}
            </p>
            <blockquote>{ref.text}</blockquote>
            <button
              className="primary"
              onClick={() => run(() => download(ref.doc, ref.name))}
            >
              <Download />
              Download original
            </button>
          </div>
        </>
      )}
    </div>
  );
}
function locationLabel(r: Ref) {
  return (
    (/\.pdf$/i.test(r.name)
      ? "Page "
      : /\.txt$/i.test(r.name)
        ? "Line "
        : "Block ") + r.page
  );
}
createRoot(document.getElementById("root")!).render(<App />);
