/** SSE 订阅：小组里有人动了，页面就该动。
 *
 * 用 `EventSource` 而不是自己写长轮询：
 * - 断线它自己重连（带了 `Last-Event-ID`，服务端能补发断线期间的事件）
 * - 我们只需要在 `onopen` 时把状态改成「实时」，`onerror` 改成「重连中」
 *
 * 服务端会发三种具名事件：`board` / `feed` / `challenge` / `member`，
 * 以及 `resync`（漏太多、补不上了，让页面整页重取）。
 */
import { useEffect, useRef, useState } from "react";

export type LiveEvent = "board" | "feed" | "challenge" | "member" | "resync";
export type LiveState = "off" | "connecting" | "live" | "lost";

const NAMED: LiveEvent[] = ["board", "feed", "challenge", "member", "resync"];

export function useLive(
  gid: number | null,
  onEvent: (t: LiveEvent, data: Record<string, unknown>) => void,
): LiveState {
  const [state, setState] = useState<LiveState>("off");
  const cb = useRef(onEvent);
  cb.current = onEvent;

  useEffect(() => {
    if (!gid) {
      setState("off");
      return;
    }
    let es: EventSource | null = null;
    try {
      es = new EventSource(`/api/v1/live?gid=${gid}`);
    } catch {
      setState("lost");
      return;
    }
    setState("connecting");

    es.onopen = () => setState("live");
    es.onerror = () => setState("lost");

    const handlers: [string, (e: MessageEvent) => void][] = NAMED.map((name) => [
      name,
      (e: MessageEvent) => {
        let data: Record<string, unknown> = {};
        try {
          data = JSON.parse(e.data || "{}");
        } catch {
          data = {};
        }
        cb.current(name, data);
      },
    ]);
    for (const [name, fn] of handlers) es.addEventListener(name, fn as EventListener);

    return () => {
      for (const [name, fn] of handlers) {
        es?.removeEventListener(name, fn as EventListener);
      }
      es?.close();
      setState("off");
    };
  }, [gid]);

  return state;
}
