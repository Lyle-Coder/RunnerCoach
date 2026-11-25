/** 本地库适配器。
 *
 * 为什么先抽接口再写实现
 * ----------------------
 * 现在跑在浏览器里（IndexedDB），M5 的 Android / iOS 壳里要换成 SQLite
 * （Capacitor 的 op-sqlite）。如果页面直接调 IndexedDB，换壳时就得把每个
 * 页面重写一遍——那正是这一轮重构要消灭的东西。
 *
 * 接口只有 6 个方法，够用就行。**故意不支持查询/索引**：数据量是「几十天 +
 * 几百条活动」，全量读进内存再过滤，比维护一套查询 DSL 便宜得多。
 */

export const STORES = ["days", "acts", "plan", "notes", "outbox", "meta",
  "today"] as const;
export type StoreName = (typeof STORES)[number];

export interface LocalStore {
  /** 主键冲突时覆盖 */
  put<T>(name: StoreName, rows: T[]): Promise<void>;
  get<T>(name: StoreName, key: string): Promise<T | undefined>;
  all<T>(name: StoreName): Promise<T[]>;
  del(name: StoreName, key: string): Promise<void>;
  clear(name: StoreName): Promise<void>;
  /** 当前实现的名字，页面上的「存储：IndexedDB / SQLite」用它 */
  readonly kind: string;
}

const KEY_PATH: Record<StoreName, string> = {
  days: "date",
  acts: "activity_id",
  plan: "date",
  notes: "date",
  outbox: "id",
  meta: "k",
  today: "date",
};

/* ------------------------------------------------------------------ */
/* IndexedDB                                                          */
/* ------------------------------------------------------------------ */
const DB_NAME = "runnercoach";
const DB_VER = 1;

function openIDB(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VER);
    req.onupgradeneeded = () => {
      const db = req.result;
      for (const name of STORES) {
        if (!db.objectStoreNames.contains(name)) {
          db.createObjectStore(name, { keyPath: KEY_PATH[name] });
        }
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error ?? new Error("IndexedDB 打不开"));
  });
}

class IDBStore implements LocalStore {
  readonly kind = "IndexedDB";
  constructor(private db: IDBDatabase) {}

  private tx(name: StoreName, mode: IDBTransactionMode) {
    return this.db.transaction(name, mode).objectStore(name);
  }

  private wrap<T>(req: IDBRequest<T>): Promise<T> {
    return new Promise((resolve, reject) => {
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error ?? new Error("IndexedDB 操作失败"));
    });
  }

  async put<T>(name: StoreName, rows: T[]): Promise<void> {
    if (!rows.length) return;
    const store = this.tx(name, "readwrite");
    await Promise.all(rows.map((r) => this.wrap(store.put(r as never))));
  }

  async get<T>(name: StoreName, key: string): Promise<T | undefined> {
    return this.wrap(this.tx(name, "readonly").get(key) as IDBRequest<T>);
  }

  async all<T>(name: StoreName): Promise<T[]> {
    return this.wrap(this.tx(name, "readonly").getAll() as IDBRequest<T[]>);
  }

  async del(name: StoreName, key: string): Promise<void> {
    await this.wrap(this.tx(name, "readwrite").delete(key));
  }

  async clear(name: StoreName): Promise<void> {
    await this.wrap(this.tx(name, "readwrite").clear());
  }
}

/* ------------------------------------------------------------------ */
/* 内存兜底：没有 IndexedDB（隐私模式 / 老 WebView）时页面仍然能用，   */
/* 只是关掉就没了。宁可能用，也不要白屏。                              */
/* ------------------------------------------------------------------ */
class MemStore implements LocalStore {
  readonly kind = "内存";
  private data = new Map<StoreName, Map<string, unknown>>();

  private m(name: StoreName) {
    let m = this.data.get(name);
    if (!m) {
      m = new Map();
      this.data.set(name, m);
    }
    return m;
  }

  private keyOf(name: StoreName, row: unknown): string {
    return String((row as Record<string, unknown>)[KEY_PATH[name]] ?? "");
  }

  async put<T>(name: StoreName, rows: T[]): Promise<void> {
    for (const r of rows) this.m(name).set(this.keyOf(name, r), r);
  }
  async get<T>(name: StoreName, key: string): Promise<T | undefined> {
    return this.m(name).get(key) as T | undefined;
  }
  async all<T>(name: StoreName): Promise<T[]> {
    return [...this.m(name).values()] as T[];
  }
  async del(name: StoreName, key: string): Promise<void> {
    this.m(name).delete(key);
  }
  async clear(name: StoreName): Promise<void> {
    this.m(name).clear();
  }
}

let singleton: Promise<LocalStore> | null = null;

export function localStore(): Promise<LocalStore> {
  if (!singleton) {
    singleton = (async () => {
      if (typeof indexedDB === "undefined") return new MemStore();
      try {
        return new IDBStore(await openIDB());
      } catch {
        return new MemStore();
      }
    })();
  }
  return singleton;
}
