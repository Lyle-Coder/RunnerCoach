/** 备赛（`/next/event`）：赛事列表 + 概览 + 检查点余量 + 补给。
 *
 * 只读本机 `events/<slug>/*.json`。轨迹地图、赛事资料、GPX 导入这些重活仍在
 * 旧页（`/event?slug=…&legacy=1`），这一层先把「赛前天天要看的东西」搬过来：
 * 还有几天、目标成绩、每个 CP 的关门余量、这一场要吃多少。
 */
import { getJSON, postJSON } from "./client";

export interface EventBrief {
  slug: string;
  name: string;
  short: string;
  date: string;
  days: number;
  status: string;
  status_cn: string;
  distance_km: number;
  ascent_m: number;
  done: boolean;
}

export interface EventDetail extends Omit<EventBrief, "done"> {
  start_time: string;
  venue: string;
  notes: string;
  duration_h: number | null;
  goal_s: number;
  goal_text: string;
  priority: string;
  role: string;
  has_course: boolean;
  cps: number;
  cutoffs: number;
  gear_done: number;
  gear_total: number;
  gear_missing: string[];
}

export interface CpRow {
  idx: number;
  name: string;
  km: number;
  dplus: number;
  cutoff: string;
  arrive: string;
  margin_s: number | null;
  margin_text: string;
  level: "ok" | "warn" | "bad" | "none";
  dropbag: boolean;
  finish: boolean;
  features: string[];
}

export interface FuelRow {
  idx: number;
  name: string;
  km: number;
  leg_h: number;
  carb_g: number;
  carry_g: number;
  carb_station_g: number;
  fluid_ml: number;
  carry_ml: number;
  sodium_mg: number;
  gels: number;
  stop_min: number;
  dropbag: boolean;
  night: boolean;
  warn: string[];
}

export interface FuelTotals {
  hours?: number;
  carb_g?: number;
  fluid_l?: number;
  sodium_mg?: number;
  gels?: number;
}

export interface EventHome {
  ok: boolean;
  today: string;
  events: EventBrief[];
  slug?: string;
  event?: EventDetail;
  rows: CpRow[];
  fuel: { rows: FuelRow[]; totals: FuelTotals; cfg: Record<string, number> };
  goal_range: { lo_h: number; hi_h: number };
  note: string;
  empty?: boolean;
  error?: string;
}

export function fetchEvent(slug?: string): Promise<EventHome> {
  return getJSON<EventHome>(
    `/api/v1/event${slug ? `?slug=${encodeURIComponent(slug)}` : ""}`,
  );
}

export interface GoalReply {
  ok: boolean;
  data?: { slug: string; goal_s: number; goal_text: string };
  error?: string;
}

export function setGoal(slug: string, goalH: number): Promise<GoalReply> {
  return postJSON<GoalReply>("/api/v1/event/goal", { slug, goal_h: goalH });
}
