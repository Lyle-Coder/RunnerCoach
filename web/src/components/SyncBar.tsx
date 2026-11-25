import { useEffect, useState } from "react";
import {
  conflicts as listConflicts,
  dropOp,
  failedOps,
  resolveConflict,
  syncNow,
} from "../sync/engine";
import { useSync } from "../sync/useSync";
import type { OutboxOp } from "../store/types";
import { DASH } from "../lib/fmt";

/** 同步状态条：一行字说清「现在能不能存、有没有没发出去的」。
 *
 * 设计上只暴露三个问题：离线、待同步、冲突。别的细节（游标、rev、重试次数）
 * 用户不需要知道，但开发者排查时能在诊断里看到。
 */
export function SyncBar() {
  const s = useSync();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<OutboxOp[]>([]);

  useEffect(() => {
    if (!open && !s.conflicts) return;
    void listConflicts().then(setItems);
  }, [open, s.conflicts, s.dataRev]);

  const tone = !s.online ? "off" : s.conflicts ? "warn" : s.pending ? "busy" : "ok";
  const at = s.lastAt ? new Date(s.lastAt).toTimeString().slice(0, 5) : "";
  const local = s.mode === "native";
  const label = !s.online
    ? local
      ? "离线 · 读的是本机数据"
      : "离线 · 改动先存在本机"
    : s.syncing
      ? local
        ? "读取中…"
        : "同步中…"
      : s.pending
        ? local
          ? `${s.pending} 条待保存`
          : `${s.pending} 条待同步`
        : s.lastAt
          ? local
            ? `本机数据 · ${at}`
            : `已同步 ${at}`
          : local
            ? "本机数据"
            : "还没有同步过";

  return (
    <div className="syncbar" data-tone={tone}>
      <div className="syncrow">
        <i className="sdot" />
        <span className="stxt">{label}</span>
        {s.error ? <span className="serr">{s.error}</span> : null}
        {s.pending > 0 || s.error ? (
          <button className="slink" onClick={() => void syncNow()}>
            {local ? "重试" : "立即同步"}
          </button>
        ) : null}
        {s.conflicts > 0 ? (
          <button className="slink warn" onClick={() => setOpen((v) => !v)}>
            {s.conflicts} 个冲突 {open ? "▾" : "▸"}
          </button>
        ) : null}
      </div>
      {open && items.length ? (
        <ul className="conflist">
          {items.map((o) => (
            <li key={o.id}>
              <div className="chd">
                <b>{o.kind === "note" ? "笔记" : "计划"} · {o.key}</b>
                <span className="dim">两边都改过</span>
              </div>
              <div className="cmp">
                <div>
                  <span className="dim">我的</span>
                  <p>{describeOp(o)}</p>
                </div>
                <div>
                  <span className="dim">服务器上的</span>
                  <p>{describeServer(o)}</p>
                </div>
              </div>
              <div className="cbtns">
                <button className="btn sm" onClick={() => void resolveConflict(o.id, "local")}>
                  用我的
                </button>
                <button className="btn sm ghost" onClick={() => void resolveConflict(o.id, "server")}>
                  用服务器的
                </button>
              </div>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function describeOp(o: OutboxOp): string {
  const p = o.payload || {};
  if (p.deleted) return "（删除）";
  if (o.kind === "note") return String(p.text || DASH);
  const bits = [p.rest ? "改成休息" : `${(p.items as unknown[] | undefined)?.length || 0} 节课`];
  if (p.note) bits.push(`备注：${String(p.note)}`);
  return bits.join(" · ");
}

function describeServer(o: OutboxOp): string {
  const s = (o.server || {}) as Record<string, unknown>;
  if (s.deleted) return "（已删除）";
  if (o.kind === "note") return String(s.text || DASH);
  const bits = [s.rest ? "休息日" : `${(s.items as unknown[] | undefined)?.length || 0} 节课`];
  if (s.note) bits.push(`备注：${String(s.note)}`);
  return bits.join(" · ");
}

/** 校验失败的操作（服务端明确说不行），只给「丢弃」一个出口。 */
export function FailedOps() {
  const s = useSync();
  const [items, setItems] = useState<OutboxOp[]>([]);
  useEffect(() => {
    void failedOps().then(setItems);
  }, [s.dataRev, s.pending]);
  if (!items.length) return null;
  return (
    <div className="card">
      <header>
        <span className="eyebrow">没能保存的改动</span>
      </header>
      <ul className="flags">
        {items.map((o) => (
          <li key={o.id} data-level="bad">
            <i />
            <span>
              {o.kind === "note" ? "笔记" : "计划"} {o.key}：{o.error || "被服务器拒绝"}
            </span>
            <button className="slink" onClick={() => void dropOp(o.id)}>
              丢弃
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
