import { useEffect, useState } from "react";
import { useSync } from "../sync/useSync";
import { acts, days } from "../store/repo";
import type { ActRec, DayRec } from "../store/types";
import { DASH, dow, dur, km, md, n, pace, sportCn, todayISO } from "../lib/fmt";

/** 历史：本地库直接出，断网照看。
 *
 * 只做「按天一行 + 当天活动」，不做图表。图表要么自己写（多一份渲染），
 * 要么引库（首屏多几十 KB），而这一页要回答的问题只有「最近练得怎么样」。
 */
export function History() {
  const s = useSync();
  const [rows, setRows] = useState<{ day: DayRec; acts: ActRec[] }[]>([]);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    void (async () => {
      const [ds, as] = await Promise.all([days(35), acts(500)]);
      const by = new Map<string, ActRec[]>();
      for (const a of as) {
        const k = a.date;
        by.set(k, [...(by.get(k) || []), a]);
      }
      if (!alive) return;
      setRows(ds.map((d) => ({ day: d, acts: by.get(d.date) || [] })));
      setLoading(false);
    })();
    return () => {
      alive = false;
    };
  }, [s.dataRev]);

  if (loading) {
    return (
      <main className="app">
        <header className="top">
          <div className="kicker">历史</div>
          <h1 className="sk" style={{ width: "36%", height: 26 }} />
        </header>
        <section className="card sk" style={{ height: 320 }} />
      </main>
    );
  }

  const totalKm = rows.reduce(
    (a, r) => a + r.acts.reduce((b, x) => b + (x.distance_m || 0) / 1000, 0),
    0,
  );
  const nights = rows.filter((r) => r.day.sleep_total_min);
  const avgSleep = nights.length
    ? nights.reduce((a, r) => a + (r.day.sleep_total_min || 0), 0) / nights.length / 60
    : null;
  const actCount = rows.reduce((a, r) => a + r.acts.length, 0);

  return (
    <main className="app">
      <header className="top">
        <div className="kicker">历史 · 近 {rows.length} 天</div>
        <h1>最近练得怎么样</h1>
        <div className="chips">
          <span className="chip">跑量 {n(totalKm, 1)} km</span>
          <span className="chip">{actCount} 次活动</span>
          {avgSleep ? <span className="chip">平均睡 {n(avgSleep, 1)} h</span> : null}
          {!s.online ? <span className="chip warn">离线</span> : null}
        </div>
      </header>

      <section className="card">
        <ul className="hist">
          {rows.map(({ day, acts: list }) => {
            const dayKm = list.reduce((a, x) => a + (x.distance_m || 0) / 1000, 0);
            const isOpen = open === day.date;
            return (
              <li key={day.date} data-today={day.date === todayISO() || undefined}>
                <button
                  className="histrow"
                  onClick={() => setOpen(isOpen ? null : day.date)}
                >
                  <span className="hd">
                    <b>{md(day.date)}</b>
                    <i>{dow(day.date).slice(1)}</i>
                  </span>
                  <span className="hm">
                    <i>睡</i>
                    {day.sleep_total_min ? n(day.sleep_total_min / 60, 1) : DASH}
                  </span>
                  <span className="hm">
                    <i>HRV</i>
                    {n(day.hrv_night, 0)}
                  </span>
                  <span className="hm">
                    <i>静息</i>
                    {n(day.resting_hr, 0)}
                  </span>
                  <span className="hk">
                    {list.length ? `${n(dayKm, 1)} km` : DASH}
                  </span>
                </button>
                {isOpen && list.length ? (
                  <ul className="histacts">
                    {list.map((a) => (
                      <li key={a.activity_id}>
                        <span className="tag">{sportCn(a.type)}</span>
                        <b>{km((a.distance_m || 0) / 1000)}</b>
                        <span className="dim">
                          {a.pace_s_km ? pace(a.pace_s_km) : dur(a.duration_s)}
                        </span>
                        <span className="dim">{a.name.slice(0, 14)}</span>
                      </li>
                    ))}
                  </ul>
                ) : null}
                {isOpen && !list.length ? (
                  <p className="note" style={{ padding: "0 0 8px" }}>
                    这天没有活动记录。
                  </p>
                ) : null}
              </li>
            );
          })}
          {!rows.length ? (
            <li className="note">本地还没有数据。联网同步一次后就能离线看。</li>
          ) : null}
        </ul>
      </section>
    </main>
  );
}
