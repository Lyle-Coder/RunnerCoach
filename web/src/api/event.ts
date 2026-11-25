/** 备赛（`/next/event`）：赛事列表 + 概览 + 检查点余量 + 补给。
 *
 * 只读本机 `events/<slug>/*.json`。轨迹地图、赛事资料、GPX 导入这些重活仍在
 * 旧页（`/event?slug=…&legacy=1`），这一层先把「赛前天天要看的东西」搬过来：
 * 还有几天、目标成绩、每个 CP 的关门余量、这一场要吃多少。
 */
import { getJSON, postJSON } from "./client";

export interface EventBrief {
  slug: string;
  name: string;
  short: string;
  date: string;
  days: number;
  status: string;
  status_cn: string;
  distance_km: number;
  ascent_m: number;
  done: boolean;
}

export interface EventDetail extends Omit<EventBrief, "done"> {
  start_time: string;
  venue: string;
  notes: string;
  duration_h: number | null;
  goal_s: number;
  goal_text: string;
  priority: string;
  role: string;
  has_course: boolean;
  cps: number;
  cutoffs: number;
  gear_done: number;
  gear_total: number;
  gear_missing: string[];
}

export interface CpRow {
  idx: number;
  name: string;
  km: number;
  dplus: number;
  cutoff: string;
  /** 可编辑的原始关门（"08:05"）；`cutoff` 那份是带日期的给人看的 */
  cutoff_in: string;
  arrive: string;
  margin_s: number | null;
  margin_text: string;
  level: "ok" | "warn" | "bad" | "none";
  dropbag: boolean;
  finish: boolean;
  features: string[];
}

export interface CourseMeta {
  provenance: { source: string; at: string; by: string; pending: number };
  issues: { level: "error" | "warn"; msg: string }[];
  /** 起跑之后不能增删（编号会挪，已记录的到达时间会挂错点） */
  can_edit_structure: boolean;
  distance_km: number;
  duration_h: number | null;
  start_time: string;
  cutoffs: number;
  points: number;
}

export interface FuelRow {
  idx: number;
  name: string;
  km: number;
  leg_h: number;
  carb_g: number;
  carry_g: number;
  carb_station_g: number;
  fluid_ml: number;
  carry_ml: number;
  sodium_mg: number;
  gels: number;
  stop_min: number;
  dropbag: boolean;
  night: boolean;
  warn: string[];
}

export interface FuelCfg {
  carb_g_h: number;
  fluid_ml_h: number;
  sodium_mg_h: number;
  carry_ratio: number;
  carry_ml: number;
  stop_min: number;
  dropbag_stop_min: number;
}

/** 假设 + 允许范围：范围来自 `event.FUEL_LIMITS`，页面拿它渲染 min/max */
export interface FuelEdit {
  cfg: FuelCfg;
  limits: Record<keyof FuelCfg, [number, number]>;
}

export interface FuelTotals {
  hours?: number;
  carb_g?: number;
  fluid_l?: number;
  sodium_mg?: number;
  gels?: number;
}

export interface TripRow {
  at: string;
  label: string;
  kind: string;
  days: number;
  place: string;
  manual: boolean;
  booked: boolean;
  source: string;
  /** 手填行程在 trip.json 里的下标；资料里认出来的那条是 null（不能删/定位） */
  idx: number | null;
  /** 有没有落到坐标上（落到才会在赛道图上打点） */
  pinned: boolean;
}

export interface BookingRow {
  kind: string;
  label: string;
  due: string;
  days: number;
  lead: number;
  booked: boolean;
  auto: boolean;
  reason: string;
  overdue: boolean;
}

export interface GearRow {
  idx: number;
  done: boolean;
  text: string;
}

export interface DocItem {
  idx: number | null;
  locked: boolean;
  kind: string;
  title: string;
  kind_cn: string;
  body: string;
  url: string;
  at: string;
}

export interface DocFile {
  name: string;
  ext: string;
  size_text: string;
  at: string;
  url: string;
}

export interface EventHome {
  ok: boolean;
  today: string;
  events: EventBrief[];
  slug?: string;
  event?: EventDetail;
  rows: CpRow[];
  trips: TripRow[];
  bookings: BookingRow[];
  gear: { items: GearRow[]; done: number; total: number };
  docs: {
    items: DocItem[];
    files: DocFile[];
    kinds: { id: string; label: string }[];
    accept: string[];
  };
  course: CourseMeta;
  fuel: {
    rows: FuelRow[];
    totals: FuelTotals;
    cfg: Record<string, number>;
    edit: FuelEdit;
  };
  race: RaceState;
  goal_range: { lo_h: number; hi_h: number };
  note: string;
  empty?: boolean;
  error?: string;
}

