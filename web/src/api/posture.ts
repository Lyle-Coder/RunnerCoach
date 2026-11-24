/** 体态评估（`/next/posture`）。
 *
 * 一次判读要等模型几秒，所以分成两条：
 * - `fetchPosture()`：动作表 + 已评 + 方案 + 趋势。只读本机，几十毫秒。
 * - `assessPosture()`：一张照片 + 一个动作 → 判读。慢，且会失败。
 *
 * 照片在 `compress()` 里先压到 1280px：手机上随手一张 4–8 MB，
 * 原图 base64 之后接近 10 MB，上游经常直接超时——这也是「老是没有结果
 * 返回」的一半原因。压完通常 200–400 KB。
 */
import { postJSON, getJSON } from "./client";

export interface PostureLevels {
  ok: string;
  mild: string;
  clear: string;
}

export interface PostureCheck {
  id: string;
  label: string;
  see: string;
  levels: PostureLevels;
}

export interface PostureMove {
  id: string;
  name: string;
  group: string;
  brief: string;
  how: string;
  shot: string;
  checks: PostureCheck[];
}

export interface PostureVerdict {
  state: string;
  evidence: string;
}

export interface PostureResult {
  move: string;
  name: string;
  checks: Record<string, PostureVerdict>;
  shot_quality: string;
  coverage: string;
  observed: string;
  note: string;
  via: string;
  brief: { text: string; level: string };
}

export interface PosturePlan {
  weak: { id: string; label: string; why: string; from: string[] }[];
  moves: { name: string; sets: number; reps: string; cue: string; why: string }[];
  weeks: { wk: number; note: string; sets: number; reps: string }[];
  unclear: number;
  resheet: string[];
  empty: boolean;
}

export interface PostureTrend {
  id: string;
  label: string;
  points: { at: string; score: number; check: string }[];
}

export interface PostureHome {
  ok: boolean;
  moves: PostureMove[];
  groups: { id: string; label: string }[];
  current: PostureResult[];
  plan: PosturePlan;
  trend: PostureTrend[];
  history: { at: string; move: string; name: string; brief: { text: string; level: string } }[];
  enabled: boolean;
  configured: boolean;
  model: string;
  today: string;
  note: string;
  error?: string;
}

export function fetchPosture(): Promise<PostureHome> {
  return getJSON<PostureHome>("/api/v1/posture");
}

export interface AssessReply {
  ok: boolean;
  data?: { result: PostureResult; brief: { text: string; level: string } };
  kind?: string;
  error?: string;
  hint?: string;
}

export async function assessPosture(payload: {
  move: string;
  image: string;
  mime: string;
}): Promise<AssessReply> {
  // 120s：模型看图本来就要几秒，留够；不加超时的话地铁里会一直转圈。
  const r = await postJSON<AssessReply>("/api/v1/posture/assess", payload, 120_000);
  return r;
}

export async function clearPosture(): Promise<void> {
  await postJSON("/api/v1/posture/clear", {}, 15_000);
}

/** 压到最长边 `max` 像素的 JPEG。返回 base64（不带 dataURL 前缀）。
 *
 * 为什么必须在客户端压：
 * - 体积：4 MB 的照片 base64 之后 5.4 MB，模型侧还要再解一遍，慢且容易超时；
 * - 精度：判读只用几何对齐关系，1280px 完全够，再大只是把 token 花在细节上。
 *
 * 解不开的图（罕见格式）抛错，让页面说「换一张 JPG/PNG」——
 * 比悄悄发原图、然后等 60 秒超时好。
 */
export async function compress(file: File, max = 1280): Promise<{
  image: string;
  mime: string;
}> {
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error("这张照片打不开，换一张 JPG / PNG"));
      el.src = url;
    });
    const scale = Math.min(1, max / Math.max(img.width, img.height));
    const w = Math.max(1, Math.round(img.width * scale));
    const h = Math.max(1, Math.round(img.height * scale));
    const cv = document.createElement("canvas");
    cv.width = w;
    cv.height = h;
    const ctx = cv.getContext("2d");
    if (!ctx) throw new Error("这台设备不支持图片处理");
    // 白底：PNG 透明区域转 JPEG 会变黑，判读时黑色块会被当成遮挡
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(img, 0, 0, w, h);
    const dataUrl = cv.toDataURL("image/jpeg", 0.82);
    const image = dataUrl.split(",")[1] || "";
    if (!image) throw new Error("照片压缩失败，换一张再试");
    return { image, mime: "image/jpeg" };
  } finally {
    URL.revokeObjectURL(url);
  }
}
