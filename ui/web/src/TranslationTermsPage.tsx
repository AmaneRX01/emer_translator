import { memo, useCallback, useEffect, useMemo, useState } from "react";
import { api, post, useResource } from "./api";
import { Loading } from "./ui";

type Entry = { source: string; alias: string; target: string };
type Location = { path: string; default_path: string; project_workspace_path: string };
type Settings = { source_language: string; language: string; token: string; entries: Entry[] };
const columns = [["source", "原文词语"], ["alias", "给译者的替代说法"], ["target", "交稿后还原的译词"]] as const;
const PAGE_SIZE = 100;

const TermRow = memo(function TermRow({ index, entry, onChange, onRemove }: {
  index: number;
  entry: Entry;
  onChange: (index: number, key: keyof Entry, value: string) => void;
  onRemove: (index: number) => void;
}) {
  return <tr>
    {columns.map(([key, label]) => <td key={key}><input required aria-label={`第 ${index + 1} 项${label}`}
      value={entry[key]} onChange={e => onChange(index, key, e.target.value)} /></td>)}
    <td><button type="button" aria-label={`删除第 ${index + 1} 项`} onClick={() => onRemove(index)}>删除</button></td>
  </tr>;
});

function LocationPicker({ location, disabled, apply }: {
  location: Location; disabled: boolean; apply: (path: string) => void;
}) {
  const [path, setPath] = useState(location.path);
  const choices = [...new Set([location.default_path, location.project_workspace_path, location.path])];
  const [custom, setCustom] = useState(false);
  return <form className="term-location" onSubmit={event => { event.preventDefault(); apply(path.trim()); }}>
    <label>工作区共享词表
      <select disabled={disabled} value={custom ? "" : path} onChange={event => {
        setCustom(event.target.value === "");
        setPath(event.target.value);
      }}>
        {choices.map(choice => <option key={choice} value={choice}>{choice}</option>)}
        <option value="">其他 YAML 文件…</option>
      </select>
    </label>
    {custom && <input required aria-label="其他 YAML 文件路径" placeholder="服务端文件路径（.yaml 或 .yml）"
      disabled={disabled} value={path} onChange={e => setPath(e.target.value)} />}
    <button disabled={disabled || !path.trim() || path.trim() === location.path}>应用位置</button>
    <small>当前文件：{location.path}</small>
  </form>;
}

export function TranslationTermsPage({ base, seq }: { base: string; seq: number }) {
  const url = `${base}/w/translation-terms`;
  const [revision, setRevision] = useState(0);
  const location = useResource<Location>(url + "/location", seq + revision);
  const resource = useResource<Settings>(url, seq + revision);
  const [draft, setDraft] = useState<Settings>();
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [filter, setFilter] = useState("");
  const [page, setPage] = useState(0);
  useEffect(() => {
    if (!dirty && resource.data) setDraft(undefined);
  }, [resource.data]);
  const settings = draft || resource.data;
  const entries = settings?.entries || [];
  const filtered = useMemo(() => {
    const q = filter.trim().toLowerCase();
    const indexed = entries.map((entry, index) => ({ entry, index }));
    if (!q) return indexed;
    return indexed.filter(({ entry }) =>
      entry.source.toLowerCase().includes(q) || entry.alias.toLowerCase().includes(q) || entry.target.toLowerCase().includes(q));
  }, [entries, filter]);
  const lastPage = Math.max(0, Math.ceil(filtered.length / PAGE_SIZE) - 1);
  const currentPage = Math.min(page, lastPage);
  const visible = filtered.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE);
  const apply = async (path: string) => {
    if (!location.data || (dirty && !window.confirm("切换词表会放弃当前未保存的编辑，继续吗？"))) return;
    setBusy(true);
    try {
      await post(url + "/location", { path, expected: location.data.path });
      setDirty(false);
      setDraft(undefined);
      setRevision(v => v + 1);
      setMessage("已切换共享词表");
    } catch (error) {
      setMessage((error as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const baseSettings = resource.data;
  const onChangeRow = useCallback((index: number, key: keyof Entry, value: string) => {
    setDraft(prev => {
      const cur = prev || baseSettings;
      if (!cur) return prev;
      const next = cur.entries.slice();
      next[index] = { ...next[index], [key]: value };
      return { ...cur, entries: next };
    });
    setDirty(true);
    setMessage("");
  }, [baseSettings]);
  const onRemoveRow = useCallback((index: number) => {
    setDraft(prev => {
      const cur = prev || baseSettings;
      if (!cur) return prev;
      return { ...cur, entries: cur.entries.filter((_, j) => j !== index) };
    });
    setDirty(true);
    setMessage("");
  }, [baseSettings]);
  const addEntry = () => {
    if (!settings) return;
    const next = [...entries, { source: "", alias: "", target: "" }];
    setDraft({ ...settings, entries: next });
    setDirty(true);
    setMessage("");
    setFilter("");
    setPage(Math.floor((next.length - 1) / PAGE_SIZE));
  };
  const update = async (reload: boolean) => {
    setBusy(true);
    try {
      const saved = reload ? await api<Settings>(url, { cache: "no-store" }) : await post<Settings>(url, { expected: settings!.token, entries });
      setDraft(saved);
      setDirty(false);
      setMessage(reload ? "已载入最新词表" : "已保存");
    } catch (error) {
      setMessage((error as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return <main className="scroll pad">
    <h2>术语替换表 {settings && <small>{settings.source_language} → {settings.language}</small>}</h2>
    {location.data && <LocationPicker key={location.data.path} location={location.data} disabled={busy} apply={apply} />}
    <div role="status">{resource.error || location.error || message}</div>
    {settings ? <>
    <p>在「翻译清单 → 通道进度」为指定初翻通道启用词表。译者按任务包的【emt】用语对照交稿，系统按领稿时的设置还原译词。原词按字面匹配，同位置优先匹配长词。</p>
    <div className="toolbar">
      <input type="search" placeholder="筛选词条（原文 / 替代 / 译词）" value={filter}
        onChange={e => { setFilter(e.target.value); setPage(0); }} />
      <span className="muted">共 {entries.length} 条{filter.trim() ? `（匹配 ${filtered.length} 条）` : ""}</span>
      {filtered.length > PAGE_SIZE && <>
        <button type="button" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}>上一页</button>
        <span>第 {currentPage + 1} / {lastPage + 1} 页</span>
        <button type="button" disabled={currentPage >= lastPage} onClick={() => setPage(currentPage + 1)}>下一页</button>
      </>}
    </div>
    <form onSubmit={e => { e.preventDefault(); void update(false); }}>
      <fieldset className="term-editor" disabled={busy}>
        <table>
          <thead><tr>{columns.map(([key, label]) => <th key={key}>{label}</th>)}<th /></tr></thead>
          <tbody>{visible.map(({ entry, index }) => <TermRow key={index} index={index} entry={entry}
            onChange={onChangeRow} onRemove={onRemoveRow} />)}</tbody>
        </table>
        {entries.length === 0 && <p className="muted">此语言对还没有共享词条。</p>}
        <div className="term-actions">
          <button type="button" onClick={addEntry}>添加词条</button>
          <button className="primary" disabled={!dirty}>保存共享词表</button>
          <button type="button" onClick={() => void update(true)}>重新载入</button>
        </div>
      </fieldset>
    </form>
    </> : <Loading error={resource.error} />}
  </main>;
}
