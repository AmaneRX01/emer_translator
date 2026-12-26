import { memo, useCallback, useEffect, useMemo, useState } from "react";
import { api, useCatalogProgress, useResource } from "./api";
import { Action, Chip, classLabel, Empty, Loading } from "./ui";
import { BlockPicker } from "./BlockPicker";
import type { BlockSummary } from "./types";

type Mark = { id: number; class: string; level: string; reason: string; harness: string | null; current: boolean;
              alternative?: string | null; rule?: string | null };
type DecideRow = {
  id: string; type: string; speaker: string; source: string;
  base: { id: number; body: string; track: string; stale?: boolean } | null;
  decision: { text: number; stage: string; note: string; at: string } | null;
  // Undecided and not acceptable as double green: left for the user to rule on.
  open: boolean;
  candidates: { track: string; id: number; body: string }[]; marks: Mark[];
};
type DecideBlock = {
  block: string; rows: DecideRow[];
  synopsis: { project: string | null; readers: Record<string, string>; marks: { class: string; level: string; reason: string; diffs: string[] }[] } | null;
};
type DecideStatus = {
  configured: boolean; stage: string; core: string; alternatives: string[]; overrides: Record<string, string>;
  blocks: { block: string; rows: number; decided?: number; open?: number; cross?: Record<string, number>; binding_pending?: number }[];
};

const markLabel = (m: Mark) => classLabel(m.class) + (m.alternative ? `(${m.alternative.split(":").pop()})` : "");

function ReaderReports({ base }: { base: string }) {
  type Report = { harness: string; body: string | null; error: string | null };
  const [revision, refresh] = useState(0);
  const { data, error } = useResource<{ reports: Report[] }>(`${base}/w/reader-reports`, revision);
  return <div className="card">
    <button onClick={() => refresh(v => v + 1)}>刷新报告</button>
    {!data ? <Loading error={error} /> : data.reports.length ? data.reports.map(r =>
      <section key={r.harness}><h3>{r.harness}</h3>
        {r.error ? <p className="error">{r.error}</p> : <div className="wrap">{r.body}</div>}
      </section>) : <p>暂无通读报告。</p>}
  </div>;
}

/** The plan's blocks. Jumping asks the server for the next open row, which triages blocks in plan order and
 * stops at the first hit; the progress view (every block's counts) is only needed for the sidebar chips. */
