/** 检查点表卡（备赛页）：看余量、改里程与关门、加/删点、粘贴规程文字。
 *
 * 为什么把「余量」和「编辑」放在同一张卡里：这是同一份数据。分成两张的话，
 * 改完一处会忘了另一处也对得上，而且手机上一屏放不下两份 CP 列表。
 *
 * 三种输入方式共用服务端的同一套校验（`event.set_cps` / `ingest.validate`）：
 * 改一格、加一个点、整段粘贴，进度盘的都是 course.json。页面只负责排版，
 * 「里程必须递增」「关门必须是 HH:MM」这些话原样来自服务端。
 */
import { useEffect, useRef, useState } from "react";
import {
  addCp,
  delCp,
  importCpsText,
  saveCps,
  type CourseMeta,
  type CpRow,
} from "../api/event";
import { km } from "../lib/fmt";

const LV: Record<string, string> = {
  ok: "lv-ok",
  warn: "lv-mild",
  bad: "lv-clear",
  none: "lv-unclear",
};

interface Draft {
  idx: number;
  name: string;
  finish: boolean;
  km: string;
  cutoff: string;
}

export function EventCourse({
  slug,
  rows,
  meta,
  note,
  onSaved,
}: {
  slug: string;
  rows: CpRow[];
  meta: CourseMeta;
  note?: string;
  onSaved: () => Promise<void> | void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Draft[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  // 加一个点：单独一个小表单，收起来时不占版面
  const [adding, setAdding] = useState(false);
  const [newName, setNewName] = useState("");
  const [newKm, setNewKm] = useState("");
  const [newCut, setNewCut] = useState("");
  // 删除两步确认（WebView 里 window.confirm 没反应）
  const [armed, setArmed] = useState<number | null>(null);
  const [paste, setPaste] = useState("");
  const [pasting, setPasting] = useState(false);
  const timer = useRef(0);

  // 换赛事或保存后重读时，把编辑态收掉：draft 留着会显示上一场的数字
  useEffect(() => {
    setEditing(false);
    setAdding(false);
    setArmed(null);
  }, [slug, meta.points, rows.length]);

  function startEdit() {
    setDraft(
      rows.map((r) => ({
        idx: r.idx,
        name: r.name,
        finish: r.finish,
        km: String(r.km),
        cutoff: r.cutoff_in || "",
      })),
    );
    setEditing(true);
    setErr("");
    setMsg("");
    setAdding(false);
  }

  function patch(idx: number, key: "km" | "cutoff", v: string) {
    setDraft((d) => d.map((x) => (x.idx === idx ? { ...x, [key]: v } : x)));
  }

  /** 提交一次写操作。成功时把服务端那句话带回来（「没有改动」也是一种结果，
   *  UI 不该一律说「已保存」——那会让人以为真写进去了）。 */
  async function run(
    fn: () => Promise<{ ok: boolean; error?: string; data?: { msg?: string } }>,
  ): Promise<{ ok: boolean; msg: string }> {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const r = await fn();
      if (!r.ok) {
        setErr(r.error || "没保存成功");
        return { ok: false, msg: "" };
      }
      return { ok: true, msg: r.data?.msg || "" };
    } catch (e) {
      setErr((e as Error).message || "没保存成功");
      return { ok: false, msg: "" };
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    const r = await run(() =>
      saveCps(
        slug,
        draft.map((d) => ({ idx: d.idx, km: d.km, cutoff: d.cutoff })),
      ),
    );
    if (!r.ok) return;
    setEditing(false);
    setMsg(r.msg || "已保存，余量与补给都重算了");
    await onSaved();
  }

  async function addOne() {
    const r = await run(() =>
      addCp(slug, { name: newName, km: newKm, cutoff: newCut }),
    );
    if (!r.ok) return;
    setAdding(false);
    setNewName("");
    setNewKm("");
    setNewCut("");
    setMsg(r.msg || "加了一个检查点");
    await onSaved();
  }

  function delRow(idx: number) {
    if (armed !== idx) {
      setArmed(idx);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setArmed(null), 4000);
      return;
    }
    setArmed(null);
    void (async () => {
      const r = await run(() => delCp(slug, idx));
      if (r.ok) {
        setMsg(r.msg || "删掉了");
        if (editing) setEditing(false);
        await onSaved();
      }
    })();
  }

  async function doPaste() {
    const text = paste.trim();
    if (!text) {
      setErr("先粘贴规程里的检查点表");
      return;
    }
    setPasting(true);
    const r = await run(() => importCpsText(slug, text));
    setPasting(false);
    if (!r.ok) return;
    setPaste("");
    setMsg(r.msg || "已按粘贴的表格重建检查点表");
    await onSaved();
  }

  const issues = meta.issues || [];
  const errs = issues.filter((i) => i.level === "error");
  const warns = issues.filter((i) => i.level === "warn");

  const pasteBox = (
    <details className="mini">
      <summary>粘贴规程里的检查点表</summary>
      <p className="note" style={{ marginTop: 6 }}>
        一行一个点，按赛道顺序：「CP1 仙山雅宿 10.9km 关门 08:05」。
        关门也可以写成出发后的小时数。整段粘贴最稳，认不出来的行会跳过。
      </p>
      <textarea
        className="input"
        rows={4}
        value={paste}
        placeholder={"CP1 仙山雅宿 10.9km 08:05\nCP2 冰川瀑布景区 22.3km 10:10"}
        onChange={(e) => setPaste(e.target.value)}
      />
      <div className="pdsave" style={{ marginTop: 6 }}>
        <button
          type="button"
          className="btn sm"
          disabled={busy || pasting || !paste.trim()}
          onClick={() => void doPaste()}
        >
          {pasting ? "导入中…" : "导入这段文字"}
        </button>
        <span className="note">整表替换：写盘前先跑校验，不过就一个字节都不改</span>
      </div>
    </details>
  );

  // 还没有检查点表（新赛事常见）：这张卡只负责「怎么把表弄进来」
  if (meta.points < 2) {
    return (
      <section className="card">
        <header>
          <span className="eyebrow">检查点表</span>
          <span className="win">还没有</span>
        </header>
        {err ? (
          <div className="err" style={{ marginTop: 0 }}>
            <b>没保存</b>
            <div className="errmsg">{err}</div>
          </div>
        ) : null}
        {msg ? <p className="note">{msg}</p> : null}
        <p className="note">
          有了每个 CP 的累计里程和关门时间，才能算「这一段还能提前多久」，
          补给也才分得清哪段要背水。
        </p>
        {pasteBox}
      </section>
    );
  }

  return (
    <section className="card">
      <header>
        <span className="eyebrow">检查点余量</span>
        <span className="win">
          {rows.length} 个点
          {meta.cutoffs < rows.length ? ` · ${meta.cutoffs} 个有关门` : ""}
        </span>
      </header>

      {err ? (
        <div className="err" style={{ marginTop: 0 }}>
          <b>没保存</b>
          <div className="errmsg">{err}</div>
        </div>
      ) : null}
      {msg ? <p className="note">{msg}</p> : null}
      {errs.length || warns.length ? (
        <ul className="cpiss">
          {errs.concat(warns).slice(0, 4).map((i, k) => (
            <li className={i.level} key={`${i.level}-${k}`}>
              {i.msg}
            </li>
          ))}
        </ul>
      ) : null}

      {editing ? (
        <>
          <div className="cpedit head">
            <span>检查点</span>
            <span>里程 km</span>
            <span>关门</span>
            <span />
          </div>
          {draft.map((d) => (
            <div className="cpedit" key={d.idx}>
              <span className="cpen">
                <b>{d.finish ? "终点" : `CP${d.idx}`}</b>
                <i>{d.name}</i>
              </span>
              <input
                className="input num"
                value={d.km}
                inputMode="decimal"
                aria-label={`CP${d.idx} 里程`}
                onChange={(e) => patch(d.idx, "km", e.target.value)}
              />
              <input
                className="input num"
                value={d.cutoff}
                inputMode="numeric"
                maxLength={5}
                placeholder="—"
                aria-label={`CP${d.idx} 关门`}
                onChange={(e) => patch(d.idx, "cutoff", e.target.value)}
              />
              <button
                type="button"
                className={`btn xs ghost${armed === d.idx ? " danger" : ""}`}
                disabled={busy || !meta.can_edit_structure || d.finish}
                onClick={() => delRow(d.idx)}
              >
                {armed === d.idx ? "确认" : "删"}
              </button>
            </div>
          ))}

          {adding ? (
            <div className="cpadd">
              <input
                className="input"
                value={newName}
                maxLength={24}
                placeholder="地点，如「水源」"
                onChange={(e) => setNewName(e.target.value)}
              />
              <input
                className="input num"
                value={newKm}
                inputMode="decimal"
                placeholder="km"
                aria-label="新检查点里程"
                onChange={(e) => setNewKm(e.target.value)}
              />
              <input
                className="input num"
                value={newCut}
                inputMode="numeric"
                maxLength={5}
                placeholder="关门"
                aria-label="新检查点关门"
                onChange={(e) => setNewCut(e.target.value)}
              />
              <button
                type="button"
                className="btn xs primary"
                disabled={busy || !newKm.trim()}
                onClick={() => void addOne()}
              >
                加
              </button>
            </div>
          ) : null}

          <div className="pdsave" style={{ marginTop: 8 }}>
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
                setEditing(false);
                setAdding(false);
                setErr("");
              }}
            >
              取消
            </button>
            {meta.can_edit_structure && !adding ? (
              <button
                type="button"
                className="btn sm ghost"
                onClick={() => setAdding(true)}
              >
                加一个点
              </button>
            ) : null}
          </div>
        </>
      ) : (
        <>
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
          {note ? <p className="note">{note}</p> : null}
          <div className="pdsave">
            <button
              type="button"
              className="btn sm"
              disabled={busy}
              onClick={startEdit}
            >
              改里程与关门
            </button>
            {!meta.can_edit_structure ? (
              <span className="note">
                比赛已经开始，增删检查点会让编号挪位、把记过的到达时间挂错点，
                所以现在只能改里程与关门。
              </span>
            ) : null}
          </div>
        </>
      )}

      <p className="note">
        数据来源：{meta.provenance.source || "手工填写"}
        {meta.provenance.at ? ` · ${meta.provenance.at}` : ""}
        {meta.provenance.by ? ` · ${meta.provenance.by}` : ""}
        {meta.provenance.pending
          ? ` · ${meta.provenance.pending} 项待核对`
          : " · 无待核对项"}
      </p>

      {pasteBox}
    </section>
  );
}
