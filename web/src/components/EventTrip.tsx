/** 行程与预订卡（备赛页）：三类预订提醒 + 逐条行程。
 *
 * 为什么要在一张卡里：提醒的锚点是比赛日，而「填了同类行程就等于已订」
 * 是这条规则的触发点——分成两张卡，用户填完看完就滚走了，不会回头看提醒
 * 是不是消失了，于是总觉得自己「可能漏了点什么」。
 *
 * 地址解析要联网（高德），所以定位单独一个动作：填行程时没认出来也能存，
 * 回头补一个更具体的地址再定位，不用删了重加。
 */
import { useEffect, useRef, useState } from "react";
import {
  addTrip,
  delTrip,
  geoTrip,
  setBooking,
  type BookingRow,
  type TripRow,
} from "../api/event";

/** 类型下拉：只给这四类，`other` 兜住「领物」「体检」这类写着玩的东西 */
const KINDS: { id: string; label: string; hint: string }[] = [
  { id: "flight", label: "航班", hint: "2027-03-25 15:00 起飞" },
  { id: "train", label: "高铁", hint: "2027-03-26 08:10 出发" },
  { id: "stay", label: "住宿", hint: "酒店名，可留空" },
  { id: "other", label: "其他", hint: "领物、体检、拍照…" },
];

/** "2027-03-25T15:00" → "03-25 15:00"（页面只留月日，年份在这一页没意义） */
function when(at: string): string {
  const s = at.replace("T", " ");
  return s.length >= 16 ? s.slice(5) : s;
}

export function EventTrip({
  slug,
  trips,
  bookings,
  onSaved,
}: {
  slug: string;
  trips: TripRow[];
  bookings: BookingRow[];
  onSaved: () => Promise<void> | void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [adding, setAdding] = useState(false);
  const [kind, setKind] = useState("flight");
  const [at, setAt] = useState("");
  const [label, setLabel] = useState("");
  const [place, setPlace] = useState("");
  // 补地址：哪一条正在改（下标），配合一个小输入框
  const [geoAt, setGeoAt] = useState<number | null>(null);
  const [geoText, setGeoText] = useState("");
  const [armed, setArmed] = useState<number | null>(null);
  const timer = useRef(0);
  const inflight = useRef(false);

  useEffect(() => {
    setArmed(null);
    setGeoAt(null);
  }, [slug]);

  async function run(fn: () => Promise<{ ok: boolean; error?: string; data?: { msg?: string } }>) {
    if (inflight.current) return { ok: false, msg: "" };
    inflight.current = true;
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
      inflight.current = false;
      setBusy(false);
    }
  }

  async function doAdd() {
    const r = await run(() => addTrip(slug, { kind, at, label, place }));
    if (!r.ok) return;
    setAdding(false);
    setLabel("");
    setPlace("");
    setAt("");
    setMsg(r.msg || "已加进行程");
    await onSaved();
  }

  async function doGeo(idx: number, text = "") {
    const r = await run(() => geoTrip(slug, idx, text));
    if (!r.ok) return;
    setGeoAt(null);
    setGeoText("");
    setMsg(r.msg || "已定位");
    await onSaved();
  }

  function doDel(idx: number) {
    if (armed !== idx) {
      setArmed(idx);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setArmed(null), 4000);
      return;
    }
    setArmed(null);
    void (async () => {
      const r = await run(() => delTrip(slug, idx));
      if (r.ok) {
        setMsg(r.msg || "已删除");
        await onSaved();
      }
    })();
  }

  const pending = bookings.filter((b) => !b.booked).length;

  return (
    <section className="card">
      <header>
        <span className="eyebrow">行程与预订</span>
        <span className="win">{pending ? `${pending} 项待订` : "都已处理"}</span>
      </header>

      {err ? (
        <div className="err" style={{ marginTop: 0 }}>
          <b>没保存</b>
          <div className="errmsg">{err}</div>
        </div>
      ) : null}
      {msg ? <p className="note">{msg}</p> : null}

      {bookings.map((b) => (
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
              void (async () => {
                const r = await run(() => setBooking(slug, b.kind, !b.booked));
                if (r.ok) await onSaved();
              })()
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
              <span className="twhen">{when(x.at)}</span>
              <span className="tlabel">{x.label}</span>
              <em>{x.days >= 0 ? `${x.days} 天后` : "已过"}</em>
              {x.manual && x.idx !== null ? (
                <span className="tacts">
                  <i className="tplace">
                    {x.place || "没填地点"}
                    {x.pinned ? " · 已定位" : ""}
                  </i>
                  <button
                    type="button"
                    className="btn xs ghost"
                    disabled={busy}
                    onClick={() => {
                      setGeoAt(geoAt === x.idx ? null : (x.idx as number));
                      setGeoText(x.place);
                    }}
                  >
                    {x.pinned ? "改位置" : "定位"}
                  </button>
                  <button
                    type="button"
                    className={`btn xs ghost${armed === x.idx ? " danger" : ""}`}
                    disabled={busy}
                    onClick={() => doDel(x.idx as number)}
                  >
                    {armed === x.idx ? "确认" : "删"}
                  </button>
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="note">
          还没填行程。把航班、酒店、领物时间加进来，这里会有倒计时；
          填了同类行程，上面的预订提醒会自动消失。
        </p>
      )}

      {geoAt !== null ? (
        <div className="tripgeo">
          <input
            className="input"
            value={geoText}
            placeholder="写具体一点，如「彭州市 白鹿镇 上书院」"
            onChange={(e) => setGeoText(e.target.value)}
          />
          <button
            type="button"
            className="btn xs primary"
            disabled={busy || !geoText.trim()}
            onClick={() => void doGeo(geoAt, geoText)}
          >
            {busy ? "定位中…" : "定位"}
          </button>
        </div>
      ) : null}

      {adding ? (
        <div className="tripform">
          <div className="tripkinds">
            {KINDS.map((k) => (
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
          <label>
            <span>时间</span>
            <input
              className="input"
              type="datetime-local"
              value={at}
              onChange={(e) => setAt(e.target.value)}
            />
          </label>
          <label>
            <span>这是什么</span>
            <input
              className="input"
              value={label}
              maxLength={80}
              placeholder={KINDS.find((k) => k.id === kind)?.hint || ""}
              onChange={(e) => setLabel(e.target.value)}
            />
          </label>
          <label>
            <span>地点（可留空，填了会在地图上标出来）</span>
            <input
              className="input"
              value={place}
              maxLength={120}
              placeholder="酒店名 / 机场 / 车站"
              onChange={(e) => setPlace(e.target.value)}
            />
          </label>
          <div className="pdsave">
            <button
              type="button"
              className="btn sm primary"
              disabled={busy || !label.trim() || !at}
              onClick={() => void doAdd()}
            >
              {busy ? "保存中…" : "加进行程"}
            </button>
            <button
              type="button"
              className="btn sm ghost"
              onClick={() => setAdding(false)}
            >
              取消
            </button>
            <span className="note">
              定位要靠高德，可能要等一两秒；没认出地址也照样存下来
            </span>
          </div>
        </div>
      ) : (
        <div className="pdsave">
          <button
            type="button"
            className="btn sm"
            onClick={() => setAdding(true)}
          >
            加一条行程
          </button>
          <span className="note">
            填了航班 / 高铁 / 住宿，对应那一类的提醒会自动关掉
          </span>
        </div>
      )}
    </section>
  );
}
