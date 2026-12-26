import { useState } from "react";
import { useCatalogProgress, useResource } from "./api";
import { Action, Chip, Empty, Loading } from "./ui";
import { BlockPicker } from "./BlockPicker";
import type { Guide } from "./GuidesPage";

type Go = (page: string, ...args: (string | null | undefined)[]) => void;

// ---- overview ---------------------------------------------------------------

type Overview = {
  stages: { name: string; folder: string; title: string; harnesses: { id: string; role: string | null; status: string }[] }[];
  knowledge: Record<string, number>;
  /** Final-text readiness per scope in play order: the original work (``edition`` null), then each adapted edition. */
  editions: { edition: string | null; ready: number; total: number; inconsistent: number }[];
};

const PHASES = [
  { title: "原文核对", page: "source", stages: ["inspection"] },
  { title: "阅读与理解", page: "source", stages: ["reading"] },
  { title: "一致性与风格", page: "source", stages: ["rules"] },
  { title: "统一与共识", page: "unify", stages: ["unification"] },
  { title: "改写", page: "adapt", stages: ["adapt"] },
  { title: "翻译", page: "loop", stages: ["translate"] },
  { title: "重写", page: "rewrite", stages: ["compose"] },
  { title: "检查与定稿", page: "decide", stages: ["review"] },
];

export function Overview({ base, seq, go }: { base: string; seq: number; go: Go }) {
  const { data, error } = useResource<Overview>(`${base}/w/overview`, seq);
  if (!data) return <Loading error={error} />;
  return (
    <div className="scroll pad">
      <h2>阶段</h2>
      <table className="grid">
        <thead><tr><th>阶段</th><th>harness</th></tr></thead>
        <tbody>
          {PHASES.map((phase) => {
            const harnesses = data.stages.filter((s) => phase.stages.includes(s.name)).flatMap((s) =>
              s.harnesses.map((h) => <Chip key={h.id} text={h.role ? `${h.id}·${h.role}` : h.id}
                                           title={`${s.folder}${h.status === "active" ? "" : " · 已停用"}`}
                                           level={h.status === "active" ? undefined : "bad"} />));
            return (
              <tr key={phase.title}>
                <td><button className="link" title="打开该阶段的页面" onClick={() => go(phase.page)}>{phase.title}</button></td>
                <td>{harnesses.length ? harnesses : <span className="muted">—</span>}</td>
              </tr>);
          })}
        </tbody>
      </table>
      <h2>当前知识</h2>
      <div>{Object.entries(data.knowledge).map(([kind, count]) => <Chip key={kind} text={`${kind} · ${count}`} />)}</div>
      <h2>数据一致性</h2>
      <table className="grid">
        <thead><tr><th>范围</th><th>终稿与相关输入一致</th><th>阶段产物</th></tr></thead>
        <tbody>
          {data.editions.map((e) => (
            <tr key={e.edition ?? ""}>
              <td>{e.edition ? `改写版本 ${e.edition}` : "原作"}</td>
              <td className="num">{e.ready} / {e.total} 句</td>
              <td>{e.inconsistent ? <Chip text={`${e.inconsistent} 句不一致`} level="bad" /> : <Chip text="一致" level="ok" />}</td>
            </tr>))}
        </tbody>
      </table>
    </div>
  );
}

// ---- unification ------------------------------------------------------------

type Question = {
  id: string; state: string; kind: string; title: string; question: string; products: string[];
  options: { id: string; label: string; text: string }[]; recommendation?: { label: string; reason: string };
  rulings: { key: string; category: string; reason: string }[];
};

export function UnifyPage({ base, seq }: { base: string; seq: number }) {
  const [tab, setTab] = useState<"questions" | "shared">("questions");
  return (
    <div className="scroll pad">
      <div className="tabs small">
        <button className={tab === "questions" ? "current" : ""} onClick={() => setTab("questions")}>待裁决问题</button>
        <button className={tab === "shared" ? "current" : ""} onClick={() => setTab("shared")}>共享知识</button>
      </div>
      {tab === "questions" ? <Questions base={base} seq={seq} /> : <Shared base={base} seq={seq} />}
    </div>
  );
}

