import { Fragment, memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, post, useResource } from "./api";
import { speakerName, type Artifact, type BlockSummary, type BlockView, type Chapter, type Review, type Row } from "./types";
import { Loading } from "./ui";

const PAGE = 300;

export function SourcePage({ base, seq, block, row, go }: {
  base: string; seq: number; block: string | null; row: string | null; go: (block: string | null, row?: string | null) => void;
}) {
  const blocks = useResource<{ blocks: BlockSummary[]; chapters: Chapter[] }>(`${base}/blocks`, seq);
  const [search, setSearch] = useState<string | null>(null);
  useEffect(() => {
    if (!block && blocks.data?.blocks.length) go(blocks.data.blocks[0].id);
  }, [blocks.data, block]);
  const pick = useCallback((b: string) => { setSearch(null); go(b, null); }, [go]);
  return (
    <div className="split">
      <BlockNav blocks={blocks.data?.blocks} chapters={blocks.data?.chapters} current={block} onPick={pick} onSearch={setSearch} />
      <main>
        {search ? <SearchResults base={base} query={search} seq={seq} onPick={(b, r) => { setSearch(null); go(b, r); }} />
          : block ? <Block key={block} base={base} id={block} row={row} seq={seq} onRow={(r) => go(block, r)} /> : null}
      </main>
    </div>
  );
}

/** Keeps the query in its own state so typing does not re-render the block list. */
function SearchBox({ onSearch }: { onSearch: (query: string | null) => void }) {
  const [query, setQuery] = useState("");
  return (
    <form onSubmit={(e) => { e.preventDefault(); onSearch(query.trim() || null); }}>
      <input placeholder="查找原文" value={query} onChange={(e) => setQuery(e.target.value)} />
    </form>
  );
}

const BlockNav = memo(function BlockNav({ blocks, chapters, current, onPick, onSearch }: {
  blocks?: BlockSummary[]; chapters?: Chapter[]; current: string | null; onPick: (id: string) => void;
  onSearch: (query: string | null) => void;
}) {
  const [filter, setFilter] = useState("");
  const titles = useMemo(() => new Map(chapters?.map((c) => [c.id, c.title])), [chapters]);
  const shown = useMemo(() => (blocks || []).filter((b) => !filter || b.id.includes(filter) || (b.title || "").includes(filter)),
                        [blocks, filter]);
  const active = useRef<HTMLButtonElement>(null);
  const ready = !!blocks;
  useEffect(() => { active.current?.scrollIntoView({ block: "nearest" }); }, [current, ready]);
  let chapter: string | null | undefined;
  return (
    <nav>
      <SearchBox onSearch={onSearch} />
      <input placeholder="筛选块" value={filter} onChange={(e) => setFilter(e.target.value)} />
      <div className="nav-list">
        {shown.map((b) => {
          // Edition blocks can share a chapter with original blocks, so one chapter heading may appear several
          // times; each block and the heading before it are keyed together by the (unique) block id.
          const head = b.chapter !== chapter ? <h4>{titles.get(b.chapter || "") || b.chapter || "其他"}</h4> : null;
          chapter = b.chapter;
          return <Fragment key={b.id}>{head}
            <button ref={b.id === current ? active : undefined}
                    className={b.id === current ? "current" : ""} onClick={() => onPick(b.id)}>
              <span>{b.id}</span>
              {b.edition && <span className="chip" title={`改写版本 ${b.edition}`}>改写·{b.edition}</span>}
              <small>{b.title || ""}</small>
              <em>{b.row_count}</em>
              {b.artifacts.length > 0 && <i title={b.artifacts.join("\n")}>{b.artifacts.length}</i>}
            </button>
          </Fragment>;
        })}
      </div>
    </nav>
  );
});

