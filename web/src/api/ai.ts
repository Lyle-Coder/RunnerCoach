/** 教练页（`/next/ai`）的数据。
 *
 * 两条路刻意分开：
 * - **本地即时**：`GET /api/v1/ai`（开关 / 快捷食物 / 今日饮食）——毫秒级。
 * - **会等几秒**：建议与训练解读，各走一条，互不阻塞。
 *
 * 建议/解读是「两层返回」：外层 ok 是请求跑通了，内层 `data` 是模型结果（可能
 * 仍是失败，带 kind）。`api/client` 见到 ok:false 会抛，kind 就丢了，页面也就
 * 没法区分「没配密钥」和「网络到不了」。
 */
import { getJSON, postJSON } from "./client";

export interface QuickFood {
  name: string;
  kcal: number;
  protein_g: number;
}

export interface MealRow {
  time?: string;
  name?: string;
  kcal?: number;
  protein_g?: number;
}

export interface MealTotal {
  ok: boolean;
  date?: string;
  has?: boolean;
  kcal?: number;
  protein_g?: number;
  carb_g?: number;
  fat_g?: number;
  items?: MealRow[];
  error?: string;
}

export interface AiHome {
  ok: boolean;
  enabled: boolean;
  configured: boolean;
  model: string;
  host: string;
  simple: boolean;
  today: string;
  meal: MealTotal;
  quick: QuickFood[];
}

/** 今日建议（`aicoach.daily_advice` 的原样）。 */
export interface Advice {
  ok: boolean;
  kind?: string;
  off?: boolean;
  headline?: string;
  focus?: string;
  dos?: string[];
  donts?: string[];
  watch?: string;
  why?: string;
  cached?: boolean;
  model?: string;
  elapsed?: number;
  error?: string;
  detail?: string;
}

/** 一次训练解读。 */
export interface ActReview {
  ok: boolean;
  kind?: string;
  title?: string;
  summary?: string;
  good?: string[];
  improve?: string[];
  next?: string;
  error?: string;
}

export function fetchAiHome(): Promise<AiHome> {
  return getJSON<AiHome>("/api/v1/ai");
}

/** 手记一条：本地落盘，不调模型。 */
export async function addMeal(body: {
  name: string;
  kcal: number;
  protein_g?: number;
}): Promise<MealTotal> {
  const r = await postJSON<{ ok: boolean; meal: MealTotal }>(
    "/api/v1/ai/meal",
    body,
    15_000,
  );
  return r.meal;
}

export async function loadAdvice(force = false): Promise<Advice> {
  const r = await postJSON<{ ok: boolean; data: Advice }>(
    "/api/v1/ai/advice",
    { force },
    120_000, // 模型慢的时候能到几十秒；超时由服务端先返回错误
  );
  return r.data;
}

export async function analyzeActivity(id = ""): Promise<ActReview> {
  const r = await postJSON<{ ok: boolean; data: ActReview }>(
    "/api/v1/ai/activity",
    { id },
    120_000,
  );
  return r.data;
}

/* ---------------- 对话（历史在服务端） ---------------- */
export interface ChatMsg {
  role: string;
  content: string;
  ts?: string;
}

export interface ChatHistory {
  ok: boolean;
  messages: ChatMsg[];
  digest?: { text?: string; upto?: number; at?: string } | null;
  total?: number;
  offset?: number;
  has_more?: boolean;
  hints?: string[];
  error?: string;
}

export function fetchChat(offset = 0, limit = 80): Promise<ChatHistory> {
  return getJSON<ChatHistory>(
    `/api/v1/ai/chat?offset=${Math.max(0, offset)}&limit=${limit}`,
  );
}

export interface ChatReply {
  ok?: boolean;
  reply?: string;
  archived?: boolean;
  kind?: string;
  error?: string;
}

export async function sendChat(text: string): Promise<ChatReply> {
  const r = await postJSON<{ ok: boolean; data: ChatReply }>(
    "/api/v1/ai/chat",
    { text },
    120_000,
  );
  return r.data;
}

export async function clearChat(): Promise<void> {
  await postJSON("/api/v1/ai/chat_clear", {}, 15_000);
}

/* ---------------- 体重 ---------------- */
export interface WeightPoint {
  date: string;
  weight?: number;
  fat?: number;
}

export interface WeightTarget {
  target_kcal?: number | null;
  protein_g?: number | null;
  carb_g?: number | null;
  fat_g?: number | null;
  goal_label?: string | null;
}

/** 体重页的即时部分（本地库里算，不调模型）。 */
export interface WeightLocal {
  ok: boolean;
  date?: string;
  days?: number;
  points?: WeightPoint[];
  fat_points?: WeightPoint[];
  delta_total?: number;
  delta_per_week?: number;
  latest?: WeightPoint;
  first?: WeightPoint;
  stale_days?: number;
  target?: WeightTarget;
  kind?: string;
  error?: string;
}

/** 体重复盘（模型）。 */
export interface WeightReview {
  ok: boolean;
  kind?: string;
  cached?: boolean;
  model?: string;
  elapsed?: number;
  days?: number;
  summary?: string;
  trend?: string;
  rate_verdict?: string;
  actions?: string[];
  cautions?: string[];
  nutrition?: string;
  target?: WeightTarget;
  error?: string;
}

export function fetchWeightLocal(days = 60): Promise<WeightLocal> {
  return getJSON<WeightLocal>(`/api/v1/ai/weight?days=${days}`);
}

export async function loadWeightReview(days = 60, force = false): Promise<WeightReview> {
  const r = await postJSON<{ ok: boolean; data: WeightReview }>(
    "/api/v1/ai/weight",
    { days, force },
    120_000,
  );
  return r.data;
}

/* ---------------------------------------------------------------- 模型服务设置 */

export interface AiProvider {
  id: string;
  label: string;
  base_url: string;
  model: string;
  key_url: string;
  note: string;
  session?: boolean;
}

export interface AiConfig {
  ok: boolean;
  mode: "own" | "platform";
  provider: string;
  provider_label: string;
  base_url: string;
  base_url_custom: boolean;
  auth_style: string;
  auth_effective?: string;
  session_on?: boolean;
  model: string;
  model_custom: boolean;
  api_key_hint: string;
  has_key: boolean;
  platform_base: string;
  platform_auto: boolean;
  platform_source?: string;
  platform_hint: string;
  platform_quota: boolean;
  has_platform_token: boolean;
  temperature: number;
  auto_advice: boolean;
  configured: boolean;
  ai_enabled: boolean;
  providers: AiProvider[];
  msg?: string;
}

export function fetchAiConfig(): Promise<AiConfig> {
  return getJSON("/api/v1/ai/config");
}

/** 保存设置。只传改过的字段：`api_key` 不传＝保持原密钥不动。 */
export async function saveAiConfig(
  patch: Record<string, unknown>,
): Promise<AiConfig> {
  try {
    return await postJSON<AiConfig>("/api/v1/ai/config", patch, 20_000);
  } catch (e) {
    // 服务端会把 aiapi 的原话当 error 返回，这里原样抛给页面显示
    throw e;
  }
}

export interface AiTest {
  ok: boolean;
  reply?: string;
  model?: string;
  elapsed?: number;
  error?: string;
  kind?: string;
}

/** 连通性测试：发一句最短的问候。失败不抛，页面要能显示原因。 */
export async function testAi(): Promise<AiTest> {
  try {
    return await postJSON<AiTest>("/api/v1/ai/test", {}, 60_000);
  } catch (e) {
    return { ok: false, error: (e as Error)?.message || "连不上" };
  }
}
