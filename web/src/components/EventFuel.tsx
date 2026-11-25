/** 补给卡（备赛页）：合计、逐段吃多少带多少，以及「改假设」。
 *
 * 参数改一份、下面整张表跟着重算——所以假设和明细必须在同一张卡里：
 * 分成两张的话，改完参数还得滚下去找表，看不出自己改出来的差别。
 *
 * 输入范围来自服务端 `event.FUEL_LIMITS`（`fuel.edit.limits`），页面不写死
 * 数字：不然迟早出现「输入框允许 150、后端只认 120」这种点不动的按钮。
 */
import { useEffect, useState } from "react";
import { saveFuel, type FuelCfg, type EventHome } from "../api/event";
import { km } from "../lib/fmt";

/** 七项假设的展示顺序与文案。单位放在输入框后面，不写进 label。 */
const FIELDS: { key: keyof FuelCfg; label: string; unit: string }[] = [
  { key: "carb_g_h", label: "碳水", unit: "g/h" },
  { key: "fluid_ml_h", label: "水", unit: "ml/h" },
  { key: "sodium_mg_h", label: "钠", unit: "mg/h" },
  { key: "carry_ratio", label: "自带比例", unit: "" },
  { key: "carry_ml", label: "携水量", unit: "ml" },
  { key: "stop_min", label: "普通站停留", unit: "min" },
  { key: "dropbag_stop_min", label: "换装站停留", unit: "min" },
];

export function EventFuel({
  slug,
  fuel,
  onSaved,
}: {
  slug: string;
  fuel: EventHome["fuel"];
  onSaved: () => Promise<void> | void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [draft, setDraft] = useState<Record<string, string>>({});

  // 每次重读（保存后 / 换赛事）都把草稿对齐到服务端的当前值，
  // 否则用户会看到自己上次改了一半、其实没存进去的数字
  useEffect(() => {
    const d: Record<string, string> = {};
    for (const f of FIELDS) d[f.key] = String(fuel.edit.cfg[f.key] ?? "");
    setDraft(d);
  }, [fuel.edit]);

  function start() {
    const d: Record<string, string> = {};
    for (const f of FIELDS) d[f.key] = String(fuel.edit.cfg[f.key] ?? "");
    setDraft(d);
    setErr("");
    setMsg("");
    setOpen(true);
  }

  async function save() {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const r = await saveFuel(slug, draft as unknown as Partial<FuelCfg>);
      if (!r.ok) {
        setErr(r.error || "没保存成功");
        return;
      }
      setOpen(false);
      setMsg(r.data?.msg || "已保存");
      await onSaved();
    } catch (e) {
      setErr((e as Error).message || "没保存成功");
    } finally {
      setBusy(false);
    }
  }

  const t = fuel.totals;

  return (
    <section className="card">
      <header>
        <span className="eyebrow">补给</span>
        <span className="win">按目标成绩算</span>
      </header>

      {err ? (
        <div className="err" style={{ marginTop: 0 }}>
          <b>没保存</b>
          <div className="errmsg">{err}</div>
        </div>
      ) : null}
      {msg ? <p className="note">{msg}</p> : null}

      <div className="kv4">
        <div>
          <b>
            {t.hours || 0}
            <small>h</small>
          </b>
          <span>预计用时</span>
        </div>
        <div>
          <b>
            {t.carb_g || 0}
            <small>g</small>
          </b>
          <span>碳水</span>
        </div>
        <div>
          <b>
            {t.fluid_l || 0}
            <small>L</small>
          </b>
          <span>水</span>
        </div>
        <div>
          <b>
            {t.gels || 0}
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
                自带 {f.carry_g}g（{f.gels} 支胶）· 站内 {f.carb_station_g}g · 钠{" "}
                {f.sodium_mg}mg · 停 {f.stop_min} 分钟
                {f.night ? " · 夜间段" : ""}
                {f.warn.length ? ` · ${f.warn.join("；")}` : ""}
              </em>
            </li>
          ))}
        </ul>
      </details>

      {open ? (
        <>
          <div className="fuelgrid">
            {FIELDS.map((f) => {
              const [lo, hi] = fuel.edit.limits[f.key];
              return (
                <label key={f.key}>
                  <span>
                    {f.label}
                    {f.unit ? <i>{f.unit}</i> : null}
                  </span>
                  <input
                    className="input num"
                    value={draft[f.key] ?? ""}
                    inputMode="decimal"
                    min={lo}
                    max={hi}
                    aria-label={`${f.label}${f.unit}`}
                    onChange={(e) =>
                      setDraft((d) => ({ ...d, [f.key]: e.target.value }))
                    }
                  />
                </label>
              );
            })}
          </div>
          <div className="pdsave">
            <button
              type="button"
              className="btn sm primary"
              disabled={busy}
              onClick={() => void save()}
            >
              {busy ? "保存中…" : "保存"}
            </button>
            <button
              type="button"
              className="btn sm ghost"
              disabled={busy}
              onClick={() => {
                setOpen(false);
                setErr("");
              }}
            >
              取消
            </button>
            <span className="note">只影响这张表，不改余量</span>
          </div>
        </>
      ) : (
        <>
          <p className="note">
            按 {fuel.cfg.carb_g_h} g 碳水/h、{fuel.cfg.fluid_ml_h} ml 水/h 算；
            默认每个 CP 有水和热食，到站补满。
          </p>
          <div className="pdsave">
            <button type="button" className="btn sm" onClick={start}>
              改补给假设
            </button>
            <span className="note">天气热就把水与钠调上去，长距离前先按实战试一次</span>
          </div>
        </>
      )}
    </section>
  );
}