function Block({ base, id, row, seq, onRow }: {
  base: string; id: string; row: string | null; seq: number; onRow: (row: string) => void;
}) {
  // The first page comes with the artifacts; later pages load as the reader scrolls.
  const pageUrl = `${base}/block/${encodeURIComponent(id)}?translations=0&limit=${PAGE}`;
  const first = useResource<BlockView>(pageUrl, seq);
  const view = first.data;
  // Rows after the first page, tagged with the first page they were loaded against.
  const [more, setMore] = useState<{ view?: BlockView; rows: Row[] }>({ rows: [] });
  const [moreState, setMoreState] = useState<{ busy?: boolean; error?: string }>({});
  const inflight = useRef<AbortController | null>(null);
  const sentinel = useRef<HTMLDivElement>(null);
  const loaded = (view?.rows.length || 0) + more.rows.length;
  const total = view?.block.row_count || 0;
  const fresh = more.view === view || !more.rows.length;
  const rows = useMemo(() => {
    const seen = new Set(view?.rows.map((r) => r.id));
    return [...(view?.rows || []), ...more.rows.filter((r) => !seen.has(r.id))];
  }, [view, more.rows]);
  // Fetch `count` rows from `offset` page by page; a newer load cancels the older one.
  const load = (offset: number, count: number, apply: (rows: Row[]) => void) => {
    inflight.current?.abort();
    const controller = inflight.current = new AbortController();
    setMoreState({ busy: true });
    (async () => {
      const got: Row[] = [];
      while (got.length < count) {
        const page = await api<BlockView>(`${pageUrl}&offset=${offset + got.length}`, { signal: controller.signal });
        got.push(...page.rows);
        if (page.rows.length < PAGE) break;
      }
      if (!controller.signal.aborted) { apply(got); setMoreState({}); }
    })().catch((error: Error) => { if (!controller.signal.aborted) setMoreState({ error: error.message }); })
      .finally(() => { if (inflight.current === controller) inflight.current = null; });
  };
  // A refreshed first page (seq changed) cancels pending loads and reloads the rows already shown below it,
  // so the reader keeps their place instead of the list collapsing back to one page.
  useEffect(() => {
    inflight.current?.abort();
    inflight.current = null;
    if (view && !fresh) load(view.rows.length, more.rows.length, (rows) => setMore({ view, rows }));
    else setMoreState((s) => (s.busy || s.error ? {} : s));
  }, [view]);
  useEffect(() => () => inflight.current?.abort(), []);
  useEffect(() => {
    const el = sentinel.current;
    if (!el || !view || !fresh || loaded >= total) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting && !inflight.current) load(loaded, PAGE, (rows) => setMore({ view, rows: [...more.rows, ...rows] }));
    }, { rootMargin: "800px" });
    observer.observe(el);
    return () => observer.disconnect();
  }, [view, more, total]);
  // Scroll to the requested row once it is on the page; load more pages if the deep-linked row is past PAGE.
  const shownRow = useRef<string | null>(null);
  useEffect(() => {
    if (!row || shownRow.current === row) return;
    const el = document.getElementById(`row-${row}`);
    if (el) { el.scrollIntoView({ block: "center" }); shownRow.current = row; return; }
    if (view && fresh && loaded < total && !inflight.current) {
      load(loaded, PAGE, (next) => setMore({ view, rows: [...more.rows, ...next] }));
    }
  }, [row, rows.length, view, fresh, loaded, total]);
  if (!view) return <Loading error={first.error} />;
  const refs = new Set(view.artifacts.flatMap((a) => Array.isArray(a.content.refs) ? a.content.refs as string[] : []));
  return (
    <div className="block">
      <section className="rows">
        <h2>{view.block.id} {view.block.title} <small>{total} 行</small></h2>
        {rows.map((r) => (
          <div key={r.id} id={`row-${r.id}`} className={`row${r.id === row ? " hit" : ""}${refs.has(r.id) ? " ref" : ""}`}
               onClick={() => onRow(r.id)}>
            <code>{r.id}</code><span className="speaker">{speakerName(r, view.speakers)}</span>
            <p>{r.text}</p>
          </div>
        ))}
        {loaded < total && <div ref={sentinel} className="notice">
          {moreState.busy ? "加载中…" : moreState.error || `已显示 ${rows.length}/${total}`}</div>}
      </section>
      <aside>
        {view.artifacts.length === 0 && <div className="notice">本块还没有提交</div>}
        {view.artifacts.map((a) => <ArtifactCard key={`${a.harness}/${a.kind}`} base={base} artifact={a} onRef={onRow} />)}
      </aside>
    </div>
  );
}

