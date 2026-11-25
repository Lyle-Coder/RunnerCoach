/** 赛道轨迹卡（备赛页）：GPX 导入 + 俯视图 + 海拔剖面 + CP 里程对照。
 *
 * 单独一个组件、单独一个接口，因为它比整页其他所有块都慢：底图缓存没命中
 * 要联网取图（最多 6 秒）。把它挂在首屏上，用户会以为页面卡了。
 *
 * 页面只负责按 720×360 画：折线、标注坐标、刻度疏密、差异判据都在服务端
 * （`native._track_payload`）算好了——底图取景那套几何和旧页同一份，
 * 前端再算一遍必然错开。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import type { ChangeEvent } from "react";
import {
  clearGpx,
  fetchTrack,
  fileToBase64,
  importGpx,
  type TrackHome,
  type TrackMap,
  type TrackPin,
} from "../api/event";
import { km } from "../lib/fmt";
import { gcAction, isNative } from "../lib/native";

/** 20 MB：GPX 是纯文本，42 km 的官方轨迹通常 1–3 MB；base64 后约 27 MB，
 *  刚好在接口 40 MB 的请求体上限内。选到视频才会超过这条线。 */
const MAX_GPX = 20 * 1024 * 1024;

function signed(v: number): string {
  const a = Math.abs(v);
  // 22 m 就写「-22」，别写成「-22.0」；只有带小数的差值才留一位
  const s =
    a < 0.05
      ? "0"
      : a >= 100 || Number.isInteger(a)
        ? Math.round(a).toString()
        : a.toFixed(1);
  return `${v > 0 ? "+" : v < 0 ? "-" : ""}${s}`;
}

function TrackMapView({ map }: { map: TrackMap }) {
  return (
    <div className="tmap">
      <svg viewBox={`0 0 ${map.w} ${map.h}`} role="img" aria-label="赛道俯视图">
        {map.img ? (
          <>
            <image
              href={map.img.url}
              x={0}
              y={0}
              width={map.img.w}
              height={map.img.h}
              transform={`translate(${map.img.tx} ${map.img.ty}) scale(${map.img.s})`}
              preserveAspectRatio="none"
            />
            {/* 底图压暗：不高德那张图太亮，浅色轨迹线会糊在里面 */}
            <rect
              className="tveil"
              x={0}
              y={0}
              width={map.w}
              height={map.h}
            />
          </>
        ) : null}
        <path d={map.path} className="tglow" />
        <path d={map.path} className="tline" />
        {map.pins.map((p) => {
          // 起终点常常是同一个点（环线）：一个往左上、一个往右下，才不会叠成一团
          const up = p.kind !== "end";
          const side = p.kind === "stay" ? "middle" : up ? "end" : "start";
          const dx = p.kind === "stay" ? 0 : up ? -4 : 4;
          const x = Math.max(24, Math.min(map.w - 24, p.x + dx));
          const y = Math.max(13, Math.min(map.h - 4, p.y + (up ? -6 : 13)));
          const open = p.view_act || p.view_url;
          return (
            <g
              className={`tpin ${p.kind}${open ? " tap" : ""}`}
              key={`${p.kind}-${p.x}-${p.y}`}
              role={open ? "button" : undefined}
              tabIndex={open ? 0 : undefined}
              aria-label={open ? `看${p.label}的位置` : undefined}
              onClick={open ? () => openPin(p, false) : undefined}
              onKeyDown={
                open
                  ? (e) => {
                      if (e.key === "Enter" || e.key === " ") openPin(p, false);
                    }
                  : undefined
              }
            >
              {/* 透明热区：点本身只有 4px 半径，手指按不中 */}
              {open ? (
                <circle className="thit" cx={p.x} cy={p.y} r={16} />
              ) : null}
              <circle cx={p.x} cy={p.y} r={p.kind === "stay" ? 3.4 : 4.4} />
              <text x={x} y={y} textAnchor={side}>
                {p.label}
              </text>
            </g>
          );
        })}
        {map.img ? (
          <text className="tsrc" x={map.w - 8} y={map.h - 7} textAnchor="end">
            高德地图
          </text>
        ) : null}
      </svg>
      <p className="note">
        {map.img
          ? "含高德底图，只作地形参考；赛前以现场公告为准。"
          : "矢量轨迹。在「我的 → 地图底图」填高德密钥后，这里会换成真实地图。"}
      </p>
      <NavRow pins={map.pins} />
    </div>
  );
}

/** 打开一个点：`nav=true` 是导航（规划路线），`false` 是只看位置。
 *
 * App 里发原生 Intent（`amapNav:` / `amapView:`）直接拉起高德；浏览器没有
 * 这个桥，退回网页 URI。两者都由 `amap.py` 算好并转了 GCJ——页面不碰坐标系。
 */
