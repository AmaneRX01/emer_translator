import { useEffect, useRef, useState } from "react";

export async function api<T>(url: string, init?: RequestInit): Promise<T> {
  // cache: "no-cache" lets the browser revalidate with the server's ETag (a 304 costs one counter read).
  const response = await fetch(url, { cache: "no-cache", ...init });
  const body = await response.json();
  if (!response.ok) throw Object.assign(new Error(body.error || `请求失败（${response.status}）`), { status: response.status });
  return body as T;
}

export function post<T>(url: string, body: unknown) {
  return api<T>(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

/** Fetch again on ``seq`` changes. Preserves object identity when the server's ETag has not changed,
 * avoiding unnecessary re-renders and pagination reloads on unrelated project updates. */
export function useResource<T>(url: string | null, seq: number, serial = false) {
  const [state, setState] = useState<{ url: string | null; seq?: number; etag?: string | null; data?: T; error?: string }>({ url });
  const latestSeq = useRef(seq);
  const request = useRef<(() => void) | null>(null);
  const restart = serial ? 0 : seq;
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    let running = false;
    let queued = false;
    const load = async () => {
      if (running) { queued = true; return; }
      running = true;
      do {
        queued = false;
        const requestedSeq = latestSeq.current;
        try {
          const response = await fetch(url, { cache: "no-cache", signal: controller.signal });
          const body = await response.json();
          if (!response.ok) throw Object.assign(new Error(body.error || `请求失败（${response.status}）`), { status: response.status });
          if (controller.signal.aborted) return;
          const etag = response.headers.get("ETag");
          setState((s) => (s.url === url && etag && s.etag === etag && s.data !== undefined
            ? { ...s, seq: requestedSeq, error: undefined }
            : { url, seq: requestedSeq, etag, data: body as T }));
        } catch (error) {
          if (!controller.signal.aborted) {
            setState((s) => ({ url, etag: s.url === url ? s.etag : undefined, data: s.url === url ? s.data : undefined, error: (error as Error).message }));
          }
        }
      } while (queued && !controller.signal.aborted);
      running = false;
    };
    request.current = () => { void load(); };
    return () => { request.current = null; controller.abort(); };
  }, [url, restart]);
  useEffect(() => { latestSeq.current = seq; request.current?.(); }, [url, seq, restart]);
  const current = state.url === url;
  return { data: current ? state.data : undefined, error: current ? state.error : undefined,
           fresh: current && state.seq === seq && !state.error };
}

/** A ``?catalog=1`` directory that can be expanded to the slower full view at the same URL. Once the full
 * view has arrived it supersedes the catalog, so only the full view refetches on ``seq``. */
export function useCatalogProgress<T>(url: string, seq: number, progressUrl = url) {
  const [open, setOpen] = useState(false);
  const full = useResource<T>(open ? progressUrl : null, seq);
  const catalog = useResource<T>(open && full.data ? null : `${url}?catalog=1`, seq);
  return { data: full.data || catalog.data, error: catalog.error, full, open, toggle: () => setOpen(!open) };
}

/** Long-poll the project's change counter; returns the latest seq, and whether the last poll reached the server.
 * No polling of heavy endpoints. */
export function useChanges(project: string | null) {
  const [seq, setSeq] = useState(0);
  const [online, setOnline] = useState(true);
  const latest = useRef(0);
  useEffect(() => {
    if (!project) return;
    let stopped = false;
    latest.current = 0;
    let files = "";
    // ?static=1: read the counter once and stop (printing, screenshots); no long-poll stays open.
    const once = new URLSearchParams(location.search).has("static");
    let controller: AbortController | null = null;
    const loop = async () => {
      while (!stopped) {
        controller = new AbortController();
        try {
          const reply = await api<{ seq: number; files: string }>(
            `/api/p/${encodeURIComponent(project)}/changes?since=${latest.current}&files=${encodeURIComponent(files)}&wait=${once || !files ? 0 : 25}`, { signal: controller.signal });
          setOnline(true);
          if (reply.seq !== latest.current || reply.files !== files) { latest.current = reply.seq; files = reply.files; setSeq((n) => n + 1); }
          if (once) return;
        } catch {
          if (stopped) return;
          setOnline(false);
          await new Promise((r) => setTimeout(r, 3000));
        }
      }
    };
    void loop();
    return () => { stopped = true; controller?.abort(); };
  }, [project]);
  return { seq, online };
}
