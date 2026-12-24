# -*- coding: utf-8 -*-
"""恢复度 v2 历史双跑：拿过去 N 天真实数据，把 v1 和 v2 并排算一遍。

为什么是双跑而不是直接换公式
----------------------------
恢复度决定「今天怎么练」，改公式等于改结论。先把历史和改后公式并排跑，列出
每一天的分数差、档位变化和**具体原因**（哪个分量权重变了、哪条护栏扣了几分），
人看过觉得合理才打开开关（`data/readiness_v2.json` 或 `RC_READINESS_V2=1`）。

用法
----
    python tools/readiness_dual.py --days 30
    python tools/readiness_dual.py --days 60 --db path/to/garmin.db \
        --out docs/恢复度v2双跑.md --html preview/readiness-v2/dual.html

口径
----
* v1：`metrics.derive` 当天输出的 `readiness`（与线上一致）。
* v2：`readiness2.readiness_v2`，历史用**近 90 天**（个人敏感度需要更长的样本，
  线上 derive 只带 30 天；基线和 v1 同口径取最近 28 天）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from garmin_cn import fetch as F  # noqa: E402
from garmin_cn import metrics as M  # noqa: E402
from garmin_cn import readiness2 as R2  # noqa: E402
from garmin_cn.store import Store  # noqa: E402


def _esc(s) -> str:
    return str(s or "").replace("|", "\\|").replace("\n", " ")


def run(days: int = 30, db=None) -> dict:
    """跑一次双跑，返回结构化结果（不写文件）。"""
    try:
        n = max(1, min(int(days), 180))
    except (TypeError, ValueError):
        n = 30
    path = F.default_db() if db is None else Path(db)
    st = Store(path)
    try:
        rows = st.conn.execute(
            "SELECT date FROM daily ORDER BY date DESC LIMIT ?", (n,)).fetchall()
        dates = sorted(str(r[0]) for r in rows)
        out_rows = []
        for d in dates:
            res = M.derive(st, d)
            v1 = res.get("readiness") or {}
            today_row = res.get("today") or {}
            td = str(res.get("data_date") or d)[:10]
            rows90 = [r for r in st.recent_days(90, end=d)
                      if str(r.get("date") or "")[:10] <= td]
            v2 = R2.readiness_v2(
                today_row, rows90,
                sleep_score=(res.get("sleep") or {}).get("score_est"),
                load=res.get("load"),
                sleep_debt_h=(res.get("sleep") or {}).get("debt_h"))
            cmp = R2.compare(v1, v2)
            out_rows.append({
                "date": d, "data_date": td,
                "v1": v1.get("score"), "v1_level": v1.get("level") or "",
                "v2": v2.get("score"), "v2_level": v2.get("level") or "",
                "delta": cmp.get("delta"),
                "level_changed": cmp.get("level_changed"),
                "causes": cmp.get("causes") or [],
                "reasons": (v2.get("reasons") or []),
                "adjust": v2.get("adjust"),
                "base": v2.get("base"),
                "weights_changed": bool(v2.get("weights_changed")),
                "fallback": bool(v2.get("fallback")),
            })
        latest = dates[-1] if dates else ""
        # 最新一天的个人权重与 90 天样本（给报告里的表用）
        weights, sens = dict(R2.DEFAULT_WEIGHTS), {}
        if latest:
            res_l = M.derive(st, latest)
            td_l = str(res_l.get("data_date") or latest)[:10]
            rows90_l = [r for r in st.recent_days(90, end=latest)
                        if str(r.get("date") or "")[:10] <= td_l]
            s = R2.sensitivity(rows90_l, td_l)
            weights, sens = s["weights"], s["stats"]
    finally:
        try:
            st.conn.close()
        except Exception:              # noqa: BLE001
            pass

    ok_rows = [r for r in out_rows if r["v1"] is not None and r["v2"] is not None]
    deltas = [int(r["delta"]) for r in ok_rows if r["delta"] is not None]
    changed = [r for r in ok_rows if r["delta"]]
    summary = {
        "days": len(out_rows),
        "compared": len(ok_rows),
        "same": sum(1 for r in ok_rows if not r["delta"]),
        "changed": len(changed),
        "level_changed": sum(1 for r in ok_rows if r["level_changed"]),
        "mean_abs": round(sum(abs(x) for x in deltas) / len(deltas), 2)
        if deltas else 0.0,
        "min_delta": min(deltas) if deltas else 0,
        "max_delta": max(deltas) if deltas else 0,
    }
    return {
        "generated": time_now(),
        "days": n,
        "range": [dates[0], dates[-1]] if dates else ["", ""],
        "latest": latest,
        "v2_enabled": bool(R2.is_enabled()),
        "summary": summary,
        "weights": weights,
        "sensitivity": sens,
        "rows": out_rows,
        "changed": sorted(changed, key=lambda r: -abs(int(r["delta"] or 0))),
    }


def time_now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def render_md(rep: dict) -> str:
    s = rep["summary"]
    rng = rep["range"]
    lines = [
        "# 恢复度 v2 历史双跑（自动生成，别手改）",
        "",
        f"由 `python tools/readiness_dual.py --days {rep['days']}` 生成于 {rep['generated']}。"
        f"对比区间 {rng[0]} ~ {rng[1]}（共 {s['days']} 天）。"
        f"v2 切换开关当前：**{'开' if rep['v2_enabled'] else '关'}**"
        "（`data/readiness_v2.json` 或 `RC_READINESS_V2=1` 打开）。",
        "",
        "## 1. 总览",
        "",
        "| 指标 | 值 |",
        "|---|---|",
        f"| 参与对比 | {s['compared']} 天 |",
        f"| 完全一致 | {s['same']} 天 |",
        f"| 分数有变化 | {s['changed']} 天 |",
        f"| 档位发生变化 | {s['level_changed']} 天 |",
        f"| 平均绝对差 | {s['mean_abs']} 分 |",
        f"| 最大下调 / 最大上调 | {s['min_delta']} / {s['max_delta']} |",
        "",
        "> v2 相对 v1 只改三件事：① 分量权重按个人敏感度上调（见 §2）；"
        "② 负荷护栏：ACWR ≥1.5 −5 / ≥1.35 −2，TSB ≤−35 −3 / ≤−25 −1"
        "（赛前 7 天减量周免）；③ 睡眠债按「比自己近 28 天中位数多多少」："
        "多 ≥1 / 2 / 4 小时扣 1 / 2 / 4（历史不足 10 天退回绝对阈值 3 / 5 / 8）。",
        "",
        "## 2. 个人权重（截至最新数据日，近 90 天样本）",
        "",
        "| 分量 | 默认权重 | 个人权重 | 相关系数 r | 样本对数 | 是否提升 |",
        "|---|---|---|---|---|---|",
    ]
    for k in ("sleep", "hrv", "rhr", "battery"):
        st_ = (rep["sensitivity"] or {}).get(k) or {}
        w0 = R2.DEFAULT_WEIGHTS.get(k, 0)
        w1 = (rep["weights"] or {}).get(k, w0)
        r = st_.get("r")
        lines.append(
            f"| {R2.COMP_NAME.get(k, k)} | {w0:.0%} | {w1:.0%} | "
            f"{('—' if r is None else f'{r:+.2f}')} | {st_.get('n', 0)} | "
            f"{'是' if st_.get('boosted') else '否'} |")
    lines += [
        "",
        "> r = corr(当日分量偏离, **次日** v1 恢复度)。只有 r ≤ −0.25 且样本 ≥14 对"
        "才提升该分量权重（最多 +48%），其余保持默认；数据不够就整体回退默认权重。",
        "",
        "## 3. 结论有变化的日期（逐条说明）",
        "",
    ]
    if not rep["changed"]:
        lines.append("区间内所有日期的分数与档位都与 v1 一致。")
    else:
        lines += ["| 日期 | v1 | v2 | 差 | 档位 | 原因 |",
                  "|---|---|---|---|---|---|"]
        for r in rep["changed"]:
            lv = (f"{r['v1_level']} → {r['v2_level']}" if r["level_changed"]
                  else r["v1_level"])
            why = "；".join([*(r["causes"] or []), *(r["reasons"][:2] or [])])
            lines.append(
                f"| {r['date']} | {r['v1']} | {r['v2']} | {r['delta']:+d} | "
                f"{_esc(lv)} | {_esc(why)} |")
    lines += ["", "## 4. 全部日期（最近在前）", "",
              "| 日期 | v1 | v2 | 差 | 档位变化 | 护栏 | 权重 |",
              "|---|---|---|---|---|---|---|"]
    for r in reversed(rep["rows"]):
        if r["v1"] is None or r["v2"] is None:
            lines.append(f"| {r['date']} | — | — | — | 数据不足 | — | — |")
            continue
        lv = "变" if r["level_changed"] else "—"
        d_txt = f"{r['delta']:+d}" if r["delta"] else "0"
        lines.append(
            f"| {r['date']} | {r['v1']} | {r['v2']} | {d_txt} | "
            f"{lv} | {r['adjust']} | {'个人' if r['weights_changed'] else '默认'} |")
    lines.append("")
    return "\n".join(lines)


def render_html(rep: dict) -> str:
    """独立预览页（深色，390 不要求；桌面看表用）。"""
    s = rep["summary"]
    rng = rep["range"]
    rows_html = []
    for r in rep["changed"]:
        lv = (f"{r['v1_level']} → {r['v2_level']}" if r["level_changed"]
              else r["v1_level"])
        why = "；".join([*(r["causes"] or []), *(r["reasons"][:2] or [])])
        rows_html.append(
            f'<tr><td class="mono">{r["date"]}</td><td class="mono">{r["v1"]}</td>'
            f'<td class="mono hl">{r["v2"]}</td>'
            f'<td class="mono {"dn" if (r["delta"] or 0) < 0 else "up"}">'
            f'{("+" if (r["delta"] or 0) > 0 else "")}{r["delta"]}</td>'
            f'<td>{lv}</td><td class="why">{why}</td></tr>')
    weights_rows = []
    for k in ("sleep", "hrv", "rhr", "battery"):
        st_ = (rep["sensitivity"] or {}).get(k) or {}
        w0 = R2.DEFAULT_WEIGHTS.get(k, 0)
        w1 = (rep["weights"] or {}).get(k, w0)
        r = st_.get("r")
        weights_rows.append(
            f'<tr><td>{R2.COMP_NAME.get(k, k)}</td><td class="mono">{w0:.0%}</td>'
            f'<td class="mono{" hl" if st_.get("boosted") else ""}">{w1:.0%}</td>'
            f'<td class="mono">{("—" if r is None else f"{r:+.2f}")}</td>'
            f'<td class="mono">{st_.get("n", 0)}</td>'
            f'<td>{("提升" if st_.get("boosted") else "默认")}</td></tr>')
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>恢复度 v2 历史双跑</title>
<style>
:root{{--bg:#0B111B;--surface:#111B29;--line:rgba(255,255,255,.09);--ink:#EDF3FA;
--ink2:#AFC0D6;--ink3:#8296AE;--brand:#2563EB;--brand-ink:#9CC6FF;--up:#E2564D;--dn:#2BB673}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;padding:28px}}
.wrap{{max-width:1040px;margin:0 auto}}h1{{font-size:22px;font-weight:600;margin:0 0 6px}}
.sub{{color:var(--ink3);font-size:12px;margin:0 0 18px}}
.stats{{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin:0 0 18px}}
.stat{{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:12px 14px}}
.stat .k{{font-size:12px;color:var(--ink3)}} .stat .v{{font-size:22px;font-weight:600;margin-top:2px;
font-variant-numeric:tabular-nums}}
.card{{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:14px;margin:0 0 16px}}
.card h2{{font-size:14px;font-weight:600;margin:0 0 10px}}
table{{width:100%;border-collapse:collapse;font-size:12.5px}}
th{{text-align:left;color:var(--ink3);font-weight:600;padding:6px 8px;
border-bottom:1px solid var(--line)}}
td{{padding:8px;border-bottom:1px solid var(--line);color:var(--ink2);vertical-align:top}}
td.mono{{font-variant-numeric:tabular-nums;white-space:nowrap}}
td.hl{{color:var(--ink);font-weight:600}} td.up{{color:var(--up)}} td.dn{{color:var(--dn)}}
td.why{{font-size:12px;color:var(--ink3);line-height:1.55}}
.note{{font-size:12px;color:var(--ink3);line-height:1.7;margin:8px 0 0}}
</style></head><body><div class="wrap">
<h1>恢复度 v2 历史双跑</h1>
<p class="sub">区间 {rng[0]} ~ {rng[1]} · 共 {s['days']} 天 · 生成于 {rep['generated']} · v2 开关：{'开' if rep['v2_enabled'] else '关'}（先看表再决定）</p>
<div class="stats">
<div class="stat"><div class="k">参与对比</div><div class="v">{s['compared']}</div></div>
<div class="stat"><div class="k">完全一致</div><div class="v">{s['same']}</div></div>
<div class="stat"><div class="k">分数有变化</div><div class="v">{s['changed']}</div></div>
<div class="stat"><div class="k">档位变化</div><div class="v">{s['level_changed']}</div></div>
<div class="stat"><div class="k">平均绝对差</div><div class="v">{s['mean_abs']}</div></div>
</div>
<div class="card"><h2>个人权重（近 90 天，截至 {rep['latest']}）</h2>
<table><tr><th>分量</th><th>默认</th><th>个人</th><th>相关系数 r</th><th>样本对数</th><th>结果</th></tr>
{''.join(weights_rows)}</table>
<p class="note">r = corr(当日分量偏离, 次日 v1 恢复度)。仅 r ≤ −0.25 且样本 ≥14 对才提升权重（最多 +48%），其余保持默认；样本不够整体回退默认权重。</p></div>
<div class="card"><h2>结论有变化的日期（逐条说明）</h2>
{f'<table><tr><th>日期</th><th>v1</th><th>v2</th><th>差</th><th>档位</th><th>原因</th></tr>{"".join(rows_html)}</table>' if rows_html else '<p class="note">区间内所有日期分数与档位都与 v1 一致。</p>'}
</div></div></body></html>"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--db", default="")
    ap.add_argument("--out", default=str(ROOT / "docs" / "恢复度v2双跑.md"))
    ap.add_argument("--html", default="")
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    rep = run(a.days, a.db or None)
    md = render_md(rep)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(md, encoding="utf-8")
    if a.html:
        Path(a.html).parent.mkdir(parents=True, exist_ok=True)
        Path(a.html).write_text(render_html(rep), encoding="utf-8")
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n",
                                encoding="utf-8")
    s = rep["summary"]
    print(f"√ 双跑完成：{s['compared']} 天，一致 {s['same']}，变化 {s['changed']}，"
          f"档位变 {s['level_changed']}，平均绝对差 {s['mean_abs']}")
    print(f"  报告 → {Path(a.out).relative_to(ROOT) if str(Path(a.out)).startswith(str(ROOT)) else a.out}")
    if a.html:
        print(f"  预览 → {a.html}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
