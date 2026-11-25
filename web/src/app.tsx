import { useEffect } from "react";
import { Nav } from "./components/Nav";
import { SyncBar, FailedOps } from "./components/SyncBar";
import { Today } from "./pages/Today";
import { Plan } from "./pages/Plan";
import { History } from "./pages/History";
import { Group } from "./pages/Group";
import { Me } from "./pages/Me";
import { Sports } from "./pages/Sports";
import { Files } from "./pages/Files";
import { Privacy } from "./pages/Privacy";
import { Training } from "./pages/Training";
import { Ai } from "./pages/Ai";
import { AiSettings } from "./pages/AiSettings";
import { Chat } from "./pages/Chat";
import { Weight } from "./pages/Weight";
import { Posture } from "./pages/Posture";
import { Account } from "./pages/Account";
import { Event } from "./pages/Event";
import { EventNew } from "./pages/EventNew";
import { Day } from "./pages/Day";
import { PlanDay } from "./pages/PlanDay";
import { BASE, installRouter, metaOf, usePath } from "./lib/router";
import { start } from "./sync/engine";
import { applyUiOverride } from "./lib/uitheme";

/** 页面表：路径 → 组件。
 *
 * **页面之间的关系（谁是上一级、返回按钮写什么）在 `lib/router.ts`**，这里只
 * 负责「画哪一个」。加页面时两处都加：路由表决定 tab 高亮与返回去向，这里决定
 * 组件；selftest 会检查「路由表认识的路径，这里都能画」。
 */
export function App() {
  const path = usePath();
  const meta = metaOf(path);

  // 路由只装一次：拦截站内链接、恢复滚动锚点、给原生返回键留 window.__rcBack
  useEffect(() => {
    installRouter();
  }, []);

  // 同步引擎只启一次：挂 online/offline 监听、先推 outbox 再拉最新。
  useEffect(() => {
    void start();
    // 覆盖样式不阻塞渲染：先让页面出来，再叠一层（拿不到就什么都不做）
    void applyUiOverride();
  }, []);

  const gidMatch = path.match(/^\/group\/(\d+)$/);
  const dayMatch = path.match(/^\/day\/(\d{4}-\d{2}-\d{2})$/);
  const planDayMatch = path.match(/^\/plan\/(\d{4}-\d{2}-\d{2})$/);

  let page = <NotFound path={path} />;
  if (path === "/") page = <Today />;
  else if (path === "/plan") page = <Plan />;
  else if (planDayMatch) page = <PlanDay />;
  else if (path === "/history") page = <History />;
  else if (dayMatch) page = <Day />;
  else if (path === "/group") page = <Group gid={null} />;
  else if (gidMatch) page = <Group gid={Number(gidMatch[1])} />;
  else if (path === "/me") page = <Me />;
  else if (path === "/sports") page = <Sports />;
  else if (path === "/files") page = <Files />;
  else if (path === "/privacy") page = <Privacy />;
  else if (path === "/training") page = <Training />;
  else if (path === "/ai") page = <Ai />;
  else if (path === "/ai/settings") page = <AiSettings />;
  else if (path === "/ai/chat") page = <Chat />;
  else if (path === "/ai/weight") page = <Weight />;
  else if (path === "/posture") page = <Posture />;
  else if (path === "/account") page = <Account />;
  else if (path === "/event") page = <Event />;
  else if (path === "/event/new") page = <EventNew />;

  return (
    <>
      <SyncBar />
      {page}
      <FailedOps />
      <Nav active={meta.tab} />
    </>
  );
}

function NotFound({ path }: { path: string }) {
  return (
    <main className="app">
      <div className="card empty">
        <b>这一页还没搬过来</b>
        <p className="note">新版目前有今日、计划、小组、历史、我的（{path}）。</p>
        <a className="btn" href={BASE} style={{ display: "inline-block" }}>
          回到今日
        </a>
      </div>
    </main>
  );
}
