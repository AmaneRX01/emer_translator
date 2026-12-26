import { useState } from "react";
import { useResource } from "./api";
import { Action, Chip, Loading } from "./ui";

/** ``titled``: the title is set in guides.yaml rather than derived from the body's heading or the file name. */
export type Guide = {
  file: string; title: string; titled: boolean; stages: string[]; tags: "*" | string[]; reveal_after?: string;
  body: string | null;
  draft?: boolean;
  editions?: string[];
  /** Why the body file cannot be read (e.g. not UTF-8); ``body`` is then null. */
  unreadable?: string;
};
type TagDef = {
  tag: string; label?: string; kind?: string; speakers?: string[]; binding_policy?: string; route?: string; note?: string;
};
type BlockTags = { id: string; title: string | null; stored: string[]; tags: string[] };
type View = {
  editions: string[];
  guides: Guide[]; unlisted: { file: string; body: string }[]; returned: string[];
  /** Body files whose names cannot be a guide (the user must rename them). */
  invalid: string[];
  /** guides.yaml entries that cannot apply as written, and body files that cannot be read. */
  problems: string[];
  /** Body files (listed or not) that cannot be read as UTF-8; fix them on disk or delete them. */
  unreadable: { file: string; problem: string }[];
  matrix: Record<string, Record<string, string[]>>; scopes: string[]; tags: TagDef[]; blocks: BlockTags[];
};
type Briefing = {
  scope: string; block: string | null;
  tags: { tag: string; label: string; kind: string; rows?: string[] }[];
  briefing: { guide: string; title: string; via: "*" | string[]; body: string }[];
};

// Route ids that can never be guide files (file segments start with a letter or digit):
// "+" opens a new guide, "+<file>" gives routing to an unlisted body file.
const NEW = "+";
const EMPTY: Guide = { file: "", title: "", titled: false, stages: [], tags: "*", body: null };

