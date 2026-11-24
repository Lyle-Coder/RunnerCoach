import { useEffect, useState } from "react";
import { revertPlanDay, savePlanDay } from "../sync/engine";
import { BackLink } from "../components/BackLink";
import { BASE, metaOf } from "../lib/router";
import { useSync } from "../sync/useSync";
import { planWeek } from "../store/repo";
import type { PlanDayRec } from "../store/types";
import { md, n, todayISO } from "../lib/fmt";

/** 本周计划：一眼看完，点某一天进去改。
 *
 * 这一页只做「看」和「今天休不休息」两件事。改课次（加一节、改里程）在
 * `/next/plan/{date}`——单独一页，因为它有校验、有增删，塞进列表里会让本周
 * 一眼看完的优势消失。
 *
 * 两个按钮的语义别搞混：
 * - **今天休息**：写一条覆盖（当天课清空）
 * - **恢复原计划 / 撤销改动**：删掉这条覆盖，退回数据源那份
 *
 * 以前这里把「恢复原计划」写成 `savePlanDay({rest:false})`——休息日的 items 是
 * 空的，`clean_day` 看到空 items 又把它判成休息日，于是这个按钮点了什么都不变。
 */
export function Plan() {
  const s = useSync();
  const local = s.mode === "native";
  const meta = metaOf("/plan");
  const [days, setDays] = useState<PlanDayRec[]>([]);
  const [loading, setLoading] = useState(true);
  const today = todayISO();

  useEffect(() => {
    let alive = true;
    void planWeek().then((rows) => {
      if (!alive) return;
      setDays(rows);
      setLoading(false);
    });
    return () => {
      alive = false;
    };
  }, [s.dataRev]);

  if (loading) {
    return (
      <main className="app">
        <header className="top">
          <BackLink meta={meta} />
          <div className="kicker">计划</div>
          <h1 className="sk" style={{ width: "40%", height: 26 }} />
        </header>
        <section className="card sk" style={{ height: 240 }} />
      </main>
    );
  }

  if (!days.length) {
    return (
      <main className="app">
        <header className="top">
          <BackLink meta={meta} />
          <div className="kicker">计划</div>
          <h1>本周计划</h1>
        </header>
        <div className="card empty">
          <b>还没有计划</b>
          <p className="note">
            先在 App 或「教练」页生成一份，这里就会显示出来。
          </p>
        </div>
      </main>
    );
  }

  const planned = days.reduce(
    (a, d) =>
      a + (d.rest ? 0 : d.items.reduce((b, it) => b + (it.km || 0), 0)),
    0,
  );
  const done = days.filter((d) => d.done).length;

  return (
    <main className="app">
      <header className="top">
        <div className="kicker">计划 · {days[0]?.date.slice(5)} 起</div>
        <h1>本周计划</h1>
        <div className="chips">
          <span className="chip">计划 {n(planned, 1)} km</span>
          <span className="chip">完成 {done} 天</span>
          {!s.online ? <span className="chip warn">离线也能改</span> : null}
        </div>
      </header>

      <section className="card">
        <ul className="plandays">
          {days.map((d) => {
            const isToday = d.date === today;
            return (
              <li key={d.date} data-today={isToday || undefined}
                  data-rest={d.rest || undefined}>
                <a className="pd-link" href={`${BASE}/plan/${d.date}`}>
                  <div className="pd-head">
                    <b>{md(d.date)}</b>
                    <span className="dim">{d.dow || ""}</span>
                    {d.pending ? <span className="tag pend">待同步</span> : null}
                    {d.edited ? <span className="tag">改过</span> : null}
                    {d.done ? <span className="tag ok">已完成</span> : null}
                    {d.missed ? <span className="tag bad">没跑</span> : null}
                    <span className="pd-go">改课 ›</span>
                  </div>

                  <div className="pd-body">
                    {d.rest ? (
                      <span className="rest">休息日</span>
                    ) : d.items.length ? (
                      d.items.map((it, i) => (
                        <span className="pi" key={`${it.name}-${i}`}>
                          {it.name}
                          {it.km ? <i>{n(it.km, 1)} km</i> : null}
                        </span>
                      ))
                    ) : (
                      <span className="dim">没有安排</span>
                    )}
                  </div>
                </a>

                <div className="pd-btns">
                  {/* 休息日没有课，「取消」＝删掉覆盖退回数据源，不是存一个空天 */}
                  {d.rest ? (
                    d.edited ? (
                      <button
                        className="btn sm ghost"
                        onClick={() => void revertPlanDay(d)}
                      >
                        恢复原计划
                      </button>
                    ) : null
                  ) : (
                    <button
                      className="btn sm ghost"
                      onClick={() => void savePlanDay(d, { rest: true })}
                    >
                      今天休息
                    </button>
                  )}
                  {d.edited && !d.rest ? (
                    <button
                      className="btn sm ghost"
                      onClick={() => void revertPlanDay(d)}
                    >
                      撤销改动
                    </button>
                  ) : null}
                </div>

                {d.note ? <p className="pd-note">{d.note}</p> : null}
              </li>
            );
          })}
        </ul>
      </section>

      <p className="note" style={{ padding: "0 4px" }}>
        点某一天改课（加一节、改里程、写备注）；这里只留「今天休不休息」。
        {local ? "改动直接写在本机。" : "改动先存在本机，联网后自动同步。"}
      </p>
    </main>
  );
}