function ArtifactCard({ base, artifact, onRef }: { base: string; artifact: Artifact; onRef: (row: string) => void }) {
  const { content } = artifact;
  const refs = Array.isArray(content.refs) ? content.refs as string[] : [];
  return (
    <article className="artifact">
      <h3>{artifact.harness}<small>{artifact.kind} · {artifact.created_at.slice(0, 16).replace("T", " ")}</small></h3>
      {typeof content.summary === "string" ? <p className="summary">{content.summary}</p>
        : <pre>{JSON.stringify(content, null, 2)}</pre>}
      {refs.length > 0 && <div className="refs">{refs.map((r) => <button key={r} onClick={() => onRef(r)}>{r}</button>)}</div>}
      {artifact.problems.length > 0 && <ul className="problems">{artifact.problems.map((p) => <li key={p}>{p}</li>)}</ul>}
      {artifact.kind !== "reading" && <ReviewForm base={base} artifact={artifact} />}
    </article>
  );
}

const STATUS: Record<Review["status"], string> = { unreviewed: "未审", reviewed: "已审", question: "有疑问" };

function ReviewForm({ base, artifact }: { base: string; artifact: Artifact }) {
  const saved = artifact.review;
  const savedStatus = saved?.status || "unreviewed";
  const savedNote = saved?.note || "";
  const savedRev = saved?.rev || 0;
  const [status, setStatus] = useState<Review["status"]>(savedStatus);
  const [note, setNote] = useState(savedNote);
  const [message, setMessage] = useState<string | null>(null);
  const lastRev = useRef(savedRev);
  useEffect(() => {
    if (savedRev !== lastRev.current) {
      lastRev.current = savedRev;
      setStatus(savedStatus);
      setNote(savedNote);
    }
  }, [savedRev, savedStatus, savedNote]);
  const dirty = status !== savedStatus || note !== savedNote;
  const save = async () => {
    setMessage(null);
    try {
      await post(`${base}/review`, { harness: artifact.harness, kind: artifact.kind, key: artifact.key,
                                     status, note, rev: saved?.rev || 0 });
      setMessage("已保存");
    } catch (error) {
      setMessage((error as Error).message);
    }
  };
  return (
    <div className="review">
      {saved?.stale && <div className="warn">当前产物内容与审阅时不一致</div>}
      <div className="statuses">
        {(Object.keys(STATUS) as Review["status"][]).map((s) => (
          <label key={s}><input type="radio" checked={status === s} onChange={() => setStatus(s)} />{STATUS[s]}</label>
        ))}
      </div>
      <textarea value={note} placeholder="批注" onChange={(e) => setNote(e.target.value)} />
      <button className="primary" disabled={!dirty} onClick={save}>保存</button>
      {message && <span className="muted"> {message}</span>}
    </div>
  );
}

function SearchResults({ base, query, seq, onPick }: {
  base: string; query: string; seq: number; onPick: (block: string, row: string) => void;
}) {
  const result = useResource<{ hits: (Row & { block: string })[]; truncated: boolean }>(
    `${base}/search?q=${encodeURIComponent(query)}&limit=200`, seq);
  if (!result.data) return <Loading error={result.error} text="查找中…" />;
  return (
    <section className="rows search">
      <h2>“{query}”<small>{result.data.hits.length}{result.data.truncated ? "+" : ""} 条</small></h2>
      {result.data.hits.map((r) => (
        <div key={r.id} className="row" onClick={() => onPick(r.block, r.id)}>
          <code>{r.block}</code><code>{r.id}</code><p>{r.text}</p>
        </div>
      ))}
    </section>
  );
}
