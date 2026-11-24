/** 改某一天的课（`/next/plan/{date}`）。
 *
 * 为什么单独一页
 * --------------
 * 「本周计划」只解决最常做的那件事（今天休不休息、写个备注），改课次内容仍然
 * 得回旧页面 `/plan/edit`——在 SPA 里点一下就被弹回旧壳，再按返回又是另一套
 * 导航。这一页补的就是这个断点。
 *
 * 页面树
 * ------
 * 树上的上一级是「本周计划」；但这页有两个入口（计划、某一天），所以返回按钮
 * 走 `useBack()`：**从哪进来就回哪去**，标签也是那一页的名字。深链接打开时
 * 才退回「本周计划」（交互树 §二/§三）。
 *
 * 校验为什么在服务端
 * ------------------
 * 「单次最多 100km、一天最多 5 节、km 不能是负数」这些规则住在
 * `garmin_cn/planedit.clean_day`。在 TS 里再写一份，过几个月必然和它说的不是
 * 一回事，而用户看到的是「网页说能存，存了又报错」。所以保存前把草稿发去
 * `/api/v1/plan/check`，错的文案原样显示。
 */
import { useEffect, useRef, useState } from "react";
import { BackLink } from "../components/BackLink";
import { BASE, back, metaOf, usePath } from "../lib/router";
import { useSync } from "../sync/useSync";
import { checkPlanDay, revertPlanDay, savePlanDay } from "../sync/engine";
import { planDay } from "../store/repo";
import type { PlanDayRec, PlanItemRec } from "../store/types";
import { dow, monthDay, n } from "../lib/fmt";

/** 课次类型。**键名必须与 `garmin_cn/planedit.KIND` 一致**（selftest 会逐个对）；
 *  不列 `rest`：休息日是这一页顶部的开关，不是一条课次。 */
const KINDS: { key: string; label: string }[] = [
  { key: "easy", label: "轻松跑" },
  { key: "tempo", label: "节奏跑" },
  { key: "interval", label: "间歇" },
  { key: "long", label: "长距离" },
  { key: "race", label: "比赛" },
  { key: "strength", label: "力量" },
];

/** 编辑中的一行。数字暂存成字符串：清空输入框时不能立刻变成 0。 */
interface Draft {
  name: string;
  kind: string;
  km: string;
  minutes: string;
  detail: string;
  sport: string;
  sport_key: string;
}

function toDraft(it: PlanItemRec): Draft {
  return {
    name: it.name || "",
    kind: it.kind || "easy",
    km: it.km === null || it.km === undefined ? "" : String(it.km),
    minutes:
      it.minutes === null || it.minutes === undefined ? "" : String(it.minutes),
    detail: it.detail || "",
    sport: it.sport || "跑步",
    sport_key: it.sport_key || "running",
  };
}

function num(s: string): number {
  const v = Number(s.trim().replace(",", "."));
  return Number.isFinite(v) ? v : 0;
}

