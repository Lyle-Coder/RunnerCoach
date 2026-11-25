/** 导出产物：`GET /api/v1/files`、`POST /api/v1/files/delete`。
 *
 * 只在那台手机上（App 的本机服务）有这批文件，云端如实回 501——所以这里也把
 * 「为什么没有」原样抛给页面，页面不去猜。
 */
import { getJSON, postJSON } from "./client";

export interface OutFile {
  name: string;
  title: string;
  group: string;
  kind: string;
  size: number;
  size_text: string;
  mtime: number;
  at: string;
}

export interface FilesData {
  ok: boolean;
  items: OutFile[];
}

export function fetchFiles(): Promise<FilesData> {
  return getJSON<FilesData>("/api/v1/files");
}

export interface DeleteResult {
  ok: boolean;
  removed: string[];
  skipped: string[];
  freed: number;
}

export function deleteFiles(names: string[]): Promise<DeleteResult> {
  return postJSON<DeleteResult>("/api/v1/files/delete", { names }, 15_000);
}

/** 产物在浏览器里的地址。
 *
 * App 里那台本地服务把 `output/` 当成站点根，所以 `/文件名` 就是文件本身。
 * 名字要 encode：产物里有中文和空格，不编码会被当成两个参数。
 */
export function fileURL(name: string): string {
  return "/" + encodeURIComponent(name);
}
