/** `/api/v1/today` 的契约。
 *
 * 字段名就是协议：改这里必须同时改 `garmin_cn/todayapi.py::build`，
 * 并在 `docs/rearch/api.md` 记一笔。数字一律 `number | null`——后端算不出来
 * 时给 null，前端画「—」，绝不用 0 冒充。
 */

export type Level = "ok" | "warn" | "bad" | "";

export interface Part {
  name: string;
  score: number | null;
  detail: string;
}

export interface Readiness {
  score: number | null;
  level: Level;
  verdict: string;
  /** 相对近 28 天基线的差，样本不足时 null */
  delta: number | null;
  /** 「比近 28 天基准低 3」/「记录不足…」——文案在后端唯一一份 */
  delta_text: string;
  /** hero 那一整句解释 */
  para: string;
  parts: Part[];
}

export interface Load {
  acute_7d: number | null;
  ctl: number | null;
  tsb: number | null;
  acwr: number | null;
  acwr_state: string;
  label: string;
  dates: string[];
  ctl_series: (number | null)[];
  atl_series: (number | null)[];
}

export interface Sleep {
  total_h: number | null;
  score: number | null;
  estimated: boolean;
  debt_h: number | null;
  deep_min: number | null;
  rem_min: number | null;
  light_min: number | null;
  start: string;
  end: string;
}

export interface BodyPoint {
  date: string;
  kg: number | null;
}

export interface Body {
  weight: number | null;
  date: string;
  body_fat: number | null;
  muscle: number | null;
  bmi: number | null;
  avg7: number | null;
  delta_w: number | null;
  stale_days: number | null;
  series: BodyPoint[];
}

export interface WeekDelta {
  now: number | null;
  prev: number | null;
  delta: number | null;
}

export interface Vitals {
  hrv: number | null;
  hrv_base: number | null;
  rhr: number | null;
  rhr_base: number | null;
  rhr_src: string;
  week: Record<"hrv" | "rhr" | "sleep_h", WeekDelta>;
  spark: Record<"hrv" | "rhr" | "sleep_h", (number | null)[]>;
}

export interface PlanItem {
  name: string;
  km: number | null;
  minutes: number | null;
  sport: string;
}

export interface PlanDay {
  date: string;
  dow: string;
  rest: boolean;
  done: boolean;
  missed: boolean;
  trained: boolean;
  km: number | null;
  count: number;
}

export interface Plan {
  available: boolean;
  source: string;
  today: { date: string; items: PlanItem[] };
  week: PlanDay[];
}

export interface Flag {
  level: Level;
  text: string;
}

export interface RecentAct {
  aid: string;
  date: string;
  type: string;
  name: string;
  km: number | null;
  dur_s: number | null;
  pace_s: number | null;
  hr: number | null;
  /** 训练负荷（旧首页每条活动右边的「负荷 76」） */
  load: number | null;
}

/** 最近 7 天的按天汇总。终点是 `data_date`，不是今天——数据停几天时，
 *  按今天画会多出空柱，看起来像这几天没练。 */
export interface WeekAct {
  dates: string[];
  km: number[];
  count: number;
  dur_s: number;
  ascent: number;
}

export interface Nutrition {
  ok: boolean;
  target_kcal?: number | null;
  left_kcal?: number | null;
  protein_g?: number | null;
  carb_g?: number | null;
  fat_g?: number | null;
  intake?: {
    kcal: number | null;
    protein_g: number | null;
    carb_g: number | null;
    fat_g: number | null;
  };
}

export interface TodayData {
  ok: true;
  date: string;
  data_date: string;
  stale_days: number;
  readiness: Readiness;
  load: Load;
  sleep: Sleep;
  body: Body;
  vitals: Vitals;
  plan: Plan;
  advice: string[];
  flags: Flag[];
  recent: RecentAct[];
  week_act: WeekAct;
  /** 未来 30 天里最近的 3 条赛事时间点（首屏「赛事提醒」用；老数据没有这个字段） */
  upcoming?: {
    at: string;
    label: string;
    event: string;
    slug: string;
    days: number;
    booking: boolean;
    due: string;
  }[];
  nutrition: Nutrition;
  meta: {
    stats_days: number;
    /** 库里一共有多少天记录（旧首页「300 天数据」那颗胶囊） */
    total_days?: number | null;
    elapsed_ms?: number;
  };
}
