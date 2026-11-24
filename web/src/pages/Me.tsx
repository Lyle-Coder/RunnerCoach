/** 「我的」tab：账号、数据源、常用动作、两个开关。
 *
 * 这一页原来是 `garmin_cn/ui.py::me_page()` 渲染的 HTML（约 200 行 Python 拼
 * 字符串 + 一套只服务于它的样式）。搬进 SPA 的好处不是「好看」，是**同一份
 * 文案只有一处**：状态由 `/api/v1/me` 算好（`native.me()`），页面只排版。
 *
 * 动作分两类，都不需要页面自己实现：
 * - **原生弹框**（登录、导出、检查更新、诊断…）→ `window.GC.action(name)`，
 *   和旧页面调的是同一个桥，Kotlin 那边一行不用改
 * - **本地页面**（文件、账号、隐私、高驰导入）→ 直接跳；运动设置已搬进
 *   `/next/sports`，不再跳出新界面
 *
 * 浏览器里没有那个桥，所以这页只做只读说明 + 指回旧页面：宁可少给按钮，
 * 不给一排点了没反应的按钮。
 */
import { useMe } from "../api/me";
import { DASH, n as num } from "../lib/fmt";
import { isNative } from "../lib/native";

/** `window.GC.action(...)`：App 的 WebView 桥（见 MainActivity 的 Bridge）。 */
function act(name: string): void {
  const gc = (window as unknown as { GC?: { action?: (n: string) => void } }).GC;
  if (gc?.action) gc.action(name);
}

const KIND: Record<string, string> = {
  garmin: "佳明 Garmin",
  coros: "高驰 COROS",
  keep: "Keep",
};

