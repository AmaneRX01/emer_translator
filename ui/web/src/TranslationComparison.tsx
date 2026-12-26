import { Fragment, useState } from "react";
import { useResource } from "./api";
import { speakerName, type BlockSummary, type BlockView } from "./types";
import { Action, Loading } from "./ui";

const PAGE_SIZE = 100;
type Catalog = { channels?: string[]; tasks?: { block: string }[] };

function MarkedText({ body, substitutions }: { body: string; substitutions?: [number, number][] }) {
  if (!substitutions?.length) return <p>{body}</p>;
  // The stored offsets count Unicode code points, including supplementary characters as one each.
  const chars = Array.from(body);
  let previous = 0;
  const parts = substitutions.map(([start, end]) => {
    const preceding = chars.slice(previous, start).join("");
    previous = end;
    return <Fragment key={start}>{preceding}<mark title="词表替换">{chars.slice(start, end).join("")}</mark></Fragment>;
  });
  return <p>{parts}{chars.slice(previous).join("")}</p>;
}

export function TranslationComparison({ base, seq, block, go, back }: {
  base: string; seq: number; block?: string; go: (block: string) => void; back: () => void;
}) {
  const directory = useResource<{ blocks: BlockSummary[] }>(`${base}/blocks`, seq);
  const catalog = useResource<Catalog>(`${base}/w/loop/translate?catalog=1`, seq);
  const blocks = directory.data?.blocks || [];
  const planned = new Set(catalog.data?.tasks?.map((task) => task.block));
  const selected = block || blocks.find((b) => planned.has(b.id))?.id || blocks[0]?.id;
  const options = (items: BlockSummary[]) => items.map((b) =>
    <option value={b.id} key={b.id}>{b.id} {b.title}</option>);
  return (
    <main className="translation-comparison">
      <div className="comparison-heading">
        <h2>译文对照</h2>
        <button className="link" onClick={back}>返回翻译清单</button>
      </div>
      {blocks.length > 0 && <label className="comparison-picker">剧情块
        <select value={selected} onChange={(e) => go(e.target.value)}>
          {planned.size > 0 && <optgroup label="翻译清单">{options(blocks.filter((b) => planned.has(b.id)))}</optgroup>}
          <optgroup label="其他剧情块">{options(blocks.filter((b) => !planned.has(b.id)))}</optgroup>
        </select>
      </label>}
      {selected ? <ComparisonTable key={selected} base={base} seq={seq} block={selected} channels={catalog.data?.channels || []} />
        : directory.data ? <p className="muted">项目还没有剧情块。</p> : <Loading error={directory.error} />}
    </main>
  );
}

function ComparisonTable({ base, seq, block, channels }: { base: string; seq: number; block: string; channels: string[] }) {
  const [page, setPage] = useState(0);
  const url = `${base}/block/${encodeURIComponent(block)}?translations=submitted&limit=${PAGE_SIZE}`;
  // The first page includes the speaker directory and total. Later pages only carry rows.
  const first = useResource<BlockView & { retranslation?: Record<string, string> }>(url, seq);
  const total = first.data?.block.row_count || 0;
  const lastPage = Math.max(0, Math.ceil(total / PAGE_SIZE) - 1);
  const current = Math.min(page, lastPage);
  const later = useResource<Pick<BlockView, "rows">>(current ? `${url}&offset=${current * PAGE_SIZE}` : null, seq);
  if (!first.data) return <Loading error={first.error} />;
  const speakers = first.data.speakers;
  const rows = current ? later.data?.rows : first.data.rows;
  const tracks = new Set(channels.map((name) => `channel:${name}`));
  for (const row of rows || []) {
    for (const candidate of row.translation?.candidates || []) tracks.add(candidate.track);
  }
  const columns = tracks.size ? [...tracks] : [""];
  return (
    <>
      <div className="comparison-pagination">
        <span>{total ? `第 ${current * PAGE_SIZE + 1}–${Math.min(total, (current + 1) * PAGE_SIZE)} 行，共 ${total} 行` : "本块没有原文行"}</span>
        {lastPage > 0 && <>
          <button disabled={current === 0} onClick={() => setPage(current - 1)}>上一页</button>
          <button disabled={current === lastPage} onClick={() => setPage(current + 1)}>下一页</button>
        </>}
      </div>
      {!rows ? <Loading error={later.error} /> : total > 0 && (
        <div key={current} className="comparison-scroll" role="region" aria-label="逐行译文对照" tabIndex={0}>
          <table aria-label="原文与译文对照" style={{ minWidth: `calc(var(--compare-column) * ${columns.length + 1})` }}>
            <thead><tr>
              <th scope="col">原文</th>
              {columns.map((track) => {
                const channel = track.replace(/^channel:/, "");
                const expected = track.startsWith("channel:") ? first.data?.retranslation?.[channel] : undefined;
                return <th key={track} scope="col">
                  {track ? `译文 · ${channel}` : "译文"}
                  {expected && <div><Action key={expected} url={`${base}/w/loop/retranslate`}
                    body={{ block, channel, expected }} label="撤下译文并重翻" tone="danger"
                    confirm={`撤下 ${channel} 对 ${block} 的整块译文，让该通道重新翻译？依赖此译文的重写或定稿可能需要重新核对。`} /></div>}
                </th>;
              })}
            </tr></thead>
            <tbody>{rows.map((row) => {
              const texts = new Map(row.translation?.candidates.map((c) => [c.track, c]));
              return <tr key={row.id}>
                <th scope="row">
                  <p>{row.text}</p>
                  <small><code>{row.id}</code>{(row.speaker_id || row.speaker_name) && ` · ${speakerName(row, speakers)}`}</small>
                </th>
                {columns.map((track) => {
                  const text = texts.get(track);
                  return <td key={track}>{text ? <MarkedText body={text.body} substitutions={text.substitutions} />
                    : <small>{row.translatable === false ? "无需翻译" : "未提交"}</small>}</td>;
                })}
              </tr>;
            })}</tbody>
          </table>
        </div>
      )}
    </>
  );
}
