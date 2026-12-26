import { useEffect, useMemo, useRef, useState, type InputHTMLAttributes, type ReactNode } from "react";
import { useResource } from "./api";
import { Chip, Loading } from "./ui";

type Hit = { id: string; block: string; edition: string | null; speakers: string[]; source: string; text: string | null };
type Found = { total: number; offset: number; limit: number; editions: string[];
  speakers: { name: string; count: number }[]; rows: Hit[] };

const PAGE = 100;

/** Search every translatable line by text, speaker, block, edition and final-text status. The filters live in
 * the route (``query``), so going back from the End page restores the search. Typing replaces the history entry
 * instead of adding one per keystroke. */
export function SearchPage({ base, seq, query, go, endHref }: {
  base: string; seq: number; query: string; go: (query: string, replace?: boolean) => void;
  endHref: (block: string, row: string) => string;
}) {
  const params = useMemo(() => new URLSearchParams(query), [query]);
  const set = (patch: Record<string, string | null>, replace = false) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) v ? next.set(k, v) : next.delete(k);
    if (!("offset" in patch)) next.delete("offset");
    go(next.toString(), replace);
  };
  const [who, setWho] = useState("");
  const found = useResource<Found>(`${base}/w/find?${params}${params.has("limit") ? "" : `&limit=${PAGE}`}`, seq);
  const data = found.data;
  const speaker = params.get("speaker");
  const offset = Number(params.get("offset") || 0);
  const speakers = (data?.speakers || []).filter((s) => !who || s.name.toLowerCase().includes(who.toLowerCase()));
  const mark = useMemo(() => highlighter(params.get("q") || "", params.get("regex") === "1"), [params]);
  const field = params.get("in") || "all";
  return (
    <div className="split">
      <aside className="side scroll">
        <h3>人物</h3>
        <input placeholder="筛选人物名" value={who} onChange={(e) => setWho(e.target.value)} />
        <button className={`listitem${speaker ? "" : " current"}`} onClick={() => set({ speaker: null })}>全部人物</button>
        {speaker && !data?.speakers.some((s) => s.name === speaker) &&
          <button className="listitem current" onClick={() => set({ speaker: null })}>{speaker} <small>0</small></button>}
        {speakers.map((s) => (
          <button key={s.name} className={`listitem${s.name === speaker ? " current" : ""}`}
                  onClick={() => set({ speaker: s.name === speaker ? null : s.name })}>
            {s.name} <small>{s.count}</small></button>))}
      </aside>
      <main className="scroll pad">
        <div className="toolbar sticky">
          <Debounced type="search" placeholder="检索台词（原文或终稿）" autoFocus value={params.get("q") || ""}
                     onCommit={(v) => set({ q: v || null }, true)} />
          <select value={field} aria-label="检索字段" onChange={(e) => set({ in: e.target.value === "all" ? null : e.target.value })}>
            <option value="all">原文和终稿</option><option value="source">仅原文</option><option value="text">仅终稿</option>
          </select>
          <label><input type="checkbox" checked={params.get("regex") === "1"}
                        onChange={(e) => set({ regex: e.target.checked ? "1" : null })} />正则</label>
          <select value={params.get("scope") || ""} aria-label="版本" onChange={(e) => set({ scope: e.target.value || null })}>
            <option value="">全部版本</option><option value="original">原作</option>
            {data?.editions.map((e) => <option key={e} value={`edition:${e}`}>改写版本 {e}</option>)}
          </select>
          <Debounced placeholder="块 ID 包含" size={10} value={params.get("block") || ""}
                     onCommit={(v) => set({ block: v || null }, true)} />
          <select value={params.get("status") || "all"} aria-label="终稿状态"
                  onChange={(e) => set({ status: e.target.value === "all" ? null : e.target.value })}>
            <option value="all">全部终稿状态</option><option value="present">已有终稿</option><option value="missing">尚无终稿</option>
          </select>
          {query && <button onClick={() => go("")}>清空条件</button>}
        </div>
        {!data ? <Loading error={found.error} /> : <>
          {found.error && <div className="notice" role="alert">{found.error}</div>}
          <p className="muted">共 {data.total} 条{speaker && ` · 人物 ${speaker}`}
            {data.total > 0 && ` · 第 ${data.offset + 1}–${Math.min(data.offset + data.limit, data.total)} 条`}。点击一行跳到终稿对应位置。</p>
          {data.rows.map((r) => (
            <a key={r.id} className={`decide-row find-row${r.text === null ? "" : " decided"}`} href={endHref(r.block, r.id)}>
              <div className="head"><code>{r.block}</code> <code>{r.id}</code>
                <span className="speaker">{r.speakers.join("、")}</span>
                {r.edition && <Chip text={`改写·${r.edition}`} />}</div>
              <p className="source">{field === "text" ? r.source : mark(r.source)}</p>
              <p className="base">{r.text === null ? <span className="muted">尚无终稿</span> : field === "source" ? r.text : mark(r.text)}</p>
            </a>))}
          {data.total > data.limit && <div className="toolbar">
            <button disabled={offset <= 0} onClick={() => set({ offset: offset > PAGE ? String(offset - PAGE) : null })}>上一页</button>
            <button disabled={offset + PAGE >= data.total} onClick={() => set({ offset: String(offset + PAGE) })}>下一页</button>
          </div>}
        </>}
      </main>
    </div>
  );
}

/** An input that commits its text a moment after typing stops, and takes over the value when it changes from
 * outside (back navigation, clearing the filters). */
function Debounced({ value, onCommit, ...props }: { value: string; onCommit: (value: string) => void }
  & Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange">) {
  const [text, setText] = useState(value);
  const sent = useRef(value);
  const commit = useRef(onCommit);
  commit.current = onCommit;
  useEffect(() => { if (value !== sent.current) { sent.current = value; setText(value); } }, [value]);
  useEffect(() => {
    if (text === sent.current) return;
    const timer = setTimeout(() => { sent.current = text; commit.current(text); }, 250);
    return () => clearTimeout(timer);
  }, [text]);
  return <input {...props} value={text} onChange={(e) => setText(e.target.value)} />;
}

/** Wraps the query's matches in <mark>. The server matches case-insensitively (Python regex); a pattern that
 * JavaScript cannot compile is shown without highlighting. */
function highlighter(query: string, regex: boolean): (value: string) => ReactNode {
  if (!query) return (value) => value;
  let pattern: RegExp;
  try {
    pattern = new RegExp(regex ? query : query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "giu");
  } catch {
    return (value) => value;
  }
  return (value) => {
    const parts: ReactNode[] = [];
    let last = 0;
    for (const m of value.matchAll(pattern)) {
      if (!m[0]) continue;
      parts.push(value.slice(last, m.index), <mark key={m.index}>{m[0]}</mark>);
      last = m.index! + m[0].length;
    }
    return parts.length ? [...parts, value.slice(last)] : value;
  };
}
