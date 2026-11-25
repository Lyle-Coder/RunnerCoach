/** 小组的只读接口（Cookie 鉴权）。
 *
 * 契约在 `server/api/groupapi.py`。这里只做形状转换，不重算任何指标——
 * 榜单的排序、综合距离、计划完成率都在服务端算一次。
 */

export interface GroupBrief {
  id: number;
  name: string;
  intro: string;
  members: number;
  role: string;
  camp: number;
  week: { rank: number; total: number; km: number } | null;
}

export interface BoardRow {
  rank: number;
  user_id: number;
  alias: string;
  is_me: boolean;
  km: number;
  ride_km: number;
  days: number;
  acts: number;
  plan_rate: number | null;
  explorer: number;
}

export interface Board {
  ok: true;
  gid: number;
  name: string;
  range: "week" | "month";
  from: string;
  to: string;
  rows: BoardRow[];
  hidden: number;
  summary: {
    members?: number;
    shown?: number;
    total_distance_m?: number;
    total_ride_m?: number;
    total_comp_m?: number;
  };
  server_time: number;
}

import { getJSON } from "./client";

export function listGroups(): Promise<{ ok: true; groups: GroupBrief[] }> {
  return getJSON("/api/v1/groups");
}

export function fetchBoard(gid: number, range: "week" | "month"): Promise<Board> {
  return getJSON(`/api/v1/group/${gid}/board?range=${range}`);
}