/** Translation guides: Markdown bodies under guides/, routed to stages and tagged blocks by guides.yaml. */
export function GuidesPage({ base, seq, tab, id, go }: {
  base: string; seq: number; tab: string; id: string | null; go: (tab: string, id?: string | null) => void;
}) {
  const [revision, setRevision] = useState(0);
  const refresh = () => setRevision((v) => v + 1);
  const { data, error } = useResource<View>(`${base}/w/guides`, seq + revision);
  if (!data) return <Loading error={error} />;
  const adopting = id && id !== NEW && id.startsWith(NEW) ? data.unlisted.find((u) => u.file === id.slice(1)) : undefined;
  const current = id === NEW ? EMPTY : adopting ? { ...EMPTY, ...adopting }
    : data.guides.find((g) => g.file === id) || null;
  const tag = data.tags.find((t) => t.tag === id) ?? data.tags[0];
  return (
    <div className="split">
      <div className="side scroll">
        <nav className="tabs small">
          {([["matrix", "矩阵"], ["tags", "块标签"], ["by-tag", "标签指导"], ["preview", "预览"]] as const).map(([t, label]) => (
            <button key={t} className={tab === t ? "current" : ""} onClick={() => go(t)}>{label}</button>))}
        </nav>
        {tab === "by-tag" ? data.tags.map((t) => (
          <button key={t.tag} className={`listitem ${t.tag === tag?.tag ? "current" : ""}`} onClick={() => go(tab, t.tag)}>
            {t.label || t.tag} {t.label && <small>{t.tag}</small>}
          </button>)) : <>
        <button className="listitem" onClick={() => go(tab, NEW)}>＋ 新指导</button>
        {data.guides.map((g) => (
          <button key={g.file} className={`listitem ${g.file === id ? "current" : ""}`} onClick={() => go(tab, g.file)}>
            <span>{g.title}</span> {g.unreadable ? <Chip text="无法读取" level="red" title={g.unreadable} />
              : g.body === null && <Chip text="缺正文" level="red" />}
            <br /><small>{g.file} · {g.stages.join(" ")} · {g.draft ? "待统筹对话确认分块" : viaLabel(g.tags)}
              {g.editions && ` · 仅 ${g.editions.join("、")}`}{g.reveal_after && ` · ${g.reveal_after} 后可见`}</small>
          </button>))}
        {data.unlisted.length > 0 && <>
          <h3>未适配的正文</h3>
          {data.unlisted.map(({ file }) => (
            <button key={file} className={`listitem ${NEW + file === id ? "current" : ""}`} onClick={() => go(tab, NEW + file)}>
              <span>{file}</span> <Chip text="未适配" level="yellow" />
            </button>))}
        </>}
        {data.invalid.length > 0 && <>
          <h3>无法适配的文件名</h3>
          <p className="muted">这些 guides/ 下的文件名不能作为指导：路径每一段只能用字母、数字和 <code>.</code> <code>_</code> <code>-</code>，
            且以字母或数字开头。请改名后再适配。</p>
          {data.invalid.map((file) => <div key={file} className="listitem"><span>{file}</span> <Chip text="需改名" level="red" /></div>)}
        </>}
        {data.unreadable.length > 0 && <>
          <h3>无法读取的正文</h3>
          <p className="muted">这些文件不是 UTF-8 文本。请用编辑器改存为 UTF-8，或删除后重写。</p>
          {data.unreadable.map(({ file, problem }) => (
            <div key={file} className="listitem"><span title={problem}>{file}</span> <Chip text="非 UTF-8" level="red" title={problem} />
              {!data.invalid.includes(file) && <Action url={`${base}/w/guide/remove`} body={{ file }} label="删除" tone="danger"
                onDone={refresh}
                confirm={`删除 guides/${file}.md${data.guides.some((g) => g.file === file) ? " 及其适配" : ""}？`} />}
            </div>))}
        </>}
        {data.returned.length > 0 && <>
          <h3>退回重写中</h3>
          <p className="muted">检查阶段退回的指导，重写前不会发给 harness。</p>
          {data.returned.map((file) => <div key={file} className="listitem"><span>{file}</span> <Chip text="退回" level="yellow" /></div>)}
        </>}
        </>}
      </div>
      <main className="scroll pad">
        {data.problems.length > 0 && (
          <div className="warn">
            <b>guides.yaml 中有 {data.problems.length} 处无法生效：</b>
            <ul>{data.problems.map((p, i) => <li key={i}>{p}</li>)}</ul>
          </div>)}
        {tab !== "by-tag" && current && <Editor key={id!} base={base} data={data} guide={current} adopting={!!adopting}
                            onSaved={(file) => { refresh(); go(tab, file); }} />}
        {tab === "matrix" && <Matrix data={data} open={(file) => go(tab, file)} />}
        {tab === "tags" && <Tags base={base} data={data} refresh={refresh} />}
        {tab === "by-tag" && (tag ? <TagGuides key={tag.tag} base={base} tag={tag} guides={data.guides} refresh={refresh} />
          : <p className="notice">暂无标签。第四阶段确认分块后，可在这里调整每个标签的指导。</p>)}
        {tab === "preview" && <Preview base={base} seq={seq + revision} data={data} />}
      </main>
    </div>
  );
}

function stageOf(scope: string) {
  return scope.split(".")[0];
}

const tagLabel = (data: View, tag: string) => data.tags.find((x) => x.tag === tag)?.label || tag;
const viaLabel = (via: "*" | string[]) => (via === "*" ? "全部块" : via.length ? `标签 ${via.join("、")}` : "暂停下发");

function Matrix({ data, open }: { data: View; open: (file: string) => void }) {
  const stages = [...new Set(data.scopes.map(stageOf))];
  const rows = ["*", ...data.tags.map((t) => t.tag)];
  const label = (t: string) => (t === "*" ? "全部块" : tagLabel(data, t));
  const guides = new Map(data.guides.map(g => [g.file, g]));
  const cell = (tag: string, stage: string) => {
    const found: [string, string][] = [];
    for (const [scope, byTag] of Object.entries(data.matrix)) {
      if (stageOf(scope) !== stage) continue;
      const role = scope.includes(".") ? scope.split(".")[1] : "";
      for (const file of byTag[tag] || []) found.push([file, role]);
    }
    return found;
  };
  const used = rows.filter((t) => stages.some((s) => cell(t, s).length));
  return (
    <>
      <h2>阶段 × 标签</h2>
      <p className="muted">格子里是对该阶段（或其某一角色）、带该标签的块生效的翻译指导，按 guides.yaml 中的顺序；点击编辑。没有指导的标签不列出。</p>
      <table className="grid">
        <thead><tr><th>标签</th>{stages.map((s) => <th key={s}>{s}</th>)}</tr></thead>
        <tbody>{used.map((t) => (
          <tr key={t}><td>{label(t)}{t !== "*" && <small> {t}</small>}</td>
            {stages.map((s) => <td key={s}>{cell(t, s).map(([file, role]) => (
              <button key={file + role} className="chip" title={guides.get(file)?.title} onClick={() => open(file)}>
                {file}{role && <small>·{role}</small>}{guides.get(file)?.editions && <small> · {guides.get(file)?.editions?.join("、")}</small>}</button>))}</td>)}
          </tr>))}</tbody>
      </table>
    </>
  );
}