function Questions({ base, seq }: { base: string; seq: number }) {
  const { data, error } = useResource<{ questions: Question[] }>(`${base}/w/questions`, seq);
  const [filter, setFilter] = useState("pending");
  if (!data) return <Loading error={error} />;
  const shown = data.questions.filter((q) => filter === "all" || q.state === filter);
  return (
    <>
      <select value={filter} onChange={(e) => setFilter(e.target.value)}>
        {["pending", "ruled", "applied", "all"].map((s) => <option key={s} value={s}>{s}（{s === "all" ? data.questions.length : data.questions.filter((q) => q.state === s).length}）</option>)}
      </select>
      {shown.map((q) => <QuestionCard key={q.id} base={base} q={q} />)}
      {!shown.length && <p className="muted">没有问题</p>}
    </>
  );
}

function QuestionCard({ base, q }: { base: string; q: Question }) {
  const [text, setText] = useState("");
  const url = `${base}/w/unify/answer`;
  return (
    <article className="card">
      <h3>{q.title} <Chip text={q.state} /> <small>{q.kind} · {q.id}</small></h3>
      <p className="wrap">{q.question}</p>
      {q.products.length > 0 && <p className="muted">影响：{q.products.join("、")}</p>}
      {q.recommendation && <p className="muted">统筹建议：{q.recommendation.label}——{q.recommendation.reason}</p>}
      {q.options.map((o) => (
        <div key={o.id} className="option">
          <b>{o.label}</b><span className="wrap">{o.text}</span>
          <Action url={url} body={{ question: q.id, option: o.id }} label="选这个" />
        </div>
      ))}
      <textarea placeholder="自定义裁定" value={text} onChange={(e) => setText(e.target.value)} />
      <Action url={url} body={{ question: q.id, text }} label="保存自定义裁定" tone="primary" disabled={!text.trim()} />
      <Action url={url} body={{ question: q.id, unresolved: true }} label="暂列未决" />
      {q.rulings.map((r) => <p key={r.key} className="muted">已裁定：{r.category} · {r.reason}</p>)}
    </article>
  );
}

function Shared({ base, seq }: { base: string; seq: number }) {
  const [prefix, setPrefix] = useState("rule");
  const { data, error } = useResource<{ items: { key: string; data: unknown }[] }>(`${base}/w/shared?prefix=${prefix}`, seq);
  const [filter, setFilter] = useState("");
  return (
    <>
      <select value={prefix} onChange={(e) => setPrefix(e.target.value)}>
        {["term", "world", "rule", "guide", "synopsis", "meta"].map((p) => <option key={p}>{p}</option>)}
      </select>
      <input placeholder="筛选" value={filter} onChange={(e) => setFilter(e.target.value)} />
      {!data && <Loading error={error} />}
      {data?.items.filter((i) => !filter || JSON.stringify(i).includes(filter)).map((i) => i.key.startsWith("guide:")
        ? <SharedGuide key={i.key} guide={i.data as Guide} />
        : <details key={i.key} className="card"><summary>{i.key}</summary>
          <pre>{typeof i.data === "string" ? i.data : JSON.stringify(i.data, null, 2)}</pre></details>
      )}
    </>
  );
}

function SharedGuide({ guide }: { guide: Guide }) {
  return (
    <details className="card"><summary>{guide.title} <small>{guide.file}</small>
      {guide.body === null && <> <Chip text="缺正文" level="red" /></>}</summary>
      <p className="muted">阶段 {guide.stages.join(" ")} · {guide.tags === "*" ? "全部块" : `标签 ${guide.tags.join(" ")}`}
        {guide.reveal_after && ` · ${guide.reveal_after} 后可见`}</p>
      {guide.body !== null && <div className="wrap">{guide.body}</div>}
    </details>
  );
}

// ---- adapt ------------------------------------------------------------------

