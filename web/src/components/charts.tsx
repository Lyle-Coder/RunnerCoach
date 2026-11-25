/** 三个最小图形：分数环、迷你折线、负荷面积图。
 *
 * 全部手写 SVG，不引图表库：三个图加起来一百多行，而一个图表库
 * （含其 tree-shaking 后的残留）通常是 40KB+，首屏不该为它多等一次解析。
 */

type Tone = "ok" | "warn" | "bad" | "none";

export function toneOf(score: number | null): Tone {
  if (score === null) return "none";
  if (score < 50) return "bad";
  if (score < 70) return "warn";
  return "ok";
}

const STROKE: Record<Tone, string> = {
  ok: "var(--ok)",
  warn: "var(--warn)",
  bad: "var(--bad)",
  none: "var(--ink-3)",
};

export function Ring({
  score,
  size = 96,
}: {
  score: number | null;
  size?: number;
}) {
  const tone = toneOf(score);
  const r = size / 2 - 6;
  const c = 2 * Math.PI * r;
  const pct = score === null ? 0 : Math.max(0, Math.min(100, score)) / 100;
  return (
    <div className="ring" style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke="rgba(255,255,255,.09)"
          strokeWidth="7"
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={STROKE[tone]}
          strokeWidth="7"
          strokeLinecap="round"
          strokeDasharray={`${c * pct} ${c}`}
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
      </svg>
      <div className="ring-txt">
        <b style={{ color: STROKE[tone] }}>{score === null ? "—" : score}</b>
        <span>恢复度</span>
      </div>
    </div>
  );
}

/** 迷你折线：只表达趋势，不画坐标轴。null 视为断点。 */
export function Spark({
  values,
  width = 72,
  height = 22,
  color = "var(--brand)",
}: {
  values: (number | null)[];
  width?: number;
  height?: number;
  color?: string;
}) {
  const pts = values
    .map((v, i) => ({ v, i }))
    .filter((p): p is { v: number; i: number } => p.v !== null);
  if (pts.length < 2) return <div className="spark" style={{ height }} />;
  const vals = pts.map((p) => p.v);
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const span = hi - lo || 1;
  const stepX = width / Math.max(values.length - 1, 1);
  const d = pts
    .map((p, k) => {
      const x = p.i * stepX;
      const y = height - 2 - ((p.v - lo) / span) * (height - 4);
      return `${k === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`;
    })
    .join(" ");
  return (
    <svg className="spark" width={width} height={height} aria-hidden="true">
      <path d={d} fill="none" stroke={color} strokeWidth="1.6" />
    </svg>
  );
}

/** 负荷图：长期（CTL）实线 + 短期（ATL）淡线，两条同一坐标。 */
export function LoadChart({
  ctl,
  atl,
  width = 300,
  height = 64,
}: {
  ctl: (number | null)[];
  atl: (number | null)[];
  width?: number;
  height?: number;
}) {
  const all = [...ctl, ...atl].filter((v): v is number => v !== null);
  if (all.length < 4) return null;
  const hi = Math.max(...all, 1);
  const n = Math.max(ctl.length, atl.length);
  const stepX = width / Math.max(n - 1, 1);
  const line = (arr: (number | null)[]) => {
    let started = false;
    return arr
      .map((v, i) => {
        if (v === null) {
          started = false;
          return "";
        }
        const x = i * stepX;
        const y = height - 3 - (v / hi) * (height - 8);
        const cmd = started ? "L" : "M";
        started = true;
        return `${cmd}${x.toFixed(1)} ${y.toFixed(1)}`;
      })
      .join(" ");
  };
  return (
    <svg
      className="loadchart"
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      <path d={line(atl)} fill="none" stroke="var(--cyan)" strokeOpacity=".45"
        strokeWidth="1.4" />
      <path d={line(ctl)} fill="none" stroke="var(--brand)" strokeWidth="2" />
    </svg>
  );
}