function Editor({ base, data, guide, adopting, onSaved }: {
  base: string; data: View; guide: Guide; adopting: boolean; onSaved: (file: string | null) => void;
}) {
  const creating = !guide.file;
  const listed = !creating && !adopting;
  const [d, setD] = useState({
    // A derived title starts empty so that it is never saved as a fixed one unless the user types it.
    file: guide.file, title: guide.titled ? guide.title : "", stages: guide.stages, body: guide.body ?? "",
    tags: guide.tags, reveal: guide.reveal_after || "", editions: guide.editions?.join(" ") ?? "",
  });
  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
  const body = {
    file: d.file.trim(), stage: d.stages, tag: d.tags === "*" ? null : d.tags, reveal_after: d.reveal || null,
    title: d.title.trim() || null, edition: d.editions.trim() ? d.editions.trim().split(/[\s,，、]+/) : null,
    text: d.body === (guide.body ?? "") ? null : d.body,  // null keeps the body file as it is
  };
  const stages = [...new Set(data.scopes.map(stageOf))];
  const roles = (s: string) => data.scopes.filter((x) => x.startsWith(s + "."));
  const selectedTags = d.tags === "*" ? [] : d.tags;
  const tagOptions = [...new Set([...data.tags.map((t) => t.tag), ...selectedTags])];
  const problem = !body.file ? "请填写文件名" : !d.stages.length ? "请至少选一个阶段"
    : body.edition && d.stages.some(s => stageOf(s) !== "adapt") ? "限定版本时仅可选择 adapt 阶段及其角色" : "";
  return (
    <div className="card">
      <h3>{creating ? "新指导" : adopting ? `为 ${guide.file} 登记适配` : `指导 ${guide.file}`}</h3>
      {listed && guide.unreadable ? <p className="error">正文文件 guides/{guide.file}.md 无法读取：{guide.unreadable}。在下方写入新正文并保存会覆盖它。</p>
        : listed && guide.body === null && <p className="error">正文文件 guides/{guide.file}.md 不存在；保存时写入下方正文即可补上。</p>}
      <div className="edit">
        {creating && <label>文件 <input value={d.file} placeholder="guides/ 下去掉 .md 的相对路径，如 voice/emma"
                                       onChange={(e) => setD({ ...d, file: e.target.value })} /></label>}
        <label>标题 <input value={d.title}
                          placeholder={`留空则取正文一级标题或文件名${listed && !guide.titled ? `（当前：${guide.title}）` : ""}`}
                          onChange={(e) => setD({ ...d, title: e.target.value })} /></label>
        <fieldset className="guide-tag-field">
          <legend>适用标签</legend>
          <div className="tag-options">
            <label><input type="checkbox" checked={d.tags === "*"}
                          onChange={(e) => setD({ ...d, tags: e.target.checked ? "*" : [] })} />全部块</label>
            {tagOptions.map((t) => (
              <label key={t}><input type="checkbox" checked={selectedTags.includes(t)}
                                    onChange={() => setD({ ...d, tags: toggle(selectedTags, t) })} />
                {tagLabel(data, t)}{tagLabel(data, t) !== t && <small>{t}</small>}
              </label>))}
          </div>
          {!tagOptions.length && <small>项目尚未定义标签。</small>}
          {d.tags !== "*" && !selectedTags.length && <small>保存后将暂停下发这份指导。</small>}
        </fieldset>
        <div className="guide-stages">阶段 / 角色{stages.map((s) => (
          <span key={s} className="chip">
            {roles(s).length > 0 && <b>{s}：</b>}
            {[s, ...roles(s)].map((x) => (
              <label key={x}><input type="checkbox" checked={d.stages.includes(x)}
                                    onChange={() => setD({ ...d, stages: toggle(d.stages, x) })} />
                {x === s ? (roles(s).length ? "全部角色" : s) : x.split(".")[1]} </label>))}
          </span>))}
        </div>
        {(d.editions || d.stages.some(s => stageOf(s) === "adapt")) && <label>改写版本（多个 ID 用空格分隔，留空适用于所有版本）
          <input value={d.editions} onChange={e => setD({ ...d, editions: e.target.value })} />
          {data.editions.length > 0 && <small>已登记版本 {data.editions.join("、")}</small>}
        </label>}
        <label>可见起点（读者视野里出现该块之后才给出；留空为始终可见）
          <select value={d.reveal} onChange={(e) => setD({ ...d, reveal: e.target.value })}>
            <option value="">（始终可见）</option>
            {d.reveal && !data.blocks.some((b) => b.id === d.reveal) && <option value={d.reveal}>{d.reveal}（未知块）</option>}
            {data.blocks.map((b) => <option key={b.id} value={b.id}>{b.id} {b.title}</option>)}
          </select></label>
        <label>正文（给 harness 的要求，markdown）
          <textarea rows={12} value={d.body} onChange={(e) => setD({ ...d, body: e.target.value })} /></label>
      </div>
      <Action url={`${base}/w/guide/set`} body={body} label="保存" tone="primary" disabled={!!problem} onDone={() => onSaved(body.file)} />
      {problem && <span className="muted">{problem}</span>}
      {!creating && <Action url={`${base}/w/guide/remove`} body={{ file: guide.file }} label={adopting ? "删除正文" : "删除"} tone="danger"
                            confirm={`删除指导 ${guide.file}（适配与正文文件）？`} onDone={() => onSaved(null)} />}
    </div>
  );
}

