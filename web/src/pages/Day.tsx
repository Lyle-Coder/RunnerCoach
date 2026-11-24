/** 某一天：从「历史」点进来，看那天的睡眠、心率、活动和笔记。
 *
 * 这是新版里的第一个**二级页**，所以它同时是「页面树怎么写」的样板：
 *
 * - 上一级从 `metaOf("/day/…")` 拿（历史），页面里不写死返回地址
 * - 返回是真回退：历史栈里那一条，**滚动位置会恢复到离开时的锚点**
 * - 数据全来自本地库（断网照看），不调 `/api/v1/today`：那一份的口径是
 *   「今天」，拿它渲染历史日期会在没同步的日子里给出错位的结论
 *
 * 刻意不做图表：这一页要回答的是「那天睡得好不好、跑了多少」，不是分析。
 */
import { useEffect, useState } from "react";
import { BackLink } from "../components/BackLink";
import { NoteCard } from "../components/NoteCard";
import { usePath, metaOf } from "../lib/router";
import { useSync } from "../sync/useSync";
import { acts, days, note as getNote, planDay } from "../store/repo";
import type { ActRec, DayRec, NoteRec, PlanDayRec } from "../store/types";
import { DASH, dow, dur, km, monthDay, n, pace, sportCn } from "../lib/fmt";

