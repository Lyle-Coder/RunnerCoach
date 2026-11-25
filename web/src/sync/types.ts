/** `/api/v1/sync` 的线上契约（和服务端 `garmin_cn/syncapi.py` 一一对应）。 */
import type { ActRec, DayRec, NoteRec, PlanDayRec, PlanOverrideRec } from "../store/types";

export interface SyncPull {
  ok: true;
  /** App 内嵌时为 true：这次没有云端参与，数据就是本机那份。 */
  native?: boolean;
  cursor: number;
  server_time: number;
  window: { from: string; to: string; days: number };
  days: DayRec[];
  acts: ActRec[];
  plan: {
    available: boolean;
    source: string;
    week: PlanDayRec[];
    overrides: PlanOverrideRec[];
    rev: number;
  };
  notes: NoteRec[];
  deleted_notes: { date: string; rev: number }[];
}

export interface AppliedOp {
  id: string;
  rev: number;
  dup?: boolean;
}

export interface Conflict {
  id: string;
  kind: string;
  key: string;
  rev: number;
  deleted: boolean;
  text?: string;
  at?: string;
  rest?: boolean;
  note?: string;
  items?: unknown[];
}

export interface FailedOp {
  id: string;
  error: string;
}

export interface SyncPush {
  ok: boolean;
  cursor: number;
  applied: AppliedOp[];
  conflicts: Conflict[];
  errors: FailedOp[];
  pull?: SyncPull;
}
