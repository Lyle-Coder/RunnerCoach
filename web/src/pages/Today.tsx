import { useEffect, useState } from "react";
import { LoadChart, Ring, Spark, toneOf } from "../components/charts";
import { NoteCard } from "../components/NoteCard";
import { latestToday, todayCache } from "../store/repo";
import { useSync } from "../sync/useSync";
import type { TodayData } from "../api/types";
import {
  DASH, dow, dur, km, md, monthDay, n, pace, sportCn, staleText, todayISO,
} from "../lib/fmt";

/** 「今日」：一页回答「今天怎么样、今天怎么练」。
 *
 * 顺序照 `docs/交互树.md` 的今日页：结论 → 负荷 → 身体 → 计划 → 最近。
 * 数据全部来自 `/api/v1/today`，页面里不做任何指标计算——算的地方只有
 * `garmin_cn/metrics.py` 一处，否则又会出现两端数字对不上。
 */
export function Today() {
  // 先读本地：有缓存就立刻画出来，网络回来再更新。断网时这一页照样能看，
  // 只是顶部会写清「这是几点的数据」。
  const sync = useSync();
  const [data, setData] = useState<TodayData | null>(null);
  const [savedAt, setSavedAt] = useState(0);
  const today = todayISO();

  useEffect(() => {
    let alive = true;
    void (async () => {
      const hit = (await todayCache(today)) ?? (await latestToday());
      if (!alive || !hit) return;
      setData(hit.data);
      setSavedAt(hit.savedAt);
    })();
    return () => {
      alive = false;
    };
  }, [today, sync.dataRev]);

  if (!data) {
    if (sync.error) {
      return (
        <main className="app">
          <div className="card empty">
            <b>没拿到数据</b>
            <p className="note">{sync.error}</p>
          </div>
        </main>
      );
    }
    return <Skeleton />;
  }

  const r = data.readiness;
  const l = data.load;
  const s = data.sleep;
  const b = data.body;
  const v = data.vitals;
  const tone = toneOf(r.score);
  const stale = staleText(data.stale_days);

  return (
    <main className="app">
      <header className="top">
        <div className="kicker">今日 · {dow(data.date)}</div>
        <h1>{monthDay(data.date)}</h1>
        <div className="chips">
          {stale ? <span className="chip warn">{stale}</span> : null}
          {!sync.online ? (
            <span className="chip warn">
              离线{savedAt ? ` · 缓存 ${new Date(savedAt).toTimeString().slice(0, 5)}` : ""}
            </span>
          ) : null}
          {data.date !== today ? (
            <span className="chip">显示 {md(data.date)} 的快照</span>
          ) : null}
          <span className="chip">近 {data.meta.stats_days} 天数据</span>
        </div>
      </header>

      {/* 结论卡：一页只允许一处辉光，就是这一块 */}
      <section className="card hero" data-tone={tone}>
        <div className="hero-row">
          <div className="hero-main">
            <div className="verdict">
              <i className={`dot ${tone}`} />
              {r.verdict}
            </div>
            <p className="para">{r.para}</p>
            <div className="pills">
              {data.advice.map((a) => (
                <span className="pill" key={a}>
                  {a}
                </span>
              ))}
            </div>
          </div>
          <Ring score={r.score} />
        </div>
        {r.parts.length ? (
          <div className="parts">
            {r.parts.map((p) => (
              <div className="part" key={p.name}>
                <span className="k">{p.name}</span>
                <b>{p.score === null ? DASH : p.score}</b>
                <span className="d">{p.detail}</span>
              </div>
            ))}
          </div>
        ) : null}
      </section>

      <section className="card">
        <header>
          <span className="eyebrow">训练负荷</span>
          <span className="win">近 7 天 / 42 天</span>
        </header>
        <div className="trio">
          <Trio k="7 天负荷" v={n(l.acute_7d, 0)} w="心率估算 TRIMP" />
          <Trio k="长期负荷" v={n(l.ctl, 1)} w="42 天均值" />
          <Trio k="训练状态" v={fmtTsb(l.tsb)} w="长期减短期" />
        </div>
        <LoadChart ctl={l.ctl_series} atl={l.atl_series} />
        {l.acwr !== null ? (
          <p className="note">
            急慢比 {n(l.acwr, 2)}
            {l.acwr_state ? ` · ${l.acwr_state}` : ""}
          </p>
        ) : null}
      </section>

      <section className="card">
        <header>
          <span className="eyebrow">身体数据</span>
          <span className="win">近 14 天趋势</span>
        </header>
        <div className="grid2">
          <Cell
            k="睡眠"
            v={n(s.total_h, 1)}
            unit="h"
            sub={sleepSub(s.score, s.debt_h, s.estimated)}
            spark={<Spark values={v.spark.sleep_h} color="var(--cyan)" />}
          />
          <Cell
            k={`HRV · ${md(data.data_date)}`}
            v={n(v.hrv, 0)}
            unit="ms"
            sub={baseSub(v.hrv_base, v.week.hrv.delta)}
            spark={<Spark values={v.spark.hrv} color="var(--brand)" />}
          />
          <Cell
            k={`静息心率 · ${md(data.data_date)}`}
            v={n(v.rhr, 0)}
            unit="bpm"
            sub={baseSub(v.rhr_base, v.week.rhr.delta)}
            spark={<Spark values={v.spark.rhr} color="var(--bad)" />}
          />
          <Cell
            k="体重 · 近 7 天"
            v={n(b.weight, 2)}
            unit="kg"
            sub={weightSub(b.avg7, b.delta_w, b.body_fat, b.stale_days)}
            spark={<Spark values={b.series.map((p) => p.kg)} color="var(--ok)" />}
          />
        </div>
        {data.nutrition.ok ? (
          <div className="nutline">
            <span>
              热量 {data.nutrition.intake?.kcal ?? 0}
              <i>/{data.nutrition.target_kcal ?? DASH}</i>
            </span>
            <span>
              蛋白 {data.nutrition.intake?.protein_g ?? 0}
              <i>/{data.nutrition.protein_g ?? DASH} g</i>
            </span>
            <span>
              碳水 {data.nutrition.intake?.carb_g ?? 0}
              <i>/{data.nutrition.carb_g ?? DASH} g</i>
            </span>
          </div>
        ) : null}
      </section>

      <section className="card">
        <header>
          <span className="eyebrow">今天的课</span>
          <span className="win">{dow(data.plan.today.date)}</span>
        </header>
        {data.plan.today.items.length ? (
          <ul className="plan">
            {data.plan.today.items.map((it) => (
              <li key={it.name}>
                <b>{it.name}</b>
                <span className="meta-line">
                  {[
                    it.sport,
                    it.km ? `${n(it.km, 1)} km` : "",
                    it.minutes ? `${it.minutes} 分钟` : "",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="note">
            {data.plan.available
              ? "今天没有排课。"
              : "还没有训练计划，去「教练」生成一份。"}
          </p>
        )}
        {data.plan.week.length ? (
          <div className="weekstrip">
            {data.plan.week.map((d) => (
              <div
                className={[
                  "day",
                  d.rest ? "rest" : "",
                  d.date === data.plan.today.date ? "today" : "",
                  d.done || d.trained ? "done" : "",
                ]
                  .filter(Boolean)
                  .join(" ")}
                key={d.date}
                title={`${d.date} ${d.dow}${d.km ? ` ${n(d.km, 1)}km` : ""}`}
              >
                <span>{d.dow.slice(-1)}</span>
                <i>{d.rest ? "休" : d.km ? n(d.km, 0) : "—"}</i>
              </div>
            ))}
          </div>
        ) : null}
        {/* 唯一入口：改课在计划树里（今日 → 本周计划 → 某一天 → 改课），
            这里只放一个「今天这天」的快捷方式，不另开一套编辑器 */}
        <a className="btn sm ghost cardlink" href={`/next/plan/${today}`}>
          改今天的课
        </a>
      </section>

      <NoteCard date={today} />

      {data.flags.length ? (
        <section className="card">
          <header>
            <span className="eyebrow">需要注意</span>
          </header>
          <ul className="flags">
            {data.flags.map((f) => (
              <li key={f.text} data-level={f.level}>
                <i />
                {f.text}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <section className="card">
        <header>
          <span className="eyebrow">最近</span>
          <a className="win" href="/next/history">
            全部 ›
          </a>
        </header>
        <ul className="acts">
          {data.recent.map((a) => (
            <li key={a.aid}>
              <span className="tag">{sportCn(a.type)}</span>
              <b>{km(a.km)}</b>
              <span className="dim">{md(a.date)}</span>
              <span className="dim">
                {a.pace_s ? pace(a.pace_s) : dur(a.dur_s)}
              </span>
            </li>
          ))}
          {data.recent.length === 0 ? <li className="note">还没有活动记录</li> : null}
        </ul>
      </section>
    </main>
  );
}

function fmtTsb(v: number | null): string {
  if (v === null) return DASH;
  return `${v > 0 ? "+" : ""}${v.toFixed(1)}`;
}

function sleepSub(score: number | null, debt: number | null, est: boolean) {
  const bits: string[] = [];
  if (score !== null) bits.push(`${est ? "估算 " : "评分 "}${score}`);
  if (debt) bits.push(`近 7 天少睡 ${debt.toFixed(1)} 小时`);
  return bits.join(" · ");
}

function baseSub(base: number | null, delta: number | null) {
  const bits: string[] = [];
  if (base !== null) bits.push(`28 天基线 ${Math.round(base)}`);
  if (delta !== null)
    bits.push(`较上周 ${delta > 0 ? "+" : ""}${delta.toFixed(1)}`);
  return bits.join(" · ");
}

function weightSub(
  avg7: number | null,
  deltaW: number | null,
  fat: number | null,
  stale: number | null,
) {
  const bits: string[] = [];
  if (fat) bits.push(`体脂 ${fat.toFixed(1)}%`);
  if (avg7) bits.push(`7 天平均 ${avg7.toFixed(1)}`);
  if (deltaW !== null && Math.abs(deltaW) >= 0.05)
    bits.push(`较前 7 天 ${deltaW > 0 ? "+" : ""}${deltaW.toFixed(1)} kg`);
  if (stale && stale >= 3) bits.push(`${stale} 天未称重`);
  return bits.join(" · ");
}

function Trio({ k, v, w }: { k: string; v: string; w: string }) {
  return (
    <div className="trio-cell">
      <div className="k">{k}</div>
      <div className="v">{v}</div>
      <div className="w">{w}</div>
    </div>
  );
}

function Cell({
  k,
  v,
  unit,
  sub,
  spark,
}: {
  k: string;
  v: string;
  unit: string;
  sub: string;
  spark: React.ReactNode;
}) {
  return (
    <div className="cell">
      <div className="k">{k}</div>
      <div className="v">
        {v}
        <i>{unit}</i>
      </div>
      <div className="sub">{sub}</div>
      {spark}
    </div>
  );
}

/** 首屏骨架：结构固定、不跳动。有它才有「立刻有反应」的体感。 */
function Skeleton() {
  return (
    <main className="app">
      <header className="top">
        <div className="kicker sk">今日</div>
        <h1 className="sk" style={{ width: "52%", height: 26 }} />
      </header>
      <section className="card hero sk" style={{ height: 176 }} />
      <section className="card sk" style={{ height: 150 }} />
      <section className="card sk" style={{ height: 200 }} />
    </main>
  );
}
