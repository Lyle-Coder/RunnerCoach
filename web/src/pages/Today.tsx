import { useEffect, useState } from "react";
import { Ring, Spark, toneOf } from "../components/charts";
import { NoteCard } from "../components/NoteCard";
import { legacyHref } from "../lib/native";
import { fetchToday } from "../api/today";
import { latestToday, todayCache } from "../store/repo";
import { useSync } from "../sync/useSync";
import type { TodayData } from "../api/types";
import { DASH, cleanName, dow, dur, km, md, n, pace, sportCn, todayISO } from "../lib/fmt";

/** 「今日」：一页回答「今天怎么样、今天怎么练」。
 *
 * 版式对着旧首页（`garmin_cn/ui.py::home_page`）一块一块排，不是另起一套
 * 设计：结论卡（结论 + 环 + 三段条 + 今日建议）→ 训练负荷 → 身体数据 →
 * 训练计划 → 赛事提醒 → 最近活动。旧首页没有的块（需要注意、笔记）放在
 * 「最近活动」之后，首屏两屏内看到的顺序和旧版一致。
 *
 * 数据全部来自 `/api/v1/today`，页面里不做任何指标计算——算的地方只有
 * `garmin_cn/metrics.py` 一处，否则又会出现两端数字对不上。
 */
export function Today() {
  const sync = useSync();
  const [data, setData] = useState<TodayData | null>(null);
  const [savedAt, setSavedAt] = useState(0);
  const today = todayISO();

  useEffect(() => {
    let alive = true;
    // 本地库和接口**同时**开跑。以前是「先等 IndexedDB 再决定要不要请求」：
    // 真机上 IDB 打开被挡住时要等满 2.5 秒超时，首屏就一直灰着——接口明明
    // 200 毫秒就回来了。现在谁先到用谁，本地库慢也拖不住首屏。
    const apiP = fetchToday()
      .then((d) => ({ d, direct: true, at: Date.now() }))
      .catch(() => null);
    const localP = (async () => {
      const hit = (await todayCache(today)) ?? (await latestToday());
      return hit ? { d: hit.data, direct: false, at: hit.savedAt } : null;
    })().catch(() => null);

    void (async () => {
      // 给本地库 250 毫秒的优先权：有缓存就零网络直接出图（断网也照看），
      // 没缓存/打不开就立刻走已经在飞的接口，不再等它。
      const first = await Promise.race([
        localP,
        new Promise<null>((r) => setTimeout(() => r(null), 250)),
      ]);
      let got = first;
      if (!got) got = await apiP;
      if (!got) got = await localP;
      if (!alive || !got) return;
      setData(got.d);
      setSavedAt(got.at);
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
  const totalDays = data.meta.total_days ?? data.meta.stats_days;
  const stale = data.stale_days > 0;

  return (
    <main className="app">
      <header className="top">
        <div className="kicker">今日 · {dow(data.date)}</div>
        <h1>今天该怎么练</h1>
        <div className="chips">
          <span className="chip">{totalDays} 天数据</span>
          <span className="chip">
            {stale ? `数据截至 ${md(data.data_date)}` : syncAt(savedAt)}
          </span>
          {!sync.online ? <span className="chip warn">离线</span> : null}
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
          </div>
          <Ring score={r.score} size={78} />
        </div>
        {/* 三段条：睡眠 / HRV / 静息心率。旧首页就是这一行带细条的样子——
            数字一样，但一眼能看出「哪一项拖了后腿」 */}
        {r.parts.length ? (
          <div className="tri3">
            {r.parts.slice(0, 3).map((p) => (
              <div className="t3" key={p.name}>
                <span className="k">{p.name}</span>
                <b>{p.score === null ? DASH : p.score}</b>
                <i>
                  <em
                    style={{
                      width: `${Math.max(0, Math.min(100, p.score ?? 0))}%`,
                    }}
                  />
                </i>
                <span className="d">{p.detail}</span>
              </div>
            ))}
          </div>
        ) : null}
        <div className="sug">
          <span className="sugk">今日建议</span>
          <div className="pills">
            {data.advice.map((a) => (
              <span className="pill" key={a}>
                {a}
              </span>
            ))}
          </div>
        </div>
        {/* 分数怎么来的要能点开：只给数字不给口径，用户会以为是「手表打分」 */}
        <details className="expl">
          <summary>恢复度怎么算的</summary>
          <p>
            睡眠、HRV、静息心率、近期负荷四项各按权重算分，再和你自己近 28
            天的基线比，满分 100。分数只在同一个人不同周之间可比：今天 75 比
            上周 81 低，说明该收着练，不代表别人比你强。
          </p>
        </details>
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
        <p className="legend">CTL · 42 天指数均线　ATL · 近 7 天疲劳</p>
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
            k={`睡眠 · ${md(data.data_date)}`}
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
            sub={weightSub(b.avg7, b.delta_w, b.body_fat, b.muscle, b.stale_days)}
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

      {/* 训练计划：旧首页是一行「今天 · 周三 | 力量 A + 轻松跑 | 11 km · 68 分钟」，
          点进去才是整周——首屏不铺七格，那是计划页的事 */}
      <section className="card">
        <header>
          <span className="eyebrow">训练计划 · 今天</span>
          <span className="win">{weekDone(data)}</span>
        </header>
        <a className="planrow" href={`/next/plan/${today}`}>
          <span className="pw">
            <b>今天</b>
            <i>{dow(data.plan.today.date || today)}</i>
          </span>
          <span className="pm">
            <b>{planTitle(data)}</b>
            <i>{planMeta(data)}</i>
          </span>
          <span className="pc">›</span>
        </a>
      </section>

      {data.upcoming?.length ? (
        <section className="card">
          <header>
            <span className="eyebrow">赛事提醒</span>
            <a className="win" href={legacyHref("event", "/app/event")}>
              全部 ›
            </a>
          </header>
          <ul className="up">
            {data.upcoming.map((u) => (
              <li key={`${u.slug}-${u.at}-${u.label}`}>
                <a href={u.slug ? `${legacyHref("event", "/app/event")}?slug=${u.slug}` : legacyHref("event", "/app/event")}>
                  <b>
                    {u.event} · {u.booking ? "该订了" : u.label}
                  </b>
                  <span className="upk">
                    {upAt(u.at)} · {u.days <= 0 ? "就是今天" : `${u.days} 天后`}
                  </span>
                  <em className="uppill">
                    {u.days <= 0
                      ? "今天"
                      : u.booking
                        ? `剩 ${u.days} 天`
                        : `${u.days} 天后`}
                  </em>
                </a>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <section className="card">
        <header>
          <span className="eyebrow">最近活动</span>
          <span className="win">最近 7 天</span>
        </header>
        <div className="wsum">
          <b>
            {n(weekKm(data), 1)}
            <small>km · 最近 7 天</small>
          </b>
          <span>{weekSide(data)}</span>
        </div>
        <WeekBars data={data} />
        <ul className="acts">
          {data.recent.slice(0, 3).map((a) => (
            <li key={a.aid}>
              <span className="tag">{sportCn(a.type)}</span>
              <span className="an">
                <b>{cleanName(a.name)}</b>
                <i>
                  {km(a.km)}
                  {a.pace_s ? ` · 配速 ${pace(a.pace_s)}` : a.dur_s ? ` · ${dur(a.dur_s)}` : ""}
                </i>
              </span>
              <span className="al">{a.load ? `负荷 ${a.load}` : ""}</span>
            </li>
          ))}
          {data.recent.length === 0 ? <li className="note">还没有活动记录</li> : null}
        </ul>
        {data.recent.length > 3 ? (
          <a className="more" href="/next/history">
            全部活动 ›
          </a>
        ) : null}
      </section>

      {/* 旧首页没有这两块。提醒不能删（装备没勾、睡眠缺口是真的），但放到
          「最近活动」之后——首屏要先把「今天怎么练」说完 */}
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

      <NoteCard date={today} />
    </main>
  );
}

/* ------------------------------------------------------------------ */
/* 首屏用到的几个小换算                                                 */
/* ------------------------------------------------------------------ */
function syncAt(ms: number): string {
  if (!ms) return "上次同步 —";
  const d = new Date(ms);
  return `上次同步 ${`${d.getHours()}`.padStart(2, "0")}:${`${d.getMinutes()}`.padStart(2, "0")}`;
}

function fmtTsb(v: number | null): string {
  if (v === null) return DASH;
  return `${v > 0 ? "+" : ""}${v.toFixed(1)}`;
}

/** 赛事时间：11/25 06:00（旧首页就是这个写法，别用 ISO 的 11-25） */
function upAt(at: string): string {
  const s = String(at || "");
  const [d, t] = s.split("T");
  const md_ = d ? d.slice(5).replace("-", "/") : "";
  return `${md_}${t ? ` ${t.slice(0, 5)}` : ""}`.trim();
}

function weekKm(data: TodayData): number {
  return (data.week_act?.km || []).reduce((a, b) => a + (b || 0), 0);
}

function weekSide(data: TodayData): string {
  const w = data.week_act;
  if (!w) return "";
  const bits = [`${w.count} 次`];
  if (w.dur_s) bits.push(durLong(w.dur_s));
  if (w.ascent) bits.push(`爬升 ${Math.round(w.ascent)} m`);
  return bits.join(" · ");
}

/** 旧首页写 13h39，不是 13:39 */
function durLong(sec: number): string {
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return h ? `${h}h${`${m}`.padStart(2, "0")}` : `${m} 分钟`;
}

function weekDone(data: TodayData): string {
  const w = data.plan.week || [];
  const total = w.filter((d) => !d.rest).length;
  const done = w.filter((d) => d.done || d.trained).length;
  return total ? `本周已完成 ${done}/${total} 次` : "本周还没有排课";
}

function planTitle(data: TodayData): string {
  const items = data.plan.today.items;
  if (!items.length) {
    return data.plan.available ? "今天没有排课" : "还没有训练计划";
  }
  return items.map((it) => cleanName(it.name)).join(" + ");
}

function planMeta(data: TodayData): string {
  const items = data.plan.today.items;
  if (!items.length) {
    return data.plan.available ? "" : "去「教练」生成一份";
  }
  const km_ = items.reduce((a, it) => a + (it.km || 0), 0);
  const min = items.reduce((a, it) => a + (it.minutes || 0), 0);
  return [km_ ? `${n(km_, 1)} km` : "", min ? `${min} 分钟` : ""]
    .filter(Boolean)
    .join(" · ");
}

/** 一周按天柱：和旧首页一样按「日期」画（11-16 … 11-22），
 *  最后一天是数据那天，不是今天——数据停几天时多画两根空柱会像「没练」。 */
function WeekBars({ data }: { data: TodayData }) {
  const w = data.week_act;
  if (!w || !w.dates?.length) return null;
  const max = Math.max(1, ...w.km);
  const today = data.data_date;
  return (
    <div className="upbars">
      {w.dates.map((d, i) => (
        <div className="ub" key={d} title={`${d} ${n(w.km[i], 1)} km`}>
          <i
            style={{ height: `${Math.max(3, Math.round(((w.km[i] || 0) / max) * 100))}%` }}
            data-today={d === today || undefined}
          />
          <span>{d.slice(5)}</span>
        </div>
      ))}
    </div>
  );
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
  muscle: number | null,
  stale: number | null,
) {
  const bits: string[] = [];
  if (stale && stale >= 3) bits.push(`${stale} 天未称重`);
  if (fat) bits.push(`体脂 ${fat.toFixed(1)}%`);
  if (muscle) bits.push(`肌肉 ${muscle.toFixed(1)} kg`);
  if (avg7) bits.push(`7 天平均 ${avg7.toFixed(1)}`);
  if (deltaW !== null && Math.abs(deltaW) >= 0.05)
    bits.push(`较前 7 天 ${deltaW > 0 ? "+" : ""}${deltaW.toFixed(1)} kg`);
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
