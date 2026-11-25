/** 赛况卡（备赛页）：开始 / 到 CP 记一遍 / 撤销 / 完赛 / 重置。
 *
 * 只在赛前 3 天之后出现（`race.visible` 由服务端判）——三个月前就把
 * 「开始比赛」摆在备赛页上，除了误触没有别的用处。
 *
 * 旧页是「向左滑动这一行」记到达；WebView 里横滑和页面滚动容易打架，
 * 这里改成每行右侧一个明确按钮：比赛当天手指是抖的，按钮比手势可靠。
 * 预测、落后量、还要提速多少全部由 `event.race_projection` 算，
 * 页面只按符号上色，不自己算时间。
 */
import { useEffect, useRef, useState } from "react";
import { setRace, type RaceState } from "../api/event";
import { km } from "../lib/fmt";

const LV: Record<string, string> = {
  ok: "lv-ok",
  warn: "lv-mild",
  bad: "lv-clear",
  none: "lv-unclear",
};

/** "03-27 13:20" → "13:20"；跨天时补上「28日」。 */
function clock(s: string): string {
  if (!s) return "—";
  const [day, time] = s.split(" ");
  return time ? time : day;
}

function dayOf(s: string, start: string): string {
  if (!s) return "";
  const d = s.slice(3, 5);
  const s0 = start ? start.slice(3, 5) : "";
  return s0 && d !== s0 ? `${Number(d)}日` : "";
}

function hm(sec: number): string {
  const s = Math.abs(Math.round(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}h${String(m).padStart(2, "0")}m` : `${m}m`;
}

export function EventRace({
  slug,
  race,
  onSaved,
}: {
  slug: string;
  race: RaceState;
  onSaved: () => Promise<void> | void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  // 开始 / 重置都会清掉已记录的到达：两步确认
  const [armed, setArmed] = useState("");
  const timer = useRef(0);
  // 连点两行时两次请求都会「读 race.json → 改 → 写」，后写的把先写的盖掉。
  // 按钮虽然 disabled，但那是重渲染之后才生效，手指快过渲染就会丢一个点。
  const inflight = useRef(false);

  useEffect(() => {
    setArmed("");
    setErr("");
    setMsg("");
  }, [slug, race.state]);

  if (!race.visible) return null;

  function arm(key: string): boolean {
    if (armed === key) {
      setArmed("");
      return true;
    }
    setArmed(key);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setArmed(""), 4000);
    return false;
  }

  async function act(
    name: "start" | "pass" | "unpass" | "finish" | "reset",
    idx?: number,
  ) {
    if (inflight.current) return;
    inflight.current = true;
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const r = await setRace(slug, name, idx);
      if (!r.ok) {
        setErr(r.error || "没记上");
        return;
      }
      if (name === "pass") setMsg(`已记下 ${idx} 号点到达`);
      else if (name === "unpass") setMsg(`已撤销 ${idx} 号点`);
      else if (name === "start") setMsg("已开始，到站后点右侧「记到达」");
      else if (name === "finish") setMsg("已记完赛");
      else setMsg("赛况已清空");
      await onSaved();
    } catch (e) {
      setErr((e as Error).message || "没记上");
    } finally {
      inflight.current = false;
      setBusy(false);
    }
  }

  const d = race.delay_s;
  const dClass = d > 0 ? "lv-clear" : d < 0 ? "lv-ok" : "";

  return (
    <section className="card">
      <header>
        <span className="eyebrow">赛中</span>
        <span className="win">
          {race.state === "pre"
            ? "还没开始"
            : race.state === "finished"
              ? "已完赛"
              : `已过 ${race.passed}/${race.total}`}
        </span>
      </header>

      {err ? (
        <div className="err" style={{ marginTop: 0 }}>
          <b>没记上</b>
          <div className="errmsg">{err}</div>
        </div>
      ) : null}
      {msg ? <p className="note">{msg}</p> : null}
      {race.warn ? <p className="warnline">{race.warn}</p> : null}

      {race.state === "pre" ? (
        <>
          <p className="note">
            起跑后点下面的按钮开始计时，每到一个检查点点一次「记到达」，
            余量与后面的预测都会按实际时间重算。
          </p>
          <div className="pdsave">
            <button
              type="button"
              className={`btn sm${armed === "start" ? " danger" : " primary"}`}
              disabled={busy}
              onClick={() => {
                // 已经有记录时「开始」会清空它们，必须先确认
                if (race.passed > 0 && !arm("start")) return;
                void act("start");
              }}
            >
              {armed === "start" ? "确认重开" : "开始比赛"}
            </button>
            <span className="note">
              起跑时间 {race.start}（计划），实际以你点的时候为准
            </span>
          </div>
        </>
      ) : (
        <>
          <div className="rvital">
            <div>
              <b>{race.state === "finished" ? race.total_text : race.elapsed_text}</b>
              <span>{race.state === "finished" ? "完赛用时" : "已用时"}</span>
            </div>
            <div>
              <b className={dClass}>
                {d === 0 ? "持平" : d > 0 ? `+${hm(d)}` : `-${hm(d)}`}
              </b>
              <span>{d === 0 ? "与计划" : d > 0 ? "落后计划" : "领先计划"}</span>
            </div>
            <div>
              <b>
                {race.req_factor === null ? "保不住" : `${race.req_factor}×`}
              </b>
              <span>需配速</span>
            </div>
          </div>

          {race.state === "finished" ? (
            <p className="note">
              起点 {race.start} · 终点 {race.finished}
            </p>
          ) : null}

          <ul className="rlist">
            {race.rows.map((r) => {
              const day = dayOf(r.cutoff, race.start);
              return (
              <li className={r.done ? "done" : ""} key={r.idx}>
                <div className="rleft">
                  <b>
                    {r.idx === race.total ? "终点" : `CP${r.idx}`}
                    <i>{r.name}</i>
                  </b>
                  <span>
                    {r.done
                      ? `已过 ${clock(r.actual)} · 计划 ${clock(r.planned)} · ${
                          r.delta_s === 0
                            ? "准时"
                            : `${r.delta_s > 0 ? "慢" : "快"} ${hm(r.delta_s)}`
                        }`
                      : `计划 ${clock(r.planned)} · 预测 ${clock(r.projected)}`}
                  </span>
                  <span>
                    {`${km(r.km)} km · 关门 ${clock(r.cutoff)}`}
                    {day ? ` · ${day}` : ""}
                  </span>
                </div>
                <div className="rright">
                  <em className={LV[r.level]}>
                    {r.cutoff ? r.margin_text : "—"}
                  </em>
                  <button
                    type="button"
                    className={`btn xs${r.done ? " ghost" : ""}`}
                    disabled={busy}
                    onClick={() => void act(r.done ? "unpass" : "pass", r.idx)}
                  >
                    {r.done ? "撤销" : "记到达"}
                  </button>
                </div>
              </li>
              );
            })}
          </ul>

          <div className="pdsave">
            {race.state !== "finished" ? (
              <button
                type="button"
                className="btn sm"
                disabled={busy}
                onClick={() => void act("finish")}
              >
                记完赛
              </button>
            ) : null}
            <button
              type="button"
              className={`btn sm ghost${armed === "reset" ? " danger" : ""}`}
              disabled={busy}
              onClick={() => {
                if (!arm("reset")) return;
                void act("reset");
              }}
            >
              {armed === "reset" ? "确认清空" : "重置赛况"}
            </button>
            <span className="note">重置会清掉所有已记录的到达时间</span>
          </div>
        </>
      )}
    </section>
  );
}
