import { useEffect, useState } from "react";
import { Nav, type TabKey } from "./components/Nav";
import { Today } from "./pages/Today";

/** 路由：手写 30 行，不引 router 库。
 *
 * M2 只有一页，引 react-router 是给未来买单（约 12KB gzip + 一套 API 心智）。
 * 真正需要嵌套路由与 loader 时再换，`useRoute()` 这个签名可以保持。
 */
const BASE = "/next";

function currentPath(): string {
  const p = location.pathname;
  if (!p.startsWith(BASE)) return "/";
  return p.slice(BASE.length) || "/";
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

export function App() {
  const path = useRoute();
  const active: TabKey = path === "/" ? "today" : "today";
  return (
    <>
      {path === "/" ? <Today /> : <NotFound path={path} />}
      <Nav active={active} />
    </>
  );
}

function NotFound({ path }: { path: string }) {
  return (
    <main className="app">
      <div className="card empty">
        <b>这一页还没搬过来</b>
        <p className="note">新版目前只有「今日」一页（{path}）。</p>
        <a className="btn" href="/next" style={{ display: "inline-block" }}>
          回到今日
        </a>
      </div>
    </main>
  );
}