type AdaptView = {
  configured: boolean; originals: { id: string; title: string | null; row_count: number }[];
  editions?: { id: string; rewrite: string; normalize: string }[];
  tasks?: { id: string; edition: string; blocks: string[]; outputs: string[]; state?: string }[];
  dropped?: string[]; orphans?: { id: string; edition: string; title: string | null; derived_from: string[] }[];
  complete?: boolean; pending?: string[];
};

const ADAPT_STATES: Record<string, string> = {
  pending: "待改写", draft: "待整理", normalized: "已整理", stale: "原作已变，需重写",
};

/** Stage 8: which original blocks each edition rewrites, the edition blocks produced, and leftovers to prune. */
export function AdaptPage({ base, seq, open: openBlock }: { base: string; seq: number; open: (block: string) => void }) {
  const { data, error, full, open, toggle } = useCatalogProgress<AdaptView>(`${base}/w/adapt`, seq);
  const [edition, setEdition] = useState("");
  if (!data) return <div className="scroll pad"><Loading error={error} /></div>;
  if (!data.configured) return (
    <div className="scroll pad"><h2>改写清单</h2>
      <Empty title="尚未登记改写计划">先建好 adapt 阶段的 rewrite 与 normalize harness，再用
        <code>python cli/emt.py adapt init &lt;项目&gt; --plan 计划.json</code> 登记版本与任务。</Empty></div>);
  const tasks = data.tasks!, editions = data.editions!, orphans = data.orphans!;
  const chosen = edition ? [edition] : editions.map((e) => e.id);
  const covered = new Set(tasks.flatMap((t) => t.blocks.map((b) => `${t.edition}/${b}`)));
  // A block counts as planned once every chosen edition has a task for it.
  const planned = data.originals.map((b) => b.id).filter((b) => chosen.every((e) => covered.has(`${e}/${b}`)));
  const blockLink = (id: string) => <button key={id} className="link" onClick={() => openBlock(id)}>{id}</button>;
  return (
    <div className="scroll pad">
      <h2>改写清单</h2>
      <p>{editions.map((e) => <Chip key={e.id} text={`改写版本 ${e.id}`} title={`改写 ${e.rewrite} · 整理 ${e.normalize}`} />)}</p>
      <div className="toolbar">
        <label>追加到 <select value={edition} onChange={(e) => setEdition(e.target.value)}>
          <option value="">全部版本</option>
          {editions.map((e) => <option key={e.id} value={e.id}>{e.id}</option>)}
        </select></label>
        <BlockPicker base={base} seq={seq} planned={planned} name="改写" url={`${base}/w/adapt/add-blocks`}
                     only={(b) => !b.edition} extra={edition ? { edition: [edition] } : {}} />
        <button aria-expanded={open} onClick={toggle}>{open ? "收起改写进度" : "检查改写进度"}</button>
      </div>
      {open && !full.data && <p className="muted">{full.error || "正在核对改写进度…"}</p>}
      {full.data?.pending && <h3>计划完成度 {full.data.complete ? <Chip text="全部整理完成" level="ok" />
        : <Chip text={`${full.data.pending.length} 项未完成`} level="bad" />}</h3>}
      <table className="grid">
        <thead><tr><th>任务</th><th>版本</th><th>原作块</th><th>改写块</th>{full.data && <th>状态</th>}</tr></thead>
        <tbody>{tasks.map((t) => (
          <tr key={t.id}><td>{t.id}</td><td>{t.edition}</td><td>{t.blocks.map(blockLink)}</td>
            <td>{t.outputs.length ? t.outputs.map(blockLink) : <span className="muted">（尚无）</span>}</td>
            {t.state && <td><Chip text={ADAPT_STATES[t.state] || t.state} level={t.state} /></td>}</tr>))}</tbody>
      </table>
      {!!data.dropped?.length && <p className="muted">原作块已排除、不再计入的任务：{data.dropped.join(" ")}</p>}
      <h3>遗留的改写块 {orphans.length ? <Chip text={`${orphans.length} 块`} level="warn" /> : <Chip text="无" level="ok" />}</h3>
      {orphans.length > 0 && <>
        <p className="muted">计划改动或原作块被排除后，没有任务再产出这些改写块。清理会把它们连同各行一并排除（可用管理命令 source revert 按增量撤销）。</p>
        <table className="grid">
          <thead><tr><th>改写块</th><th>版本</th><th>来自原作块</th><th>标题</th></tr></thead>
          <tbody>{orphans.map((b) => (
            <tr key={b.id}><td>{blockLink(b.id)}</td><td>{b.edition}</td><td>{b.derived_from.join(" ")}</td><td>{b.title}</td></tr>))}</tbody>
        </table>
        <Action url={`${base}/w/adapt/prune`} body={{}} label={`清理遗留的改写块（${orphans.length}）`} tone="danger"
                confirm={`排除 ${orphans.length} 个遗留的改写块及其各行？`} />
      </>}
    </div>
  );
}

