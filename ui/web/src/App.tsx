import { useEffect, useState } from "react";
import { useChanges, useResource } from "./api";
import { SourcePage } from "./SourcePage";
import { TranslationTermsPage } from "./TranslationTermsPage";
import { TranslationComparison } from "./TranslationComparison";
import { Overview, UnifyPage, AdaptPage, LoopPage, RewritePage } from "./WorkPages";
import { DecidePage, EndPage } from "./DecidePages";
import { SearchPage } from "./SearchPage";
import { GuidesPage } from "./GuidesPage";
import { Loading } from "./ui";

type Route = { project: string | null; page: string; args: string[] };

// Grouped by the workflow: overview | preparing the source and shared knowledge | translating | the result.
const GROUPS: [string, string][][] = [
  [["overview", "概览"]],
  [["source", "原文"], ["translation-terms", "术语替换表"], ["unify", "统一"], ["guides", "翻译指导"], ["adapt", "改写"]],
  [["loop", "翻译"], ["rewrite", "重写"], ["decide", "检查与定稿"]],
  [["find", "检索"], ["end", "终稿"]],
];
const LABELS = Object.fromEntries(GROUPS.flat());

function parseHash(): Route {
  const [project, page, ...args] = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  return { project: project || null, page: page || "overview", args: args.filter(Boolean) };
}

function useRoute(): [Route, (page: string, ...args: (string | null | undefined)[]) => void] {
  const [route, setRoute] = useState(parseHash);
  useEffect(() => {
    const onChange = () => setRoute(parseHash());
    addEventListener("hashchange", onChange);
    return () => removeEventListener("hashchange", onChange);
  }, []);
  const go = (page: string, ...args: (string | null | undefined)[]) => {
    location.hash = "/" + [route.project, page, ...args].filter(Boolean).map((x) => encodeURIComponent(x!)).join("/");
  };
  return [route, go];
}

export default function App() {
  const [route, go] = useRoute();
  const projects = useResource<{ projects: string[] }>("/api/projects", 0);
  useEffect(() => {
    const list = projects.data?.projects;
    if (!route.project && list?.length) location.hash = `/${encodeURIComponent(list[0])}/overview`;
  }, [projects.data, route.project]);
  if (!projects.data) return <Loading error={projects.error} />;
  if (!projects.data.projects.length) return <div className="notice">还没有项目：python cli/emt.py project init &lt;名称&gt;</div>;
  if (!route.project) return null;
  return <Project key={route.project} route={route} go={go} projects={projects.data.projects} />;
}

function Project({ route, go, projects }: { route: Route; go: ReturnType<typeof useRoute>[1]; projects: string[] }) {
  const project = route.project!;
  const base = `/api/p/${encodeURIComponent(project)}`;
  const { seq, online } = useChanges(project);
  const [a, b, c] = route.args;
  useEffect(() => { document.title = `${LABELS[route.page] || route.page} · ${project} · EMT`; }, [route.page, project]);
  return (
    <div className="layout">
      <header>
        <span className="brand">EMT</span>
        <select value={project} aria-label="项目" onChange={(e) => { location.hash = `/${encodeURIComponent(e.target.value)}/overview`; }}>
          {projects.map((p) => <option key={p}>{p}</option>)}
        </select>
        <nav className="tabs">
          {GROUPS.map((group, i) => [
            i > 0 && <span key={`sep${i}`} className="sep" aria-hidden />,
            ...group.map(([id, label]) => (
              <a key={id} href={`#/${encodeURIComponent(project)}/${id}`} className={route.page === id ? "current" : undefined}
                 aria-current={route.page === id ? "page" : undefined}>{label}</a>)),
          ])}
        </nav>
        <span className={`status${online ? "" : " offline"}`} title={online ? "页面随项目数据自动刷新" : "与服务器的连接中断，正在重试；页面显示的可能不是最新数据"}>
          {online ? "实时同步" : "连接中断"}</span>
      </header>
      <div className="page">
        {route.page === "source" && <SourcePage base={base} seq={seq} block={a || null} row={b || null}
                                                go={(blk, row) => go("source", blk, row)} />}
        {route.page === "overview" && <Overview base={base} seq={seq} go={go} />}
        {route.page === "translation-terms" && <TranslationTermsPage base={base} seq={seq} />}
        {route.page === "unify" && <UnifyPage base={base} seq={seq} />}
        {route.page === "adapt" && <AdaptPage base={base} seq={seq} open={(blk) => go("source", blk)} />}
        {route.page === "loop" && (a === "compare"
          ? <TranslationComparison base={base} seq={seq} block={b} go={(blk) => go("loop", "compare", blk)} back={() => go("loop")} />
          : <LoopPage base={base} seq={seq} stage={a || "translate"} item={b || null} go={(stage, item) => go("loop", stage, item)} />)}
        {route.page === "rewrite" && <RewritePage base={base} seq={seq} stage={a || "compose"} channel={b} block={c}
                                                go={(channel, block) => go("rewrite", a || "compose", channel, block)} />}
        {route.page === "decide" && <DecidePage key={a || "review"} base={base} seq={seq} stage={a || "review"} block={b || null}
                                                row={c || null} go={(stage, blk, row) => go("decide", stage, blk, row)} />}
        {route.page === "find" && <SearchPage base={base} seq={seq} query={a || ""}
            go={(query, replace) => replace ? location.replace(`#/${encodeURIComponent(project)}/find/${encodeURIComponent(query)}`)
                                            : go("find", query)}
            endHref={(blk, row) => `#/${encodeURIComponent(project)}/end/${encodeURIComponent(blk)}/${encodeURIComponent(row)}`} />}
        {route.page === "guides" && <GuidesPage base={base} seq={seq} tab={a || "matrix"} id={b || null}
                                                go={(tab, id) => go("guides", tab, id)} />}
        {route.page === "end" && <EndPage base={base} seq={seq} block={a || null} row={b || null} go={(blk) => go("end", blk)}
                                          openBlock={(blk) => go("loop", "compare", blk)} />}
      </div>
    </div>
  );
}
