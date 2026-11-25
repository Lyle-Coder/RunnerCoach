/** 小格式化。全部返回「—」而不是 0/NaN：数字缺失时页面必须看得出来，
 *  这是 App 那边反复踩过的坑（拿 0 顶替，用户以为是真实值）。 */

export const DASH = "—";

export function n(v: number | null | undefined, nd = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return DASH;
  return nd === 0 ? String(Math.round(v)) : v.toFixed(nd).replace(/\.0+$/, "");
}

export function km(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return DASH;
  return v >= 100 ? v.toFixed(0) : v.toFixed(2).replace(/0$/, "");
}

export function dur(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || !Number.isFinite(sec) || sec <= 0)
    return DASH;
  const s = Math.round(sec);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h) return `${h}:${String(m).padStart(2, "0")}`;
  return `${m}:${String(s % 60).padStart(2, "0")}`;
}

export function pace(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || !Number.isFinite(sec) || sec <= 0)
    return DASH;
  const s = Math.round(sec);
  return `${Math.floor(s / 60)}'${String(s % 60).padStart(2, "0")}"`;
}

/** 课名清洗：去掉「W2 周二」这种内部周标签（手表把课名写进活动名时会带上）。
 *  规则和 `garmin_cn/ui.py::_plan_name` 一致——同一个名字在两套界面里不能一遍
 *  干净一遍露开发口径。 */
export function cleanName(name: string | null | undefined): string {
  const t = String(name || "").trim();
  if (!t) return "训练";
  const out = t.replace(/W\d+\s*周[一二三四五六日]\s*/g, "").replace(/^[-·—\s]+|[-·—\s]+$/g, "");
  return out || "训练";
}

/** 本地日历今天（YYYY-MM-DD）。不用 toISOString：那是 UTC，东八区早上 8 点前会差一天。 */
export function todayISO(): string {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

const DOW = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

export function dow(iso: string): string {
  const d = new Date(`${iso}T00:00:00`);
  return Number.isNaN(d.getTime()) ? "" : DOW[d.getDay()];
}

export function md(iso: string): string {
  const p = iso.split("-");
  return p.length === 3 ? `${+p[1]}/${+p[2]}` : iso;
}

export function monthDay(iso: string): string {
  const p = iso.split("-");
  return p.length === 3 ? `${+p[1]} 月 ${+p[2]} 日` : iso;
}

/** 相对今天的滞后描述，用于「数据停在 11/22」这类提示。 */
export function staleText(days: number): string {
  if (!days) return "";
  if (days === 1) return "数据是昨天的";
  return `数据停在 ${days} 天前`;
}

const SPORT_CN: Record<string, string> = {
  running: "跑",
  trail_running: "越野",
  treadmill_running: "跑步机",
  cycling: "骑",
  road_biking: "骑",
  mountain_biking: "骑",
  indoor_cycling: "骑行台",
  swimming: "游",
  walking: "走",
  hiking: "徒步",
  strength_training: "力量",
};

export function sportCn(type: string): string {
  return SPORT_CN[type] || (type ? type.slice(0, 2) : "运动");
}