export function DecidePage({ base, seq, stage, block, row, go }: {
  base: string; seq: number; stage: string; block: string | null; row: string | null;
  go: (stage: string, block?: string | null, row?: string | null) => void;
}) {
  const { data: status, error, full: progress, open, toggle } = useCatalogProgress<DecideStatus>(`${base}/w/decide/${stage}`, seq);
  const [jumping, setJumping] = useState(false);
  const [notice, setNotice] = useState("");
  const [reports, setReports] = useState(false);
  const openTotal = progress.data?.blocks.reduce((n, b) => n + (b.open || 0), 0);
  // The next open row after ``after``/``from`` (in plan order, wrapping round).
  const jump = useCallback(async (after: string | null, from: string | null = null) => {
    setJumping(true);
    setNotice("");
    try {
      const query = new URLSearchParams({ ...(after ? { block: after } : {}), ...(from ? { row: from } : {}) });
      const next = await api<{ block: string | null; row: string | null }>(`${base}/w/decide/${stage}/next?${query}`);
      if (!next.block) setNotice("没有待裁定的行");
      else if (next.block === after && next.row === from) setNotice("没有其他待裁定的行");
      else go(stage, next.block, next.row);
    } catch (e) {
      setNotice((e as Error).message);
    } finally {
      setJumping(false);
    }
  }, [base, stage, go]);
  return (
    <div className="split">
      <aside className="side scroll">
        <h3>检查与定稿</h3>
        {status?.configured && <>
          <p className="muted">核心 {status.core}</p>
          <div className="toolbar">
            <BlockPicker base={base} seq={seq} planned={status.blocks.map((b) => b.block)} name="定稿"
                         url={`${base}/w/decide/${status.stage}/add-blocks`} />
            <button aria-expanded={open} onClick={toggle}>{open ? "收起各块进度" : "查看各块进度"}</button>
          </div>
          {open && !progress.data && <p className="muted">{progress.error || "正在核对各块进度…"}</p>}
          <div className="toolbar">
            <button className="primary" disabled={jumping} onClick={() => void jump(null)}>
              {jumping ? "正在查找待裁定…" : openTotal === undefined ? "定位待裁定" : `定位待裁定（${openTotal}）`}</button>
            <Action url={`${base}/w/decide/review/accept`} body={{}} label="接受全部双绿行"
                    confirm="计划内所有未定稿、语义与结构双绿且无红黄、定文就绪的行将按现选译文定稿。继续？"
                    onDone={(reply) => {
                      const { accepted, left_for_user } = reply as { accepted: number; left_for_user: number };
                      setNotice(`已接受 ${accepted} 行，${left_for_user} 行待裁定`);
                    }} />
          </div>
          <p className="muted">待裁定：尚未定稿，且不能按双绿接受的行——语义、结构未双绿，或有红黄标记、定文未就绪、没有可用译文。</p>
          {notice && <p role="status">{notice}</p>}
          {status.blocks.map((b) => (
            <button key={b.block} className={`listitem${b.block === block ? " current" : ""}`}
                    onClick={() => go(stage, b.block)}>
              {b.block} <small>{b.decided === undefined ? `${b.rows} 行` : `${b.decided}/${b.rows}`}</small>
              {!!b.open && <Chip text={`待裁${b.open}`} level="pending" title="未定稿且非双绿的行" />}
              {!!b.cross?.red && <Chip text={`红${b.cross.red}`} level="red" />}
              {!!b.cross?.yellow && <Chip text={`黄${b.cross.yellow}`} level="yellow" />}
              {!!b.binding_pending && <Chip text={`定文${b.binding_pending}`} level="bad" />}
            </button>))}
        </>}
      </aside>
      <main className="scroll pad">
        {status?.configured && <details onToggle={e => setReports(e.currentTarget.open)}>
          <summary>通读报告（全作，含剧透）</summary>
          {reports && <ReaderReports key={base} base={base} />}
        </details>}
        {!status ? <Loading error={error} /> : !status.configured
          ? <Empty title="尚未登记检查与定稿计划">先建好 review 阶段的检查 harness，再用
            <code>python cli/emt.py review init &lt;项目&gt; --plan 计划.json</code> 登记核心译本与各块。</Empty>
          : block && status.blocks.some((b) => b.block === block)
          ? <DecideBlockView key={`${status.stage}/${block}`} base={base} seq={seq} stage={status.stage} block={block}
                             focus={row} jumping={jumping} focusRow={(id) => go(stage, block, id)}
                             nextAfter={(from) => void jump(block, from)}
                             onRemove={() => {
                               setNotice(`已将 ${block} 移出审核计划`);
                               go(stage);
                             }} />
          : <div className="notice">点“定位待裁定”逐条处理未定稿的非双绿行；也可在左侧选一个块逐行检查并定稿。</div>}
      </main>
    </div>
  );
}

type Inspection = { selected: number; already_decided: number; ready: boolean; token: string; problems: string[] };

