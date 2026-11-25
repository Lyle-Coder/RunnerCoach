/** 同步引擎：本地优先的那一半。
 *
 * 一条规则管所有：**先写本地，再推服务端**。页面永远读本地，所以断网时
 * 一切照常；联网后 outbox 里的操作按顺序重放。
 *
 * 状态机（只有一个方向，不绕回去）：
 *
 *   pending ──flush──> applied（从 outbox 删掉）
 *      │
 *      ├── 4xx 校验失败 ──> error（留在 outbox，界面显示原因，用户可丢弃）
 *      └── base_rev 对不上 ──> conflict（留在 outbox，界面让用户选「用我的 / 用服务器的」）
 *
 * 为什么不自动挑一个：两条改动都是用户自己做的（比如手机和电脑各改一次），
 * 程序替人做决定等于悄悄丢一半。冲突少而可见，比多而无声好。
 */
import { getJSON, postJSON } from "../api/client";
import { fetchToday } from "../api/today";
import type { TodayData } from "../api/types";
import {
  clearPlan,
  delNote,
  enqueue,
  metaGet,
  metaSet,
  mergeOverrides,
  outbox,
  outboxDel,
  outboxPut,
  planWeek,
  putActs,
  putDays,
  putNote,
  putPlan,
  putToday,
} from "../store/repo";
import { localStore } from "../store/db";
import type { NoteRec, OutboxOp, PlanDayRec, PlanItemRec } from "../store/types";
import type { Conflict, SyncPull, SyncPush } from "./types";

export interface SyncState {
  /** cloud = 有云端参与；native = 服务器就在这台手机里（App 内嵌 SPA） */
  mode: "cloud" | "native";
  online: boolean;
  syncing: boolean;
  /** 待推送（含冲突/失败） */
  pending: number;
  conflicts: number;
  /** 上次同步成功的时刻（ms） */
  lastAt: number | null;
  error: string | null;
  storage: string;
  /** 本地数据变过一次就 +1，页面用它当 useEffect 的依赖 */
  dataRev: number;
}

const state: SyncState = {
  mode: "cloud",
  online: typeof navigator === "undefined" ? true : navigator.onLine,
  syncing: false,
  pending: 0,
  conflicts: 0,
  lastAt: null,
  error: null,
  storage: "",
  dataRev: 0,
};

const listeners = new Set<(s: SyncState) => void>();

export function subscribe(fn: (s: SyncState) => void): () => void {
  listeners.add(fn);
  fn({ ...state });
  return () => {
    listeners.delete(fn);
  };
}

export function snapshot(): SyncState {
  return { ...state };
}

function emit(patch: Partial<SyncState> = {}): void {
  Object.assign(state, patch);
  const snap = { ...state };
  for (const fn of listeners) fn(snap);
  // `?debug=1` 把状态写进标题：手机上没法开控制台，这一行能救命
  // （`document.title` 在浏览器标签和 Chrome 的 dump 里都看得到）。
  if (typeof document !== "undefined" &&
      typeof location !== "undefined" && location.search.includes("debug=1")) {
    document.title = JSON.stringify(snap);
  }
}

async function refreshCounts(): Promise<void> {
  const rows = await outbox();
  emit({
    pending: rows.filter((o) => o.state !== "conflict").length,
    conflicts: rows.filter((o) => o.state === "conflict").length,
  });
}

/* ------------------------------------------------------------------ */
/* 启动                                                                */
/* ------------------------------------------------------------------ */
let started = false;
let retryTimer: ReturnType<typeof setTimeout> | null = null;
let retryStep = 0;

export async function start(): Promise<void> {
  if (started) return;
  started = true;
  try {
    const store = await localStore();
    // 上次同步时刻要落盘：重开 App 时如果连不上，页面得能说清「上次是几点
    // 同步的」，而不是假装从来没同步过（那会让人以为数据全丢了）。
    const last = Number(await metaGet("last_at")) || 0;
    emit({ storage: store.kind, lastAt: last || null });
    await refreshCounts();
  } catch (e) {
    // 启不起来（本地库被禁用、隐私模式…）也要让人看见，不能白屏
    emit({ error: `本地库用不了：${(e as Error)?.message || e}` });
    return;
  }
  await syncNow();

  if (typeof window !== "undefined") {
    window.addEventListener("online", () => {
      emit({ online: true, error: null });
      retryStep = 0;
      void syncNow();
    });
    window.addEventListener("offline", () => emit({ online: false }));
    document.addEventListener("visibilitychange", () => {
      // 回前台：超过 30 秒没同步就补一次（和 App 的后台补传同一个思路）
      if (document.visibilityState === "visible" &&
          Date.now() - (state.lastAt || 0) > 30_000) {
        void syncNow();
      }
    });
  }
}

