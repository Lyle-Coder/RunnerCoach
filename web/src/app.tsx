import { useEffect, useState } from "react";
import { Nav, type TabKey } from "./components/Nav";
import { SyncBar, FailedOps } from "./components/SyncBar";
import { Today } from "./pages/Today";
import { Plan } from "./pages/Plan";
import { History } from "./pages/History";
import { Group } from "./pages/Group";
import { Me } from "./pages/Me";
import { start } from "./sync/engine";
import { applyUiOverride } from "./lib/uitheme";

/** 路由：手写 40 行，不引 router 库。
 *
 * M3 有三页：今日 / 计划 / 历史。真正需要嵌套路由与 loader 时再换，
 * `useRoute()` 这个签名可以保持。
 */
const BASE = "/next";

function currentPath(): string {
  const p = location.pathname;
  if (!p.startsWith(BASE)) return "/";
  return p.slice(BASE.length).replace(/\/$/, "") || "/";
}

function useRoute(): string {
  const [p, setP] = useState(currentPath);
  useEffect(() => {
    const onPop = () => setP(currentPath());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  return p;
}

const TAB: Record<string, TabKey> = {
  "/": "today",
  "/plan": "plan",
  "/history": "history",
  "/group": "group",
  "/me": "me",
};

export function App() {
  const path = useRoute();

  // 同步引擎只启一次：挂 online/offline 监听、先推 outbox 再拉最新。
  useEffect(() => {
    void start();
    // 覆盖样式不阻塞渲染：先让页面出来，再叠一层（拿不到就什么都不做）
    void applyUiOverride();
  }, []);

  const gidMatch = path.match(/^\/group\/(\d+)$/);
  let page = <NotFound path={path} />;
  if (path === "/") page = <Today />;
  else if (path === "/plan") page = <Plan />;
  else if (path === "/history") page = <History />;
  else if (path === "/group") page = <Group gid={null} />;
  else if (gidMatch) page = <Group gid={Number(gidMatch[1])} />;
  else if (path === "/me") page = <Me />;

  return (
    <>
      <SyncBar />
      {page}
      <FailedOps />
      <Nav active={TAB[path] ?? "today"} />
    </>
  );
}

function NotFound({ path }: { path: string }) {
  return (
    <main className="app">
      <div className="card empty">
        <b>这一页还没搬过来</b>
        <p className="note">新版目前有今日、计划、小组、历史、我的（{path}）。</p>
        <a className="btn" href="/next" style={{ display: "inline-block" }}>
          回到今日
        </a>
      </div>
    </main>
  );
}