function DecideBlockView({ base, seq, stage, block, focus, jumping, focusRow, nextAfter, onRemove }: {
  base: string; seq: number; stage: string; block: string; focus: string | null; jumping: boolean;
  focusRow: (row: string) => void; nextAfter: (row: string | null) => void; onRemove: () => void;
}) {
  const { data, error } = useResource<DecideBlock>(`${base}/w/decide/${stage}?block=${encodeURIComponent(block)}`, seq);
  const [onlyOpen, setOnlyOpen] = useState(!!focus);
  const [selected, setSelected] = useState<Record<string, number | null>>({});
  const [inspection, setInspection] = useState<{ key: string; result: Inspection } | null>(null);
  const [notice, setNotice] = useState("");
  // Stable across renders so the memoized rows only re-render when their own props change.
  const changeSelection = useCallback((id: string, value: number | null, checked: boolean) => {
    setNotice("");
    setSelected((previous) => {
      if (checked) return { ...previous, [id]: value };
      const next = { ...previous };
      delete next[id];
      return next;
    });
  }, []);
  const loaded = !!data;
  useEffect(() => {
    if (loaded && focus) document.getElementById(`decide-${focus}`)?.scrollIntoView({ block: "start" });
  }, [loaded, focus]);
  if (!data) return <Loading error={error} />;
  const openRows = data.rows.filter((r) => r.open);
  // The focused row stays in the filtered list after it is decided, so the page does not jump under the user.
  const rows = onlyOpen ? data.rows.filter((r) => r.open || r.id === focus) : data.rows;
  // The next open row after the focused one; past the block's last, the next block with open rows.
  const at = focus ? data.rows.findIndex((r) => r.id === focus) : -1;
  const next = data.rows.slice(at + 1).find((r) => r.open);
  const selectedRows = Object.keys(selected);
  const selectedStale = data.rows.filter((r) => Object.hasOwn(selected, r.id) && !r.decision && r.base?.stale).length;
  const blockStale = data.rows.filter((r) => !r.decision && r.base?.stale).length;
  const key = JSON.stringify([selected, seq]);
  const result = inspection?.key === key ? inspection.result : null;
  return (
    <>
      <h2>{block} <small>{data.rows.filter((r) => r.decision).length}/{data.rows.length} 已定稿 · 待裁定 {openRows.length}</small></h2>
      <div className="toolbar sticky">
        <label><input type="checkbox" checked={onlyOpen} onChange={(e) => setOnlyOpen(e.target.checked)} />只看待裁定</label>
        <button className="primary" disabled={jumping} onClick={() => (next ? focusRow(next.id) : nextAfter(focus))}>
          {jumping ? "正在查找…" : "下一条待裁定"}</button>
        <Action url={`${base}/w/decide/${stage}/remove-blocks`} body={{ block: [block] }} label="移出审核计划" tone="danger"
                confirm={`将 ${block} 移出审核计划？审核标记和已有定稿会保留。`} onDone={onRemove} />
        <Action url={`${base}/w/decide/${stage}/inspect`} body={{ block, row: selectedRows }} label="检查选中行"
                disabled={!selectedRows.length} onDone={(reply) => setInspection({ key, result: reply as Inspection })} />
        <Action url={`${base}/w/decide/${stage}/confirm`}
                body={{ block, row: selectedRows, expected: selected, ...(selectedStale ? { allow_stale: true } : {}) }}
                label={`定稿选中行（${selectedRows.length}）`} tone="primary" disabled={!selectedRows.length}
                confirm={selectedStale
                  ? `所选 ${selectedRows.length} 行中有 ${selectedStale} 行译文依据已变，确认已复核并按当前译文定稿？`
                  : `确认将所选 ${selectedRows.length} 行按当前译文定稿？`}
                onDone={(reply) => {
                  setNotice(`本次已定稿 ${(reply as { newly_decided: number }).newly_decided} 行`);
                  setSelected({});
                }} />
        <Action url={`${base}/w/decide/review/accept`} body={{ block }} label="接受本块双绿行" />
        <Action url={`${base}/w/decide/${stage}/confirm`}
                body={{ block, expected: Object.fromEntries(data.rows.map((r) => [r.id, r.base?.id ?? null])), ...(blockStale ? { allow_stale: true } : {}) }}
                label="确认本块（未定稿的行采用现选）"
                confirm={blockStale
                  ? `本块未定稿的行中有 ${blockStale} 行译文依据已变，确认已复核并全部采用现选文字？`
                  : "未单独定稿的行将采用现选文字。继续？"} />
      </div>
      {result && <div className={result.ready ? "notice" : "warn"} role="status">
        {result.ready ? `所选 ${result.selected} 行已通过定稿条件检查` : result.problems.join("；")}
      </div>}
      {notice && <div className="notice" role="status">{notice}</div>}
      {data.synopsis && <SynopsisPanel synopsis={data.synopsis} />}
      {rows.map((r) => <DecideRowView key={r.id} base={base} stage={stage} block={block} row={r} focused={r.id === focus}
                            selected={Object.hasOwn(selected, r.id)} onSelect={changeSelection} />)}
    </>
  );
}

function SynopsisPanel({ synopsis }: { synopsis: NonNullable<DecideBlock["synopsis"]> }) {
  return (
    <details className="card" open={synopsis.marks.some((m) => m.level !== "green" && m.class === "synopsis")}>
      <summary>第四类·梗概比对 {synopsis.marks.map((m, i) => <Chip key={i} text={`${classLabel(m.class)}:${m.level}`} level={m.level} title={m.reason} />)}</summary>
      <p><b>项目梗概</b> {synopsis.project}</p>
      {Object.entries(synopsis.readers).map(([k, v]) => <p key={k}><b>{k}</b> {v}</p>)}
      {synopsis.marks.map((m, i) => <p key={i} className="muted wrap">{m.reason}{m.diffs.length ? "；" + m.diffs.join("；") : ""}</p>)}
    </details>
  );
}