// ---- loops and board -----------------------------------------------------------

type LoopView = {
  configured: boolean; stage: string; channels: string[]; term_channels?: string[];
  current?: Record<string, string | null>; submitted?: Record<string, number>;
  admission_problems?: string[];
  handoff_problems?: string[];
  tasks: { id: string; block: string; label?: string; states?: Record<string, string>;
           stale?: Record<string, number>; marked_channels?: string[] }[];
};
const CHANNEL_STATES: Record<string, string> = {
  pending: "未交齐", blocked: "已阻塞",
  skipped: "已跳过", context: "仅作语境", confirmed: "已定稿", submitted: "已交齐", passed: "已交齐且一致",
};
type BoardItem = { id: number; stage: string; anchor: string; kind: string; title: string; body: string; author: string;
                   status: string; resolution: string; rev: number; blocking: boolean;
                   data: Record<string, unknown> };

export function LoopPage({ base, seq, stage, item, go }: {
  base: string; seq: number; stage: string; item: string | null; go: (stage: string, item?: string | null) => void;
}) {
  const url = `${base}/w/loop/${stage}`;
  const { data: summary, error } = useResource<LoopView>(item ? `${url}?catalog=1` : `${url}?progress=1`, seq, true);
  const audit = useResource<LoopView>(item ? null : `${url}?progress=1&verify=1`, seq, true);
  const view = (audit.fresh && audit.data) || summary;
  const problems = audit.fresh ? audit.data?.handoff_problems : undefined;
  const board = useResource<{ items: BoardItem[] }>(`${base}/w/board`, seq).data;
  return (
    <div className="split">
      <aside className="side scroll">
        <button className={`listitem${item ? "" : " current"}`} onClick={() => go(stage)}>翻译清单</button>
        <button className="listitem" onClick={() => go("compare", view?.tasks?.[0]?.block)}>译文对照</button>
        <h3>审核区 {board && <small>{board.items.filter((i) => i.status === "open").length} 项待处理</small>}</h3>
        {board && !board.items.length && <p className="muted">暂无审核项</p>}
        {board?.items.map((i) => (
          <button key={i.id} className={`listitem${String(i.id) === item ? " current" : ""}`} onClick={() => go(stage, String(i.id))}>
            <Chip text={i.status} level={i.status === "open" ? "bad" : "ok"} /> {i.id} {i.title}
          </button>))}
      </aside>
      <main className="scroll pad">
        {item ? <BoardDetail key={item} base={base} seq={seq} id={item} /> : !view ? <Loading error={error} /> : (
            <>
              <h2>翻译清单</h2>
              {view.admission_problems?.length ? <section aria-label="翻译准入待处理">
                <h3>翻译准入待处理</h3>
                <p>请核对这些块的前置视野，确认哪些块可以独立开始。</p>
                <ul className="handoff-problems">
                  {view.admission_problems.map(problem => <li key={problem} className="wrap">{problem}</li>)}
                </ul>
              </section> : <div className="toolbar">
                <BlockPicker base={base} seq={seq} planned={view.tasks?.map((t) => t.block) || []}
                             name="翻译" url={`${base}/w/loop/add-blocks`} initial={!view.configured} />
              </div>}
              {view.configured && <>
              {!view.admission_problems?.length && <>
              <h3>初翻交接</h3>
              {problems === undefined ? !audit.error && <p role="status">正在核对初翻交接条件…</p>
                : problems.length ? <section aria-label="初翻交接待处理">
                    <Chip text={`${problems.length} 项待处理`} level="red" />
                    <ul className="handoff-problems" tabIndex={0} aria-label="待处理的通道、块和审核项">
                      {problems.map(problem => <li key={problem} className="wrap">{problem}</li>)}
                    </ul>
                  </section>
                : view.tasks.length > 0 && <Chip text="初翻已就绪，可交接" level="green" />}
              </>}
              {error && <p className="error" role="alert">{error}</p>}
              {audit.error && <p className="error" role="alert">{audit.error}</p>}
              <h3>通道进度</h3>
              {!view.channels.length ? <p className="muted">尚未登记翻译通道。</p> : <table className="grid">
                <thead><tr><th>通道</th><th>已交齐 / 分配</th><th>下一待交块</th><th>术语替换表</th></tr></thead>
                <tbody>{view.channels.map(c => {
                  const assigned = view.tasks.map(t => t.states?.[c]).filter(s => s && s !== "skipped" && s !== "context");
                  const usesTerms = view.term_channels?.includes(c);
                  const stale = view.tasks.filter(t => t.stale?.[c]).length;
                  return <tr key={c}><td>{c}</td><td>{view.submitted?.[c]} / {assigned.length}
                    {stale > 0 && <Chip text={`${stale} 块初翻不一致`} level="red" />}</td>
                    <td>{view.current?.[c] || "—"}</td>
                    <td>{usesTerms ? "已启用" : "已停用"} <Action url={`${base}/w/loop/term-substitution`}
                      body={{ hid: c, state: usesTerms ? "off" : "on" }} label={usesTerms ? "停用" : "启用"} /></td></tr>;
                })}</tbody>
              </table>}
              <table className="grid">
                <thead><tr><th>块</th><th>任务</th><th>翻译结果</th>
                  {view.channels.map((c) => <th key={c}>{c}</th>)}<th>操作</th></tr></thead>
                <tbody>{view.tasks.map((t) => (
                  <tr key={t.block}><td>{t.block}</td><td>{t.label || ""}</td>
                    <td><button className="link" onClick={() => go("compare", t.block)}>查看对照</button></td>
                    {view.channels.map((c) => {
                      const state = t.states?.[c];
                      const stale = t.stale?.[c] ?? 0;
                      return <td key={c}>{state ? state !== "stale" && <Chip text={CHANNEL_STATES[state] || state} level={state} /> : "—"}
                        {stale > 0 && <Chip text={`${stale} 句初翻不一致`} level="red" />}
                        {t.marked_channels?.includes(c) && <Chip text="词表替换" title="可在译文对照中查看标记位置" />}</td>;
                    })}
                    <td><Action url={`${base}/w/loop/remove-blocks`} body={{ block: [t.block] }} label="移出翻译计划" tone="danger"
                                confirm={`将 ${t.block} 移出翻译计划？已提交的译文会保留。`} /></td></tr>))}</tbody>
              </table>
              {!view.tasks.length && <p className="muted">翻译计划中暂无块。</p>}
              </>}
            </>)}
      </main>
    </div>
  );
}