function scheduleRetry(): void {
  if (retryTimer) return;
  const delay = Math.min(30_000 * 2 ** retryStep, 5 * 60_000);
  retryStep = Math.min(retryStep + 1, 4);
  retryTimer = setTimeout(() => {
    retryTimer = null;
    void syncNow();
  }, delay);
}

/* ------------------------------------------------------------------ */
/* 主流程                                                              */
/* ------------------------------------------------------------------ */
export async function syncNow(): Promise<void> {
  if (state.syncing) return;
  emit({ syncing: true, error: null });
  try {
    await flush();
    await pull();
    await refreshToday();
    const now = Date.now();
    emit({ lastAt: now, error: null, online: true });
    await metaSet("last_at", String(now));
    retryStep = 0;
  } catch (e) {
    const msg = (e as Error)?.message || "同步失败";
    emit({ error: msg, online: navigator.onLine });
    scheduleRetry();
  } finally {
    emit({ syncing: false });
    await refreshCounts();
  }
}

async function pull(): Promise<void> {
  const cursor = Number(await metaGet("cursor")) || 0;
  const data = await getJSON<SyncPull>(
    `/api/v1/sync?cursor=${cursor}&window=35`,
  );
  await applyPull(data);
}

export async function applyPull(p: SyncPull): Promise<void> {
  // 本地有未推送改动的日期，服务端版本不能盖——否则用户会看到自己刚改的
  // 东西「自己变回去了」。
  // outbox 里留着的都是「还没成功推上去」的（applied 的已经删了）
  const ops = await outbox();
  const pending = new Set(ops.map((o) => o.key));

  await putDays(p.days);
  await putActs(p.acts);

  const merged = mergeOverrides(p.plan.week, p.plan.overrides);
  const keep = (await planWeek()).filter((d) => pending.has(d.date));
  await clearPlan();
  await putPlan([...merged.filter((d) => !pending.has(d.date)), ...keep]);

  for (const n of p.notes) {
    if (pending.has(n.date)) continue;
    const rec: NoteRec = { date: n.date, text: n.text, at: n.at, rev: n.rev };
    await putNote(rec);
  }
  for (const d of p.deleted_notes) {
    if (pending.has(d.date)) continue;
    await delNote(d.date);
  }

  await metaSet("cursor", String(p.cursor));
  // 状态条要说清「这次没有云端」：否则 App 里会写「已同步」，让人以为改动
  // 已经传到别的设备上了。
  emit({ dataRev: state.dataRev + 1, mode: p.native ? "native" : "cloud" });
}

async function refreshToday(): Promise<void> {
  // 走 `api/today` 那份 45 秒缓存：首屏自己也会请求一次，两边共用同一个
  // in-flight，别让手机把同一套指标算两遍（本机服务真的会算两遍）。
  const data: TodayData = await fetchToday();
  await putToday({ date: data.date, savedAt: Date.now(), data });
  emit({ dataRev: state.dataRev + 1 });
}

/* ------------------------------------------------------------------ */
/* 推送                                                                */
/* ------------------------------------------------------------------ */
async function flush(): Promise<void> {
  const ops = (await outbox()).filter((o) => o.state === "pending");
  if (!ops.length) return;
  const cursor = Number(await metaGet("cursor")) || 0;
  const res = await postJSON<SyncPush>("/api/v1/sync", {
    cursor,
    ops: ops.map((o) => ({
      id: o.id,
      kind: o.kind,
      key: o.key,
      payload: o.payload,
      base_rev: o.base_rev,
    })),
  });

  for (const a of res.applied) await outboxDel(a.id);

  for (const c of res.conflicts) {
    const op = ops.find((o) => o.id === c.id);
    if (!op) continue;
    const next: OutboxOp = {
      ...op,
      state: "conflict",
      server: c as unknown as Record<string, unknown>,
    };
    await outboxPut(next);
  }

  for (const e of res.errors) {
    const op = ops.find((o) => o.id === e.id);
    if (!op) continue;
    await outboxPut({ ...op, state: "error", tries: op.tries + 1, error: e.error });
  }

  if (res.pull) await applyPull(res.pull);
  else await metaSet("cursor", String(res.cursor));
  emit({ dataRev: state.dataRev + 1 });
}

/* ------------------------------------------------------------------ */
/* 写操作：先落本地，再进 outbox                                        */
/* ------------------------------------------------------------------ */
function newId(): string {
  const rnd = Math.random().toString(36).slice(2, 8);
  return `c-${Date.now().toString(36)}-${rnd}`;
}

