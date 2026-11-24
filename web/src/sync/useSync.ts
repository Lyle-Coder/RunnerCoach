/** 把引擎状态接进 React：一个 useState + 一个订阅。 */
import { useEffect, useState } from "react";
import { snapshot, subscribe, type SyncState } from "./engine";

export function useSync(): SyncState {
  const [s, setS] = useState<SyncState>(snapshot);
  useEffect(() => subscribe(setS), []);
  return s;
}
