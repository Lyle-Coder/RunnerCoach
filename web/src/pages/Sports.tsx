/** 运动设置（`/next/sports`）：心率阈值、FTP、骑行模板、心率区间名称。
 *
 * 为什么搬这一页
 * --------------
 * 「我的」里那颗「运动设置」原来跳到旧页 `/sports`——一个**只有本机能打开**的
 * 页面（`_is_loopback` + 页面令牌），在 App 里跳过去还行，跳到之后返回又会回到
 * 旧版我的，等于从新界面掉出去一次。这一页把它收回来，页面树里就是
 * 「我的 → 运动设置」。
 *
 * 校验只有一份
 * ------------
 * 上下限、阈值必须小于最大心率、区间名称要五个，全在 `sports.save_settings`；
 * 这里一个数字都不写。错的那句原样显示（服务端给的就是人话）。
 *
 * 文案与选项由服务端下发（`settings_payload()` 里的 `note` / `workouts`）：
 * 旧表单页和这一页说的必须是同一套话。
 */
import { useEffect, useState } from "react";
import { BackLink } from "../components/BackLink";
import { metaOf } from "../lib/router";
import { fetchSports, saveSports, toForm, type SportsForm } from "../api/sports";

/** 表单字段的分组。顺序就是页面上的顺序，也是旧表单页的顺序。 */
const GROUPS = [
  {
    key: "run",
    title: "跑步",
    fields: [
      { name: "run_max_hr", label: "最大心率", unit: "次/分" },
      { name: "run_lthr", label: "阈值心率", unit: "次/分" },
    ],
    zones: "run_hr_zone_names",
  },
  {
    key: "bike",
    title: "骑行",
    fields: [
      { name: "bike_max_hr", label: "最大心率", unit: "次/分" },
      { name: "bike_lthr", label: "阈值心率", unit: "次/分" },
      { name: "bike_ftp_w", label: "功能阈值功率 FTP", unit: "瓦" },
    ],
    zones: "bike_hr_zone_names",
    workout: "bike_workout",
  },
] as const;

export function Sports() {
  const meta = metaOf("/sports");
  const [form, setForm] = useState<SportsForm | null>(null);
  const [note, setNote] = useState("");
  const [hint, setHint] = useState("");
  const [workouts, setWorkouts] = useState<{ key: string; label: string }[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    let alive = true;
    fetchSports()
      .then((d) => {
        if (!alive) return;
        setForm(toForm(d.values));
        setNote(String(d.values.note || ""));
        setHint(String(d.values.zone_hint || ""));
        setWorkouts(d.values.workouts || []);
        setErr("");
      })
      .catch((e: Error) => {
        if (alive) setErr(e.message || "读不到运动设置");
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  function set(name: string, value: string) {
    setSaved(false);
    setForm((f) => ({ ...(f || {}), [name]: value }));
  }

  async function onSave() {
    if (!form) return;
    setErr("");
    setSaving(true);
    try {
      const d = await saveSports(form);
      setForm(toForm(d.values));
      setWorkouts(d.values.workouts || workouts);
      setSaved(true);
    } catch (e) {
      setErr((e as Error)?.message || "保存失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <main className="app">
      <header className="top">
        <BackLink meta={meta} />
        <div className="kicker">设置</div>
        <h1>运动设置</h1>
        <div className="chips">
          <span className="chip">跑步与骑行分开设</span>
          {saved ? <span className="chip ok">已保存</span> : null}
        </div>
      </header>

      {loading ? (
        <section className="card sk" style={{ height: 260 }} />
      ) : !form ? (
        <section className="card empty">
          <b>读不到设置</b>
          <p className="note">{err || "配置无法读取。"}</p>
        </section>
      ) : (
        <>
          <section className="card">
            <span className="eyebrow">训练偏好</span>
            <div className="seg">
              {[
                { key: "run", label: "跑步" },
                { key: "bike", label: "骑行" },
              ].map((o) => (
                <button
                  key={o.key}
                  type="button"
                  className={form.preferred_sport === o.key ? "on" : ""}
                  onClick={() => set("preferred_sport", o.key)}
                >
                  {o.label}
                </button>
              ))}
            </div>
            <p className="note">主要运动决定首页与计划默认看哪一类。</p>
          </section>

          {GROUPS.map((g) => (
            <section className="card" key={g.key}>
              <span className="eyebrow">{g.title}</span>
              <div className="sgrid">
                {g.fields.map((f) => (
                  <label key={f.name}>
                    <span>
                      {f.label}
                      <i>{f.unit}</i>
                    </span>
                    <input
                      className="input"
                      inputMode="numeric"
                      value={form[f.name] ?? ""}
                      placeholder="未设置"
                      aria-label={`${g.title}${f.label}`}
                      onChange={(e) => set(f.name, e.target.value)}
                    />
                  </label>
                ))}
              </div>

              {"workout" in g && g.workout ? (
                <label className="sline">
                  <span>骑行课表模板</span>
                  <select
                    className="input"
                    value={form[g.workout] || "endurance"}
                    aria-label="骑行课表模板"
                    onChange={(e) => set(g.workout, e.target.value)}
                  >
                    {workouts.map((w) => (
                      <option key={w.key} value={w.key}>
                        {w.label}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}

              <label className="sline">
                <span>心率区间名称（Z1–Z5）</span>
                <input
                  className="input"
                  value={form[g.zones] ?? ""}
                  placeholder={hint}
                  aria-label={`${g.title}心率区间名称`}
                  onChange={(e) => set(g.zones, e.target.value)}
                />
              </label>
            </section>
          ))}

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
          </div>

          <p className="note" style={{ padding: "0 4px 8px" }}>
            {note}
          </p>
        </>
      )}
    </main>
  );
}