function BoardDetail({ base, seq, id }: { base: string; seq: number; id: string }) {
  const { data: item, error } = useResource<BoardItem & { thread: { id: number; author: string; kind: string; text: string; at: string }[] }>(
    `${base}/w/board/${id}`, seq);
  const [resolution, setResolution] = useState<string | null>(null);
  const [reply, setReply] = useState("");
  if (!item) return <Loading error={error} />;
  const persist = (item.data as { persist?: Record<string, unknown> }).persist || {};
  return (
    <article>
      <h2>{item.id} {item.title} <Chip text={item.status} /></h2>
      <p className="muted">{item.anchor} · {item.kind} · {item.author} · rev {item.rev}{item.blocking ? " · 阻塞" : ""}</p>
      <p className="wrap">{item.body}</p>
      <h3>结论</h3>
      <textarea value={resolution ?? item.resolution} onChange={(e) => setResolution(e.target.value)} />
      <Action url={`${base}/w/board/edit`} label="保存为结论（resolved）" tone="primary"
              body={{ id: item.id, rev: item.rev, status: "resolved", resolution: resolution ?? item.resolution }} />
      <Action url={`${base}/w/board/edit`} label="不采纳（dismissed）" body={{ id: item.id, rev: item.rev, status: "dismissed" }} />
      <Action url={`${base}/w/board/edit`} label="重新打开" body={{ id: item.id, rev: item.rev, status: "open" }} />
      <h3>共识去向 <Chip text={String(persist.state || "pending")} /></h3>
      {persist.proposal ? <p className="wrap">{String(persist.target)} · {String(persist.proposal)}</p> : <p className="muted">统筹尚未提议</p>}
      {persist.state === "proposed" && <>
        <Action url={`${base}/w/board/decide`} label="批准" tone="primary" body={{ id: item.id, rev: item.rev, decision: "approve" }} />
        <Action url={`${base}/w/board/decide`} label="仅限本条" body={{ id: item.id, rev: item.rev, decision: "local" }} />
        <Action url={`${base}/w/board/decide`} label="驳回" body={{ id: item.id, rev: item.rev, decision: "reject" }} />
      </>}
      <h3>讨论</h3>
      {item.thread.map((m) => (
        <div key={m.id} className="message"><b>{m.author}</b> <Chip text={m.kind} /> <small>{m.at.slice(0, 16)}</small>
          <p className="wrap">{m.text}</p></div>))}
      <textarea placeholder="以用户身份回复" value={reply} onChange={(e) => setReply(e.target.value)} />
      <Action url={`${base}/w/board/reply`} label="回复" body={{ id: item.id, text: reply }} disabled={!reply.trim()}
              onDone={() => setReply("")} />
    </article>
  );
}

