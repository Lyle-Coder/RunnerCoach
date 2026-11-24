/** 「我的」页的数据：`GET /api/v1/me`（App 里的本地服务 / 云端的只读接口）。
 *
 * 页面只负责排版：**文案与状态都在服务端算好**（`native.me()` 一处口径）。
 * 这里不判断「已登录 / 未登录」该说哪句话——那种判断一分成两处，就会同时出现
 * 「界面说已登录、同步报 401」这种自相矛盾。
 */
import { useEffect, useState } from "react";
import { getJSON } from "./client";

export interface SourceState {
  logged_in: boolean;
  account: string;
}

export interface MeData {
  ok: boolean;
  native?: boolean;
  version: string;
  last_sync: string;
  coverage: { days: number; activities: number; first: string; last: string };
  sources: Record<"garmin" | "coros" | "keep" | "mi" | "hw", SourceState>;
  body: { preferred: string; label: string };
  ai: { enabled: boolean; configured: boolean; model: string; host: string };
  simple: boolean;
  map: boolean;
  clips: number;
  /** 数据源状态算不出来时的原因（页面照常显示，只是少了那几行） */
  status_error?: string;
}

export function fetchMe(): Promise<MeData> {
  return getJSON<MeData>("/api/v1/me");
}

export interface MeState {
  data: MeData | null;
  error: string | null;
  reload: () => void;
}

/** 「我的」页的取数。**不做缓存**：这一页的状态是「现在连没连、开没开」，
 *  拿一份 45 秒前的快照只会让人以为刚点的开关没生效。 */
export function useMe(): MeState {
  const [data, setData] = useState<MeData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let alive = true;
    fetchMe()
      .then((d) => {
        if (!alive) return;
        setData(d);
        setError(null);
      })
      .catch((e: Error) => {
        if (alive) setError(e.message || "加载失败");
      });
    return () => {
      alive = false;
    };
  }, [tick]);

  // 从原生的对话框回来（登录、导出、更新检查）状态会变，回到页面就重取一次。
  useEffect(() => {
    const onShow = () => {
      if (document.visibilityState === "visible") setTick((n) => n + 1);
    };
    document.addEventListener("visibilitychange", onShow);
    window.addEventListener("focus", onShow);
    return () => {
      document.removeEventListener("visibilitychange", onShow);
      window.removeEventListener("focus", onShow);
    };
  }, []);

  return { data, error, reload: () => setTick((n) => n + 1) };
}