export interface RaceRow {
  idx: number;
  name: string;
  km: number;
  done: boolean;
  dropbag: boolean;
  /** 都是「MM-DD HH:MM」；没值给空串 */
  planned: string;
  actual: string;
  projected: string;
  cutoff: string;
  margin_s: number | null;
  margin_text: string;
  level: "ok" | "warn" | "bad" | "none";
  delta_s: number;
}

export interface RaceState {
  /** 赛前 3 天之前不显示这张卡（服务端判的） */
  visible: boolean;
  state: "pre" | "racing" | "finished";
  start: string;
  finished: string;
  total_text: string;
  elapsed_s: number;
  elapsed_text: string;
  passed: number;
  total: number;
  delay_s: number;
  delay_text: string;
  /** null = 目标已保不住；>1 = 要提速 */
  req_factor: number | null;
  warn: string;
  rows: RaceRow[];
}

export function fetchEvent(slug?: string): Promise<EventHome> {
  return getJSON<EventHome>(
    `/api/v1/event${slug ? `?slug=${encodeURIComponent(slug)}` : ""}`,
  );
}

export interface GoalReply {
  ok: boolean;
  data?: { slug: string; goal_s: number; goal_text: string };
  error?: string;
}

export function setGoal(slug: string, goalH: number): Promise<GoalReply> {
  return postJSON<GoalReply>("/api/v1/event/goal", { slug, goal_h: goalH });
}

export interface ActReply {
  ok: boolean;
  data?: Record<string, unknown>;
  error?: string;
}

/** 勾选强制装备。`idx` 是清单里的第几项（不含说明行）。 */
export function setGear(slug: string, idx: number, done: boolean): Promise<ActReply> {
  return postJSON<ActReply>("/api/v1/event/gear", { slug, idx, done });
}

/** 标「已订 / 不用提醒」（done=true）或「仍需提醒」（done=false）。 */
export function setBooking(
  slug: string,
  kind: string,
  done: boolean,
): Promise<ActReply> {
  return postJSON<ActReply>("/api/v1/event/booking", { slug, kind, done });
}

export interface DocsPayload {
  items: DocItem[];
  files: DocFile[];
  kinds: { id: string; label: string }[];
  accept: string[];
}

export interface DocsReply {
  ok: boolean;
  data?: DocsPayload;
  error?: string;
}

/** 加一条文字资料（规则 / 领物 / 官网链接…）。 */
export function addDoc(
  slug: string,
  doc: { kind: string; title: string; body: string; url: string },
): Promise<DocsReply> {
  return postJSON<DocsReply>("/api/v1/event/doc", { slug, act: "add", ...doc });
}

export function editDoc(
  slug: string,
  idx: number,
  doc: { title: string; body: string; url: string },
): Promise<DocsReply> {
  return postJSON<DocsReply>("/api/v1/event/doc", { slug, act: "edit", idx, ...doc });
}

/** 删一条资料。`idx` 必须是服务端给的原始下标（不是列表里的第几个）。 */
export function delDoc(slug: string, idx: number): Promise<DocsReply> {
  return postJSON<DocsReply>("/api/v1/event/doc", { slug, act: "del", idx });
}

export function delFile(slug: string, name: string): Promise<DocsReply> {
  return postJSON<DocsReply>("/api/v1/event/file", { slug, act: "del", name });
}

/** 传附件：`data` 是 base64（不带 dataURL 前缀）。 */
export function uploadFile(
  slug: string,
  name: string,
  data: string,
): Promise<{ ok: boolean; error?: string; data?: { docs: DocsPayload } }> {
  // 20 MB 原文件 base64 之后约 27 MB，超时要给够
  return postJSON("/api/v1/event/attach", { slug, name, data }, 180_000);
}

/** 读成本地 base64（不带前缀）。附件不压缩：规程 PDF 压缩只会更糟。 */
export function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onerror = () => reject(new Error("这个文件读不出来"));
    fr.onload = () => {
      const s = String(fr.result || "");
      resolve(s.slice(s.indexOf(",") + 1));
    };
    fr.readAsDataURL(file);
  });
}

/* ---------------------------------------------------------------- 赛道轨迹 */

