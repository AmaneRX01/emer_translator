import { useEffect, useState, type ReactNode } from "react";
import { post } from "./api";

/** A button that posts one action; shows the server's error next to it, or a brief tick once it succeeded.
 * ``tone``: "primary" for the step the page is about, "danger" for removals. */
export function Action({ url, body, label, confirm, disabled, onDone, tone }: {
  url: string; body: unknown; label: string; confirm?: string; disabled?: boolean; onDone?: (reply: unknown) => void;
  tone?: "primary" | "danger";
}) {
  const [state, setState] = useState<{ busy?: boolean; error?: string; done?: boolean }>({});
  useEffect(() => {
    if (!state.done) return;
    const timer = setTimeout(() => setState({}), 2000);
    return () => clearTimeout(timer);
  }, [state.done]);
  const run = async () => {
    if (confirm && !window.confirm(confirm)) return;
    setState({ busy: true });
    try {
      const reply = await post(url, body);
      setState({ done: true });
      onDone?.(reply);
    } catch (error) {
      setState({ error: (error as Error).message });
    }
  };
  return (
    <span className="action">
      <button className={tone} disabled={disabled || state.busy} onClick={run} aria-busy={state.busy || undefined}>
        {state.busy ? `${label}…` : label}</button>
      {state.error && <span className="error" role="alert">{state.error}</span>}
      {state.done && <span className="done" role="status">✓ 已完成</span>}
    </span>
  );
}

/** An empty page or list: what is missing, then how to start (a sentence or a command). */
export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="empty"><b>{title}</b>{children}</div>;
}

/** Placeholder while a resource loads; shows the error instead once the request has failed. */
export function Loading({ error, text = "加载中…" }: { error?: string; text?: string }) {
  return <div className="notice">{error || text}</div>;
}

const LEVEL_CLASS: Record<string, string> = {
  green: "ok", clear: "ok", passed: "ok", normalized: "ok", confirmed: "ok", applied: "ok", accept: "ok",
  yellow: "warn", suspect: "warn", stale: "warn", draft: "warn", ruled: "warn", blocked: "warn", review: "warn",
  red: "bad", conflict: "bad", pending: "bad", revise: "bad",
};

export function Chip({ text, level, title, faded }: { text: string; level?: string; title?: string; faded?: boolean }) {
  return <span className={`chip ${LEVEL_CLASS[level || text] || ""}${faded ? " faded" : ""}`} title={title}>{text}</span>;
}

const CLASS_LABEL: Record<string, string> = {
  binding: "定文", cross: "一·译本", semantic: "二·语义", structure: "三·结构", synopsis: "四·梗概",
  check: "检查", recommend: "推荐", "synopsis-confirm": "梗概确认",
};
export const classLabel = (c: string) => CLASS_LABEL[c] || c;
