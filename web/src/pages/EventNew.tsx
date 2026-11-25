/** 新建赛事（`/next/event/new`）：一场比赛的四个必填 + 两个可空。
 *
 * 为什么单独一页而不是备赛页里的一段折叠：建完要立刻切到新赛事继续贴 CP 表，
 * 留在原页会让「现在是哪一场」变得含糊；单独一页提交后直接跳过去，路径清楚。
 * 也正好接住「备赛页还没有赛事」那个空状态的主按钮。
 *
 * 只问四件事：名字、日期、距离、起跑时间。累计爬升与「越野/路跑」影响目标
 * 初值和补给估算，给个默认值即可，建完在检查点表与补给卡里都能改。
 */
import { useState } from "react";
import { createEvent } from "../api/event";
import { BackLink } from "../components/BackLink";
import { BASE, metaOf, navigate } from "../lib/router";

const PRIS = [
  { id: "A", label: "A 主赛", hint: "全年就这一场" },
  { id: "B", label: "B 目标赛", hint: "要出成绩" },
  { id: "C", label: "训练赛", hint: "当拉练" },
];

export function EventNew() {
  const meta = metaOf("/event/new");
  const [name, setName] = useState("");
  const [date, setDate] = useState("");
  const [dist, setDist] = useState("");
  const [up, setUp] = useState("");
  const [start, setStart] = useState("06:00");
  const [kind, setKind] = useState("trail");
  const [pri, setPri] = useState("C");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const ready = Boolean(name.trim() && date && Number(dist) > 0);

  async function submit() {
    if (!ready) {
      setErr("名字、日期、距离都要填");
      return;
    }
    setBusy(true);
    setErr("");
    try {
      const r = await createEvent({
        name: name.trim(),
        date,
        distance_km: dist,
        ascent_m: up,
        start_time: start || "08:00",
        priority: pri,
        kind,
      });
      if (!r.ok || !r.data) {
        setErr(r.error || "没建成");
        return;
      }
      // replace：从新建页返回不该退回一张已经提交过的表单
      navigate(`${BASE}/event?slug=${encodeURIComponent(r.data.slug)}`, {
        replace: true,
      });
    } catch (e) {
      setErr((e as Error).message || "没建成");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="app">
      <BackLink meta={meta} />
      <h1>新建赛事</h1>

      {err ? (
        <div className="err" style={{ marginBottom: 12 }}>
          <b>没建成</b>
          <div className="errmsg">{err}</div>
        </div>
      ) : null}

      <section className="card">
        <label className="nfld">
          <span>赛事名（含组别，例：2027 熊猫 105K）</span>
          <input
            className="input"
            value={name}
            maxLength={40}
            placeholder="2027 熊猫 105K"
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label className="nfld">
          <span>比赛日期</span>
          <input
            className="input"
            type="date"
            value={date}
            onChange={(e) => setDate(e.target.value)}
          />
        </label>
        <div className="nrow">
          <label className="nfld">
            <span>距离 km</span>
            <input
              className="input num"
              value={dist}
              inputMode="decimal"
              placeholder="105"
              onChange={(e) => setDist(e.target.value)}
            />
          </label>
          <label className="nfld">
            <span>累计爬升 m（可留空）</span>
            <input
              className="input num"
              value={up}
              inputMode="numeric"
              placeholder="5500"
              onChange={(e) => setUp(e.target.value)}
            />
          </label>
        </div>
        <label className="nfld">
          <span>起跑时间</span>
          <input
            className="input"
            type="time"
            value={start}
            onChange={(e) => setStart(e.target.value)}
          />
        </label>

        <div className="nfld">
          <span>类型</span>
          <div className="tripkinds">
            {[
              { id: "trail", label: "越野" },
              { id: "road", label: "路跑" },
            ].map((k) => (
              <button
                type="button"
                key={k.id}
                className={kind === k.id ? "on" : ""}
                onClick={() => setKind(k.id)}
              >
                {k.label}
              </button>
            ))}
          </div>
        </div>
        <div className="nfld">
          <span>这场在今年的位置</span>
          <div className="tripkinds">
            {PRIS.map((p) => (
              <button
                type="button"
                key={p.id}
                className={pri === p.id ? "on" : ""}
                title={p.hint}
                onClick={() => setPri(p.id)}
              >
                {p.label}
              </button>
            ))}
          </div>
        </div>

        <div className="pdsave">
          <button
            type="button"
            className="btn sm primary"
            disabled={busy || !ready}
            onClick={() => void submit()}
          >
            {busy ? "创建中…" : "建好，去填关门表"}
          </button>
          <span className="note">
            目标成绩先按距离给个初值（越野约 9.6 min/km、路跑约 6
            min/km），建完在备赛页能改
          </span>
        </div>
      </section>
    </main>
  );
}
