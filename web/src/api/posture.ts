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

/** 图片压缩在 `lib/image.ts`：体态判读和检查点截图识别共用同一份。
 *  这里再导出一次，Posture 那边的 import 不用改。 */
export { compress } from "../lib/image";