export function PlanDay() {
  const path = usePath();
  const meta = metaOf(path);
  const date = (path.match(/(\d{4}-\d{2}-\d{2})/) || [])[1] || "";
  const s = useSync();

  const [base, setBase] = useState<PlanDayRec | null>(null);
  const [items, setItems] = useState<Draft[]>([]);
  const [rest, setRest] = useState(false);
  const [note, setNote] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState("");
  /** 用户动过输入没有。动过之后就别再拿同步回来的数据盖掉草稿——
   *  在改课的时候后台正好拉完一次同步，输入的半节课凭空消失，比不同步还糟。 */
  const dirty = useRef(false);
  /** 已经灌进表单的那一天。换了日期（前进/后退到另一天）必须重新灌。 */
  const loadedFor = useRef("");

  useEffect(() => {
    let alive = true;
    const fresh = loadedFor.current !== date;
    if (fresh) {
      dirty.current = false;
      setLoading(true);
    }
    void planDay(date).then((rec) => {
      if (!alive) return;
      if (!fresh && dirty.current) return;
      loadedFor.current = date;
      setBase(rec || null);
      setItems((rec?.items || []).map(toDraft));
      setRest(Boolean(rec?.rest));
      setNote(rec?.note || "");
      setLoading(false);
    });
    return () => {
      alive = false;
    };
  }, [date, s.dataRev]);

  const totalKm = items.reduce((a, it) => a + num(it.km), 0);

  function patch(i: number, key: keyof Draft, value: string) {
    dirty.current = true;
    setItems((rows) => rows.map((r, k) => (k === i ? { ...r, [key]: value } : r)));
  }

  async function onSave() {
    setErr("");
    setSaving(true);
    const day: PlanDayRec =
      base ||
      {
        date,
        dow: dow(date),
        rest: false,
        done: false,
        missed: false,
        trained: false,
        note: "",
        items: [],
        rev: 0,
      };
    try {
      // 不休息又没有课次 = 没有意义的一天。已经改过的话，正确动作是「撤销改动」
      // （退回数据源那份），而不是存一个空的天——clean_day 会把空 items 当成
      // 休息日，用户点「取消休息」反而更休了。
      if (!rest && items.length === 0) {
        if (day.edited) {
          await revertPlanDay(day);
          back(meta.parent?.href || `${BASE}/plan`);
          return;
        }
        setErr("这天还没有安排：加一节，或者标成休息日。");
        return;
      }
      const checked = await checkPlanDay(date, {
        items: items.map((it) => ({
          name: it.name.trim(),
          kind: it.kind,
          km: num(it.km),
          minutes: num(it.minutes),
          detail: it.detail.trim(),
          sport: it.sport,
          sport_key: it.sport_key,
        })),
        rest,
        note,
      });
      await savePlanDay(day, {
        items: checked.items,
        rest: checked.rest,
        note: checked.note,
      });
      // 存完真回退：回到进来那一页，且停在原来的位置（锚点由路由恢复）
      back(meta.parent?.href || `${BASE}/plan`);
    } catch (e) {
      setErr((e as Error)?.message || "保存失败");
    } finally {
      setSaving(false);
    }
  }

  if (loading) {
    return (
      <main className="app">
        <header className="top">
          <BackLink meta={meta} />
          <div className="kicker">计划</div>
          <h1 className="sk" style={{ width: "40%", height: 26 }} />
        </header>
        <section className="card sk" style={{ height: 220 }} />
      </main>
    );
  }

  return (
    <main className="app">
      <header className="top">
        <BackLink meta={meta} />
        <div className="kicker">
          {dow(date)} · {date.slice(0, 7)}
        </div>
        <h1>{monthDay(date)}</h1>
        <div className="chips">
          <span className="chip">
            {rest ? "休息日" : `${items.length} 节 · ${n(totalKm, 1)} km`}
          </span>
          {base?.edited ? <span className="chip">改过</span> : null}
          {base?.pending ? <span className="chip warn">待同步</span> : null}
          {base?.done ? <span className="chip">已完成</span> : null}
        </div>
      </header>

      <section className="card">
        <div className="restrow">
          <div>
            <b>休息日</b>
            <p className="note" style={{ margin: "2px 0 0" }}>
              {base?.edited
                ? "打开＝清空当天的课；关掉再保存＝退回原计划。"
                : "打开＝把这一天的课删掉。"}
            </p>
          </div>
          <button
            type="button"
            className={`switch${rest ? " on" : ""}`}
            role="switch"
            aria-checked={rest}
            aria-label="休息日"
            onClick={() => {
              dirty.current = true;
              setRest((v) => !v);
            }}
          />
        </div>
      </section>

      {!rest ? (
        <>
          {items.map((it, i) => (
            <section className="card pdedit" key={i}>
              <div className="pdrow">
                <input
                  className="input"
                  value={it.name}
                  maxLength={40}
                  placeholder="课次名称，比如 轻松跑 8km"
                  aria-label={`第 ${i + 1} 节名称`}
                  onChange={(e) => patch(i, "name", e.target.value)}
                />
                <button
                  type="button"
                  className="btn sm ghost"
                  aria-label={`删掉第 ${i + 1} 节`}
                  onClick={() => {
                    dirty.current = true;
                    setItems((rows) => rows.filter((_, k) => k !== i));
                  }}
                >
                  删除
                </button>
              </div>
              <div className="pdgrid">
                <label>
                  <span>类型</span>
                  <select
                    className="input"
                    value={it.kind}
                    onChange={(e) => patch(i, "kind", e.target.value)}
                  >
                    {KINDS.map((k) => (
                      <option key={k.key} value={k.key}>
                        {k.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  <span>里程 km</span>
                  <input
                    className="input"
                    inputMode="decimal"
                    value={it.km}
                    placeholder="0"
                    onChange={(e) => patch(i, "km", e.target.value)}
                  />
                </label>
                <label>
                  <span>时长 分</span>
                  <input
                    className="input"
                    inputMode="numeric"
                    value={it.minutes}
                    placeholder="0"
                    onChange={(e) => patch(i, "minutes", e.target.value)}
                  />
                </label>
              </div>
              <input
                className="input"
                value={it.detail}
                maxLength={200}
                placeholder="说明（可选），比如 4×800m，组间慢跑 200m"
                aria-label={`第 ${i + 1} 节说明`}
                onChange={(e) => patch(i, "detail", e.target.value)}
              />
            </section>
          ))}

          <button
            type="button"
            className="btn ghost addit"
            onClick={() => {
              dirty.current = true;
              setItems((rows) => [
                ...rows,
                {
                  name: "",
                  kind: "easy",
                  km: "",
                  minutes: "",
                  detail: "",
                  sport: "跑步",
                  sport_key: "running",
                },
              ])
            }}
          >
            ＋ 加一节
          </button>
        </>
      ) : null}

      <section className="card">
        <span className="eyebrow">备注</span>
        <textarea
          className="input"
          rows={3}
          maxLength={200}
          value={note}
          placeholder="给这天写一句，比如「腿有点紧，减量」"
          onChange={(e) => {
            dirty.current = true;
            setNote(e.target.value);
          }}
        />
      </section>

      {err ? (
        <section className="card perr" role="alert">
          <b>存不了</b>
          <p>{err}</p>
        </section>
      ) : null}

      <div className="pdsave">
        <button
          type="button"
          className="btn primary"
          disabled={saving}
          onClick={() => void onSave()}
        >
          {saving ? "保存中…" : "保存"}
        </button>
        {base?.edited ? (
          <button
            type="button"
            className="btn ghost"
            disabled={saving}
            onClick={() => {
              void revertPlanDay(base);
              back(meta.parent?.href || `${BASE}/plan`);
            }}
          >
            撤销改动
          </button>
        ) : null}
      </div>

      <p className="note" style={{ padding: "0 4px 8px" }}>
        保存前会先校验（规则在服务端，和 App 共用一份）。
        {s.mode === "native" ? "改动直接写在本机。" : "改动先存本机，联网后自动同步。"}
      </p>
    </main>
  );
}
