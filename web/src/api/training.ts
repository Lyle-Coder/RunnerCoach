/** 高驰课表导入：`/api/v1/training`。
 *
 * 两层返回：外层 `ok` 表示「请求跑通了」，内层 `data` 是操作结果（可能仍然是
 * 失败的，比如「导入结果待核对」）。`api/client` 见到 ok:false 会直接抛，所以
 * 业务状态必须放在内层，否则页面拿不到 uncertain 和逐条明细。
 */
import { getJSON, postJSON } from "./client";

export interface TrainingStatus {
  ok: boolean;
  authorized: boolean;
  running: boolean;
  error: string;
  region: string;
  can_refresh: boolean;
  today: string;
  max_date: string;
  recent: RecentImport[];
  recent_error?: string;
}

export interface RecentImport {
  import_key: string;
  name: string;
  date: string;
  state: string;
  state_text: string;
}

export interface StepRow {
  kind: "step" | "group";
  label: string;
  value?: string;
  children?: StepRow[];
}

export interface Course {
  name: string;
  description: string;
  steps: StepRow[];
}

export interface Preview {
  preview_id: string;
  date: string;
  warnings: string[];
  courses: Course[];
}

/** 导入 / 核对的结果（`coros_workout.submit` 的原样）。 */
export interface ImportResult {
  ok?: boolean;
  message?: string;
  error?: string;
  uncertain?: boolean;
  items?: { name?: string; ok?: boolean; duplicate?: boolean; error?: string }[];
}

export interface Form {
  sport: string;
  source_date: string;
  destination: string;
  date: string;
  no_intensity: boolean;
}

export function fetchTraining(): Promise<TrainingStatus> {
  return getJSON<TrainingStatus>("/api/v1/training");
}

/** 五个动作共用一个入口：预览/导入/核对/授权。 */
async function action<T>(name: string, body: unknown = {}): Promise<T> {
  const r = await postJSON<{ ok: boolean; data: T }>(
    `/api/v1/training/${name}`,
    body,
    name === "submit" ? 90_000 : 30_000,   // 导入要跑高驰接口，慢一点
  );
  return r.data;
}

export function previewWorkout(form: Form): Promise<Preview> {
  return action<Preview>("preview", form);
}

export function submitWorkout(previewId: string): Promise<ImportResult> {
  return action<ImportResult>("submit", { preview_id: previewId });
}

export function checkWorkout(previewId: string): Promise<ImportResult> {
  return action<ImportResult>("check", { preview_id: previewId });
}

export function recheckImport(importKey: string): Promise<ImportResult> {
  return action<ImportResult>("recheck", { import_key: importKey });
}

/** 桌面/网页：走本地回环的浏览器授权。App 里不用它（Kotlin 有专门的登录页）。 */
export function startAuth(): Promise<{ running?: boolean; ok?: boolean; error?: string }> {
  return action("auth", {});
}
