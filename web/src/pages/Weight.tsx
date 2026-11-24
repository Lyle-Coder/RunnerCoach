/** 体重（`/next/ai/weight`）：趋势 + 速率的解读。
 *
 * 和教练首页、对话一样按「快慢」切：
 * - **线条与数字**来自本地库（`aicoach.weight_series`，几十毫秒），进来就有；
 * - **解读**要问模型（几秒），只在自己那张卡里转圈，失败也只影响那张卡。
 *
 * 这条线以前是「整页骨架屏 → 等模型 → 一起出来」。而这一页最常被打开的理由是
 * 「我今天多少斤」，那不该等一段分析。
 *
 * 一个必须说清的点：秤不一定会每天同步。`stale_days > 0` 时标题写「已 N 天没称」，
 * 不把旧体重说成现在的（旧页的提示词里也专门盯这条）。
 */
import { useCallback, useEffect, useState } from "react";
import { BackLink } from "../components/BackLink";
import { AiError } from "../components/AiError";
import { Spark } from "../components/charts";
import { metaOf } from "../lib/router";
import { isNative } from "../lib/native";
import { DASH, n as num } from "../lib/fmt";
import {
  fetchWeightLocal,
  loadWeightReview,
  type WeightLocal,
  type WeightReview,
  type WeightTarget,
} from "../api/ai";

