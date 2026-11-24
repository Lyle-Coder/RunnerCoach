import type { ReactNode } from "react";

/** 动作示例图：一张示意图，告诉人「摆成什么样」而不是再写一段字。
 *
 * 为什么是 SVG 简笔而不是照片：
 * - 照片要请模特、要修图、要跟着包走，几十张下来包体积和版权都难办；
 * - 判读只看几何关系，示意图正好只画几何：关节位置、对齐线、该平行的地方。
 *
 * 每张图都画一条**虚线参考线**（垂直线 / 身体轴），因为判读就是对着这些线看的。
 * 颜色全用设计令牌，深浅色主题都不用另写一份。
 */

const TONE = "var(--brand-ink)";
const GUIDE = "var(--ink-3)";

function Frame({ children }: { children: ReactNode }) {
  return (
    <svg viewBox="0 0 132 96" className="part" role="img" aria-hidden="true">
      <g fill="none" stroke={TONE} strokeWidth="2.2" strokeLinecap="round">
        {children}
      </g>
    </svg>
  );
}

function Head({ cx, cy, r = 6 }: { cx: number; cy: number; r?: number }) {
  return <circle cx={cx} cy={cy} r={r} fill={TONE} stroke="none" />;
}

function Guide({ x1, y1, x2, y2 }: { x1: number; y1: number; x2: number; y2: number }) {
  return (
    <line
      x1={x1}
      y1={y1}
      x2={x2}
      y2={y2}
      stroke={GUIDE}
      strokeWidth="1.2"
      strokeDasharray="4 4"
    />
  );
}

/** 过头深蹲：正面看膝盖有没有越过脚尖 */
function Lower() {
  return (
    <Frame>
      <Guide x1={46} y1={14} x2={46} y2={86} />
      <Guide x1={86} y1={14} x2={86} y2={86} />
      <Head cx={66} cy={17} />
      {/* 手臂举过头顶：从肩出发，别从脖子交叉出去 */}
      <path d="M62 27 L46 7 M70 27 L86 7" />
      <path d="M66 24 L66 50" />
      {/* 大腿接近水平、小腿竖直：膝盖落在虚线（脚尖）上 */}
      <path d="M66 50 L50 57 L46 82 M66 50 L82 57 L86 82" />
      <path d="M40 82 L52 82 M80 82 L92 82" />
      <line x1={34} y1={86} x2={98} y2={86} stroke={GUIDE} strokeWidth="1.2" />
    </Frame>
  );
}

/** 单腿提踵：后视图，看跟腱直不直 */
function Ankle() {
  return (
    <Frame>
      <Guide x1={66} y1={12} x2={66} y2={88} />
      <Head cx={66} cy={18} r={5.4} />
      <path d="M66 36 L66 54" />
      <path d="M66 36 L48 48 M66 36 L84 48" />
      {/* 支撑腿：脚跟抬起，前掌着地 */}
      <path d="M66 54 L66 74 L72 78" />
      <path d="M72 78 L82 80" />
      <path d="M66 54 L78 66 L80 80" strokeOpacity=".35" />
      <line x1={36} y1={82} x2={98} y2={82} stroke={GUIDE} strokeWidth="1.2" />
    </Frame>
  );
}

/** 平板支撑：侧面，肩髋踝一条线 */
function Core() {
  return (
    <Frame>
      <Guide x1={30} y1={52} x2={104} y2={44} />
      <Head cx={104} cy={40} r={5.4} />
      <path d="M98 46 L84 50" />
      <path d="M84 50 L60 54 L40 60" />
      {/* 前臂撑地 */}
      <path d="M84 50 L76 66 L60 70" />
      <path d="M62 62 L50 66" strokeOpacity=".35" />
      <line x1={26} y1={70} x2={108} y2={70} stroke={GUIDE} strokeWidth="1.2" />
    </Frame>
  );
}

/** 靠墙滑臂：侧面，背贴墙往上滑 */
function Upper() {
  return (
    <Frame>
      <line x1={34} y1={8} x2={34} y2={88} stroke={GUIDE} strokeWidth="1.2" />
      <Guide x1={34} y1={52} x2={72} y2={52} />
      <Head cx={44} cy={20} r={5.4} />
      <path d="M44 26 L38 26 L38 60 L40 84" />
      {/* 手臂贴墙上滑 */}
      <path d="M38 34 L34 30" />
      <path d="M34 30 L48 12" strokeDasharray="5 4" />
      <path d="M44 60 L56 72 L58 84" />
    </Frame>
  );
}

/** 直腿上抬：仰卧，一条腿抬到最高，腰别离地 */
function Posterior() {
  return (
    <Frame>
      <line x1={22} y1={78} x2={110} y2={78} stroke={GUIDE} strokeWidth="1.2" />
      <Head cx={28} cy={70} r={5.4} />
      <path d="M34 74 L66 74" />
      {/* 抬起腿：直膝、脚背向上 */}
      <path d="M66 74 L64 34" />
      <path d="M64 34 L56 30" />
      <Guide x1={64} y1={34} x2={96} y2={26} />
      {/* 对侧腿贴地 */}
      <path d="M66 74 L100 74" />
    </Frame>
  );
}

const ART: Record<string, () => ReactNode> = {
  lower: Lower,
  ankle: Ankle,
  core: Core,
  upper: Upper,
  posterior: Posterior,
};

export function PostureArt({ group }: { group: string }) {
  const Draw = ART[group] || Lower;
  return (
    <div className="partwrap">
      <Draw />
      <span>示意：摆到这个位置，虚线是判读时的参考线</span>
    </div>
  );
}