export function Day() {
  const path = usePath();
  const meta = metaOf(path);
  const date = (path.match(/(\d{4}-\d{2}-\d{2})/) || [])[1] || "";
  const s = useSync();
  const [day, setDay] = useState<DayRec | null>(null);
  const [list, setList] = useState<ActRec[]>([]);
  const [plan, setPlan] = useState<PlanDayRec | null>(null);
  const [note, setNote] = useState<NoteRec | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    void (async () => {
      const [ds, as, pd, nt] = await Promise.all([
        days(120),
        acts(500),
        planDay(date),
        getNote(date),
      ]);
      if (!alive) return;
      setDay(ds.find((d) => d.date === date) || null);
      setList(as.filter((a) => a.date === date));
      setPlan(pd || null);
      setNote(nt || null);
      setLoading(false);
    })();
    return () => {
      alive = false;
    };
  }, [date, s.dataRev]);

  const sleepH = day?.sleep_total_min ? day.sleep_total_min / 60 : null;
  const dayKm = list.reduce((a, x) => a + (x.distance_m || 0) / 1000, 0);
  const dayLoad = list.reduce((a, x) => a + (x.load || 0), 0);

  return (
    <main className="app">
      <header className="top">
        <BackLink meta={meta} />
        <div className="kicker">
          {dow(date)} · {date.slice(0, 7)}
        </div>
        <h1>{monthDay(date)}</h1>
        <div className="chips">
          {list.length ? (
            <span className="chip">
              {n(dayKm, 1)} km · {list.length} 次
            </span>
          ) : (
            <span className="chip">这天没有活动</span>
          )}
          {sleepH ? <span className="chip">睡 {n(sleepH, 1)} h</span> : null}
          {dayLoad ? <span className="chip">负荷 {n(dayLoad, 0)}</span> : null}
        </div>
      </header>

      {loading ? (
        <section className="card sk" style={{ height: 220 }} />
      ) : (
        <>
          {!day && !list.length ? (
            <section className="card empty">
              <b>这天没有记录</b>
              <p className="note">
                可能还没同步，也可能那天设备没戴。后台补齐历史后会自己出现。
              </p>
            </section>
          ) : (
            <section className="card">
              <span className="eyebrow">身体</span>
              <div className="dgrid">
                <Cell label="睡眠" value={sleepH ? n(sleepH, 1) : DASH} unit="h"
                      sub={day?.sleep_score ? `评分 ${n(day.sleep_score, 0)}` : ""} />
                <Cell label="HRV" value={n(day?.hrv_night, 0)} unit="ms"
                      sub="夜间均值" />
                <Cell label="静息心率" value={n(day?.resting_hr, 0)} unit="bpm"
                      sub="睡眠期间" />
                <Cell label="体重" value={day?.weight_kg ? n(day.weight_kg, 2) : DASH}
                      unit="kg"
                      sub={day?.body_fat_pct ? `体脂 ${n(day.body_fat_pct, 1)}%` : ""} />
                <Cell label="步数" value={day?.steps ? n(day.steps, 0) : DASH}
                      unit="步"
                      sub={day?.step_goal ? `目标 ${n(day.step_goal, 0)}` : ""} />
                <Cell label="全天距离" value={day?.distance_m ? n(day.distance_m / 1000, 1) : DASH}
                      unit="km" sub="含走路" />
              </div>
              {day?.sleep_total_min ? (
                <p className="note" style={{ marginTop: 10 }}>
                  深睡 {n((day.deep_min || 0) / 60, 1)} h · 快速眼动{" "}
                  {n((day.rem_min || 0) / 60, 1)} h
                </p>
              ) : null}
            </section>
          )}

          {list.length ? (
            <section className="card">
              <span className="eyebrow">活动</span>
              <ul className="dacts">
                {list.map((a) => (
                  <li key={a.activity_id}>
                    <div className="da-hd">
                      <b>{a.name || sportCn(a.type)}</b>
                      <span className="tag">{sportCn(a.type)}</span>
                    </div>
                    <div className="da-num">
                      <span>
                        <i>距离</i>
                        {km((a.distance_m || 0) / 1000)}
                      </span>
                      <span>
                        <i>用时</i>
                        {dur(a.duration_s)}
                      </span>
                      <span>
                        <i>配速</i>
                        {pace(a.pace_s_km)}
                      </span>
                      <span>
                        <i>心率</i>
                        {n(a.avg_hr, 0)}
                      </span>
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          {plan ? (
            <section className="card">
              <span className="eyebrow">当天的课</span>
              <div className="pd-head">
                <b>{plan.date}</b>
                {plan.rest ? (
                  <span className="rest">休息日</span>
                ) : (
                  <span className="tag">
                    {plan.items.length} 节 ·{" "}
                    {n(plan.items.reduce((a, x) => a + (x.km || 0), 0), 1)} km
                  </span>
                )}
                {plan.done ? <span className="tag ok">已完成</span> : null}
                {plan.missed ? <span className="tag bad">没做</span> : null}
                {plan.edited ? <span className="tag pend">改过</span> : null}
              </div>
              {plan.items.length ? (
                <div className="pd-body">
                  {plan.items.map((it, i) => (
                    <span className="pi" key={`${it.name}-${i}`}>
                      {it.name}
                      {it.km ? <i>{n(it.km, 1)} km</i> : null}
                    </span>
                  ))}
                </div>
              ) : null}
              {plan.note ? <p className="pd-note">{plan.note}</p> : null}
              <a className="btn sm ghost cardlink" href={`/next/plan/${date}`}>
                改这天的课
              </a>
            </section>
          ) : (
            // 这天没有排课也给个入口：想临时加一节的话，不该先回「本周计划」找
            <section className="card">
              <span className="eyebrow">当天的课</span>
              <p className="note">这天没有排课。</p>
              <a className="btn sm ghost cardlink" href={`/next/plan/${date}`}>
                给这天加课
              </a>
            </section>
          )}

          <NoteCard date={date} initial={note?.text || ""} />

          <p className="note" style={{ padding: "0 4px 8px" }}>
            这一页读的是本机数据；没同步到的日子会显示「没有记录」。
          </p>
        </>
      )}
    </main>
  );
}

function Cell(props: {
  label: string;
  value: string;
  unit: string;
  sub?: string;
}) {
  return (
    <div className="dcell">
      <span className="dim">{props.label}</span>
      <b>
        {props.value}
        <i>{props.unit}</i>
      </b>
      <span className="dsub">{props.sub || "\u00a0"}</span>
    </div>
  );
}