// ---- rewrite ------------------------------------------------------------------

const REWRITE_STATE = { pending: "待重写", draft: "待规范化", normalized: "已规范化", stale: "待复核" };
type RewriteState = keyof typeof REWRITE_STATE;
type RewriteUpstream = { missing: string[]; stale: Record<string, string[]> };
type RewriteTask = { id: string; channel: string; block: string; state?: RewriteState; upstream?: RewriteUpstream };
type RewriteView = { configured: boolean; tasks: RewriteTask[] };
type RewriteText = RewriteTask & { state: RewriteState; draft: string | null; rows: { id: string; speaker: string; body: string }[] };

export function RewritePage({ base, seq, stage, channel, block, go }: {
  base: string; seq: number; stage: string; channel?: string; block?: string;
  go: (channel?: string, block?: string) => void;
}) {
  const url = `${base}/w/rewrite/${encodeURIComponent(stage)}`;
  if (channel && block) {
    const query = new URLSearchParams({ channel, block, verify: "1" });
    return <RewriteDetail key={query.toString()} url={`${url}?${query}`} seq={seq} back={() => go()} />;
  }
  return <RewriteCatalog url={url} seq={seq} openTask={go} />;
}

function RewriteCatalog({ url, seq, openTask }: {
  url: string; seq: number; openTask: (channel: string, block: string) => void;
}) {
  const { data, error, full, open, toggle } = useCatalogProgress<RewriteView>(url, seq);
  return (
    <div className="scroll pad">
      <h2>重写清单</h2>
      {data?.configured && <div className="toolbar">
        <button aria-expanded={open} onClick={toggle}>{open ? "收起重写进度" : "查看重写进度"}</button></div>}
      {open && full.error && <p className="error" role="alert">{full.error}</p>}
      {open && !full.data && !full.error && <p className="muted" role="status">正在读取重写进度…</p>}
      {!data ? <Loading error={error} /> : !data.configured ? <Empty title="尚未登记重写计划">先建好 compose 阶段的 rewrite 与
        normalize harness，再用 <code>python cli/emt.py rewrite init &lt;项目&gt; --plan 计划.json</code> 登记通道与任务。</Empty> : (
        <table className="grid">
          <thead><tr><th>任务</th><th>通道</th><th>块</th>{full.data && <th>状态</th>}<th>正文</th></tr></thead>
          <tbody>{data.tasks.map((t) => (
            <tr key={JSON.stringify([t.channel, t.block])}>
              <td>{t.id}</td><td>{t.channel}</td><td>{t.block}</td>
              {full.data && <td>{t.state && <Chip text={REWRITE_STATE[t.state]} level={t.state} />}</td>}
              <td><button className="link" aria-label={`查看 ${t.id} 的正文`} onClick={() => openTask(t.channel, t.block)}>
                查看正文
              </button></td>
            </tr>
          ))}</tbody>
        </table>)}
    </div>
  );
}

