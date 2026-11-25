import type { ReactNode } from "react";

/** 动作示例图：一张示意图，告诉人「摆成什么样」而不是再写一段字。
 *
 * 为什么是 SVG 简笔而不是照片：
 * - 照片要请模特、要修图、要跟着包走，几十张下来包体积和版权都难办；
 * - 判读只看几何关系，示意图正好只画几何：关节位置、对齐线、该平行的地方。
 *
 * **一张图对一个动作**（不是一组一张）。13 个动作里有 7 个同属「下肢」，
 * 早先按 group 取图，结果过头深蹲、单腿蹲、弓步、跨栏步长得一模一样——
 * 用户一眼就看出来「示例都是同一张」。现在按 move id 取，左右腿那几条用
 * 镜像，不重复画。
 *
 * 每张图都画一条**虚线参考线**（垂直线 / 身体轴 / 地面），因为判读就是对着
 * 这些线看的。颜色全用设计令牌，深浅色主题都不用另写一份。
 */

const TONE = "var(--brand-ink)";
const GUIDE = "var(--ink-3)";

function Frame({ children, mirror }: { children: ReactNode; mirror?: boolean }) {
  return (
    <svg viewBox="0 0 132 96" className="part" role="img" aria-hidden="true">
      <g
        fill="none"
        stroke={TONE}
        strokeWidth="2.2"
        strokeLinecap="round"
        transform={mirror ? "translate(132,0) scale(-1,1)" : undefined}
      >
        {children}
      </g>
    </svg>
  );
}

function Head({ cx, cy, r = 6 }: { cx: number; cy: number; r?: number }) {
  return <circle cx={cx} cy={cy} r={r} fill={TONE} stroke="none" />;
}

