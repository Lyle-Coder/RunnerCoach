import { useCallback, useEffect, useRef, useState } from "react";
import { fetchBoard, listGroups, type Board, type BoardRow, type GroupBrief } from "../api/group";
import { BackLink } from "../components/BackLink";
import { metaOf } from "../lib/router";
import { isNative } from "../lib/native";
import { useLive, type LiveEvent } from "../sync/live";
import { DASH, km, md, n } from "../lib/fmt";

/** 小组：一份榜单，实时。
 *
 * 页面本身不判断「谁第一」——名次、综合距离、计划完成率都由服务端算一次
 * （`groups.api_board`）。这里只做三件事：画、按事件重取、把刚变的那几行标出来。
 *
 * 为什么「高亮」不能只改颜色：榜单里同一行可能同时改了里程和名次，用户需要
 * 知道**哪一行动过**。所以收到 `board` 事件后对比新旧数据，变的行闪 3 秒。
 */
export function Group({ gid }: { gid: number | null }) {
  // 上一级由页面树决定：组详情 → 组列表（带 list=1，见交互树 §三）
  const meta = metaOf(gid ? `/group/${gid}` : "/group");
  const [groups, setGroups] = useState<GroupBrief[] | null>(null);
  const [cur, setCur] = useState<number | null>(gid);
  const [board, setBoard] = useState<Board | null>(null);
  const [range, setRange] = useState<"week" | "month">("week");
  const [err, setErr] = useState<string | null>(null);
  const [flash, setFlash] = useState<Record<number, boolean>>({});
  const [updatedAt, setUpdatedAt] = useState(0);
  const boardRef = useRef<Board | null>(null);

  // 组列表：进来没指定 gid 时，只有一个组就直接进它（和 App 一致）
  useEffect(() => {
    let alive = true;
    void listGroups()
      .then((r) => {
        if (!alive) return;
        setGroups(r.groups);
        const first = gid ?? r.groups[0]?.id ?? null;
        setCur(first);
      })
      .catch((e: Error) => alive && setErr(e.message));
    return () => {
      alive = false;
    };
  }, [gid]);

  const load = useCallback(
    async (g: number, rng: "week" | "month", highlight: boolean) => {
      try {
        const next = await fetchBoard(g, rng);
        if (highlight) {
          const prev = boardRef.current;
          if (prev && prev.gid === next.gid && prev.range === next.range) {
            const before = new Map(prev.rows.map((x) => [x.user_id, x]));
            const changed: Record<number, boolean> = {};
            for (const row of next.rows) {
              const old = before.get(row.user_id);
              if (!old) continue;
              if (old.km !== row.km || old.rank !== row.rank || old.days !== row.days) {
                changed[row.user_id] = true;
              }
            }
            if (Object.keys(changed).length) {
              setFlash(changed);
              window.setTimeout(() => setFlash({}), 3000);
            }
          }
        }
        boardRef.current = next;
        setBoard(next);
        setUpdatedAt(Date.now());
        setErr(null);
      } catch (e) {
        setErr((e as Error).message || "榜单没拿到");
      }
    },
    [],
  );

  useEffect(() => {
    if (!cur) return;
    void load(cur, range, false);
  }, [cur, range, load]);

  const onLive = useCallback(
    (t: LiveEvent) => {
      if (!cur) return;
      if (t === "board" || t === "resync" || t === "challenge") {
        void load(cur, range, true);
      }
    },
    [cur, range, load],
  );
  const live = useLive(cur, onLive);

  if (err && !board) {
    return (
      <main className="app">
        <div className="card empty">
          <b>没拿到小组数据</b>
          <p className="note">{err}</p>
        </div>
      </main>
    );
  }

  if (groups && groups.length === 0) {
    return (
      <main className="app">
        <header className="top">
          <BackLink meta={meta} />
          <div className="kicker">小组</div>
          <h1>还没有加入小组</h1>
        </header>
        <div className="card empty">
          <p className="note">建组和加入都在 App 里做，加入之后这里就能看到榜单。</p>
        </div>
      </main>
    );
  }

  if (!board) {
    return (
      <main className="app">
        <header className="top">
          <BackLink meta={meta} />
          <div className="kicker">小组</div>
          <h1 className="sk" style={{ width: "44%", height: 26 }} />
        </header>
        <section className="card sk" style={{ height: 280 }} />
      </main>
    );
  }

  const totalKm = (board.summary.total_distance_m ?? 0) / 1000;
  const me = board.rows.find((r) => r.is_me);

  return (
    <main className="app">
      <header className="top">
        <BackLink meta={meta} />
        <div className="kicker">
          小组 · {board.range === "month" ? "本月" : "本周"}
          <span
            className={`live ${live}`}
            title={live === "poll" ? "App 里每 20 秒刷新一次" : "实时更新"}
          >
            {live === "live"
              ? "实时"
              : live === "poll"
                ? "定时刷新"
                : live === "lost"
                  ? "重连中"
                  : "…"}
          </span>
        </div>
        <h1>{board.name || "小组"}</h1>
        <div className="chips">
          <span className="chip">全组 {n(totalKm, 1)} km</span>
          {me ? (
            <span className="chip">
              我第 {me.rank} / {board.rows.length} · {n(me.km, 1)} km
            </span>
          ) : (
            <span className="chip">我本周还没有记录</span>
          )}
          {board.hidden ? <span className="chip">{board.hidden} 人未共享</span> : null}
        </div>
      </header>

      <div className="seg">
        <button
          className={range === "week" ? "on" : ""}
          onClick={() => setRange("week")}
        >
          本周
        </button>
        <button
          className={range === "month" ? "on" : ""}
          onClick={() => setRange("month")}
        >
          本月
        </button>
        {groups && groups.length > 1 ? (
          <select
            className="gsel"
            value={cur ?? ""}
            onChange={(e) => setCur(Number(e.target.value))}
          >
            {groups.map((g) => (
              <option key={g.id} value={g.id}>
                {g.name}
              </option>
            ))}
          </select>
        ) : null}
      </div>

      <section className="card">
        <ul className="board">
          {board.rows.map((r) => (
            <Row key={r.user_id} r={r} flash={Boolean(flash[r.user_id])} />
          ))}
          {!board.rows.length ? (
            <li className="note">这周还没有人上报。</li>
          ) : null}
        </ul>
        <p className="note" style={{ marginTop: 10 }}>
          {board.from} – {md(board.to)} · 更新于{" "}
          {updatedAt ? new Date(updatedAt).toTimeString().slice(0, 5) : DASH}
          {err ? ` · ${err}` : ""}
        </p>
        {/* App 里还有几件事只在旧页：上传运动数据、组内设置、审核、远征。
            榜单已经搬完了，但那些还没搬，给一条明确的路比让人找不着强。 */}
        {isNative() ? (
          <a className="mrow" href="/groups">
            <b>组内设置与上传</b>
            <span className="msub">上传运动数据、审核、远征、组内设置</span>
            <i className="chev">›</i>
          </a>
        ) : null}
      </section>
    </main>
  );
}

function Row({ r, flash }: { r: BoardRow; flash: boolean }) {
  return (
    <li className={`grow${r.is_me ? " me" : ""}${flash ? " flash" : ""}`}>
      <span className="grank">{r.rank}</span>
      <span className="gname">
        {r.alias}
        {r.explorer ? <i className="gexp">新 {r.explorer} 格</i> : null}
      </span>
      <span className="gkm">
        {km(r.km)}
        <i>km</i>
      </span>
      <span className="gsub">
        {r.ride_km ? `骑 ${n(r.ride_km, 0)}` : ""}
        {r.ride_km && r.days ? " · " : ""}
        {r.days ? `${r.days} 天` : ""}
      </span>
    </li>
  );
}