export interface TrackPin {
  kind: "start" | "end" | "stay";
  label: string;
  name: string;
  lat: number;
  lon: number;
  x: number;
  y: number;
  /** 高德导航（GCJ 已转好）：App 里发原生 Intent，浏览器里开网页 */
  nav_url?: string;
  nav_act?: string;
  view_url?: string;
  view_act?: string;
}

export interface TrackMap {
  w: number;
  h: number;
  /** 底图；没配高德密钥、或取景失败时是 null，只剩矢量轨迹 */
  img: { url: string; w: number; h: number; s: number; tx: number; ty: number } | null;
  /** 已经算好的 SVG 折线（720×360 画幅） */
  path: string;
  pins: TrackPin[];
}

export interface TrackCmpRow {
  idx: number;
  name: string;
  km_official: number;
  km_gpx: number;
  d_km: number;
  level: "ok" | "warn" | "bad";
}

export interface TrackHome {
  ok: boolean;
  has: boolean;
  slug: string;
  km?: number;
  ascent?: number;
  descent?: number;
  points?: number;
  min_ele?: number;
  max_ele?: number;
  tick_km?: number;
  profile?: [number, number][];
  waypoints?: number;
  compare?: TrackCmpRow[];
  same_course?: boolean;
  unmatched?: string[];
  vs?: { km: number | null; up: number | null; off: boolean; edition: string };
  map?: TrackMap;
  note?: string;
  error?: string;
}

/** 轨迹是慢块（可能要取底图），单独拉，页面先出骨架屏。 */
export function fetchTrack(slug?: string): Promise<TrackHome> {
  return getJSON<TrackHome>(
    `/api/v1/event/track${slug ? `?slug=${encodeURIComponent(slug)}` : ""}`,
  );
}

export interface TrackReply {
  ok: boolean;
  data?: TrackHome;
  error?: string;
}

/** 导入 / 换一条 GPX。解析在服务端，失败会原话返回（点太少、不是轨迹…）。 */
export function importGpx(
  slug: string,
  name: string,
  data: string,
): Promise<TrackReply> {
  // 几十 MB 的轨迹要走 base64，超时给够；解析本身也要几百毫秒
  return postJSON<TrackReply>("/api/v1/event/gpx", { slug, name, data }, 180_000);
}

/** 清空轨迹：GPX 与统计一起删，回到「未导入」。 */
export function clearGpx(slug: string): Promise<TrackReply> {
  return postJSON<TrackReply>("/api/v1/event/gpx_del", { slug });
}


/* ---------------------------------------------------------------- 检查点表 */

export interface CpReply {
  ok: boolean;
  data?: { msg: string; points?: number; changed?: number };
  error?: string;
}

/** 保存改过的里程与关门。服务端只写真正变了的格，其余保留原来源标记。 */
export function saveCps(
  slug: string,
  rows: { idx: number; km: string; cutoff: string }[],
): Promise<CpReply> {
  return postJSON<CpReply>("/api/v1/event/cp", { slug, act: "save", rows });
}

/** 加一个检查点（会按里程重排编号，只在起跑前允许）。 */
export function addCp(
  slug: string,
  cp: { name: string; km: string; cutoff: string },
): Promise<CpReply> {
  return postJSON<CpReply>("/api/v1/event/cp", { slug, act: "add", ...cp });
}

export function delCp(slug: string, idx: number): Promise<CpReply> {
  return postJSON<CpReply>("/api/v1/event/cp", { slug, act: "del", idx });
}

/** 粘贴规程表格文字：整表替换，校验不过一个字节都不写。 */
export function importCpsText(slug: string, text: string): Promise<CpReply> {
  return postJSON<CpReply>("/api/v1/event/cp", { slug, act: "text", text });
}

/** 沿用另一场（通常是上一届）的赛道。每段会标上「沿用」来源，等你核对。 */
export function importCpsFromPrev(
  slug: string,
  from: string,
): Promise<CpReply> {
  return postJSON<CpReply>("/api/v1/event/cp", { slug, act: "prev", from });
}

export interface OcrReply extends CpReply {
  /** 模型侧的错误分类（off / config / auth / quota / rate / net…），给 AiError 用 */
  kind?: string;
}

/** 检查点表截图 → CP 行。要模型看图，给足 120 秒。 */
export function ocrCps(
  slug: string,
  image: string,
  mime: string,
): Promise<OcrReply> {
  return postJSON<OcrReply>(
    "/api/v1/event/cp_ocr",
    { slug, image, mime },
    120_000,
  );
}

