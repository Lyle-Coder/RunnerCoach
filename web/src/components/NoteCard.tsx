import { useEffect, useRef, useState } from "react";
import { note as readNote } from "../store/repo";
import { saveNote } from "../sync/engine";
import { useSync } from "../sync/useSync";
import { todayISO } from "../lib/fmt";

/** 每日笔记：本地优先，写完立刻在页面上，联网自己推上去。
 *
 * 不做富文本、不做多条：一条就够用，而且「一天一条」让冲突处理简单到
 * 只有「我的 / 服务器的」两个选项。
 */
export function NoteCard({ date, initial }: { date: string; initial?: string }) {
  const s = useSync();
  const [text, setText] = useState(initial ?? "");
  const [orig, setOrig] = useState(initial ?? "");
  const [at, setAt] = useState("");
  const [pending, setPending] = useState(false);
  const [busy, setBusy] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // `initial` 有值时说明调用方已经读过一遍（Day 页把当天数据一起取了），
  // 不再重复读库；仍然保留订阅，改完/同步回来能刷新。
  const seeded = initial !== undefined;

  useEffect(() => {
    if (seeded) return;
    let alive = true;
    void readNote(date).then((n) => {
      if (!alive) return;
      setText(n?.text ?? "");
      setOrig(n?.text ?? "");
      setAt(n?.at ?? "");
      setPending(Boolean(n?.pending));
    });
    return () => {
      alive = false;
    };
  }, [date, s.dataRev, seeded]);

  const dirty = text.trim() !== orig.trim();

  async function save() {
    if (busy) return;
    setBusy(true);
    try {
      await saveNote(date, text.trim());
      setOrig(text.trim());
    } finally {
      setBusy(false);
    }
  }

  // 停手 1.2 秒自动保存：手机上「写完就走」是常态，没人会去找保存按钮。
  function onChange(v: string) {
    setText(v);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      if (v.trim() !== orig.trim()) void save();
    }, 1200);
  }

  return (
    <section className="card">
      <header>
        <span className="eyebrow">
          {date === todayISO() ? "今天的笔记" : "这天的笔记"}
        </span>
        <span className="win">
          {pending ? "待同步" : at ? `已保存 ${at.slice(11, 16)}` : "只有自己看得见"}
        </span>
      </header>
      <textarea
        className="notebox"
        value={text}
        rows={3}
        maxLength={2000}
        placeholder="今天感觉怎么样？腿有没有不舒服？"
        onChange={(e) => onChange(e.target.value)}
        onBlur={() => {
          if (timer.current) clearTimeout(timer.current);
          if (dirty) void save();
        }}
      />
      <div className="notefoot">
        <span className="dim">{text.length}/2000</span>
        {dirty ? (
          <button className="btn sm" onClick={() => void save()} disabled={busy}>
            {busy ? "保存中…" : "保存"}
          </button>
        ) : null}
      </div>
    </section>
  );
}