type Changes = { add: string[]; remove: string[] };
const NO_CHANGES: Changes = { add: [], remove: [] };
function changeSelection(edits: Changes, id: string, initial: boolean, checked: boolean): Changes {
  const add = edits.add.filter((v) => v !== id);
  const remove = edits.remove.filter((v) => v !== id);
  if (checked !== initial) (checked ? add : remove).push(id);
  return { add, remove };
}

function isSelected(edits: Changes, id: string, initial: boolean) {
  return edits.add.includes(id) || (initial && !edits.remove.includes(id));
}

function TagGuides({ base, tag, guides, refresh }: { base: string; tag: TagDef; guides: Guide[]; refresh: () => void }) {
  const [edits, setEdits] = useState(NO_CHANGES);
  const dirty = edits.add.length + edits.remove.length > 0;
  return (
    <>
      <h2>{tag.label || tag.tag}的关联指导</h2>
      <p className="muted">勾选全作指导会将其限定到当前标签。取消一份指导的最后一个标签会暂停下发。</p>
      <div className="toolbar">
        <Action url={`${base}/w/tags/edit-guides`} body={{ tag: tag.tag, ...edits }} label="保存关联" tone="primary"
                disabled={!dirty} onDone={() => { setEdits(NO_CHANGES); refresh(); }} />
        {dirty && <button onClick={() => setEdits(NO_CHANGES)}>取消修改</button>}
      </div>
      {!guides.length && <p className="muted">暂无可关联的指导。</p>}
      <div className="guide-choices">
        {guides.map((g) => {
          const linked = g.tags !== "*" && g.tags.includes(tag.tag);
          return (
            <label key={g.file} className="guide-choice">
              <input type="checkbox" checked={isSelected(edits, g.file, linked)}
                     onChange={(e) => setEdits(changeSelection(edits, g.file, linked, e.target.checked))} />
              <span><b>{g.title}</b> <small>{g.file}</small><br /><small>{g.stages.join(" · ")}</small></span>
              <small>{g.draft && "待确认 · "}{viaLabel(g.tags)}</small>
            </label>
          );
        })}
      </div>
    </>
  );
}

