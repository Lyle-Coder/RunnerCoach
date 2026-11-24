import { useEffect, useState } from "react";
import { revertPlanDay, savePlanDay } from "../sync/engine";
import { BackLink } from "../components/BackLink";
import { metaOf } from "../lib/router";
import { useSync } from "../sync/useSync";
import { planWeek } from "../store/repo";
import type { PlanDayRec } from "../store/types";
import { md, n, todayISO } from "../lib/fmt";

/** 本周计划：看 + 改「休息 / 备注」。
 *
 * 刻意不在这里改课次内容（加一节 5km、改配速）：那套编辑在 App 里有完整的
 * 校验和交互，搬一份到网页只会多出第二份要维护的规则。这里解决的是最常用
 * 的那件事——「今天不想跑了」「明天想加个备注」。
 */
export function Plan() {
  const s = useSync();
  const local = s.mode === "native";
  const meta = metaOf("/plan");
  const [days, setDays] = useState<PlanDayRec[]>([]);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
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
                <div className="pd-head">
                  <b>{md(d.date)}</b>
                  <span className="dim">{d.dow || ""}</span>
                  {d.pending ? <span className="tag pend">待同步</span> : null}
                  {d.edited ? <span className="tag">改过</span> : null}
                  {d.done ? <span className="tag ok">已完成</span> : null}
                  {d.missed ? <span className="tag bad">没跑</span> : null}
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

                {editing === d.date ? (
                  <div className="pd-edit">
                    <input
                      className="input"
                      value={draft}
                      maxLength={200}
                      placeholder="给这天写个备注，比如「腿有点紧」"
                      onChange={(e) => setDraft(e.target.value)}
                    />
                    <div className="pd-btns">
                      <button
                        className="btn sm"
                        onClick={() => {
                          void savePlanDay(d, { note: draft });
                          setEditing(null);
                        }}
                      >
                        保存
                      </button>
                      <button className="btn sm ghost" onClick={() => setEditing(null)}>
                        取消
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="pd-btns">
                    <button
                      className="btn sm ghost"
                      onClick={() => {
                        void savePlanDay(d, { rest: !d.rest });
                      }}
                    >
                      {d.rest ? "恢复原计划" : "今天休息"}
                    </button>
                    <button
                      className="btn sm ghost"
                      onClick={() => {
                        setEditing(d.date);
                        setDraft(d.note || "");
                      }}
                    >
                      备注
                    </button>
                    {d.edited ? (
                      <button
                        className="btn sm ghost"
                        onClick={() => void revertPlanDay(d)}
                      >
                        撤销改动
                      </button>
                    ) : null}
                  </div>
                )}

                {d.note ? <p className="pd-note">{d.note}</p> : null}
              </li>
            );
          })}
        </ul>
      </section>

      <p className="note" style={{ padding: "0 4px" }}>
        改课次内容（距离、配速）仍在 App 里做；这里只处理「今天休不休息」和备注。
        {local ? "改动直接写在本机。" : "改动先存在本机，联网后自动同步。"}
      </p>
    </main>
  );
}
