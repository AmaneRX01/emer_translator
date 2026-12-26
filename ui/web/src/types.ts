export type Row = {
  id: string; type: string; speaker_id: string | null; speaker_name?: string; text: string;
  translatable?: boolean; block?: string;
  translation?: { candidates: { id: number; track: string; body: string; substitutions?: [number, number][] }[] } | null;
};
export type Speaker = { id: string; name: string | null; blank?: boolean };
export function speakerName(row: Row, speakers: Record<string, Speaker>) {
  if (row.speaker_name) return row.speaker_name;
  if (row.speaker_id == null) return "无名牌";
  const s = speakers[row.speaker_id];
  return s?.name || (s?.blank ? "无名牌" : row.speaker_id);
}
export type BlockSummary = {
  id: string; chapter: string | null; title: string | null; row_count: number; artifacts: string[];
  /** The edition id for blocks the adapt stage derived from original blocks; null for original blocks. */
  edition?: string | null;
};
export type Chapter = { id: string; title: string; first_block: string };
export type Review = {
  status: "reviewed" | "question" | "unreviewed"; note: string; rev: number; at: string; stale: boolean;
};
export type Artifact = {
  id: number; harness: string; kind: string; key: string; created_at: string;
  content: Record<string, unknown>; problems: string[]; review: Review | null;
};
export type BlockView = {
  block: { id: string; title: string | null; chapter: string | null; row_count: number };
  offset: number; limit: number; rows: Row[]; artifacts: Artifact[]; speakers: Record<string, Speaker>;
};