export function Weight() {
  const meta = metaOf("/ai/weight");
  const native = isNative();
  const [local, setLocal] = useState<WeightLocal | null>(null);
  const [localErr, setLocalErr] = useState("");
  const [review, setReview] = useState<WeightReview | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!native) return;
    void fetchWeightLocal(60)
      .then((d) => {
        setLocal(d);
        if (!d.ok) setLocalErr(d.error || "读不到体重记录");
      })
      .catch((e: Error) => setLocalErr(e.message || "读不到体重记录"));
  }, [native]);

  const ask = useCallback(async (force: boolean) => {
    setBusy(true);
    try {
      setReview(await loadWeightReview(60, force));
    } catch (e) {
      setReview({ ok: false, kind: "net", error: (e as Error)?.message || "请求失败" });
    } finally {
      setBusy(false);
    }
  }, []);

  // 有记录才值得问模型：一条都没有时，解读只能是「你还没称过」
  useEffect(() => {
    if (!local?.ok) return;
    void ask(false);
  }, [local?.ok, ask]);

  if (!native) {
    return (
      <main className="app">
        <header className="top">
          <BackLink meta={meta} />
          <div className="kicker">教练</div>
          <h1>体重</h1>
        </header>
        <section className="card empty">
          <b>新版体重页只在那台手机上</b>
          <p className="note">它读本机体重记录、用你填的模型密钥，网页版请用旧版。</p>
          <a className="btn" href="/app/ai">打开旧版教练</a>
        </section>
      </main>
    );
  }

  const last = local?.latest;
  const stale = local?.stale_days || 0;
  const delta = local?.delta_total ?? 0;
  const perWeek = local?.delta_per_week ?? 0;
  const fatPts = (local?.fat_points || []).filter((p) => p.fat);
  const fatLast = fatPts.length ? fatPts[fatPts.length - 1].fat : null;

  return (
    <main className="app">
      <header className="top">
        <BackLink meta={meta} />
        <div className="kicker">
          体重 · {local?.days ? `最近 ${local.days} 天` : "最近 60 天"}
        </div>
        <h1>
          {last?.weight != null ? `${num(last.weight, 1)} kg` : DASH}
        </h1>
        <div className="chips">
          {last?.weight != null ? (
            <span className="chip">
              {delta > 0 ? "+" : ""}
              {num(delta, 1)} kg
            </span>
          ) : null}
          {last?.weight != null ? (
            <span className="chip">
              {perWeek > 0 ? "+" : ""}
              {num(perWeek, 2)} kg/周
            </span>
          ) : null}
          {stale > 0 ? <span className="chip warn">已 {stale} 天没称</span> : null}
        </div>
      </header>

      {localErr ? (
        <section className="card empty">
          <b>{localErr}</b>
          <p className="note">
            同步一次体重来源（小米体重秤 / 佳明 / 手动导入），这里就会有曲线。
          </p>
        </section>
      ) : !local ? (
        <section className="card sk" style={{ height: 160 }} />
      ) : (
        <>
          <section className="card">
            <div className="wchart">
              <Spark
                values={(local.points || []).map((p) => p.weight ?? null)}
                width={300}
                height={78}
                color="var(--ok)"
              />
            </div>
            <div className="wfoot">
              <span className="dim">
                {local.first?.date || DASH} → {last?.date || DASH}
              </span>
              <span className="dim">
                {(local.points || []).length} 次称重
                {fatLast != null ? ` · 体脂 ${num(fatLast, 1)}%` : ""}
              </span>
            </div>
          </section>

          <TargetCard target={local.target} />
        </>
      )}

      <section className="card">
        <header>
          <span className="eyebrow">解读</span>
          {review?.ok ? (
            <span className="dim small">
              {(review.cached ? "缓存 · " : "") + (review.model || "")}
              {review.elapsed ? ` · ${review.elapsed}s` : ""}
            </span>
          ) : null}
        </header>

        {busy && !review ? (
          <div className="sk" style={{ height: 110 }} />
        ) : review && !review.ok ? (
          <AiError
            kind={review.kind || "request"}
            detail={review.error}
            onRetry={() => void ask(true)}
          />
        ) : review?.ok ? (
          <>
            <b className="head">{review.summary || "趋势如下"}</b>
            {review.rate_verdict ? (
              <p className="focus">{review.rate_verdict}</p>
            ) : null}
            {review.actions?.length ? (
              <ul className="list">
                {review.actions.map((t) => (
                  <li key={t}>
                    <span className="ic yes">✓</span>
                    <span>{t}</span>
                  </li>
                ))}
              </ul>
            ) : null}
            {review.cautions?.length ? (
              <ul className="list">
                {review.cautions.map((t) => (
                  <li key={t}>
                    <span className="ic no">!</span>
                    <span>{t}</span>
                  </li>
                ))}
              </ul>
            ) : null}
            {review.nutrition ? (
              <p className="watch" style={{ background: "var(--brand-soft)", color: "var(--brand-ink)" }}>
                {review.nutrition}
              </p>
            ) : null}
            <div className="pdsave" style={{ marginTop: 10 }}>
              <button
                type="button"
                className="btn ghost"
                disabled={busy}
                onClick={() => void ask(true)}
              >
                {busy ? "重新分析中…" : "重新分析"}
              </button>
            </div>
          </>
        ) : local?.ok ? (
          <div className="sk" style={{ height: 90 }} />
        ) : (
          <p className="note">先有体重记录，才有可解读的趋势。</p>
        )}
      </section>

      <p className="note" style={{ padding: "0 4px 8px" }}>
        体重只是参考：同一天不同时间能差 1–2 kg。看周平均，别被单日数字牵着走。
      </p>
    </main>
  );
}

/** 吃法目标：本地算好的（`nutrition.targets`），不用等模型。 */
function TargetCard({ target }: { target?: WeightTarget }) {
  if (!target?.target_kcal) return null;
  const cells: [string, number | null | undefined, string][] = [
    ["热量", target.target_kcal, "kcal"],
    ["蛋白", target.protein_g, "g"],
    ["碳水", target.carb_g, "g"],
    ["脂肪", target.fat_g, "g"],
  ];
  return (
    <section className="card">
      <header>
        <span className="eyebrow">吃法目标</span>
        {target.goal_label ? (
          <span className="dim small">{target.goal_label}</span>
        ) : null}
      </header>
      <div className="dgrid">
        {cells.map(([label, value, unit]) => (
          <div className="dcell" key={label}>
            <span className="dim">{label}</span>
            <b>
              {value != null ? num(value, 0) : DASH}
              <i>{unit}</i>
            </b>
          </div>
        ))}
      </div>
    </section>
  );
}