function Guide({
  x1,
  y1,
  x2,
  y2,
}: {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}) {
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

/** 地面线：站姿的脚必须踩在上面 */
function Floor({ y = 84, x1 = 40, x2 = 92 }: { y?: number; x1?: number; x2?: number }) {
  return <line x1={x1} y1={y} x2={x2} y2={y} stroke={GUIDE} strokeWidth="1.2" />;
}

/* ------------------------------------------------------------------ */
/* 13 个动作，9 张图（左右腿用镜像）                                    */
/* ------------------------------------------------------------------ */

/** 过头深蹲 · 正面：膝盖对准脚尖，看有没有内扣 */
function OhsFront() {
  return (
    <>
      <Guide x1={48} y1={12} x2={48} y2={84} />
      <Guide x1={84} y1={12} x2={84} y2={84} />
      <Head cx={66} cy={17} />
      {/* 双手举过头顶：从肩出发，别从脖子交叉出去 */}
      <path d="M62 28 L46 8 M70 28 L86 8" />
      <path d="M66 25 L66 48" />
      {/* 大腿接近水平、膝盖落在脚尖虚线上 */}
      <path d="M66 48 L50 56 L48 82 M66 48 L82 56 L84 82" />
      <path d="M42 82 L54 82 M78 82 L90 82" />
      <Floor y={84} x1={36} x2={96} />
    </>
  );
}

/** 过头深蹲 · 侧面：躯干别趴下去，蹲到髋褶低于膝 */
function OhsSide() {
  return (
    <>
      {/* 躯干与小腿的平行关系就是这张图的判据 */}
      <Guide x1={58} y1={26} x2={70} y2={52} />
      <Guide x1={86} y1={46} x2={86} y2={84} />
      <Head cx={54} cy={20} r={5.6} />
      <path d="M58 27 L66 50" />
      {/* 手臂前上举，别垂在体侧 */}
      <path d="M60 30 L78 14" />
      <path d="M66 50 L82 60 L86 82" />
      <path d="M80 82 L94 82" />
      <path d="M66 50 L54 62 L50 82" strokeOpacity=".55" />
      <Floor y={84} x1={42} x2={100} />
    </>
  );
}

/** 单腿蹲（左腿支撑）：抬起的腿**伸直**朝前，骨盆不许掉 */
function Sls() {
  return (
    <>
      {/* 骨盆水平线 + 支撑腿的垂直线：判读就看这两条 */}
      <Guide x1={40} y1={48} x2={86} y2={48} />
      <Guide x1={54} y1={48} x2={54} y2={84} />
      <Head cx={60} cy={16} r={5.6} />
      {/* 双手前平举 */}
      <path d="M56 30 L38 30 M64 30 L82 30" />
      <path d="M60 23 L60 48" />
      {/* 支撑腿：屈膝下蹲，膝盖对着脚尖虚线 */}
      <path d="M58 48 L52 63 L54 82" />
      <path d="M48 82 L60 82" />
      {/* 抬起的腿：一条直线伸向前方，脚离地 */}
      <path d="M64 48 L76 53 L88 57" />
      <path d="M88 57 L90 51" />
      <Floor y={84} x1={44} x2={96} />
    </>
  );
}

/** 直线弓步：前后脚一条线，前腿小腿竖直，后膝接近地面 */
function Lunge() {
  return (
    <>
      <Guide x1={62} y1={24} x2={62} y2={52} />
      <Guide x1={84} y1={52} x2={84} y2={84} />
      <Head cx={62} cy={16} r={5.6} />
      <path d="M62 23 L62 50" />
      {/* 手叉腰 */}
      <path d="M62 29 L55 42 M62 29 L69 42" />
      {/* 前腿：膝盖在脚踝正上方 */}
      <path d="M62 50 L80 58 L82 82" />
      <path d="M76 82 L90 82" />
      {/* 后腿：膝盖下沉到接近地面，小腿贴地 */}
      <path d="M62 50 L46 66 L36 76" />
      <path d="M30 82 L42 82" />
      <Floor y={84} x1={28} x2={98} />
    </>
  );
}

/** 跨栏步（左腿支撑）：抬起的膝盖到髋高，骨盆保持水平 */
function Hurdle() {
  return (
    <>
      <Guide x1={40} y1={48} x2={84} y2={48} />
      <Guide x1={58} y1={48} x2={58} y2={84} />
      <Head cx={60} cy={14} r={5.6} />
      <path d="M60 21 L60 48" />
      <path d="M60 29 L48 36 M60 29 L72 36" />
      {/* 支撑腿站直 */}
      <path d="M60 48 L57 66 L58 82" />
      <path d="M52 82 L64 82" />
      {/* 抬起的腿：大腿抬到水平，小腿自然下垂 */}
      <path d="M62 48 L80 46 L80 62" />
      <path d="M76 62 L86 62" />
      <Floor y={84} x1={44} x2={94} />
    </>
  );
}

/** 单腿提踵（左腿）：后视，跟腱垂直，脚跟抬到最高、前掌着地 */
function Calf() {
  return (
    <>
      {/* 跟腱—小腿的垂直线，判读看它歪不歪 */}
      <Guide x1={58} y1={14} x2={58} y2={84} />
      <Head cx={58} cy={17} r={5.4} />
      <path d="M58 24 L58 50" />
      {/* 后视：两臂稍微外展 */}
      <path d="M58 30 L46 44 M58 30 L70 44" />
      {/* 支撑腿：到脚踝，脚跟抬离地面 */}
      <path d="M58 50 L56 70" />
      <path d="M56 70 L66 82" />
      <path d="M56 70 L50 75" />
      <path d="M50 75 L50 82" strokeDasharray="2 3" strokeOpacity=".6" />
      {/* 另一条腿屈膝抬起（单腿所以另一只脚不着地） */}
      <path d="M58 50 L68 60 L66 72" strokeOpacity=".5" />
      <path d="M62 74 L72 76" strokeOpacity=".5" />
      <Floor y={84} x1={40} x2={90} />
    </>
  );
}

/** 平板支撑：肩—髋—踝一条线，肘在肩下 */
function Plank() {
  return (
    <>
      <Guide x1={36} y1={50} x2={100} y2={44} />
      <Head cx={104} cy={40} r={5.4} />
      <path d="M98 46 L86 49" />
      <path d="M86 49 L62 52 L40 58" />
      {/* 前臂撑地 */}
      <path d="M86 49 L80 66 L66 70" />
      <path d="M92 52 L86 62" strokeOpacity=".4" />
      <Floor y={71} x1={28} x2={108} />
    </>
  );
}

/** 靠墙滑臂：背贴墙，手臂贴墙上滑，腰不许离开墙 */
function WallAngel() {
  return (
    <>
      <line x1={32} y1={6} x2={32} y2={88} stroke={GUIDE} strokeWidth="1.2" />
      <Guide x1={32} y1={54} x2={66} y2={54} />
      <Head cx={50} cy={20} r={5.4} />
      {/* 后脑、上背、臀贴墙：一条贴着墙的竖线 */}
      <path d="M48 26 L38 30 L38 60" />
      {/* 双腿：前脚掌朝前，膝盖微屈 */}
      <path d="M38 60 L46 72 L46 84" />
      <path d="M38 60 L54 70 L54 84" strokeOpacity=".6" />
      {/* 手臂贴墙上滑：实线是最高位，虚线是起始位 */}
      <path d="M38 33 L33 26 L41 10" />
      <path d="M38 33 L33 46" strokeDasharray="5 4" strokeOpacity=".55" />
      <Floor y={84} x1={28} x2={70} />
    </>
  );
}

/** 直腿上抬（左腿）：仰卧，直膝抬到最高，对侧腿不离地 */
function Aslr() {
  return (
    <>
      <Floor y={80} x1={20} x2={112} />
      <Head cx={28} cy={72} r={5.4} />
      <path d="M34 76 L66 76" />
      {/* 抬起的腿：直膝，脚背朝上 */}
      <path d="M66 76 L62 38" />
      <path d="M62 38 L56 33" />
      <Guide x1={62} y1={38} x2={94} y2={70} />
      {/* 对侧腿贴地 */}
      <path d="M66 76 L100 76" />
    </>
  );
}

const ART: Record<string, { draw: () => ReactNode; mirror?: boolean }> = {
  ohs_front: { draw: OhsFront },
  ohs_side: { draw: OhsSide },
  sls_left: { draw: Sls },
  sls_right: { draw: Sls, mirror: true },
  inline_lunge: { draw: Lunge },
  hurdle_left: { draw: Hurdle },
  hurdle_right: { draw: Hurdle, mirror: true },
  calf_left: { draw: Calf },
  calf_right: { draw: Calf, mirror: true },
  plank: { draw: Plank },
  wall_angel: { draw: WallAngel },
  aslr_left: { draw: Aslr },
  aslr_right: { draw: Aslr, mirror: true },
};

/** 兜底：只有拿不到 move id 的老数据才按分组取 */
const BY_GROUP: Record<string, string> = {
  lower: "ohs_front",
  ankle: "calf_left",
  core: "plank",
  upper: "wall_angel",
  posterior: "aslr_left",
};

export function PostureArt({ move, group }: { move?: string; group?: string }) {
  const key = (move && ART[move] ? move : BY_GROUP[group || ""]) || "ohs_front";
  const art = ART[key] || ART.ohs_front;
  const Draw = art.draw;
  return (
    <div className="partwrap">
      <Frame mirror={art.mirror}>
        <Draw />
      </Frame>
      <span>示意：摆到这个位置，虚线是判读时的参考线</span>
    </div>
  );
}