/* ---------------------------------------------------------------- 赛况与补给 */

export type RaceAct = "start" | "pass" | "unpass" | "finish" | "reset";

export interface RaceReply {
  ok: boolean;
  data?: RaceState;
  error?: string;
}

/** 打一个点。`pass` 记当前时间，`unpass` 撤销，`reset` 清空（要二次确认）。 */
export function setRace(
  slug: string,
  act: RaceAct,
  idx?: number,
): Promise<RaceReply> {
  return postJSON<RaceReply>("/api/v1/event/race", { slug, act, idx });
}

export interface FuelReply {
  ok: boolean;
  data?: { msg: string; cfg: FuelEdit; totals: FuelTotals };
  error?: string;
}

/** 存补给假设。范围校验在服务端，越界会原话返回。 */
export function saveFuel(
  slug: string,
  cfg: Partial<FuelCfg>,
): Promise<FuelReply> {
  return postJSON<FuelReply>("/api/v1/event/fuel", { slug, ...cfg });
}

/* ---------------------------------------------------------------- 行程与装备 */

export interface TripReply {
  ok: boolean;
  data?: { msg: string; trips: TripRow[]; bookings: BookingRow[] };
  error?: string;
}

/** 加一条行程。`place` 填了会顺便解析坐标（要联网，慢一点）。 */
export function addTrip(
  slug: string,
  t: { kind: string; at: string; label: string; place: string },
): Promise<TripReply> {
  // 地址解析走高德 Web 服务，给 20 秒：超时不代表没存，服务端先存文字再定位
  return postJSON<TripReply>("/api/v1/event/trip", { slug, act: "add", ...t }, 20_000);
}

/** 补/改地点并重新定位。第一次没认出地址时用，不用删了重加。 */
export function geoTrip(
  slug: string,
  idx: number,
  place: string,
): Promise<TripReply> {
  return postJSON<TripReply>("/api/v1/event/trip", { slug, act: "geo", idx, place }, 20_000);
}

export function delTrip(slug: string, idx: number): Promise<TripReply> {
  return postJSON<TripReply>("/api/v1/event/trip", { slug, act: "del", idx });
}

export interface GearReply {
  ok: boolean;
  data?: {
    msg: string;
    items: GearRow[];
    done: number;
    total: number;
    missing: string[];
  };
  error?: string;
}

/** 加一条强制装备（写进 gear.md 的最后一条勾选项之后）。 */
export function addGear(slug: string, text: string): Promise<GearReply> {
  return postJSON<GearReply>("/api/v1/event/gear_add", { slug, text });
}

/** 删一条。`idx` 是第几个勾选项（不是文件第几行）。 */
export function delGear(slug: string, idx: number): Promise<GearReply> {
  return postJSON<GearReply>("/api/v1/event/gear_del", { slug, idx });
}

/* ---------------------------------------------------------------- 赛事设置 / 新建 */

export interface MetaReply {
  ok: boolean;
  data?: {
    slug: string;
    status: string;
    status_cn: string;
    start_time: string;
    days: number;
    msg: string;
  };
  error?: string;
}

/** 改状态 / 起跑时间。没传的那一项不动（校验在 `event.set_target`）。 */
export function saveEventMeta(
  slug: string,
  m: { status?: string; start_time?: string },
): Promise<MetaReply> {
  return postJSON<MetaReply>("/api/v1/event/meta", { slug, ...m });
}

export interface NewEventReply {
  ok: boolean;
  data?: { slug: string; name: string; msg: string };
  error?: string;
}

/** 新建赛事。只要求名字 + 日期 + 距离，目标成绩与关门由服务端给初值。 */
export function createEvent(p: {
  name: string;
  date: string;
  distance_km: string;
  ascent_m: string;
  start_time: string;
  priority: string;
  kind: string;
}): Promise<NewEventReply> {
  return postJSON<NewEventReply>("/api/v1/event/new", p);
}

export interface DeleteReply {
  ok: boolean;
  data?: { slug: string; msg: string };
  error?: string;
}

/** 删一整场（连目录、CP 表、资料、附件）。不可逆，`confirm` 必须等于 slug。 */
export function deleteEvent(slug: string): Promise<DeleteReply> {
  return postJSON<DeleteReply>("/api/v1/event/delete", { slug, confirm: slug });
}