function openPin(p: TrackPin, nav: boolean): void {
  const act = nav ? p.nav_act : p.view_act;
  const url = nav ? p.nav_url : p.view_url;
  if (isNative() && act && gcAction(act)) return;
  if (url) window.open(url, "_blank");
}

/** 到起点 / 终点 / 住宿的一键导航。 */
function NavRow({ pins }: { pins: TrackPin[] }) {
  const usable = pins.filter((p) => p.nav_url || p.nav_act);
  if (!usable.length) return null;
  function go(p: TrackPin) {
    openPin(p, true);
  }
  return (
    <div className="tnav">
      {usable.map((p) => (
        <button
          type="button"
          className="btn sm ghost"
          key={`${p.kind}-${p.lat}`}
          onClick={() => go(p)}
        >
          导航到{p.label}
        </button>
      ))}
    </div>
  );
}

function Profile({ pts, tick }: { pts: [number, number][]; tick: number }) {
  if (pts.length < 3) return null;
  const km0 = pts[0][0];
  const km1 = pts[pts.length - 1][0] || 1;
  const eles = pts.map((p) => p[1]);
  const lo = Math.min(...eles);
  const hi = Math.max(...eles);
  const span = hi - lo || 1;
  const W = 1000;
  const H = 100;
  const pad = 8;
  const X = (k: number) => ((k - km0) / ((km1 - km0) || 1)) * W;
  const Y = (e: number) => H - pad - ((e - lo) / span) * (H - pad * 2);
  const d = pts
    .map(([k, e], i) => `${i ? "L" : "M"}${X(k).toFixed(1)},${Y(e).toFixed(1)}`)
    .join(" ");
  const ticks: number[] = [];
  if (tick > 0) {
    for (let k = tick; k < km1 - 0.05; k += tick) ticks.push(k);
  }
  return (
    <div className="tprof">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
        <path d={`${d} L${W},${H} L0,${H} Z`} className="tarea" />
        {ticks.map((k) => (
          <line
            key={k}
            x1={X(k)}
            y1={0}
            x2={X(k)}
            y2={H}
            className="ttick"
            vectorEffect="non-scaling-stroke"
          />
        ))}
        <path d={d} className="tcurve" vectorEffect="non-scaling-stroke" />
      </svg>
      {/* 最高/最低写在同一个角上：分开放时，最低点那个数字正好压在曲线上 */}
      <span className="trange">
        海拔 {lo}–{hi} m
      </span>
      <div className="taxis">
        {ticks.map((k) => (
          <span key={k} style={{ left: `${(X(k) / W) * 100}%` }}>
            {k}
          </span>
        ))}
      </div>
    </div>
  );
}