function upstreamBlocked(upstream: RewriteUpstream) {
  return upstream.missing.length > 0 || Object.keys(upstream.stale).length > 0;
}

function UpstreamStatus({ upstream }: { upstream: RewriteUpstream }) {
  if (!upstreamBlocked(upstream)) return <Chip text="初翻齐全且一致" level="green" />;
  const issues = Object.entries(upstream.stale).map(([channel, rows]) => ({ label: `${channel} · ${rows.length} 句初翻不一致`, rows }));
  if (upstream.missing.length) issues.unshift({ label: `${upstream.missing.length} 句缺少初翻`, rows: upstream.missing });
  return (
    <section className="card" aria-labelledby="compose-upstream">
      <h3 id="compose-upstream">上游初翻阻塞重写提交</h3>
      <ul>{issues.map(({ label, rows }) => <li key={label} className="wrap">{label}（<code>{rows.join("、")}</code>）</li>)}</ul>
    </section>
  );
}

function RewriteDetail({ url, seq, back }: { url: string; seq: number; back: () => void }) {
  const { data, error } = useResource<RewriteText>(url, seq);
  return (
    <main className="scroll pad">
      <div className="comparison-heading">
        <h2>{data?.id || "重写正文"}</h2>
        <button className="link" onClick={back}>返回重写清单</button>
      </div>
      {!data ? <Loading error={error} /> : (
        <>
          <div className="toolbar">
            <span className="muted">通道 {data.channel} · 剧情块 {data.block}</span>
            <Chip text={REWRITE_STATE[data.state]} level={data.state} />
          </div>
          {data.upstream && <UpstreamStatus upstream={data.upstream} />}
          <div className="rewrite-panels">
            <section className="card" aria-labelledby="compose-draft">
              <h3 id="compose-draft">重写稿</h3>
              {data.draft === null ? <p className="muted">尚未提交重写稿。</p> : <p className="wrap">{data.draft}</p>}
            </section>
            <section className="card" aria-labelledby="compose-normalized">
              <h3 id="compose-normalized">规范化译文</h3>
              {data.rows.length ? (
                <table className="grid" aria-label="逐条规范化译文">
                  <thead><tr><th scope="col">消息</th><th scope="col">译文</th></tr></thead>
                  <tbody>{data.rows.map((row) => (
                    <tr key={row.id}>
                      <th scope="row"><code>{row.id}</code><small>{row.speaker}</small></th>
                      <td className="wrap">{row.body}</td>
                    </tr>
                  ))}</tbody>
                </table>
              ) : <p className="muted">{data.state === "normalized" ? "本块没有可译消息。" : "尚未提交规范化译文。"}</p>}
            </section>
          </div>
        </>
      )}
    </main>
  );
}
