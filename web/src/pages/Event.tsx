/** 备赛（`/next/event`）：赛前天天要看的那几件事。
 *
 * 旧 `/event` 是一页七个分区（概览 / 轨迹地图 / 赛况 / 补给 / 装备 / 行程 /
 * 资料 / 设置），光首屏就要滑三屏。这一版按赛前真正会问的问题排：
 *
 * 1. 还有几天、什么状态、目标多少（概览）
 * 2. 每个 CP 到得比关门早多少（余量，最需要盯的一张表）
 * 3. 这一场要吃多少、哪段要背水（补给）
 * 4. 赛道长什么样、爬升多少（轨迹，单独一个接口，自己带骨架屏）
 * 5. 机票酒店订了没、强制装备齐了没、规程文件存了没
 *
 * 还没搬过来的只剩「检查点表编辑」和赛事新建表单，底部给了明确入口。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import type { ChangeEvent } from "react";
import { BackLink } from "../components/BackLink";
import { EventTrack } from "../components/EventTrack";
import { metaOf } from "../lib/router";
import { isNative } from "../lib/native";
import {
  addDoc,
  delDoc,
  delFile,
  fetchEvent,
  fileToBase64,
  setBooking,
  setGear,
  setGoal,
  uploadFile,
  type CpRow,
  type EventHome,
} from "../api/event";

const LV: Record<string, string> = {
  ok: "lv-ok",
  warn: "lv-mild",
  bad: "lv-clear",
  none: "lv-unclear",
};

function km(v: number): string {
  return v >= 100 ? v.toFixed(0) : v.toFixed(1);
}

export function Event() {
  const meta = metaOf("/event");
  const native = isNative();
  const [home, setHome] = useState<EventHome | null>(null);
  const [slug, setSlug] = useState<string>(() => {
    const q = new URLSearchParams(location.search).get("slug") || "";
    return q;
  });
  const [err, setErr] = useState("");
  const [goal, setGoalInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState("");

  // 资料：加一条 / 删一条 / 传附件
  const [docOpen, setDocOpen] = useState(false);
  const [docKind, setDocKind] = useState("rule");
  const [docTitle, setDocTitle] = useState("");
  const [docBody, setDocBody] = useState("");
  const [docUrl, setDocUrl] = useState("");
  const [uploading, setUploading] = useState("");
  // 删除是两步：第一次点变「确认」，4 秒内再点才真删。
  // WebView 里 window.confirm 没反应，这个项目统一用这套。
  const [armed, setArmed] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(
    async (want?: string) => {
      if (!native) return;
      try {
        const d = await fetchEvent(want || slug || undefined);
        setHome(d);
        setErr(d.ok ? "" : d.error || "读不到赛事");
        if (d.slug && d.slug !== slug) {
          // 服务端回落到「下一场」时，地址栏跟着改：刷新/分享看到的是同一场
          setSlug(d.slug);
          history.replaceState(history.state, "", `/next/event?slug=${d.slug}`);
        }
      } catch (e) {
        setErr((e as Error).message || "读不到赛事");
      }
    },
    [native, slug],
  );

  useEffect(() => {
    void load();
    // 只在首次挂载时读一次；切换赛事走 pick()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [native]);

  /** 勾装备 / 标预订：写完重读一次。合计、余量、缺失项都在服务端算，
   *  在前端「自己减一」就会出现页面 8/9、磁盘 7/9 这种对不上的状态。 */
  async function act(fn: () => Promise<{ ok: boolean; error?: string }>) {
    if (!home?.event) return;
    setBusy(true);
    setErr("");
    try {
      const r = await fn();
      if (!r.ok) setErr(r.error || "没保存成功");
      else await load(home.event.slug);
    } catch (e) {
      setErr((e as Error).message || "没保存成功");
    } finally {
      setBusy(false);
    }
  }

  function arm(key: string) {
    if (armed === key) {
      setArmed("");
      return true;
    }
    setArmed(key);
    window.setTimeout(() => setArmed((k) => (k === key ? "" : k)), 4000);
    return false;
  }

  async function saveDoc() {
    if (!home?.event) return;
    const title = docTitle.trim();
    if (!title) {
      setErr("先写个标题");
      return;
    }
    await act(async () => {
      const r = await addDoc(home.event!.slug, {
        kind: docKind,
        title,
        body: docBody.trim(),
        url: docUrl.trim(),
      });
      if (r.ok) {
        setDocOpen(false);
        setDocTitle("");
        setDocBody("");
        setDocUrl("");
      }
      return r;
    });
  }

  function onPickFile(e: ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f || !home?.event) return;
    // 20 MB 与旧页上限一致：再大说明选错了文件（视频、整包照片）
    if (f.size > 20 * 1024 * 1024) {
      setErr("文件太大了（上限 20 MB）");
      return;
    }
    const slug = home.event.slug;
    setUploading(f.name);
    setErr("");
    void (async () => {
      try {
        const data = await fileToBase64(f);
        const r = await uploadFile(slug, f.name, data);
        if (!r.ok) setErr(r.error || "上传失败");
        else await load(slug);
      } catch (err) {
        setErr((err as Error).message || "上传失败");
      } finally {
        setUploading("");
      }
    })();
  }

  function pick(s: string) {
    setSlug(s);
    setSaved("");
    history.replaceState(history.state, "", `/next/event?slug=${s}`);
    void load(s);
  }

  async function saveGoal() {
    const v = Number(goal);
    if (!home?.event || !v) {
      setErr("目标填小时数，比如 5.5");
      return;
    }
    setBusy(true);
    setErr("");
    setSaved("");
    try {
      const r = await setGoal(home.event.slug, v);
      if (r.ok) {
        setSaved(`目标已改成 ${r.data?.goal_text || ""}`);
        setGoalInput("");
        await load(home.event.slug);
      } else {
        setErr(r.error || "保存失败");
      }
    } catch (e) {
      setErr((e as Error).message || "保存失败");
    } finally {
      setBusy(false);
    }
  }

  if (!native) {
    return (
      <main className="app">
        <BackLink meta={meta} />
        <h1>备赛</h1>
        <section className="card">
          <b>备赛页只在那台手机上能用</b>
          <p className="note">
            赛事档案（检查点表、装备清单、行程）存在 App 本机的
            <code> events/ </code>目录里，网页版没有这批文件。
          </p>
        </section>
      </main>
    );
  }

  const ev = home?.event;
  const rows = home?.rows || [];
  const fuel = home?.fuel;
  const goalsHours = ev ? ev.goal_s / 3600 : 0;

  return (
    <main className="app">
      <BackLink meta={meta} />
      <h1>备赛</h1>

      {err ? (
        <div className="err" style={{ marginBottom: 12 }}>
          <b>没成功</b>
          <div className="errmsg">{err}</div>
        </div>
      ) : null}

      {home?.empty ? (
        <section className="card">
          <b>还没有赛事</b>
          <p className="note">
            建一场就能按关门时间算余量、按目标成绩算补给。
          </p>
          <a className="btn sm primary" href="/event?new=1">
            新建赛事
          </a>
        </section>
      ) : null}

      {/* 赛事切换：两场以上才有意义，一场时不占版面 */}
      {(home?.events.length || 0) > 1 ? (
        <div className="chsel">
          {(home?.events || []).map((e) => (
            <button
              type="button"
              key={e.slug}
              className={e.slug === slug ? "on" : ""}
              onClick={() => pick(e.slug)}
            >
              {e.short || e.name}
              <i>
                {e.done
                  ? "已过"
                  : e.days === 0
                    ? "今天"
                    : `${e.days} 天`}
              </i>
            </button>
          ))}
        </div>
      ) : null}

      {ev ? (
        <>
          <section className="card">
            <header>
              <span className="eyebrow">{ev.status_cn}</span>
              <span className="win">
                {ev.days >= 0 ? `还有 ${ev.days} 天` : `已过 ${-ev.days} 天`}
              </span>
            </header>
            <b className="evname">{ev.name}</b>
            <div className="kv4">
              <div>
                <b>
                  {km(ev.distance_km)}
                  <small>km</small>
                </b>
                <span>距离</span>
              </div>
              <div>
                <b>
                  +{ev.ascent_m}
                  <small>m</small>
                </b>
                <span>累计爬升</span>
              </div>
              <div>
                <b>{ev.duration_h ? `${ev.duration_h}h` : "—"}</b>
                <span>总关门</span>
              </div>
              <div>
                <b>{ev.has_course ? ev.cps : "整段"}</b>
                <span>CP 数</span>
              </div>
            </div>
            <p className="note" style={{ marginTop: 10 }}>
              {ev.date} {ev.start_time} 起跑
              {ev.venue ? ` · ${ev.venue}` : ""}
            </p>
            {ev.notes ? <p className="note">{ev.notes}</p> : null}
            {!ev.has_course ? (
              <p className="warnline">
                这场还没有检查点表：只按整段算总用时与补给。拿到官方关门时间后，
                在「完整赛事页」里补填，再回来看能提前多少。
              </p>
            ) : ev.cutoffs === 0 ? (
              <p className="warnline">
                有 {ev.cps} 个检查点，但都还没填关门时间，所以余量算不出来。
                在「完整赛事页 → 检查点表」补上后，这里会显示每段能提前多少。
              </p>
            ) : null}

            <div className="goalrow">
              <span>
                目标 <b>{ev.goal_text}</b>
                <i>
                  （{home?.goal_range.lo_h}–{home?.goal_range.hi_h} h）
                </i>
              </span>
              <input
                className="input num"
                value={goal}
                inputMode="decimal"
                placeholder={goalsHours.toFixed(1)}
                onChange={(e) => setGoalInput(e.target.value)}
              />
              <button
                type="button"
                className="btn sm ghost"
                disabled={busy || !goal.trim()}
                onClick={() => void saveGoal()}
              >
                {busy ? "保存中…" : "改目标"}
              </button>
            </div>
            {saved ? <p className="note">{saved}</p> : null}
            {/* 只报个数：装备名里有「跑鞋（磨合过的，别穿新鞋）」这种长备注，
                拼在句子里会变成一整段读不通的话。清单在完整赛事页。 */}
            {ev.gear_total ? (
              <p className="note">
                强制装备 {ev.gear_done}/{ev.gear_total} 已备
                {ev.gear_done < ev.gear_total
                  ? ` · 还差 ${ev.gear_total - ev.gear_done} 项`
                  : " · 都齐了"}
              </p>
            ) : null}
          </section>

          {rows.length > 1 ? (
            <section className="card">
              <header>
                <span className="eyebrow">检查点余量</span>
                <span className="win">{rows.length} 个点</span>
              </header>
              <ul className="cplist">
                {rows.map((r: CpRow) => (
                  <li key={`${r.idx}-${r.km}`}>
                    <div className="cpleft">
                      <b>
                        {r.finish ? "终点" : `CP${r.idx}`}
                        <i>{r.name}</i>
                      </b>
                      <span>
                        {km(r.km)} km
                        {r.dplus ? ` · +${r.dplus}m` : ""}
                        {r.dropbag ? " · 换装" : ""}
                      </span>
                    </div>
                    <div className="cpright">
                      <em className={LV[r.level]}>{r.margin_text}</em>
                      <span>
                        关门 {r.cutoff ? r.cutoff.slice(-5) : "—"} · 计划{" "}
                        {r.arrive ? r.arrive.slice(-5) : "—"}
                      </span>
                    </div>
                  </li>
                ))}
              </ul>
              <p className="note">{home?.note}</p>
            </section>
          ) : null}

          {fuel && fuel.rows.length ? (
            <section className="card">
              <header>
                <span className="eyebrow">补给</span>
                <span className="win">按目标成绩算</span>
              </header>
              <div className="kv4">
                <div>
                  <b>
                    {fuel.totals.hours || 0}
                    <small>h</small>
                  </b>
                  <span>预计用时</span>
                </div>
                <div>
                  <b>
                    {fuel.totals.carb_g || 0}
                    <small>g</small>
                  </b>
                  <span>碳水</span>
                </div>
                <div>
                  <b>
                    {fuel.totals.fluid_l || 0}
                    <small>L</small>
                  </b>
                  <span>水</span>
                </div>
                <div>
                  <b>
                    {fuel.totals.gels || 0}
                    <small>支</small>
                  </b>
                  <span>胶</span>
                </div>
              </div>
              <details className="mini">
                <summary>逐段：吃什么、背多少</summary>
                <ul className="chklist">
                  {fuel.rows.map((f) => (
                    <li key={f.idx}>
                      <b>
                        {f.name} · {km(f.km)}km
                      </b>
                      <span className="rep">
                        {f.leg_h}h · {f.carb_g}g · 水 {f.fluid_ml}ml
                      </span>
                      <em>
                        自带 {f.carry_g}g（{f.gels} 支胶）· 站内{" "}
                        {f.carb_station_g}g · 钠 {f.sodium_mg}mg · 停{" "}
                        {f.stop_min} 分钟{f.night ? " · 夜间段" : ""}
                        {f.warn.length ? ` · ${f.warn.join("；")}` : ""}
                      </em>
                    </li>
                  ))}
                </ul>
              </details>
              <p className="note">
                按 {fuel.cfg.carb_g_h} g 碳水/h、{fuel.cfg.fluid_ml_h} ml 水/h
                算；默认每个 CP 有水和热食，到站补满。要改这些假设在「完整赛事页」。
              </p>
            </section>
          ) : null}

          <EventTrack slug={ev.slug} />

          {(() => {
            const trips = home?.trips || [];
            const books = home?.bookings || [];
            const pending = books.filter((b) => !b.booked).length;
            if (!trips.length && !books.length) return null;
            return (
              <section className="card">
                <header>
                  <span className="eyebrow">行程与预订</span>
                  <span className="win">
                    {pending ? `${pending} 项待订` : "都已处理"}
                  </span>
                </header>
                {books.map((b) => (
                  <div className="bkrow" key={b.kind}>
                    <div className="bkinfo">
                      <b>{b.label}</b>
                      <span
                        className={`lv ${
                          b.booked ? "lv-ok" : b.overdue ? "lv-clear" : "lv-mild"
                        }`}
                      >
                        {b.booked
                          ? "已订"
                          : b.overdue
                            ? `已过期 ${-b.days} 天`
                            : `还有 ${b.days} 天`}
                      </span>
                      <em>
                        建议 {b.due} 前（赛前 {b.lead} 天）
                        {b.auto ? " · 已填行程，自动视为已订" : ""}
                      </em>
                    </div>
                    <button
                      type="button"
                      className={`btn sm${b.booked ? " ghost" : ""}`}
                      disabled={busy}
                      onClick={() =>
                        void act(() =>
                          setBooking(ev.slug, b.kind, !b.booked),
                        )
                      }
                    >
                      {b.booked ? "仍需提醒" : "标为已订"}
                    </button>
                  </div>
                ))}
                {trips.length ? (
                  <ul className="tplist">
                    {trips.map((x, i) => (
                      <li key={`${x.at}-${i}`}>
                        <span className="twhen">{x.at.slice(5).replace("T", " ")}</span>
                        <span className="tlabel">{x.label}</span>
                        <em>{x.days >= 0 ? `${x.days} 天后` : "已过"}</em>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="note">
                    还没填行程。航班、酒店、领物时间写在「完整赛事页 → 行程与预订」里，
                    这里会显示倒计时；填了同类行程，上面的提醒会自动消失。
                  </p>
                )}
              </section>
            );
          })()}

          {home?.gear.items.length ? (
            <section className="card">
              <header>
                <span className="eyebrow">强制装备</span>
                <span className="win">
                  {home.gear.done}/{home.gear.total}
                </span>
              </header>
              <div className="gearlist">
                {home.gear.items.map((g) => (
                  <button
                    type="button"
                    className="gearrow"
                    key={g.idx}
                    aria-pressed={g.done}
                    disabled={busy}
                    onClick={() =>
                      void act(() => setGear(ev.slug, g.idx, !g.done))
                    }
                  >
                    <span className="ck" aria-pressed={g.done} aria-hidden="true">
                      {g.done ? "✓" : ""}
                    </span>
                    <span className="gtx">{g.text}</span>
                  </button>
                ))}
              </div>
              <p className="note">
                清单是这场比赛的组委会要求，勾一下记在这台手机上；增删条目在完整赛事页。
              </p>
            </section>
          ) : null}

          {(() => {
            const items = home?.docs.items || [];
            const files = home?.docs.files || [];
            const n = items.length + files.length;
            const kinds = home?.docs.kinds || [];
            const accept = (home?.docs.accept || []).join(",");
            return (
              <details className="card fold" open={n === 0}>
                <summary>赛事资料（{n} 项）</summary>
                {n ? (
                  <ul className="chklist">
                    {items.map((d, i) => {
                      const key = `d-${d.idx ?? i}`;
                      return (
                        <li key={key}>
                          <div className="dochead">
                            <b>{d.title}</b>
                            <span>{d.kind_cn}</span>
                            {!d.locked && d.idx !== null ? (
                              <button
                                type="button"
                                className={`delbtn${armed === key ? " on" : ""}`}
                                onClick={() => {
                                  if (!arm(key)) return;
                                  void act(() => delDoc(ev.slug, d.idx as number));
                                }}
                              >
                                {armed === key ? "确认删" : "删"}
                              </button>
                            ) : null}
                          </div>
                          {d.body ? <em>{d.body}</em> : null}
                          {d.url ? (
                            <em>
                              <a href={d.url}>{d.url}</a>
                            </em>
                          ) : null}
                        </li>
                      );
                    })}
                    {files.map((f) => {
                      const key = `f-${f.name}`;
                      return (
                        <li key={key}>
                          <div className="dochead">
                            <b>
                              <a href={f.url}>{f.name}</a>
                            </b>
                            <span>{f.size_text}</span>
                            <button
                              type="button"
                              className={`delbtn${armed === key ? " on" : ""}`}
                              onClick={() => {
                                if (!arm(key)) return;
                                void act(() => delFile(ev.slug, f.name));
                              }}
                            >
                              {armed === key ? "确认删" : "删"}
                            </button>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                ) : (
                  <p className="note">
                    规程 PDF、参赛号截图、关门表都可以放这里；点名字直接在软件里看。
                  </p>
                )}

                <div className="pdsave" style={{ marginTop: 8 }}>
                  <button
                    type="button"
                    className="btn sm"
                    disabled={!!uploading}
                    onClick={() => fileRef.current?.click()}
                  >
                    {uploading ? "上传中…" : "传附件"}
                  </button>
                  <button
                    type="button"
                    className="btn sm ghost"
                    onClick={() => setDocOpen((v) => !v)}
                  >
                    {docOpen ? "收起" : "加一条资料"}
                  </button>
                </div>
                <input
                  ref={fileRef}
                  type="file"
                  hidden
                  accept={accept}
                  onChange={onPickFile}
                />

                {docOpen ? (
                  <div className="docform">
                    <label>
                      <span>分类</span>
                      <select
                        className="input"
                        value={docKind}
                        onChange={(e) => setDocKind(e.target.value)}
                      >
                        {kinds.map((k) => (
                          <option value={k.id} key={k.id}>
                            {k.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      <span>标题</span>
                      <input
                        className="input"
                        value={docTitle}
                        maxLength={80}
                        placeholder="例：关门与罚则"
                        onChange={(e) => setDocTitle(e.target.value)}
                      />
                    </label>
                    <label>
                      <span>正文（可留空）</span>
                      <textarea
                        className="input"
                        rows={3}
                        value={docBody}
                        maxLength={4000}
                        placeholder="规则条款、领物时间、号码布领取地点…"
                        onChange={(e) => setDocBody(e.target.value)}
                      />
                    </label>
                    <label>
                      <span>链接（可留空，只认 http/https）</span>
                      <input
                        className="input"
                        value={docUrl}
                        inputMode="url"
                        placeholder="https://"
                        onChange={(e) => setDocUrl(e.target.value)}
                      />
                    </label>
                    <div className="pdsave" style={{ marginTop: 6 }}>
                      <button
                        type="button"
                        className="btn sm primary"
                        disabled={busy || !docTitle.trim()}
                        onClick={() => void saveDoc()}
                      >
                        {busy ? "保存中…" : "保存"}
                      </button>
                      <button
                        type="button"
                        className="btn sm ghost"
                        onClick={() => setDocOpen(false)}
                      >
                        取消
                      </button>
                    </div>
                  </div>
                ) : null}
              </details>
            );
          })()}

          <section className="card">
            <header>
              <span className="eyebrow">更多</span>
              <span className="win">还在旧版页面</span>
            </header>
            <a
              className="mrow"
              href={`/event?slug=${encodeURIComponent(ev.slug)}&legacy=1`}
            >
              <b>完整赛事页</b>
              <span className="msub">
                检查点表编辑、补给假设、赛况记录、赛事设置
              </span>
              <i className="chev">›</i>
            </a>
            <a className="mrow" href="/event?new=1">
              <b>新建赛事</b>
              <span className="msub">填名字、日期、距离，再补检查点表</span>
              <i className="chev">›</i>
            </a>
          </section>
        </>
      ) : null}

      <p className="note" style={{ padding: "0 4px 8px" }}>
        余量与补给都是按你填的目标成绩和官方关门时间推的，不是官方数据。比赛当天
        以现场公告为准。
      </p>
    </main>
  );
}