export function Me() {
  const { data, error, reload } = useMe();
  const native = isNative();

  if (!native) {
    return (
      <main className="app">
        <div className="card empty">
          <b>这页还没搬进新版</b>
          <p className="note">
            「我的」涉及登录、导出、诊断这些只有 App 才有的动作，网页版暂时仍是旧页面。
          </p>
          <a className="btn" href="/app/me">
            打开旧版我的
          </a>
        </div>
      </main>
    );
  }
  if (error && !data) {
    return (
      <main className="app">
        <div className="card empty">
          <b>没拿到状态</b>
          <p className="note">{error}</p>
          <button className="btn" onClick={reload}>
            重试
          </button>
        </div>
      </main>
    );
  }
  if (!data) {
    return (
      <main className="app">
        <div className="card">
          <div className="sk" style={{ width: "45%" }} />
          <div className="sk" style={{ width: "70%" }} />
        </div>
      </main>
    );
  }

  const cov = data.coverage;
  const src = data.sources;
  const ai = data.ai;

  return (
    <main className="app">
      {/* 和今日页用同一套头部（.top），页与页之间的节奏才对得上 */}
      <header className="top">
        <div className="kicker">设置与数据</div>
        <h1>我的</h1>
        <div className="chips">
          <span className="chip">v{data.version || DASH}</span>
          <span className="chip">数据只在本机</span>
        </div>
      </header>

      <section className="card">
        <div className="minirow">
          <span>
            <b>{num(cov.days)}</b> 天数据
          </span>
          <span>
            <b>{num(cov.activities)}</b> 条活动
          </span>
          <span>
            上次同步 <b>{data.last_sync.slice(5, 16) || DASH}</b>
          </span>
        </div>
        <div className="note" style={{ marginTop: 6 }}>
          {cov.first ? `${cov.first.slice(5)} ~ ${cov.last.slice(5)}` : "还没有数据"}
          {" · 后台自动补齐历史，进度在今日页顶部"}
        </div>
      </section>

      <section className="card">
        <span className="eyebrow">账号与数据源</span>
        {(["garmin", "coros", "keep"] as const).map((k) => {
          const s = src[k];
          return (
            <button
              key={k}
              className="mrow"
              onClick={() => act(`login:${k}`)}
              type="button"
            >
              <b>{KIND[k]}</b>
              <span className="msub">
                {s.logged_in
                  ? `已保存登录${s.account ? ` · ${s.account}` : ""}`
                  : "未连接 · 去登录"}
              </span>
              <i className="chev">›</i>
            </button>
          );
        })}
        <button className="mrow" onClick={() => act("bodySource")} type="button">
          <b>体重数据</b>
          <span className="msub">
            小米 {src.mi.logged_in ? "已保存" : "未连接"} · 华为{" "}
            {src.hw.logged_in ? "已保存" : "未连接"} · 当前{" "}
            {data.body.label || data.body.preferred}
          </span>
          <i className="chev">›</i>
        </button>
        {data.status_error ? (
          <p className="note" style={{ color: "var(--warn)" }}>
            数据源状态没算出来：{data.status_error}
          </p>
        ) : null}
      </section>

      <section className="card">
        <span className="eyebrow">常用</span>
        <div className="mgrid">
          <Tile label="导出今日看板" sub="生成长图" onClick={() => act("export")} />
          <Tile
            label="回放素材"
            sub={`${data.clips} 项照片和视频`}
            onClick={() => act("clips")}
          />
          <Tile
            label="地图底图"
            sub={data.map ? "已设置 · 显示地图" : "未设置 · 仅显示轨迹"}
            onClick={() => act("amap")}
          />
          <Tile label="运动设置" sub="心率区间与骑行 FTP" href="/next/sports" />
          <Tile label="导入到高驰" sub="预览训练课表" href="/next/training" />
          <Tile label="日历提醒" sub="同步到系统日历" onClick={() => act("calendarSync")} />
          <Tile label="导出数据" sub="打包历史与设置" onClick={() => act("dbExport")} />
          <Tile label="导入数据" sub="先备份再覆盖" onClick={() => act("dbImport")} />
          <Tile label="导出文件" sub="查看图片和视频" href="/next/files" />
          <Tile
            label="检查更新"
            sub={`当前 v${data.version || DASH}`}
            onClick={() => act("update")}
          />
        </div>
      </section>

      <section className="card">
        <span className="eyebrow">服务</span>
        <button className="mrow" onClick={() => act("aiSettings")} type="button">
          <b>AI 模型服务</b>
          <span className="msub">
            {!ai.enabled
              ? "已关闭 · 点开设置"
              : ai.configured
                ? `${ai.model || "未指定模型"} · ${ai.host}`
                : "未设置 · 去填 API 密钥"}
          </span>
          <Switch on={ai.enabled} onToggle={() => act("aiToggle")} />
        </button>
        <button className="mrow" onClick={() => act("simpleToggle")} type="button">
          <b>简洁模式</b>
          <span className="msub">
            {data.simple
              ? "已开启 · 教练页只留今日建议和体重"
              : "已关闭 · 教练页显示全部功能"}
          </span>
          <Switch on={data.simple} onToggle={() => act("simpleToggle")} />
        </button>
      </section>

      <section className="card">
        <button className="mrow" onClick={() => (location.href = "/account")} type="button">
          <b>账号</b>
          <span className="msub">这台机器连着谁</span>
          <i className="chev">›</i>
        </button>
        <button className="mrow" onClick={() => act("diag")} type="button">
          <b>诊断日志</b>
          <span className="msub">遇到问题时，可以复制日志帮助排查</span>
          <i className="chev">›</i>
        </button>
        {/* 站内链接用 <a>：路由会拦下来 pushState，不整页重载（隐私页回来时
            这一页的滚动位置还在）。`location.href=` 会当成新文档，等于退回 M2 之前 */}
        <a className="mrow" href="/next/privacy">
          <b>隐私说明</b>
          <span className="msub">数据怎么存、怎么用</span>
          <i className="chev">›</i>
        </a>
      </section>

      <p className="note" style={{ padding: "0 4px 8px" }}>
        卸载即清空；无 CDN、远程字体与统计。{" "}
        <a href="/me?legacy=1">回到旧版本页</a>
      </p>
    </main>
  );
}

function Tile(props: {
  label: string;
  sub: string;
  onClick?: () => void;
  href?: string;
}) {
  const inner = (
    <>
      <b>{props.label}</b>
      <span>{props.sub}</span>
    </>
  );
  if (props.href) {
    return (
      <a className="mtile" href={props.href}>
        {inner}
      </a>
    );
  }
  return (
    <button className="mtile" onClick={props.onClick} type="button">
      {inner}
    </button>
  );
}

/** 开关：视觉上是开关，实际由原生那一侧改配置（点整行也能改）。
 *
 *  `role="switch"` 是为了 TalkBack 能读出来；`aria-checked` 跟着状态走。
 *  注意别在按钮里再嵌 button（HTML 不允许），所以它是个 span。
 */
function Switch({ on, onToggle }: { on: boolean; onToggle: () => void }) {
  return (
    <span
      className="msw"
      data-on={on ? "1" : "0"}
      role="switch"
      aria-checked={on}
      aria-label={on ? "已开启" : "已关闭"}
      onClick={(e) => {
        e.stopPropagation();
        onToggle();
      }}
    />
  );
}
