/** 本地库的读写门面：页面只认这里的函数，不碰 IndexedDB。
 *
 * 每条读函数都返回「已经排好序」的结果——页面里再排序一次，就会出现
 * 两个页面顺序不一样这种莫名其妙的问题。
 */
import { localStore } from "./db";
import type { ActRec, DayRec, NoteRec, OutboxOp, PlanDayRec, PlanOverrideRec } from "./types";
import type { TodayData } from "../api/types";

export interface TodayCache {
  date: string;
  savedAt: number;
  data: TodayData;
}

export async function putDays(rows: DayRec[]): Promise<void> {
  const s = await localStore();
  await s.put("days", rows);
}

/** 近 n 天，**新到旧**。 */
export async function days(n = 35): Promise<DayRec[]> {
  const s = await localStore();
  const rows = await s.all<DayRec>("days");
  return rows.sort((a, b) => (a.date < b.date ? 1 : -1)).slice(0, n);
}

export async function putActs(rows: ActRec[]): Promise<void> {
  const s = await localStore();
  await s.put("acts", rows);
}

export async function acts(n = 200): Promise<ActRec[]> {
  const s = await localStore();
  const rows = await s.all<ActRec>("acts");
  return rows
    .sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0))
    .slice(0, n);
}

export async function putPlan(rows: PlanDayRec[]): Promise<void> {
  const s = await localStore();
  await s.put("plan", rows);
}

export async function planWeek(): Promise<PlanDayRec[]> {
  const s = await localStore();
  const rows = await s.all<PlanDayRec>("plan");
  return rows.sort((a, b) => (a.date < b.date ? -1 : 1));
}

export async function clearPlan(): Promise<void> {
  const s = await localStore();
  await s.clear("plan");
}

export async function planDay(date: string): Promise<PlanDayRec | undefined> {
  const s = await localStore();
  return s.get<PlanDayRec>("plan", date);
}

export async function putNote(n: NoteRec): Promise<void> {
  const s = await localStore();
  await s.put("notes", [n]);
}

export async function note(date: string): Promise<NoteRec | undefined> {
  const s = await localStore();
  return s.get<NoteRec>("notes", date);
}

export async function delNote(date: string): Promise<void> {
  const s = await localStore();
  await s.del("notes", date);
}

export async function enqueue(op: OutboxOp): Promise<void> {
  const s = await localStore();
  await s.put("outbox", [op]);
}

export async function outbox(): Promise<OutboxOp[]> {
  const s = await localStore();
  const rows = await s.all<OutboxOp>("outbox");
  return rows.sort((a, b) => a.at - b.at);
}

export async function outboxDel(id: string): Promise<void> {
  const s = await localStore();
  await s.del("outbox", id);
}

export async function outboxPut(op: OutboxOp): Promise<void> {
  const s = await localStore();
  await s.put("outbox", [op]);
}

export async function metaGet(key: string): Promise<string> {
  const s = await localStore();
  const row = await s.get<{ k: string; v: string }>("meta", key);
  return row?.v ?? "";
}

export async function metaSet(key: string, v: string): Promise<void> {
  const s = await localStore();
  await s.put("meta", [{ k: key, v }]);
}

export async function putToday(c: TodayCache): Promise<void> {
  const s = await localStore();
  await s.put("today", [c]);
}

export async function todayCache(date: string): Promise<TodayCache | undefined> {
  const s = await localStore();
  return s.get<TodayCache>("today", date);
}

/** 最近一份今日快照（离线时按它显示，日期写在页面上）。 */
export async function latestToday(): Promise<TodayCache | undefined> {
  const s = await localStore();
  const rows = await s.all<TodayCache>("today");
  return rows.sort((a, b) => b.savedAt - a.savedAt)[0];
}

/** 覆盖类改动的合并：同一日期，后到的按 rev 大者胜（仅用于本地缓存合并）。 */
export function mergeOverrides(
  week: PlanDayRec[],
  overrides: PlanOverrideRec[],
): PlanDayRec[] {
  const byDate = new Map(week.map((d) => [d.date, { ...d }]));
  for (const o of overrides) {
    const base = byDate.get(o.date);
    const items = (o.items || []).map((x) => ({ ...x }));
    if (base) {
      byDate.set(o.date, {
        ...base,
        rest: o.rest,
        note: o.note,
        items,
        edited: true,
        rev: o.rev,
        // 用户改过之后，原来的「完成/未完成」结论作废（和服务端 planedit 一致）
        done: false,
        missed: false,
      });
    } else {
      byDate.set(o.date, {
        date: o.date,
        dow: "",
        rest: o.rest,
        done: false,
        missed: false,
        trained: false,
        edited: true,
        note: o.note,
        items,
        rev: o.rev,
      });
    }
  }
  return [...byDate.values()].sort((a, b) => (a.date < b.date ? -1 : 1));
}
