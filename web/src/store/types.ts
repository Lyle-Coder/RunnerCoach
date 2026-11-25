/** 本地库的记录类型。
 *
 * 这些形状**就是**服务端 `/api/v1/sync` 的契约（见 `docs/rearch/sync.md`）。
 * 字段名和服务端一致，不做 camelCase 转换：转换层是「又一份要维护的映射」，
 * 而这个项目已经吃过「两处对不齐」的亏。
 */

export interface DayRec {
  date: string;
  sleep_total_min: number | null;
  sleep_score: number | null;
  deep_min: number | null;
  rem_min: number | null;
  hrv_night: number | null;
  resting_hr: number | null;
  steps: number | null;
  step_goal: number | null;
  distance_m: number | null;
  calories_active: number | null;
  bb_high: number | null;
  bb_low: number | null;
  weight_kg: number | null;
  body_fat_pct: number | null;
  vo2max: number | null;
  synced_at: string | null;
}

export interface ActRec {
  activity_id: string;
  date: string;
  start_ts: string | null;
  type: string;
  name: string;
  duration_s: number | null;
  distance_m: number | null;
  avg_hr: number | null;
  max_hr: number | null;
  load: number | null;
  pace_s_km: number | null;
  ascent: number | null;
  source: string | null;
}

/** 一条课次。字段与 `garmin_cn/planedit.ITEM_KEYS` 一一对应。
 *
 * 这里**多发**几个字段不是冗余：课次会原样发回服务端（`savePlanDay`），少一个
 * 字段就等于「用户改一次备注，那一课的分类和说明被清掉」。协议改字段要同时改
 * `planedit.ITEM_KEYS`，`tools/test_sync_plan.py` 会用真实数据对一遍。
 */
export interface PlanItemRec {
  name: string;
  km: number | null;
  minutes: number | null;
  /** 课次类型：easy/tempo/interval/long/race/strength */
  kind?: string;
  sport?: string;
  sport_key?: string;
  detail?: string;
  note?: string;
  steps?: unknown[];
}

export interface PlanDayRec {
  date: string;
  dow: string;
  rest: boolean;
  done: boolean;
  missed: boolean;
  trained: boolean;
  edited?: boolean;
  note: string;
  items: PlanItemRec[];
  rev: number;
  /** 本地有未推送改动时标 true（只在本机有意义，不上传） */
  pending?: boolean;
}

export interface PlanOverrideRec {
  date: string;
  rev: number;
  rest: boolean;
  note: string;
  km: number | null;
  items: PlanItemRec[];
}

export interface NoteRec {
  date: string;
  text: string;
  at: string;
  rev: number;
  pending?: boolean;
}

export type OpKind = "note" | "plan";
export type OpState = "pending" | "conflict" | "error";

export interface OutboxOp {
  id: string;
  kind: OpKind;
  key: string;
  payload: Record<string, unknown>;
  base_rev: number;
  at: number;
  state: OpState;
  tries: number;
  error?: string;
  /** 冲突时服务端那份，用来给用户看「服务器上是什么」 */
  server?: Record<string, unknown>;
}
