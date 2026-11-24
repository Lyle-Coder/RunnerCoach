/** 导出文件（`/next/files`）：output 目录里的看板 / 活动图 / 回放视频。
 *
 * 为什么不跳出去看
 * ----------------
 * 产物是自包含的 HTML / PNG / MP4，旧页是「点一行 → 整页跳走」。在 SPA 里这么
 * 做等于把页面状态扔掉：回来时列表从头加载、滚动归零——正是这一轮在修的
 * 「进入和返回混乱」。所以这里用页内浮层看：图片直接 `<img>`、视频 `<video
 * controls>`、网页 `<iframe>`（同源，产物本来就是独立文档）。
 *
 * 删除
 * ----
 * 两条规则不在页面里：哪些能删、怎么挡 `..`，都在 `garmin_cn/outfiles.py`，
 * 和列表用的是同一套判断。页面只负责「选中 → 两次确认 → 发名字」。
 */
import { useEffect, useState } from "react";
import { BackLink } from "../components/BackLink";
import { metaOf } from "../lib/router";
import {
  deleteFiles,
  fetchFiles,
  fileURL,
  type OutFile,
} from "../api/files";

export function Files() {
  const meta = metaOf("/files");
  const [items, setItems] = useState<OutFile[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [manage, setManage] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<OutFile | null>(null);

  function load() {
    setLoading(true);
    fetchFiles()
      .then((d) => {
        setItems(d.items || []);
        setErr("");
      })
      .catch((e: Error) => setErr(e.message || "读不到产物清单"))
      .finally(() => setLoading(false));
  }

  useEffect(load, []);

  // 浮层打开时按 Esc 关掉。手机上没有 Esc，但连着键盘的平板/网页版有
  useEffect(() => {
    if (!open) return;
    const on = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(null);
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [open]);

  const total = items.reduce((a, f) => a + f.size, 0);

  function toggle(name: string) {
    setConfirming(false);
    setPicked((s) => {
      const next = new Set(s);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }

  async function doDelete() {
    if (!picked.size) return;
    if (!confirming) {
      setConfirming(true);
      return;
    }
    setBusy(true);
    try {
      const r = await deleteFiles([...picked]);
      setItems((rows) => rows.filter((f) => !r.removed.includes(f.name)));
      setPicked(new Set());
      setConfirming(false);
      // 全都删成功就退出管理态；有跳过的留在原地，让人看得见没删掉什么
      if (!r.skipped.length) setManage(false);
      else setErr(`有 ${r.skipped.length} 个没删掉（可能是文件名不合法）`);
    } catch (e) {
      setErr((e as Error)?.message || "删除失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="app">
      <header className="top">
        <BackLink meta={meta} />
        <div className="kicker">产物</div>
        <h1>导出文件</h1>
        <div className="chips">
          <span className="chip">
            {items.length} 个 · {mb(total)}
          </span>
          {items.length ? (
            <button
              type="button"
              className="chip asbtn"
              onClick={() => {
                setManage((v) => !v);
                setPicked(new Set());
                setConfirming(false);
              }}
            >
              {manage ? "完成" : "管理"}
            </button>
          ) : null}
        </div>
      </header>

      {loading ? (
        <section className="card sk" style={{ height: 240 }} />
      ) : err && !items.length ? (
        <section className="card empty">
          <b>这里没有文件</b>
          <p className="note">{err}</p>
        </section>
      ) : !items.length ? (
        <section className="card empty">
          <b>还没有导出文件</b>
          <p className="note">
            同步后可以看每日看板，也可以从「我的」导出活动图或回放视频。
          </p>
        </section>
      ) : (
        <section className="card">
          <ul className="flist">
            {items.map((f) => (
              <li key={f.name} data-pick={manage ? picked.has(f.name) : undefined}>
                {manage ? (
                  <button
                    type="button"
                    className="ck"
                    aria-label={`选择 ${f.title}`}
                    aria-pressed={picked.has(f.name)}
                    onClick={() => toggle(f.name)}
                  >
                    {picked.has(f.name) ? "✓" : ""}
                  </button>
                ) : null}
                <button
                  type="button"
                  className="frow"
                  onClick={() => (manage ? toggle(f.name) : setOpen(f))}
                >
                  <span className="fic" data-kind={f.kind}>
                    {f.kind === "视频" ? "▶" : f.kind === "图片" ? "▣" : "▤"}
                  </span>
                  <span className="ftx">
                    <b>{f.title}</b>
                    <i>
                      {f.group} · {f.at} · {f.size_text}
                    </i>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {err && items.length ? (
        <section className="card perr" role="alert">
          <b>有文件没处理完</b>
          <p>{err}</p>
        </section>
      ) : null}

      {manage ? (
        <div className="pickbar">
          <button
            type="button"
            className="btn sm ghost"
            onClick={() =>
              setPicked(
                picked.size === items.length
                  ? new Set()
                  : new Set(items.map((f) => f.name)),
              )
            }
          >
            {picked.size === items.length ? "全不选" : "全选"}
          </button>
          <span className="n">已选 {picked.size} 个</span>
          <button
            type="button"
            className={`btn sm${confirming ? " danger" : " ghost"}`}
            disabled={!picked.size || busy}
            onClick={() => void doDelete()}
          >
            {busy ? "删除中…" : confirming ? `确认删除 ${picked.size} 个` : "删除"}
          </button>
        </div>
      ) : null}

      <p className="note" style={{ padding: "0 4px 8px" }}>
        文件都在这台手机上，删了不会同步到别处；活动数据本身还在库里。
      </p>

      {open ? (
        <div className="overlay" role="dialog" aria-modal="true"
             aria-label={open.title} onClick={() => setOpen(null)}>
          <div className="ovbox" onClick={(e) => e.stopPropagation()}>
            <div className="ovhd">
              <b>{open.title}</b>
              <button type="button" className="ovx" aria-label="关闭"
                      onClick={() => setOpen(null)}>
                ✕
              </button>
            </div>
            {open.kind === "图片" ? (
              <img className="ovimg" src={fileURL(open.name)} alt={open.title} />
            ) : open.kind === "视频" ? (
              <video className="ovimg" src={fileURL(open.name)} controls
                     playsInline />
            ) : (
              <iframe className="ovframe" src={fileURL(open.name)}
                      title={open.title} />
            )}
            <div className="ovft">
              <span className="dim">
                {open.at} · {open.size_text}
              </span>
              {/* 网页产物在 App 里用同一个 WebView 看更舒服（能缩放、能分享） */}
              <a className="btn sm ghost" href={fileURL(open.name)}>
                单独打开
              </a>
            </div>
          </div>
        </div>
      ) : null}
    </main>
  );
}

function mb(n: number): string {
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(n / 1024))} KB`;
}
