/** 运动设置：`GET/POST /api/v1/sports`。
 *
 * 形状由服务端 `garmin_cn/sports.settings_payload()` 决定，**页面不复制校验规则**
 * （上下限、阈值必须小于最大心率、区间名要五个）——那些都在
 * `sports.save_settings` 里，App 的旧表单页走的也是它。这里只做两件事：把
 * 数字/`null` 变成输入框能用的字符串，把字符串原样发回去。
 */
import { getJSON, postJSON } from "./client";

/** 表单字段（扁平键，和服务端一致）。值统一当字符串用：输入框清空就是 ""，
 *  不能变成 0——0 是「设成零」，"" 是「没设」。 */
export type SportsForm = Record<string, string>;

export interface SportsData {
  ok: boolean;
  values: Record<string, string | number | null> & {
    note?: string;
    zone_hint?: string;
    workouts?: { key: string; label: string }[];
  };
}

export function fetchSports(): Promise<SportsData> {
  return getJSON<SportsData>("/api/v1/sports");
}

export function saveSports(form: SportsForm): Promise<SportsData> {
  return postJSON<SportsData>("/api/v1/sports", { values: form }, 15_000);
}

/** 服务端的值 → 输入框的值。数字不带小数点（190 而不是 190.0）。 */
export function toForm(values: Record<string, unknown>): SportsForm {
  const out: SportsForm = {};
  for (const [k, v] of Object.entries(values || {})) {
    if (v === null || v === undefined) out[k] = "";
    else if (typeof v === "object") continue;   // note / workouts 不是表单字段
    else out[k] = String(v);
  }
  return out;
}