function Tags({ base, data, refresh }: { base: string; data: View; refresh: () => void }) {
  const [filter, setFilter] = useState("");
  const [query, setQuery] = useState("");
  const term = query.trim().toLowerCase();
  const shown = data.blocks.filter((b) => (!filter || b.tags.includes(filter))
    && `${b.id} ${b.title || ""}`.toLowerCase().includes(term));
  return (
    <>
      <h2>块标签</h2>
      <div className="toolbar">
        <input aria-label="查找剧情块" placeholder="块 ID 或标题" value={query} onChange={(e) => setQuery(e.target.value)} />
        <select aria-label="按标签筛选块" value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="">全部块</option>
          {data.tags.map((t) => <option key={t.tag} value={t.tag}>{t.label || t.tag}</option>)}
        </select>
        <span className="muted">虚线标签按说话人匹配，可为单个块取消。</span>
      </div>
      <table className="grid">
        <thead><tr><th>块</th><th>标签</th><th /></tr></thead>
        <tbody>{shown.map((b) => <TagRow key={b.id} base={base} data={data} block={b} refresh={refresh} />)}</tbody>
      </table>
      {!shown.length && <p className="muted">没有匹配的剧情块。</p>}
    </>
  );
}

function TagRow({ base, data, block, refresh }: { base: string; data: View; block: BlockTags; refresh: () => void }) {
  const [edit, setEdit] = useState<Changes | null>(null);
  const label = (t: string) => tagLabel(data, t);
  return (
    <tr>
      <td><code>{block.id}</code> {block.title}</td>
      <td>{edit === null ? (block.tags.length ? block.tags.map((t) => block.stored.includes(t)
        ? <Chip key={t} text={label(t)} title={t} />
        : <span key={t} className="chip auto" title={`${t}（按说话人自动）`}>{label(t)}</span>) : <small>无标签</small>)
        : <div className="tag-options">{data.tags.map((t) => {
          const selected = block.tags.includes(t.tag);
          return <label key={t.tag} title={t.tag}><input type="checkbox" checked={isSelected(edit, t.tag, selected)}
            onChange={(e) => setEdit(changeSelection(edit, t.tag, selected, e.target.checked))} />{t.label || t.tag}</label>;
        })}</div>}</td>
      <td>{edit === null ? <button disabled={!data.tags.length} onClick={() => setEdit(NO_CHANGES)}>编辑标签</button>
        : <><Action url={`${base}/w/tags/edit-block`} body={{ block: block.id, ...edit }} label="保存" tone="primary"
                  disabled={!edit.add.length && !edit.remove.length} onDone={() => { setEdit(null); refresh(); }} />
          <button onClick={() => setEdit(null)}>取消</button></>}</td>
    </tr>
  );
}

function Preview({ base, seq, data }: { base: string; seq: number; data: View }) {
  const [picked, setScope] = useState(data.scopes[0] || "");
  const scope = data.scopes.includes(picked) ? picked : data.scopes[0] || "";
  const [block, setBlock] = useState(data.blocks[0]?.id || "");
  const [edition, setEdition] = useState("");
  const adapt = stageOf(scope) === "adapt";
  const query = new URLSearchParams({ scope, block, ...(adapt && edition ? { edition } : {}) });
  const view = useResource<Briefing>(`${base}/w/guide/preview?${query}`, seq);
  return (
    <>
      <h2>harness 会收到什么</h2>
      <div className="toolbar">
        <select value={scope} onChange={(e) => setScope(e.target.value)}>{data.scopes.map((s) => <option key={s}>{s}</option>)}</select>
        {adapt && <select aria-label="改写版本" value={edition} onChange={e => setEdition(e.target.value)}>
          <option value="">只看通用指导</option>
          {[...new Set([...data.editions, ...data.guides.flatMap(g => g.editions ?? [])])].map(id => <option key={id}>{id}</option>)}
        </select>}
        <select value={block} onChange={(e) => setBlock(e.target.value)}>
          <option value="">（只看全部块的指导）</option>
          {data.blocks.map((b) => <option key={b.id} value={b.id}>{b.id} {b.title}</option>)}
        </select>
      </div>
      {view.error && <p className="error">{view.error}</p>}
      {view.data && <>
        <p>{view.data.tags.map((t) => <Chip key={t.tag} text={t.label} title={t.tag} />)}</p>
        {!view.data.briefing.length && <p className="muted">没有适用的翻译指导</p>}
        {view.data.briefing.map((item) => (
          <div key={item.guide} className="card">
            <h3>{item.title} <small>{item.guide} · {viaLabel(item.via)}</small></h3>
            <div className="wrap">{item.body}</div>
          </div>))}
      </>}
    </>
  );
}