export function EventTrack({ slug }: { slug: string }) {
  const [data, setData] = useState<TrackHome | null>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  // 两步确认：WebView 里 window.confirm 没反应，全项目统一用这套
  const [armed, setArmed] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      const d = await fetchTrack(slug);
      setData(d);
      setErr(d.ok ? "" : d.error || "读不到轨迹");
    } catch (e) {
      setErr((e as Error).message || "读不到轨迹");
    }
  }, [slug]);

  useEffect(() => {
    setData(null);
    setErr("");
    setMsg("");
    setArmed(false);
    void load();
  }, [load]);

  function onPick(e: ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    if (f.size > MAX_GPX) {
      setErr("文件太大了（上限 20 MB），确认选的是轨迹而不是视频");
      return;
    }
    setBusy(true);
    setErr("");
    setMsg("");
    void (async () => {
      try {
        const b64 = await fileToBase64(f);
        const r = await importGpx(slug, f.name, b64);
        if (!r.ok || !r.data) {
          setErr(r.error || "导入失败");
        } else {
          setData({ ...r.data, ok: true });
          setMsg(
            `已导入 ${km(r.data.km || 0)} km / 爬升 +${r.data.ascent || 0} m`,
          );
        }
      } catch (e) {
        setErr((e as Error).message || "导入失败");
      } finally {
        setBusy(false);
      }
    })();
  }

  function onClear() {
    if (!armed) {
      setArmed(true);
      window.setTimeout(() => setArmed(false), 4000);
      return;
    }
    setArmed(false);
    setBusy(true);
    setErr("");
    setMsg("");
    void (async () => {
      try {
        const r = await clearGpx(slug);
        if (!r.ok) setErr(r.error || "清空失败");
        else await load();
      } catch (e) {
        setErr((e as Error).message || "清空失败");
      } finally {
        setBusy(false);
      }
    })();
  }

  const picker = (
    <>
      <button
        type="button"
        className="btn sm"
        disabled={busy}
        onClick={() => fileRef.current?.click()}
      >
        {busy ? "处理中…" : data?.has ? "换一条 GPX" : "选择 GPX 文件"}
      </button>
      <input
        ref={fileRef}
        type="file"
        hidden
        accept=".gpx,application/gpx+xml"
        onChange={onPick}
      />
    </>
  );

  if (!data) {
    return (
      <section className="card">
        <header>
          <span className="eyebrow">赛道轨迹</span>
          <span className="win">读取中</span>
        </header>
        <div className="sk" style={{ height: 96, marginTop: 8 }} />
      </section>
    );
  }

  if (!data.has) {
    return (
      <section className="card">
        <header>
          <span className="eyebrow">赛道轨迹</span>
          <span className="win">未导入</span>
        </header>
        {err ? (
          <p className="warnline" style={{ marginTop: 0 }}>
            {err}
          </p>
        ) : null}
        <p className="note">
          把官方 GPX 导进来，就能算滤波爬升、画海拔剖面，还能跟官方 CP
          里程逐段对照。赛事小程序、官网公布的成绩页多半都能下到。
        </p>
        <div className="pdsave">
          {picker}
          {data.note ? <span className="note">{data.note}</span> : null}
        </div>
      </section>
    );
  }

  const vs = data.vs;
  const map = data.map;
  const cmp = data.compare || [];
  const edition = vs?.edition ? `${vs.edition} 官方` : "赛事标注";

  return (
    <section className="card">
      <header>
        <span className="eyebrow">赛道轨迹</span>
        <span className="win">
          {data.points} 点 · {data.waypoints} 个途经点
        </span>
      </header>

      {err ? (
        <p className="warnline" style={{ marginTop: 0 }}>
          {err}
        </p>
      ) : null}
      {msg ? <p className="note">{msg}</p> : null}

      {/* 三格而不是四格：四格时「641–1761 m」在 360 屏上放不下会折行，
          把标签顶下去，四列就再也对不齐了。海拔范围交给剖面两端的数字 */}
      <div className="kv4 kv3">
        <div>
          <b>
            {km(data.km || 0)}
            <small>km</small>
          </b>
          <span>轨迹里程</span>
        </div>
        <div>
          <b>
            +{data.ascent}
            <small>m</small>
          </b>
          <span>滤波爬升</span>
        </div>
        <div>
          <b>
            -{data.descent}
            <small>m</small>
          </b>
          <span>下降</span>
        </div>
      </div>

      {vs && vs.off ? (
        <p className="warnline">
          轨迹与{edition}相差
          {vs.km !== null ? ` ${signed(vs.km)} km` : ""}
          {vs.up !== null ? ` / ${signed(vs.up)} m` : ""}
          {data.same_course === false
            ? "；中间有几段是改线区，CP 里程与关门以海报为准，轨迹只作地形参考"
            : ""}
        </p>
      ) : null}

      {map && map.path ? <TrackMapView map={map} /> : null}

      <Profile pts={data.profile || []} tick={data.tick_km || 0} />

      {data.waypoints === 0 ? (
        <p className="note">
          只有路线、没有途经点：距离和海拔照常算，剖面按 {data.tick_km} km
          打了刻度，但做不了 CP 对照（马拉松的官方 GPX 一般就是这样）。
        </p>
      ) : null}

      {cmp.length > 1 ? (
        <details className="mini">
          <summary>CP 里程对照（官方 vs 轨迹）</summary>
          <div className="tcmp">
            <div className="tcmph">
              <span>CP</span>
              <span>地点</span>
              <span>官方</span>
              <span>轨迹</span>
              <span>Δ</span>
            </div>
            {cmp.map((r) => (
              <div className="tcmpr" key={r.idx}>
                <span className="tcpn">CP{r.idx}</span>
                <span className="tcpl">{r.name}</span>
                <span>{km(r.km_official)}</span>
                <span>{km(r.km_gpx)}</span>
                <em className={`lv-${r.level}`}>{signed(r.d_km)}</em>
              </div>
            ))}
          </div>
          {(data.unmatched || []).length ? (
            <p className="note">
              轨迹里有、CP 表里没有的点：
              {(data.unmatched || []).join("、")}
            </p>
          ) : null}
        </details>
      ) : null}

      <p className="note">
        爬升是先把高程做 5 点平滑、再只累计超过 3 m 的段落——GPS
        高程噪声有几米，直接累加会把 5500 m 算成 8000 m。
      </p>

      <div className="pdsave">
        {picker}
        <button
          type="button"
          className={`btn sm ghost${armed ? " danger" : ""}`}
          disabled={busy}
          onClick={onClear}
        >
          {armed ? "确认清空" : "清空轨迹"}
        </button>
      </div>
    </section>
  );
}
