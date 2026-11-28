# -*- coding: utf-8 -*-
"""Keep 数据源：账号密码登录 → Bearer token → 运动记录摘要。

Keep 没有面向个人的开放接口（开放平台要企业实名 + 审核），这里走的是 App
的私有 API `api.gotokeep.com`，和高驰的 Training Hub 是同一类做法：
登录一次拿 token，之后带着 `Authorization: Bearer ...` 取数据。

凭据与续期
----------
`data/keep_auth.json` 里的手机号/密码/token 整块用 `secretstore` 加密
（Windows 是 DPAPI，绑定当前用户，换机器解不开）。没有系统加密的平台上
只存 token、不落密码，过期就要求重新登录；安卓侧密码由 Kotlin Keystore
保管，调用时传进来，不经过这个文件。

token 是短效的，接口一旦回 401/403 就自动用存着的账密重登一次并重试，
调用方只会看到 `relogged=True`。

只取摘要，不解轨迹
------------------
Keep 的 `geoPoints` / `heartRates` 是 base64 → AES-CBC → gzip 的多层密文，
密钥来自第三方逆向。写进仓库既不稳妥也没必要：第一版只取运动摘要
（开始时间、距离、时长、平均心率、卡路里），活动图按「无轨迹」降级。
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from . import secretstore

BASE = "https://api.gotokeep.com"
LOGIN_API = "/v1.1/users/login"
STATS_API = "/pd/v3/stats/detail"
# 统计在 **v3**，单条详情在 **v2** —— 这是 2026-11-27 实测出来的：两处都写 v3 时，
# `/pd/v3/runninglog/<id>` 是个不存在的路由（Spring 回 404 "No message available"），
# 而 `/pd/v2/runninglog/<id>`、`/pd/v2/cyclinglog/…`、`/pd/v2/hikinglog/…` 都回 401
# （路由在、要登录）。表现就是「同步成功但永远是 0 条」。
LOG_API = "/pd/v2/{kind}log/{run_id}"

UA = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36 Keep/8.4.0")

# Keep 的 token 没有公开有效期，保守按 6 小时算；到期前主动重登，
# 避免每次同步都先撞一次 401。
TOKEN_TTL = 6 * 3600
PAGE_SLEEP = 0.6
MAX_PAGES = 40

TYPE_MAP = {
    "outdoorrunning": "running",
    "indoorrunning": "treadmill_running",
    "outdoorcycling": "cycling",
    "indoorcycling": "indoor_cycling",
    "outdoorwalking": "walking",
    "indoorwalking": "walking",
    "mountaineering": "hiking",
}
TYPE_CN = {
    "running": "跑步",
    "treadmill_running": "跑步机",
    "cycling": "骑行",
    "indoor_cycling": "室内骑行",
    "walking": "健走",
    "hiking": "徒步",
    "other": "运动",
}


class KeepError(Exception):
    pass


class KeepAuthError(KeepError):
    pass


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f


def _secs(v) -> float | None:
    """Keep 的时间戳有毫秒、厘秒两种写法，按数量级归一化到秒。"""
    t = _num(v)
    if t is None:
        return None
    if t > 1e12:
        t /= 1000
    elif t > 1e10:
        t /= 100
    if t < 1e8:
        return None
    return t


class KeepCloud:
    """一个 Keep 账号的会话；用法与 `CorosCloud` 保持一致。"""

    def __init__(self, home: Path | str):
        self.home = Path(home)
        self.auth_path = self.home / "data" / "keep_auth.json"
        self.mobile = ""
        self.password = ""
        self.token = ""
        self.token_at = 0.0
        self.device_id = ""
        self.user_id = ""
        self.relogged = False
        # 详情接口不可用时的降级说明（拿列表里的 stats 摘要凑），给上层拼提示用
        self.notice = ""

    # ---------------- 凭据 ----------------
    def load(self) -> bool:
        try:
            d = json.loads(self.auth_path.read_text(encoding="utf-8"))
        except Exception:
            return False
        if isinstance(d.get("enc"), str):
            try:
                d = json.loads(secretstore.unprotect(d["enc"]))
            except Exception:
                return False
        self.mobile = str(d.get("mobile") or "")
        self.password = str(d.get("password") or "")
        self.token = str(d.get("token") or "")
        self.token_at = _num(d.get("token_at")) or 0.0
        self.device_id = str(d.get("device_id") or "")
        self.user_id = str(d.get("user_id") or "")
        return bool(self.token or (self.mobile and self.password))

    def save(self) -> None:
        self.auth_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "mobile": self.mobile,
            "password": self.password,
            "token": self.token,
            "token_at": self.token_at,
            "device_id": self.device_id,
            "user_id": self.user_id,
        }
        if secretstore.available() and (self.mobile or self.password):
            body = {"v": 1, "enc": secretstore.protect(
                json.dumps(payload, ensure_ascii=False))}
        else:
            # 没有系统加密就不落密码：只留 token，过期让用户重登
            payload.pop("password", None)
            body = {"v": 1, **payload}
        self.auth_path.write_text(json.dumps(body, ensure_ascii=False, indent=2),
                                  encoding="utf-8")
        try:
            self.auth_path.chmod(0o600)
        except OSError:
            pass

    def clear(self) -> None:
        try:
            self.auth_path.unlink()
        except OSError:
            pass

    # ---------------- HTTP ----------------
    def _headers(self) -> dict:
        h = {"Accept": "application/json", "User-Agent": UA}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _req(self, method: str, path: str, *, params: dict | None = None,
             form: dict | None = None, _retry: bool = True) -> dict:
        url = BASE + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = None
        headers = self._headers()
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded;charset=utf-8"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                text = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403) and _retry:
                self._relogin()
                return self._req(method, path, params=params, form=form, _retry=False)
            if e.code == 404:
                # Spring 的 404 体（timestamp/status/path）对用户零信息量，
                # 真正有用的是「哪个路由没了」——接口改版时一眼能看出来。
                raise KeepError(f"接口不存在（HTTP 404）：{path}") from None
            raw = e.read().decode("utf-8", "replace")
            self._dump(f"{method} {url}\nHTTP {e.code}\n{raw[:2000]}")
            # Spring 的错误体里只有 `message` 对人有意义（缺哪个参数、哪个字段
            # 转不过去）。整块糊上去，手机上的 Toast 两行就截断了（2026-11-28）。
            hint = ""
            try:
                j = json.loads(raw)
                if isinstance(j, dict):
                    hint = str(j.get("message") or j.get("error") or "")
            except ValueError:
                pass
            raise KeepError(f"Keep 接口 HTTP {e.code}：{(hint or raw)[:160]}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise KeepError(f"连不上 Keep 服务器：{type(e).__name__}: {e}") from None
        try:
            out = json.loads(text)
        except json.JSONDecodeError:
            raise KeepError(f"Keep 返回的不是 JSON（可能改版）：{text[:160]}") from None
        if isinstance(out, dict) and out.get("ok") is False:
            if _retry and str(out.get("errorCode")) in ("401", "403", "1001"):
                self._relogin()
                return self._req(method, path, params=params, form=form, _retry=False)
            msg = out.get("message") or out.get("errorCode") or "未知错误"
            raise KeepError(f"Keep 返回错误：{msg}")
        return out

    def _dump(self, text: str) -> None:
        """把最近一次失败的完整报文落到 data/keep_error.txt。

        手机上的 Toast 只有两行，Spring 那句「Required request parameter 'date'
        …」正好在第三行。写盘是给排查留的；失败也不影响同步。
        """
        try:
            (Path(self.home) / "data").mkdir(parents=True, exist_ok=True)
            (Path(self.home) / "data" / "keep_error.txt").write_text(
                time.strftime("%Y-%m-%d %H:%M:%S\n") + text + "\n",
                encoding="utf-8")
        except OSError:
            pass

    # ---------------- 登录 ----------------
    def login(self, mobile: str, password: str) -> dict:
        mobile, password = (mobile or "").strip(), password or ""
        if not mobile or not password:
            raise KeepAuthError("Keep 账号和密码都要填")
        if not self.device_id:
            self.device_id = uuid.uuid4().hex
        r = self._req("POST", LOGIN_API, form={
            "mobile": mobile,
            "password": password,
            "deviceId": self.device_id,
            "platform": "web",
        }, _retry=False)
        data = r.get("data") or {}
        token = data.get("token") or data.get("accessToken") or ""
        if not token:
            raise KeepAuthError("Keep 登录没有返回 token，账号或密码可能不对")
        self.mobile = mobile
        self.password = password
        self.token = token
        self.token_at = time.time()
        user = data.get("user") or {}
        self.user_id = str(data.get("userId") or user.get("_id") or "")
        self.save()
        return {"user_id": self.user_id, "token": token}

    def _relogin(self) -> None:
        if not (self.mobile and self.password):
            raise KeepAuthError("Keep 登录已过期，请重新登录")
        self.login(self.mobile, self.password)
        self.relogged = True

    def ensure_token(self) -> None:
        if self.token and time.time() - self.token_at < TOKEN_TTL:
            return
        if self.mobile and self.password:
            self._relogin()
            return
        if self.token:
            return
        raise KeepAuthError("还没登录 Keep 账号")

    # ---------------- 数据 ----------------
    def _detail(self, kind: str, stats_id: str, date: str = "") -> dict:
        """单条详情。`date` 是这条记录的日期（yyyyMMdd）。

        v2 的日志路由是按日期分片的，不带 `date` 会 400（Spring 报缺必填参数，
        2026-11-28 用户第一次真机同步撞上的就是这个）。带错了也只是查不到，
        调用方会退回「用列表里的 stats 摘要」，不会整条丢。
        """
        run_id = stats_id.split("_")[1] if "_" in stats_id else stats_id
        params = {"date": date} if date else None
        r = self._req("GET", LOG_API.format(kind=kind, run_id=run_id),
                      params=params)
        return r.get("data") or {}

    def activities(self, days: int = 30, cap: int = 0) -> list[dict]:
        """最近 `days` 天的运动摘要（无轨迹、无分圈）。

        `cap` 是条数上限（0 = 不限）。首次连接要补一年历史时用它兜住耗时：
        每条记录都要单独请求一次详情，一年几百条会把手机拖在那儿转圈。
        """
        self.ensure_token()
        cutoff = time.time() - max(1, int(days)) * 86400
        out: list[dict] = []
        # 取不到记录时**必须说为什么**。以前这两处 `except KeepError: break/continue`
        # 把接口改版、路由 404 全吞了，用户只看到「同步完成：Keep 0 条」，查不出原因。
        errs: list[str] = []
        # 详情有两种形状（带 date / 不带）。第一次失败时两种都试一遍，记住能用
        # 的那种；都不行就**关掉详情通道**——拿几百次请求去撞一个坏路由，只会让
        # 同步转得更久，还多撞几次风控。关掉之后仍用列表里的 stats 出摘要。
        detail_mode = "date"
        degraded = 0
        for kind in ("running", "hiking", "cycling"):
            if cap and len(out) >= cap:
                break
            last, pages = 0, 0
            while True:
                try:
                    r = self._req("GET", STATS_API, params={
                        "dateUnit": "all", "type": kind, "lastDate": last})
                except KeepAuthError:
                    raise
                except KeepError as e:
                    errs.append(f"{kind} 列表：{e}")
                    break
                data = r.get("data") or {}
                records = data.get("records") or []
                oldest = None
                for rec in records:
                    for log in rec.get("logs") or []:
                        st = log.get("stats") or {}
                        sid = str(st.get("id") or "")
                        if not sid or st.get("isDoubtful"):
                            continue
                        t = _secs(st.get("startTime"))
                        if t:
                            oldest = t if oldest is None else min(oldest, t)
                            if t < cutoff:
                                continue
                        day = (time.strftime("%Y%m%d", time.localtime(t))
                               if t else "")
                        d, row = {}, None
                        if detail_mode:
                            order = [detail_mode]
                            if detail_mode == "date" and day:
                                order.append("plain")     # 先按新形状，再退一步
                            last_err = None
                            for mode in order:
                                try:
                                    d = self._detail(
                                        kind, sid, day if mode == "date" else "")
                                    row = parse(d, sid)
                                    detail_mode = mode    # 记住能用的形状
                                    last_err = None
                                    break
                                except KeepAuthError:
                                    raise
                                except KeepError as e:
                                    last_err, d, row = e, {}, None
                            if last_err is not None:
                                detail_mode = ""      # 详情通道熔断
                                if len(errs) < 3:
                                    errs.append(f"{kind} 详情：{last_err}")
                        if row:
                            out.append(row)
                            continue
                        # 详情没用上（路由改版 / 字段缺）：列表接口的 stats 里常常
                        # 已经带 distance/duration/startTime，够写一条摘要。
                        # 少心率、卡路里，但「有记录」比「0 条」有用得多。
                        if st:
                            row = parse(st, sid)
                            if row:
                                degraded += 1
                                out.append(row)
                                continue
                        # 到这里：详情没给出可用字段、stats 也没凑出摘要。
                        # 把**真实键名**带出去——「duration 改名了」和「路由换了」
                        # 是两种病，键名一眼能分开。详情是空的就报 stats 的键，
                        # 这样下次连改版的形状都不用猜。
                        src = d if d else (st or {})
                        if len(errs) < 3:
                            errs.append(f"{kind} 字段对不上："
                                        f"{','.join(sorted(src)[:6]) or '空'}")
                if cap and len(out) >= cap:
                    break
                last = data.get("lastTimestamp") or 0
                pages += 1
                if not last or pages >= MAX_PAGES:
                    break
                if oldest is not None and oldest < cutoff:
                    break
                time.sleep(PAGE_SLEEP)
        # 同一 id 只留一条（不同运动类型接口偶有交叉）
        seen, uniq = set(), []
        for r in out:
            if r["activity_id"] in seen:
                continue
            seen.add(r["activity_id"])
            uniq.append(r)
        uniq.sort(key=lambda r: r.get("start_ts") or "", reverse=True)
        if degraded:
            self.notice = (f"{degraded} 条只有摘要（详情接口不可用，"
                           f"缺心率和卡路里）")
        if not uniq and errs:
            # 一条都没拿到、又确实出过错 —— 这时候回「0 条」是骗人
            raise KeepError("没取到任何记录 · " + errs[0])
        return uniq


def parse(detail: dict, stats_id: str) -> dict | None:
    """Keep 详情 → activities 行。缺时长/距离的直接丢（室内拉伸、课程记录）。"""
    if not isinstance(detail, dict):
        return None
    # v2 详情有的版本把字段套在 `stats` 里，也有把 distance 写全称的；
    # 两种形状都认，免得「接口没坏、字段名换了」又变成静默 0 条。
    if isinstance(detail.get("stats"), dict):
        detail = {**detail, **detail["stats"]}
    start = _secs(detail.get("startTime") or detail.get("startTimestamp"))
    dur = _num(detail.get("duration") or detail.get("durationSeconds"))
    dist = _num(detail.get("distance") or detail.get("distanceMeters"))
    if not start or not dur or not dist or dist < 200:
        return None
    local = time.localtime(start)
    dtype = str(detail.get("dataType") or "").strip()
    typ = TYPE_MAP.get(dtype.lower(), "other")
    hr = detail.get("heartRate") or {}
    avg_hr = _num(hr.get("averageHeartRate") or hr.get("avgHeartRate"))
    if avg_hr is not None and avg_hr < 0:
        avg_hr = None
    run_id = stats_id.split("_")[1] if "_" in stats_id else stats_id
    return {
        "activity_id": f"keep_{run_id}",
        "date": time.strftime("%Y-%m-%d", local),
        "start_ts": time.strftime("%Y-%m-%d %H:%M:%S", local),
        "type": typ,
        "name": f"Keep {TYPE_CN.get(typ, '运动')}",
        "duration_s": dur,
        "distance_m": dist,
        "avg_hr": avg_hr,
        "max_hr": None,
        "calories": _num(detail.get("calorie") or detail.get("calories")),
        "load": None,
        "aerobic_te": None,
        "anaerobic_te": None,
        "pace_s_km": (dur / (dist / 1000.0)) if dist else None,
        "ascent": None,
        "raw": json.dumps(detail, ensure_ascii=False)[:20000],
        "source": "keep",
    }


def _prompt(text: str, secret: bool = False) -> str:
    if secret:
        import getpass

        try:
            return getpass.getpass(text)
        except Exception:
            pass
    return input(text).strip()


def cli(args, home: Path | str, db) -> int:
    """命令行入口。主体放在这里，`cli.py` 只留薄包装（它有行数上限）。"""
    act = (getattr(args, "action", None) or "status").lower()
    cloud = KeepCloud(home)

    if act == "logout":
        cloud.clear()
        print("√ 已删除 data/keep_auth.json")
        return 0

    if act == "login":
        mobile = getattr(args, "user", None) or _prompt("Keep 手机号: ")
        pwd = getattr(args, "password", None) or _prompt(
            "密码（输入时不显示）: ", secret=True)
        print("→ 登录 Keep…", flush=True)
        try:
            r = cloud.login(mobile, pwd)
        except KeepError as e:
            print(f"× {e}")
            return 2
        print(f"√ 登录成功（userId={r['user_id']}），"
              f"凭据已加密存 data/keep_auth.json")
        return 0

    if not cloud.load():
        print("× 还没登录 Keep 账号 → run.bat keep login")
        return 2
    print(f"√ 已登录（{cloud.mobile or '凭据已保存'}）")

    if act == "sync":
        from .store import Store

        store = Store(db)
        try:
            r = sync(store, home, days=getattr(args, "days", 30) or 30,
                     mobile=getattr(args, "user", "") or "",
                     password=getattr(args, "password", "") or "")
        except KeepError as e:
            print(f"× 同步失败：{e}")
            return 2
        finally:
            store.conn.close()
        tail = "（已静默重登）" if r.get("relogged") else ""
        print(f"√ 最近 {r['days']} 天：运动 {r['activities']} 条{tail}")
    return 0


def register(sub, home: Path | str, db) -> None:
    """把 `keep` 子命令挂到参数解析器上（cli.py 只留一行调用）。"""
    q = sub.add_parser("keep", help="Keep：登录 / 状态 / 同步（运动记录摘要）")
    q.add_argument("action", nargs="?", default="status",
                   choices=["login", "status", "sync", "logout"])
    q.add_argument("--user", help="Keep 手机号（sync 时带上可自动重登）")
    q.add_argument("--password", help="密码（不推荐写在命令行历史里）")
    q.add_argument("--days", type=int, default=30, help="同步回溯天数，默认 30")
    q.set_defaults(func=lambda a: cli(a, home, db))


def sync(store, home: Path | str, days: int = 30, mobile: str = "",
         password: str = "") -> dict:
    """拉取并写入 activities。返回统计信息，失败抛 KeepError。"""
    cloud = KeepCloud(home)
    cloud.load()
    if mobile and password:
        # 安卓每次同步都会把 Keystore 里的账密传进来：token 还新鲜就直接复用，
        # 不要每次都撞登录（频繁登录最容易触发风控）；401 时再自动重登。
        if not (cloud.token and time.time() - cloud.token_at < TOKEN_TTL):
            cloud.login(mobile, password)
        else:
            cloud.mobile, cloud.password = mobile.strip(), password
    rows = cloud.activities(days)
    if not rows and not store.get_meta("last_sync_keep") and days < 365:
        # 首次连接只拉最近 30 天，历史页就是一片空白——用户会当成「同步坏了」。
        # 空的时候补一年，上限 120 条兜住耗时（详情要一条一请求）。
        rows = cloud.activities(365, cap=120)
    for r in rows:
        store.upsert_activity(r)
    store.set_meta("last_sync_keep", time.strftime("%Y-%m-%d %H:%M"))
    return {"activities": len(rows), "days": days,
            "relogged": bool(cloud.relogged),
            "notice": cloud.notice,
            "first": rows[-1]["date"] if rows else "",
            "last": rows[0]["date"] if rows else ""}
