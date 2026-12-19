# -*- coding: utf-8 -*-
"""佳明**官方**个人 API：一个长期 key 换 24 小时 Bearer token，只读拉数据。

和 `auth.py` 那条路的区别（也是这个模块存在的理由）
--------------------------------------------------
`auth.py` 走的是**网页会话**：浏览器登录拿 `JWT_WEB`，两小时过期，续期要过
Cloudflare 的门户，所以必须周期性让人重新登录。这条是佳明 2026-10 重新开放
的 Personal API：几十天到一年的 key，自己换 24 小时 token，不需要密码、
不需要人机验证、也不违反条款。代价是**只读**，而且没有 Training/Courses
（写训练计划到手表仍然只能走网页那条路）。

一份 key 只属于一个人，且佳明只在生成时显示一次——所以这里只做「粘贴保存」，
不做「帮你从官网拉」：读那个页面本身又需要登录会话，等于绕回原来的问题。
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import secretstore
from .client import GarminCNClient

# 国区与国际区各一套（域名不同，路径一样）。用哪套由 key 所在区域决定，
# 这里先按国区；国际区留常量，接的时候改一处就够。
TOKEN_URL_CN = ("https://personal.connectapi.garmin.cn"
                "/personalapitoken-service/personal-api/personal-api-key/token")
TOKEN_URL_INTL = ("https://personal.connectapi.garmin.com"
                  "/personalapitoken-service/personal-api/personal-api-key/token")
# 数据面**必须是 personal.* 这个域名**。personal 令牌是发给
# `personal.connectapi` 的，拿去打 `connectapi.garmin.cn` 会一律 401/403，
# 上层把非 200 当成「这次没数据」，界面上就是「体检全是空」——排查了两轮
# 才发现是域名少了个 `personal.`（官方 OpenAPI 的 servers 段写得很清楚）。
DATA_CN = "https://personal.connectapi.garmin.cn"
DATA_INTL = "https://personal.connectapi.garmin.com"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# 数据接口（官方 Python 客户端里逐个列出来的那几个，路径一致）
P_PROFILE = "/userprofile-service/userprofile/settings"
P_ACTIVITIES = "/activitylist-service/activities/search/activities"
P_DAILY = "/usersummary-service/v2/dailysummaries"
P_SLEEP = "/sleep-service/sleep/dailySleep"
P_HRV = "/hrv-service/hrv/{date}"
P_STEPS = "/usersummary-service/stats/steps/daily/{a}/{b}"
P_WEIGHT = "/weight-service/weight/range/{a}/{b}?includeAll=true"

TIMEOUT = 15


class ApiError(RuntimeError):
    def __init__(self, msg: str, status: int = 0):
        super().__init__(msg)
        self.status = status


def _home() -> Path:
    from . import appapi as A

    return A.HOME


def key_path() -> Path:
    return _home() / "data" / "garmin_api.json"


# ---------------------------------------------------------------- 存取
def _load() -> dict:
    p = key_path()
    if not p.exists():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(d.get("enc"), str):
        try:
            d = json.loads(secretstore.unprotect(d["enc"]))
        except Exception:      # noqa: BLE001 - 换机器解不开就当作没有
            return {}
    return d if isinstance(d, dict) else {}


def _save(d: dict) -> None:
    p = key_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(d, ensure_ascii=False)
    out = {"enc": secretstore.protect(raw)} if _can_encrypt() else json.loads(raw)
    p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    try:
        p.chmod(0o600)
    except OSError:
        pass


def _can_encrypt() -> bool:
    try:
        return bool(secretstore.available())
    except Exception:      # noqa: BLE001
        return False


def state() -> dict:
    """只读状态：有没有 key、尾巴四位、什么时候存的、还能用多久、token 活着吗。

    「还能用多久」佳明不会告诉你——key 本身不带有效期，只在生成时选了时长。
    所以保存时记下用户选的天数（`days`），这里按它倒推。不填就只能是「不知道」，
    那就别装懂：`days_left=None`。
    """
    d = _load()
    key = str(d.get("key") or "")
    tok = str(d.get("token") or "")
    exp = float(d.get("exp") or 0)
    days = int(d.get("days") or 0)
    left = None
    if days and d.get("saved_at_ts"):
        left = int(days - (time.time() - float(d["saved_at_ts"])) // 86400)
    return {
        "ok": True,
        "has_key": bool(key),
        "tail": key[-4:] if key else "",
        "saved_at": str(d.get("saved_at") or ""),
        "last_sync": str(d.get("last_sync") or ""),
        "region": str(d.get("region") or "cn"),
        "days": days,
        "days_left": left,
        # 7 天内要提醒：一次 90 天的密钥，等到「过期那天」才说就晚了
        "expiring": bool(left is not None and left <= 7),
        "expired": bool(left is not None and left < 0),
        "token_alive": bool(tok and exp > time.time()),
        "token_exp": (dt.datetime.fromtimestamp(exp).strftime("%m-%d %H:%M")
                      if exp else ""),
    }


def save_key(key: str, region: str = "cn", days: int = 0) -> dict:
    key = (key or "").strip()
    if len(key) < 20 or " " in key or "\n" in key:
        return {"ok": False, "error": "看起来不是 API Key（长度或格式不对）"}
    d = _load()
    changed = d.get("key") != key
    if changed:
        d["token"] = ""          # 换 key 就把旧 token 作废
        d["exp"] = 0
        d["saved_at_ts"] = int(time.time())
    d["key"] = key
    d["region"] = region if region in ("cn", "intl") else "cn"
    if days in (30, 90, 180, 365):
        d["days"] = days
        if changed or not d.get("saved_at_ts"):
            d["saved_at_ts"] = int(time.time())
    d["saved_at"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    _save(d)
    return {"ok": True, **state()}


def clear() -> dict:
    try:
        key_path().unlink()
    except OSError:
        pass
    return {"ok": True, **state()}


# ---------------------------------------------------------------- 网络
def _opener():
    # 明确不走环境代理：手机上本来没有代理，桌面端有 http_proxy 时
    # urllib 会默认套上去，表现为「接口莫名其妙 502」。
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=_ctx()),
    )


def _ctx():
    import ssl

    try:
        return ssl.create_default_context()
    except Exception:      # noqa: BLE001
        return ssl._create_unverified_context()      # noqa: SLF001


def _req(url: str, headers: dict, method: str = "GET", body: bytes | None = None):
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _opener().open(req, timeout=TIMEOUT) as r:
            return r.status, r.read().decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), dict(e.headers or {})
    except Exception as e:      # noqa: BLE001 - 网络错也当一种结果
        raise ApiError(f"{type(e).__name__}: {e}") from e


def _jwt_exp(tok: str) -> float:
    try:
        p = tok.split(".")[1]
        p += "=" * (-len(p) % 4)
        d = json.loads(base64.urlsafe_b64decode(p))
        return float(d.get("exp") or 0)
    except Exception:      # noqa: BLE001
        return 0.0


def token(force: bool = False) -> str:
    """用 key 换 24 小时 Bearer token。缓存到「过期前 10 分钟」。"""
    d = _load()
    key = str(d.get("key") or "")
    if not key:
        raise ApiError("还没有保存 API Key")
    now = time.time()
    if not force and d.get("token") and float(d.get("exp") or 0) - 600 > now:
        return str(d["token"])

    url = TOKEN_URL_INTL if d.get("region") == "intl" else TOKEN_URL_CN
    status, text, _ = _req(url, {"Authorization": f"ApiKey {key}",
                                 "User-Agent": UA,
                                 "Accept": "text/plain"}, method="POST")
    tok = (text or "").strip().strip('"')
    if status != 200:
        # 401 = key 错 / 过期 / 被删；别的状态按网络或服务端问题报，别混为一谈
        why = ("密钥无效或已过期" if status == 401 else f"HTTP {status}")
        raise ApiError(f"{why}（{text.strip()[:120] or '无响应体'}）", status)
    if tok.count(".") != 2:
        # 官方客户端的实现里这个响应就是 JWT 文本，不是 JSON
        try:
            j = json.loads(text)
            tok = str(j.get("access_token") or j.get("token") or "")
        except ValueError:
            tok = ""
        if not tok:
            raise ApiError("令牌端点没有返回 JWT")
    exp = _jwt_exp(tok) or (now + 24 * 3600)
    d.update(token=tok, exp=exp, token_at=int(now))
    _save(d)
    return tok


def get(path: str, params: dict | None = None, force: bool = False) -> dict:
    """带 Bearer 的 GET，返回解析后的 JSON（失败抛 ApiError）。"""
    d = _load()
    base = DATA_INTL if d.get("region") == "intl" else DATA_CN
    url = base + path
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    try:
        tok = token(force=force)
    except ApiError:
        raise
    status, text = 0, ""
    for attempt in range(3):
        status, text, _ = _req(url, {"Authorization": f"Bearer {tok}",
                                     "User-Agent": UA,
                                     "Accept": "application/json"})
        if status == 401 and attempt < 2:
            # token 可能被提前吊销：换一张再试一次，别急着报「密钥过期」
            tok = token(force=True)
            continue
        if status == 429 and attempt < 2:
            # 个人 API 有每分钟上限（实测 100/分钟，响应带 retryInSeconds）。
            # 批量补明细/历史时会撞上：等一会儿重发，别当「没这个数据」。
            time.sleep(_retry_after(text))
            continue
        break
    if status != 200:
        raise ApiError(f"HTTP {status}：{text.strip()[:140]}", status)
    try:
        return json.loads(text) if text.strip() else {}
    except ValueError as e:
        raise ApiError(f"返回不是 JSON：{text[:80]}") from e


def _retry_after(text: str, default: float = 20.0) -> float:
    """429 响应里的 retryInSeconds，夹在 [2, 60] 秒。"""
    try:
        v = json.loads(text or "{}").get("retryInSeconds")
        return max(2.0, min(60.0, float(v if v is not None else default)))
    except (ValueError, TypeError, AttributeError):
        return default


def download(path: str, *, timeout: float = 45.0) -> bytes:
    """带 Bearer 的原始字节 GET（下载原始 FIT 用，不走 JSON 解析）。"""
    d = _load()
    base = DATA_INTL if d.get("region") == "intl" else DATA_CN
    url = base + path
    headers = {"Authorization": f"Bearer {token()}", "User-Agent": UA,
               "Accept": "application/zip, application/octet-stream, */*"}
    for attempt in range(3):
        req = urllib.request.Request(url, headers=headers)
        try:
            with _opener().open(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 401 and attempt < 2:
                # token 可能被提前吊销：换一张再试一次
                headers["Authorization"] = f"Bearer {token(force=True)}"
                continue
            try:
                msg = e.read(200).decode("utf-8", "replace").strip()
            except Exception:      # noqa: BLE001
                msg = ""
            if e.code == 429 and attempt < 2:
                # FIT 下载同样吃每分钟上限；等 retryInSeconds 再下
                time.sleep(_retry_after(msg))
                continue
            raise ApiError(f"HTTP {e.code}：{msg[:140]}", e.code) from None
        except Exception as e:      # noqa: BLE001
            raise ApiError(f"{type(e).__name__}: {e}") from e
    raise ApiError("HTTP 401：令牌重试后仍被拒绝", 401)


def probe() -> dict:
    """连通性自检：换 token → 读一次资料 → 读一条最近活动。

    只回「能不能用、是谁的号、最近有没有数据」，不落任何业务表。接数据是
    下一步，得先看见真实 JSON 再定映射，别拿猜的字段写进库里。
    """
    try:
        prof = get(P_PROFILE)
    except ApiError as e:
        return {"ok": False, "status": e.status, "error": str(e)}
    name = " ".join(x for x in (prof.get("displayName"), prof.get("fullName")) if x)
    out = {"ok": True, "name": name or "（没读到昵称）",
           "id": prof.get("profileId") or prof.get("id") or "",
           "unit": (prof.get("userData") or {}).get("measurementSystem") or ""}
    try:
        acts = get(P_ACTIVITIES, {"start": 0, "limit": 1})
        if isinstance(acts, list) and acts:
            a = acts[0]
            out["last_activity"] = {
                "name": str(a.get("activityName") or "")[:40],
                "date": str(a.get("startTimeLocal") or "")[:10],
                "type": (a.get("activityType") or {}).get("typeKey") or "",
            }
        else:
            out["last_activity"] = None
    except ApiError as e:
        out["activities_error"] = str(e)[:120]
    return out


def health(date: str | None = None) -> dict:
    """逐端点体检：这条 key 到底能拿到哪几样。

    为什么要它：官方 API 和网页会话的字段覆盖面**不一样**。同步只会说
    「成功/新增几条」，拿不到睡眠、HRV 时一声不响，界面上就是几个空格；
    不给出一条能看的清单，只能靠猜（这次「首页三格没了」就是这么绕了很久）。

    只读：换一次 token、打四次接口，不写业务表。
    """
    d = date or dt.date.today().isoformat()
    out: dict = {"ok": True, "date": d, "sources": [], "fields": {}}
    try:
        c = ApiClient()
    except Exception as e:      # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    from . import sync as SY

    row: dict = {}
    probes = (
        ("日汇总", lambda: c.daily_summary(d),
         lambda raw: SY.parse_daily(raw, d)),
        ("睡眠", lambda: c.sleep(d), SY.parse_sleep),
        ("HRV", lambda: c.hrv(d), SY.parse_hrv),
        ("身体电量", lambda: c.body_battery_day(d), SY.parse_bb),
    )
    for label, fetch, parse in probes:
        n0 = len(c.last_errors)
        try:
            raw = fetch()
        except Exception as e:      # noqa: BLE001 - 401/404/超时都算一种结果
            out["sources"].append({"label": label, "state": "error",
                                   "detail": f"{type(e).__name__}: {str(e)[:60]}"})
            continue
        if not raw:
            # 光说「没有返回数据」等于什么都没说：401（令牌不对）、403（没权限）、
            # 404（路径不对）和 200 空响应，四种修法完全不同。把状态码写出来。
            errs = " ".join(c.last_errors[n0:])[:80]
            st = c.last_status
            out["sources"].append({
                "label": label, "state": "empty",
                "detail": (f"HTTP {st}" if st else "请求没发出去")
                          + (f" {errs}" if errs else "")})
            continue
        try:
            got = parse(raw) or {}
        except Exception as e:      # noqa: BLE001 - 返回体形状不对
            out["sources"].append({"label": label, "state": "parse",
                                   "detail": f"{type(e).__name__}"})
            continue
        row.update({k: v for k, v in got.items() if v is not None})
        n = len([1 for v in got.values() if v is not None])
        out["sources"].append({"label": label, "state": "ok",
                               "detail": f"{n} 个字段"})
    for k, label in (("sleep_total_min", "睡眠时长"), ("hrv_night", "HRV"),
                     ("resting_hr", "静息心率"), ("bb_high", "电量最高"),
                     ("bb_now", "电量当前"), ("steps", "步数")):
        out["fields"][label] = row.get(k) is not None
    return out


def health_text(h: dict) -> str:
    """把体检结果压成一句话（页面 303 回来时放在 msg 里）。"""
    if not h.get("ok"):
        return str(h.get("error") or "体检没跑起来")[:120]
    marks = {"ok": "有", "empty": "空", "error": "错", "parse": "读不懂"}
    parts = []
    for x in (h.get("sources") or []):
        st = str(x.get("state"))
        one = f"{x['label']} {marks.get(st, '?')}"
        # 非成功态把原因带出来（HTTP 403 / HTTP 404 一眼能分），否则这句话
        # 和「什么都没说」没区别。
        if st != "ok" and x.get("detail"):
            one += f"（{x['detail']}）"
        parts.append(one)
    miss = [k for k, v in (h.get("fields") or {}).items() if not v]
    tail = ("；缺 " + "、".join(miss)) if miss else "；六项字段齐全"
    return "、".join(parts) + tail


# ---------------------------------------------------------------- 当客户端用
class ApiAuthError(RuntimeError):
    """key 或 token 被佳明拒绝（401/403）。和「网络不通」区分开。"""


class _Counter:
    """`SyncService` 会读 `client.net.count` 记请求数，这里只提供这一个字段。"""

    def __init__(self) -> None:
        self.count = 0


class ApiClient(GarminCNClient):
    """把个人 API 包成 `GarminCNClient` 的形状，好让 `SyncService` 原样复用。

    为什么不改同步引擎：它已经处理好增量、区间、活动翻页、字段归一化这些
    麻烦事，而且被几百条测试盯着。这里只换「怎么发请求」，其余一行不动。

    差别只有两点：目标是 `connectapi`（没有 `/gc-api` 前缀），鉴权是 Bearer
    而不是 CSRF + Cookie。路径是同一套后端服务，这也是当初判断「能搬」的依据。
    """

    #: 课表（日历代办）不在这条通道里，同步时别去拉，也别把 plan.json 写坏
    supports_plan = False

    #: 字段覆盖不全：日汇总 / 睡眠 / HRV 是三个独立端点，key 的令牌未必都能读
    #: （实测有的端点回 401/403，有的解析不出形状）。所以写库走 merge——
    #: 拿不到的字段保留原值，而不是把上一轮（会话通道）拉到的抹成 NULL。
    partial = True

    def __init__(self) -> None:
        # 继承是为了白拿 `daily_summary` / `activities` / `sleep` / `hrv` 这些
        # 现成方法（它们只依赖 `self.get`）。Cookie 那套（net / csrf）这里不用，
        # 所以传 None 再换成一个只记请求数的桩。
        super().__init__(net=None)      # type: ignore[arg-type]
        self.net = _Counter()
        self.last_errors = []
        self.last_status = None

    # 这些方法在 Cookie 通道里用来拿 CSRF，Bearer 下没有意义
    def csrf(self):
        return None

    def refresh_csrf(self):
        return None

    def _headers(self) -> dict:
        return {"Authorization": "Bearer " + token(), "User-Agent": UA,
                "Accept": "application/json, text/plain, */*"}

    def get(self, path: str, params: dict | None = None, *, tries: int | None = None,
            timeout: int = 30, retries: int = 3):
        """和 `GarminCNClient.get` 同语义：成功回 JSON，拿不到回 None。

        唯一的区别是**鉴权失败必须抛出去**（`ApiAuthError`）。以前它和网络
        错误混在一起回 None，上层就当「这次没数据」，于是 key 坏了界面上
        什么都不说，用户只会觉得同步坏得很神秘。
        """
        d = _load()
        base = DATA_INTL if d.get("region") == "intl" else DATA_CN
        url = base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)

        tok = self._token_or_raise()
        for attempt in range(max(1, retries)):
            hdrs = {"Authorization": "Bearer " + tok, "User-Agent": UA,
                    "Accept": "application/json, text/plain, */*"}
            try:
                self.net.count += 1
                status, text, _ = _req(url, hdrs)
            except ApiError as e:      # 网络层（DNS/超时/TLS）
                if attempt == retries - 1:
                    self.last_errors.append(f"{path}: {e}")
                    return None
                time.sleep(0.6 * (attempt + 1))
                continue
            self.last_status = status
            if status == 401:
                # token 可能被提前吊销（换 key / 后台删 key）：换一张再来一次。
                # 换不到 = key 的问题，直接抛，不要伪装成「这次没数据」。
                tok = self._token_or_raise(force=True)
                continue
            if status in (403, 429) and attempt < retries - 1:
                time.sleep(1.2 * (attempt + 1))
                continue
            if status != 200:
                self.last_errors.append(f"{path}: HTTP {status}")
                return None
            if not text.strip():
                return None
            import json as _json

            try:
                return _json.loads(text)
            except ValueError:
                self.last_errors.append(f"{path}: 返回不是 JSON")
                return None
        return None

    def _token_or_raise(self, force: bool = False) -> str:
        try:
            return token(force=force)
        except ApiError as e:
            raise ApiAuthError(str(e)) from e

    # ---- 身份：日汇总的 URL 里要带 displayName ----
    def profile(self):
        """先按网页那套拿 socialProfile，不行再从 settings 里取昵称。

        个人 API 的文档里没有 socialProfile 这一条，但同一套后端通常还在；
        拿不到就退回 settings 的 displayName。两者都没有时**返回 None 而不是
        抛异常**——`daily_summary` 有「不带 dn」的备用 URL，抛了反而整轮同步
        直接失败（第一次接的时候就是这么炸的）。
        """
        data = self.get("/userprofile-service/socialProfile")
        if isinstance(data, dict) and data.get("displayName"):
            self._display_name = data["displayName"]
            return data
        st = self.get(P_PROFILE)
        if isinstance(st, dict):
            name = st.get("displayName") or st.get("userName") or ""
            if name:
                self._display_name = name
            return st
        return None

    @property
    def display_name(self) -> str:
        if not self._display_name:
            try:
                self.profile()
            except Exception:      # noqa: BLE001 - 拿不到昵称不该中断同步
                pass
        return self._display_name or ""

    # 设备名走的是另一套接口，个人层没有；返回空串，卡片就说「未命名设备」
    def primary_device(self) -> str:
        return ""

    # ---- 取数：personal 域的路径和网页 /gc-api 不是一套 ----
    # 继承来的方法用的是网页端路径（比如睡眠是
    # `/wellness-service/wellness/dailySleepData?date=`），在 personal 域上是 404。
    # 这里按官方 OpenAPI 重写，旧路径留作兜底（两边后端同源，万一哪天合并）。
    #   睡眠  /sleep-service/sleep/dailySleep?date=
    #   日汇总 /usersummary-service/usersummary/daily?calendarDate=
    #   电量  /wellness-service/wellness/bodyBattery/reports/daily?startDate=&endDate=
    def daily_summary(self, date: str):
        # **不要**在这里引用 self.display_name：列表字面量是先把参数算完再交给
        # `_first` 的，写成 f-string 就等于每拉一天都先查一次资料（socialProfile
        # 404 + settings），白花两个请求。personal 域的日汇总本来就不需要昵称。
        return self._first([
            ("/usersummary-service/usersummary/daily", {"calendarDate": date}),
        ])

    def sleep(self, date: str):
        # 只留官方路径：网页端那条在 personal 域上必然 404，留着就是每天多打
        # 一次必定失败的请求（慢，还会在体检里写成「空」）。
        return self._first([(P_SLEEP, {"date": date})])

    def body_battery_day(self, date: str, *, timeout: int = 30,
                         retries: int = 3):
        return self._first([
            ("/wellness-service/wellness/bodyBattery/reports/daily",
             {"startDate": date, "endDate": date}),
        ], timeout=timeout, retries=retries)

    def daily_heart_rate(self, date: str):
        return self._first([
            ("/wellness-service/wellness/dailyHeartRate", {"date": date}),
        ])


def usable() -> bool:
    """这条通道现在能不能用：有 key，且知道的有效期没过。"""
    try:
        st = state()
    except Exception:      # noqa: BLE001
        return False
    if not st.get("has_key"):
        return False
    return not st.get("expired")


def sync_weight(store, days: int = 30, end: str | None = None) -> dict:
    """把佳明那边的称重记录拉进 `body` 表（体重页/AI 都读这张）。

    为什么必须单独一步：`/weight-service/weight/range` 是体重专用接口，
    日汇总接口**根本没有体重字段**。只跑日汇总的话，`daily.weight_kg` 永远
    是 NULL，网页版和教练页的体重就永远显示「还没有体重记录」。

    走 `body.import_garmin`：`body` 表才是各来源（小米/华为/佳明/CSV 导入）
    的统一落点，`_prefer` 会按来源可信度挑一条，不会把秤上的值顶掉。
    """
    from . import body as B

    class _Shim:
        """body.import_garmin 只要一个 `.get(path)` 的客户端。"""

        def get(self, path, params=None):
            return get(path, params)

    n = B.import_garmin(store, _Shim(), days=max(30, min(int(days or 30), 400)))
    try:
        # 回填 daily.weight_kg：别的页面（今日/我的）读的是 daily
        B.fill_daily(store, days=max(30, min(int(days or 30), 400)))
    except Exception:      # noqa: BLE001 - 回填失败不影响 body 已写入
        pass
    return {"ok": True, "saved": int(n or 0)}


def sync(days: int = 30, end: str | None = None, force: bool = False,
         activity_pages: int = 1, progress=None, bulk: bool = False,
         incremental: bool = True, deep: bool = False) -> dict:
    """用 API key 跑一轮同步。只写 `garmin.db`，不碰 `plan.json`。

    「只写库」是刻意的：课表属于另一条通道（日历接口），这条通道拿不到；
    真去拉会 404，然后把 plan.json 写成「不可用」——那就是拿新功能弄坏旧功能。

    `incremental` **必须原样传给 SyncService.sync**。默认 True 时它只重拉
    最近 10 天（`INCREMENTAL_DAYS`），那是给「下拉刷新」用的；补历史要
    传 False，否则一段 60 天只补最后 10 天，而游标照样往前跳 60 天——
    中间 50 天**永久丢失**。2026-11-27 线上就是这么坏的：网页版配了 API key
    的用户，历史里只剩零星几天，任务日志还写着「已到最早记录」。
    """
    from . import appapi as A
    from .store import Store
    from .sync import SyncService

    store = Store(A.DB)
    try:
        svc = SyncService(ApiClient(), store)
        res = svc.sync(days=days, end=end, extras=False, progress=progress,
                       force=force, activity_pages=activity_pages, bulk=bulk,
                       incremental=incremental, deep=deep)
        # 体重单独拉一次：日汇总里没有体重（`daily.weight_kg` 一直是空），
        # 而个人 API 有 `/weight-service/weight/range`。不拉这一步，网页版
        # 和教练页的「体重」就永远是「还没有体重记录」。
        try:
            res["weight"] = sync_weight(store, days=days, end=end)
        except Exception as e:      # noqa: BLE001 - 体重拉不到不影响主同步
            res["weight"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        try:
            store.conn.close()
        except Exception:      # noqa: BLE001
            pass
    try:
        _d = _load()
        _d["last_sync"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        _save(_d)
    except Exception:      # noqa: BLE001 - 记不上时间不影响同步
        pass
    return {"ok": True,
            "via": "api",
            "range": res.get("range"),
            "days": res.get("days"),
            "fetched": res.get("fetched", res.get("days")),
            "skipped": res.get("skipped", 0),
            "requests": res.get("requests", 0),
            "activities": res.get("activities"),
            "errors": res.get("errors"),
            "earliest_activity": res.get("earliest_activity"),
            "list_exhausted": bool(res.get("list_exhausted"))}
