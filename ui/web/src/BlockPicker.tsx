import { useState } from "react";
import { useResource } from "./api";
import { Action, Chip } from "./ui";
import type { BlockSummary } from "./types";

/** Adds blocks to a plan. The write advances the change counter, so the caller's plan refetches through ``seq``.
 * ``only`` narrows the candidates; ``extra`` is sent with the chosen blocks. Edition blocks (adapted by stage 8)
 * carry a chip so the user sees which version is being added. */
export function BlockPicker({ base, seq, planned, url, name, initial = false, only, extra }: {
  base: string; seq: number; planned: string[]; url: string; name: "翻译" | "定稿" | "改写"; initial?: boolean;
  only?: (block: BlockSummary) => boolean; extra?: Record<string, unknown>;
}) {
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState<string[]>([]);
  const selecting = open || initial;
  const blocks = useResource<{ blocks: BlockSummary[] }>(selecting ? `${base}/blocks` : null, seq);
  const existing = new Set(planned);
  const available = blocks.data?.blocks.filter((b) => !existing.has(b.id) && (!only || only(b)));
  return <section className="picker">
    {!initial && <button aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "收起选块" : `＋ 追加${name}块`}</button>}
    {selecting && <div className="picker-panel">
      {initial && <p>建议先选几个有代表性的剧情块，之后可继续追加。</p>}
      {!available ? <p>{blocks.error || "正在读取剧情块…"}</p> : available.length === 0 ? <p>所有剧情块已加入清单</p> : <>
        <div className="block-picker">{available.map((b) => <label key={b.id}>
          <input type="checkbox" checked={chosen.includes(b.id)} onChange={(e) => setChosen(
            e.target.checked ? [...chosen, b.id] : chosen.filter((id) => id !== b.id))} />
          {b.id} {b.title} {b.edition && <Chip text={`改写·${b.edition}`} title={`改写版本 ${b.edition} 的块`} />}
          <small>{b.row_count} 行</small>
        </label>)}</div>
        <div className="toolbar">
          <button onClick={() => setChosen(available.map((b) => b.id))}>全选可用块</button>
          {chosen.length > 0 && <button onClick={() => setChosen([])}>清空选择</button>}
          <Action url={url} body={{ ...extra, block: chosen }} label={`加入${name}清单（${chosen.length}）`} tone="primary"
                  disabled={!chosen.length} onDone={() => { setChosen([]); setOpen(false); }} />
        </div>
      </>}
    </div>}
  </section>;
}