export async function saveNote(date: string, text: string): Promise<void> {
  const store = await localStore();
  const existing = await store.get<NoteRec>("notes", date);
  const rec: NoteRec = {
    date,
    text,
    at: new Date().toISOString().slice(0, 16).replace("T", " "),
    rev: existing?.rev ?? 0,
    pending: true,
  };
  await putNote(rec);
  await enqueue({
    id: newId(),
    kind: "note",
    key: date,
    payload: text.trim() ? { text } : { deleted: true },
    base_rev: existing?.rev ?? 0,
    at: Date.now(),
    state: "pending",
    tries: 0,
  });
  emit({ dataRev: state.dataRev + 1 });
  await refreshCounts();
  void syncNow();
}

/** 保存前问服务端一句「这样填行不行」。
 *
 * 规则在 `garmin_cn/planedit.clean_day` 一处，前端**不复制**任何上下限：
 * 复制出去的那份迟早和这里对不上，用户看到的是「网页说能存，存了又报错」。
 * 失败时抛 ApiError，`message` 就是要显示给用户的那句话（服务端给的原话）。
 */
export async function checkPlanDay(
  date: string,
  draft: { items: PlanItemRec[]; rest: boolean; note: string },
): Promise<{ items: PlanItemRec[]; rest: boolean; note: string }> {
  const res = await postJSON<{
    ok: boolean;
    day: { items: PlanItemRec[]; rest: boolean; note: string };
  }>("/api/v1/plan/check", { date, ...draft }, 10_000);
  return res.day;
}

export async function savePlanDay(
  day: PlanDayRec,
  patch: { rest?: boolean; note?: string; items?: PlanItemRec[] },
): Promise<void> {
  const items = patch.items ?? day.items ?? [];
  const rest = patch.rest ?? day.rest;
  const note = patch.note ?? day.note ?? "";
  const local: PlanDayRec = {
    ...day,
    rest,
    note,
    items: rest ? [] : items,
    edited: true,
    pending: true,
    done: false,
    missed: false,
  };
  await putPlan([local]);
  await enqueue({
    id: newId(),
    kind: "plan",
    key: day.date,
    payload: { rest, note, items: local.items },
    base_rev: day.rev || 0,
    at: Date.now(),
    state: "pending",
    tries: 0,
  });
  emit({ dataRev: state.dataRev + 1 });
  await refreshCounts();
  void syncNow();
}

/** 撤销某天的改动（回到数据源的说法）。 */
export async function revertPlanDay(day: PlanDayRec): Promise<void> {
  await enqueue({
    id: newId(),
    kind: "plan",
    key: day.date,
    payload: { deleted: true },
    base_rev: day.rev || 0,
    at: Date.now(),
    state: "pending",
    tries: 0,
  });
  await refreshCounts();
  void syncNow();
}

/* ------------------------------------------------------------------ */
/* 冲突处理                                                            */
/* ------------------------------------------------------------------ */
export async function conflicts(): Promise<OutboxOp[]> {
  return (await outbox()).filter((o) => o.state === "conflict");
}

/** 被服务端明确拒绝的操作（校验失败），只能丢弃。 */
export async function failedOps(): Promise<OutboxOp[]> {
  return (await outbox()).filter((o) => o.state === "error");
}

export async function resolveConflict(
  id: string,
  choice: "local" | "server",
): Promise<void> {
  const op = (await outbox()).find((o) => o.id === id);
  if (!op) return;
  const server = (op.server || {}) as Partial<Conflict>;

  if (choice === "local") {
    // 用服务端 rev 当新的 base_rev 再推一次：这次一定能写进去
    await outboxPut({
      ...op,
      state: "pending",
      base_rev: Number(server.rev ?? 0),
      tries: 0,
      server: undefined,
    });
  } else {
    // 采用服务端：把本地改成服务端那份，然后丢掉这条 op
    if (op.kind === "note") {
      const text = String(server.text || "");
      if (server.deleted || !text) await delNote(op.key);
      else {
        await putNote({
          date: op.key,
          text,
          at: String(server.at || ""),
          rev: Number(server.rev ?? 0),
        });
      }
    } else {
      const existing = (await planWeek()).find((d) => d.date === op.key);
      const rest = Boolean(server.rest);
      const items = (server.items as PlanItemRec[]) || [];
      await putPlan([{
        date: op.key,
        dow: existing?.dow || "",
        rest,
        note: String(server.note || ""),
        items: rest ? [] : items,
        done: false,
        missed: false,
        trained: existing?.trained || false,
        edited: true,
        rev: Number(server.rev ?? 0),
        pending: false,
      }]);
    }
    await outboxDel(id);
  }
  emit({ dataRev: state.dataRev + 1 });
  await refreshCounts();
  void syncNow();
}

/** 丢掉一条推不上去的操作（校验失败时用户唯一能做的）。 */
export async function dropOp(id: string): Promise<void> {
  await outboxDel(id);
  await refreshCounts();
  emit({ dataRev: state.dataRev + 1 });
}