const DecideRowView = memo(function DecideRowView({ base, stage, block, row, focused, selected, onSelect }: {
  base: string; stage: string; block: string; row: DecideRow; focused: boolean; selected: boolean;
  onSelect: (id: string, value: number | null, checked: boolean) => void;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const [note, setNote] = useState(row.decision?.note || "");
  const url = `${base}/w/decide/${stage}/set`;
  return (
    <div id={`decide-${row.id}`} className={`decide-row${row.decision ? " decided" : ""}${focused ? " focused" : ""}`}>
      <div className="head"><label><input type="checkbox" aria-label={`选择 ${row.id}`} checked={selected}
          disabled={!!row.decision && !selected} onChange={(e) => onSelect(row.id, row.base?.id ?? null, e.target.checked)} />
          <code>{row.id}</code></label> <span className="speaker">{row.speaker}</span>
        {row.marks.map((m) => (
          <Chip key={m.id} text={`${markLabel(m)}:${m.level}`}
                level={m.level} title={`${m.harness || ""} ${m.rule ? `规则 ${m.rule} ` : ""}${m.reason}`} faded={!m.current} />))}
        {row.decision ? <Chip text={`已定稿·${row.decision.stage}`} level="ok" />
          : row.open ? <Chip text="待裁定" level="bad" />
          : <Chip text="未定稿·双绿" level="yellow" title="可由“接受双绿行”按现选译文定稿" />}
        {!row.decision && row.base?.stale && <Chip text="依据已变" level="stale"
          title="现选译文的术语、规则或同块草稿已变更，请核对译文后再确认或改写" />}
      </div>
      <p className="source">{row.source}</p>
      <p className="base">{row.base?.body ?? "（无现选文字）"} <small>{row.base?.track}</small></p>
      {row.marks.filter((m) => m.current && m.reason && !["green", "clear"].includes(m.level)).map((m) => (
        <p key={m.id} className={`opinion ${m.level}`}>
          <Chip text={markLabel(m)} level={m.level} />
          {m.harness && <small>{m.harness} </small>}{m.rule && <small>规则 {m.rule} </small>}{m.reason}
        </p>))}
      <div className="versions">
        {row.candidates.filter((v) => v.id !== row.base?.id).map((v) => (
          <div key={v.track} className="version"><small>{v.track}</small> <span>{v.body}</span>
            <Action url={url} body={{ row: row.id, use: v.track, note }} label="采用" /></div>))}
      </div>
      {editing === null ? <button onClick={() => setEditing(row.base?.body || "")}>改写</button> : (
        <div className="edit">
          <textarea value={editing} onChange={(e) => setEditing(e.target.value)} />
          <input placeholder="说明" value={note} onChange={(e) => setNote(e.target.value)} />
          <Action url={url} body={{ row: row.id, text: editing, note }} label="保存改写" tone="primary" onDone={() => setEditing(null)} />
          <button onClick={() => setEditing(null)}>取消</button>
        </div>)}
      {!row.decision && row.base && <Action url={`${base}/w/decide/${stage}/confirm`}
          body={{ block, row: row.id, expected: { [row.id]: row.base.id }, ...(row.base.stale ? { allow_stale: true } : {}) }}
          label={row.base.stale ? "复核并确认本行" : "确认本行"} />}
    </div>
  );
});

// ---- END ------------------------------------------------------------------------

type FinalRow = { id: string; source: string; speaker: string | null; text: string | null;
  consistent: boolean; token: string; expected_inputs: string };

const editionQuery = (edition: string) => (edition ? `edition=${encodeURIComponent(edition)}` : "");

/** Final text of the original work or of one adapted edition. The route only names the block, whose edition is
 * shown; picking another edition in the selector clears the block. */
export function EndPage({ base, seq, block, row, go, openBlock }: {
  base: string; seq: number; block: string | null; row: string | null; go: (b: string) => void; openBlock: (b: string) => void;
}) {
  const blocksRes = useResource<{ blocks: BlockSummary[] }>(`${base}/blocks`, seq);
  const blocks = blocksRes.data?.blocks;
  // "" is the original work. A selected block decides the edition; the pick only applies while none is selected.
  const [picked, setPicked] = useState("");
  const editions = useMemo(() => [...new Set((blocks || []).flatMap((b) => (b.edition ? [b.edition] : [])))], [blocks]);
  const current = blocks?.find((b) => b.id === block);
  const blockEdition = current?.edition || "";
  const edition = current ? blockEdition : picked;
  const shown = useMemo(() => (blocks || []).filter((b) => (b.edition || "") === edition), [blocks, edition]);
  const query = editionQuery(edition);
  // Wait for the block list so the status is fetched once, for the edition the selected block belongs to.
  const status = useResource<{ ready: number; total: number; consistent: boolean }>(
    blocks ? `${base}/w/product/status${query ? `?${query}` : ""}` : null, seq);
  const pick = (next: string) => {
    setPicked(next);
    if (current && next !== blockEdition) go("");
  };
  return (
    <div className="split">
      <aside className="side scroll">
        <h3>当前终稿</h3>
        <select value={edition} onChange={(e) => pick(e.target.value)}>
          <option value="">原作</option>
          {editions.map((e) => <option key={e} value={e}>改写版本 {e}</option>)}
        </select>
        {status.data ? <p>一致：{status.data.ready} / {status.data.total}</p>
          : status.error ? <p className="error">{status.error}</p> : <p className="muted">加载中…</p>}
        <p className="muted">逐句保存后立即生效。导出要求所有终稿与相关输入一致。</p>
        {shown.map((b) => <button key={b.id} className={`listitem${b.id === block ? " current" : ""}`} onClick={() => go(b.id)}>{b.id}</button>)}
      </aside>
      <main className="scroll pad">{!blocks ? <Loading error={blocksRes.error} />
        : block ? <><button className="link" onClick={() => openBlock(block)}>查看本块译文对照</button>
          <EndBlock key={block} base={base} seq={seq} block={block} edition={blockEdition} focus={row} /></>
          : <div className="notice">在左侧选择一个块，逐句查看和修改当前终稿。</div>}</main>
    </div>
  );
}

/** ``focus``: a row opened from the search page, scrolled to and outlined. */
function EndBlock({ base, seq, block, edition, focus }: { base: string; seq: number; block: string; edition: string; focus: string | null }) {
  const query = editionQuery(edition);
  const resource = useResource<{ rows: FinalRow[] }>(
    `${base}/w/product?block=${encodeURIComponent(block)}${query ? `&${query}` : ""}`, seq);
  const loaded = !!resource.data;
  useEffect(() => {
    if (loaded && focus) document.getElementById(`end-${focus}`)?.scrollIntoView({ block: "center" });
  }, [loaded, focus]);
  if (!resource.data) return <Loading error={resource.error} />;
  return <><h2>{block}{edition && <small> 改写版本 {edition}</small>}</h2>
    {resource.data.rows.map((row) => <EndRow key={row.id} base={base} row={row} focused={row.id === focus} />)}</>;
}

function EndRow({ base, row, focused }: { base: string; row: FinalRow; focused: boolean }) {
  const [text, setText] = useState<string | null>(null);
  return (
    <div id={`end-${row.id}`} className={`decide-row${row.consistent ? " decided" : " pending"}${focused ? " focused" : ""}`}>
      <div className="head"><code>{row.id}</code><span className="speaker">{row.speaker}</span>
        <Chip text={row.consistent ? "一致" : "不一致"} level={row.consistent ? "green" : "yellow"} /></div>
      <p className="source">{row.source}</p>
      {text === null ? <p className="base" title="点击修改" onClick={() => setText(row.text ?? "")}>{row.text ?? "尚无终稿"}</p> : (
        <div className="edit"><textarea value={text} onChange={(e) => setText(e.target.value)} />
          <Action url={`${base}/w/end/set`} body={{ row: row.id, text, expected: row.token, expected_inputs: row.expected_inputs }} label="保存修改" tone="primary" onDone={() => setText(null)} />
          <button onClick={() => setText(null)}>取消</button></div>)}
    </div>
  );
}
