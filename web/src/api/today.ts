/** 今日数据的取数与缓存。
 *
 * 不做「全局 store」：M2 只有一个页面，一个 45 秒的模块级缓存足够。
 * 真的开始有多页共享状态时（M3 本地库），这里换成离线库的查询层，
 * 页面组件不用改——它只认 `useToday()` 这个接口。
 */
import { useEffect, useState } from "react";
import { getJSON } from "./client";
import type { TodayData } from "./types";

const TTL = 45_000;

let cache: { at: number; data: TodayData } | null = null;
let inflight: Promise<TodayData> | null = null;

export function peek(): TodayData | null {
  if (cache && Date.now() - cache.at < TTL) return cache.data;
  return null;
}

export function fetchToday(force = false): Promise<TodayData> {
  if (!force) {
    const hit = peek();
    if (hit) return Promise.resolve(hit);
    if (inflight) return inflight;
  }
  inflight = getJSON<TodayData>("/api/v1/today")
    .then((d) => {
      cache = { at: Date.now(), data: d };
      return d;
    })
    .finally(() => {
      inflight = null;
    });
  return inflight;
}

export interface TodayState {
  data: TodayData | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

export function useToday(): TodayState {
  const [data, setData] = useState<TodayData | null>(() => peek());
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(() => peek() === null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let alive = true;
    const hit = tick === 0 ? peek() : null;
    if (hit) {
      setData(hit);
      setLoading(false);
      return;
    }
    setLoading(true);
    fetchToday(tick > 0)
      .then((d) => {
        if (!alive) return;
        setData(d);
        setError(null);
      })
      .catch((e: Error) => {
        if (!alive) return;
        setError(e.message || "加载失败");
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [tick]);

  return { data, error, loading, reload: () => setTick((n) => n + 1) };
}
