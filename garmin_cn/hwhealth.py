"""华为 Health Service Kit（官方 REST）· 运动记录同步。

只做**锻炼记录**：跑步、跑步机、骑行、健走、力量等，以及记录里的
运动心率、步频、海拔、距离、卡路里。**不读**连续心率、睡眠、血氧、
血压这些日常体征——它们在华为的开放等级里属于高阶数据，只对企业
开发者开放（个人开发者只能拿基础数据）。

链路
----
1. 用户在浏览器打开华为账号授权页（`login_url`），同意 `activityrecord.read`
   （锻炼记录概要）。详情 scope 只在卡片里确实批下来时才加，见 `scopes()`。
2. 华为 302 回 `HW_HEALTH_REDIRECT_URI`，带 `code`。
3. 服务端用 `client_id` + `client_secret` 换 `access_token` /
   `refresh_token`（`exchange`）。
4. 调 `GET /healthkit/v1/activityRecords` 拉区间记录（`activities`）。
5. `to_rows()` 归一化成 `store.upsert_activity` 的行。

配置（服务器环境变量，**不要**写进 App）
----------------------------------------
    HW_HEALTH_CLIENT_ID        AGC 应用的 OAuth Client ID
    HW_HEALTH_CLIENT_SECRET    AGC 应用的 OAuth Client Secret
    HW_HEALTH_REDIRECT_URI     默认 https://runnercoach.cn/app/huawei/callback
    HW_HEALTH_SCOPES           选填，默认只请求 activityrecord.read（概要）。
                               卡片里确实批了详情才加 `,activity.read`。

未配置时所有入口都抛 `HwHealthError`，由上层显示「待开通」，不会假装成功。
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

AUTH_URL = "https://oauth-login.cloud.huawei.com/oauth2/v3/authorize"
TOKEN_URL = "https://oauth-login.cloud.huawei.com/oauth2/v3/token"
API_BASE = "https://health-api.cloud.huawei.com/healthkit/v1"

# 锻炼记录概要（读）—— 个人开发者能拿到的就是这一项，也只申请这一项。
# 详情（activity.read）要看卡片里是否真的批了：没批却写进授权请求，华为会回
# 1001502014（请求的数据类型未在 Health Service Kit 卡片中申请），整条授权直接失败。
# 所以默认只请求概要，确实批了详情再用 HW_HEALTH_SCOPES 显式加。
SCOPE_SUMMARY = "https://www.huawei.com/healthkit/activityrecord.read"
SCOPE_DETAIL = "https://www.huawei.com/healthkit/activity.read"
# 位置明细（location.read）个人开发者拿不到，别加。
SCOPES = (SCOPE_SUMMARY,)


def scopes() -> tuple[str, ...]:
    """本次授权要请求的 scope。HW_HEALTH_SCOPES 优先，逗号或空格分隔。

    允许简写，例如 `activityrecord.read,activity.read` 会被补成完整 URL。
    """
    raw = (os.environ.get("HW_HEALTH_SCOPES") or "").strip()
    if not raw:
        return SCOPES
    out: list[str] = []
    for s in re.split(r"[\s,]+", raw):
        s = s.strip()
        if not s:
            continue
        if not s.startswith("http"):
            s = "https://www.huawei.com/healthkit/" + s.lstrip("/")
        if s not in out:
            out.append(s)
    return tuple(out) or SCOPES

DEFAULT_REDIRECT = "https://runnercoach.cn/app/huawei/callback"
AUTH_NAME = "hwhealth_auth.json"
PENDING_NAME = "hwhealth_pending.json"
TOKEN_MARGIN = 300          # 提前 5 分钟续期，避开刚好过期的边界
MAX_PAGES = 50              # 分页护栏，参数写错时不至于打爆对端


class HwHealthError(RuntimeError):
    """华为 Health Kit 侧的通用失败。"""


class HwHealthAuthError(HwHealthError):
    """未配置、未授权、token 过期且续不上。"""


# ---------------------------------------------------------------- 授权 state
# 网页版每次请求都是一个短命子进程，内存里的 state 带不过去，所以落盘。
# 只存 state 和开始时间，不存 code、不存 token。
def save_pending(home: Path, state: str) -> None:
    p = Path(home) / "data" / PENDING_NAME
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"state": state, "started": time.time()}),
                 encoding="utf-8")
    try:
        p.chmod(0o600)
    except Exception:  # noqa: BLE001
        pass


def load_pending(home: Path) -> tuple[str, float]:
    try:
        d = json.loads((Path(home) / "data" / PENDING_NAME).read_text(encoding="utf-8"))
    except Exception:
        return "", 0.0
    try:
        return str(d.get("state") or ""), float(d.get("started") or 0)
    except (TypeError, ValueError):
        return "", 0.0


def clear_pending(home: Path) -> None:
    try:
        (Path(home) / "data" / PENDING_NAME).unlink()
    except FileNotFoundError:
        pass


def config() -> dict:
    """从环境变量读应用级配置。返回值里含 secret，只给本模块用。"""
    return {
        "client_id": (os.environ.get("HW_HEALTH_CLIENT_ID") or "").strip(),
        "client_secret": (os.environ.get("HW_HEALTH_CLIENT_SECRET") or "").strip(),
        "redirect_uri": ((os.environ.get("HW_HEALTH_REDIRECT_URI") or "").strip()
                         or DEFAULT_REDIRECT),
    }


def configured() -> bool:
    c = config()
    return bool(c["client_id"] and c["client_secret"] and c["redirect_uri"])


def login_url(state: str) -> str:
    """华为账号授权页。`state` 由调用方生成并做一次性校验。"""
    c = config()
    if not configured():
        raise HwHealthError(
            "华为 Health Kit 还没配置：需要 AGC 的 Client ID / Secret，"
            "并申请锻炼记录读权限。")
    params = {
        "response_type": "code",
        "client_id": c["client_id"],
        "redirect_uri": c["redirect_uri"],
        "scope": " ".join(scopes()),
        "state": state,
        # offline 才会下发 refresh_token；否则一小时后就要用户重新授权
        "access_type": "offline",
    }
    return AUTH_URL + "?" + urllib.parse.urlencode(params)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _http_form(url: str, body: dict, timeout: int = 30) -> dict:
    """POST application/x-www-form-urlencoded。OAuth token 端点只认这种。"""
    data = urllib.parse.urlencode(body).encode()
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        text = (e.read() or b"").decode("utf-8", "ignore")
    except Exception as e:  # noqa: BLE001 - 网络层异常统一翻译
        raise HwHealthError(
            f"连不上华为授权服务：{type(e).__name__} {e}") from None
    try:
        data = json.loads(text) if text.strip() else {}
    except Exception:
        raise HwHealthError(f"华为授权服务返回的不是 JSON：{text[:160]}") from None
    if not isinstance(data, dict):
        raise HwHealthError("华为授权服务返回了意外结构")
    if data.get("error"):
        desc = data.get("error_description") or data.get("error")
        raise HwHealthAuthError(f"华为授权失败：{desc}")
    return data


def _http_json(url: str, headers: dict, timeout: int = 30) -> dict:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", "ignore")
            status = resp.status
    except urllib.error.HTTPError as e:
        text = (e.read() or b"").decode("utf-8", "ignore")
        status = e.code
    except Exception as e:  # noqa: BLE001
        raise HwHealthError(
            f"连不上华为健康数据服务：{type(e).__name__} {e}") from None
    try:
        data = json.loads(text) if text.strip() else {}
    except Exception:
        raise HwHealthError(
            f"华为健康数据服务返回的不是 JSON（HTTP {status}）：{text[:160]}") from None
    if not isinstance(data, dict):
        raise HwHealthError(f"华为健康数据服务返回了意外结构（HTTP {status}）")
    if status in (401, 403):
        raise HwHealthAuthError(
            f"华为健康数据被拒（HTTP {status}）：授权可能过期或未勾选锻炼记录权限")
    if data.get("error"):
        raise HwHealthError(
            f"华为健康数据服务报错（HTTP {status}）："
            f"{data.get('error_description') or data.get('error')}")
    return data


class HwHealthCloud:
    """一份授权会话。只存 token，不存任何健康数值。"""

    def __init__(self, home: Path):
        self.home = Path(home)
        self.auth_path = self.home / "data" / AUTH_NAME
        self.access_token = ""
        self.refresh_token = ""
        self.expires_at = 0.0
        self.scope = ""

    # ---------- 凭据 ----------
    def load(self) -> bool:
        if not self.auth_path.exists():
            return False
        try:
            d = json.loads(self.auth_path.read_text(encoding="utf-8"))
        except Exception:
            return False
        self.access_token = str(d.get("access_token") or "")
        self.refresh_token = str(d.get("refresh_token") or "")
        try:
            self.expires_at = float(d.get("expires_at") or 0)
        except (TypeError, ValueError):
            self.expires_at = 0.0
        self.scope = str(d.get("scope") or "")
        return bool(self.access_token or self.refresh_token)

    def save(self) -> None:
        self.auth_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": int(self.expires_at),
            "scope": self.scope,
            "saved_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        self.auth_path.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                  encoding="utf-8")
        try:
            self.auth_path.chmod(0o600)
        except Exception:  # noqa: BLE001 - Windows/Android 上可能不支持
            pass

    def clear(self) -> None:
        try:
            self.auth_path.unlink()
        except FileNotFoundError:
            pass

    def has_auth(self) -> bool:
        return bool(self.access_token or self.refresh_token)

    def expired(self, margin: int = TOKEN_MARGIN) -> bool:
        return not self.access_token or self.expires_at <= time.time() + margin

    # ---------- OAuth ----------
    def _take(self, res: dict) -> None:
        if res.get("error"):
            desc = res.get("error_description") or res.get("error")
            raise HwHealthAuthError(f"华为授权失败：{desc}")
        at = str(res.get("access_token") or "")
        if not at:
            raise HwHealthAuthError("华为没有返回 access_token，请重新授权")
        self.access_token = at
        # 华为通常不轮换 refresh_token；万一以后轮换，这里也不会把自己锁外面
        self.refresh_token = str(res.get("refresh_token") or self.refresh_token)
        try:
            ttl = int(res.get("expires_in") or 3600)
        except (TypeError, ValueError):
            ttl = 3600
        self.expires_at = time.time() + max(60, ttl)
        self.scope = str(res.get("scope") or self.scope)
        self.save()

    def exchange(self, code: str) -> None:
        """授权码换 token。code 只能消费一次。"""
        c = config()
        if not configured():
            raise HwHealthError("华为 Health Kit 还没配置（缺 Client ID / Secret）")
        if not code:
            raise HwHealthAuthError("缺少华为授权码，请重新授权")
        res = _http_form(TOKEN_URL, {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": c["client_id"],
            "client_secret": c["client_secret"],
            "redirect_uri": c["redirect_uri"],
        })
        self._take(res)

    def refresh(self) -> bool:
        c = config()
        if not configured():
            raise HwHealthError("华为 Health Kit 还没配置（缺 Client ID / Secret）")
        if not self.refresh_token:
            raise HwHealthAuthError("没有 refresh_token，需要重新授权一次")
        res = _http_form(TOKEN_URL, {
            "grant_type": "refresh_token",
            "refresh_token": self.refresh_token,
            "client_id": c["client_id"],
            "client_secret": c["client_secret"],
        })
        self._take(res)
        return True

    def open_session(self) -> bool:
        """确保手里有一个还能用的 access_token。"""
        if self.access_token and not self.expired():
            return True
        return self.refresh()

    # ---------- 数据 ----------
    def _headers(self) -> dict:
        c = config()
        return {
            "Authorization": f"Bearer {self.access_token}",
            "x-client-id": c["client_id"],
            "x-version": "1.0",
            "x-caller-trace-id": uuid.uuid4().hex,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def activities(self, start_ms: int, end_ms: int) -> list[dict]:
        """拉区间内的运动记录。按 cursor 翻页，最多 MAX_PAGES 页。"""
        if not self.open_session():
            raise HwHealthAuthError("华为授权已过期，请重新连接")
        params = {"startTime": str(int(start_ms)), "endTime": str(int(end_ms))}
        out: list[dict] = []
        seen: set[str] = set()
        for _ in range(MAX_PAGES):
            url = API_BASE + "/activityRecords?" + urllib.parse.urlencode(params)
            data = _http_json(url, self._headers())
            batch = data.get("activityRecord")
            if not isinstance(batch, list):
                batch = data.get("activityRecords")
            if not isinstance(batch, list):
                batch = []
            for it in batch:
                if not isinstance(it, dict):
                    continue
                rid = str(it.get("id") or "")
                if rid and rid in seen:
                    continue
                if rid:
                    seen.add(rid)
                out.append(it)
            cursor = data.get("cursor") or data.get("nextCursor")
            more = data.get("hasMoreData")
            if not (more and cursor):
                break
            params["cursor"] = str(cursor)
        return out


# ---------------------------------------------------------------- 归一化
# 官方常量：55 户外跑、56 跑步机、13 骑行、90 健走、78 力量。
# 文档示例里也出现过 56/57 都叫 running 的旧口径，所以按集合认，别只认一个数。
_RUN = {55, 56, 57}
_BIKE = {13}
_WALK = {90, 44}
_STRENGTH = {78}


def _num(v) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def _val(v: dict) -> float | None:
    for k in ("floatValue", "integerValue", "doubleValue", "longValue"):
        n = _num(v.get(k))
        if n is not None:
            return n
    return None


def _summary(a: dict) -> dict[tuple[str, str], float]:
    """把 dataSummary 摊平成 {(dataTypeName, fieldName): number}。"""
    out: dict[tuple[str, str], float] = {}
    sm = a.get("activitySummary")
    if not isinstance(sm, dict):
        return out
    for item in sm.get("dataSummary") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("dataTypeName") or "")
        for v in item.get("value") or []:
            if not isinstance(v, dict):
                continue
            n = _val(v)
            if n is None:
                continue
            out[(name, str(v.get("fieldName") or ""))] = n
    return out


def _first(sm: dict, name: str, fields: tuple[str, ...]) -> float | None:
    for f in fields:
        if (name, f) in sm:
            return sm[(name, f)]
    return None


def _tz(text: str) -> dt.tzinfo:
    """华为的 timeZone 形如 +0800 / +08:00；认不出就按中国时区。"""
    m = re.match(r"^([+-])(\d{2}):?(\d{2})$", str(text or "").strip())
    if not m:
        return dt.timezone(dt.timedelta(hours=8))
    sign = 1 if m.group(1) == "+" else -1
    off = dt.timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
    return dt.timezone(sign * off)


def _local(ms: int, tz: dt.tzinfo) -> dt.datetime:
    return dt.datetime.fromtimestamp(int(ms) / 1000.0, tz=dt.timezone.utc).astimezone(tz)


def _kind(activity_type: int | None, desc: str) -> str:
    if activity_type in _RUN:
        return "run"
    if activity_type in _BIKE:
        return "bike"
    if activity_type in _WALK:
        return "walk"
    if activity_type in _STRENGTH:
        return "strength"
    low = str(desc or "").lower()
    if any(k in low for k in ("run", "jog", "treadmill")) or "跑" in low:
        return "run"
    if any(k in low for k in ("cycl", "bike", "spinning")) or "骑" in low:
        return "bike"
    if any(k in low for k in ("walk", "hike")) or "走" in low:
        return "walk"
    if any(k in low for k in ("strength", "weight", "training")) or "力量" in low:
        return "strength"
    return "other"


def normalize(a: dict) -> dict | None:
    """一条华为 ActivityRecord → activities 表行。字段缺失就留 None。"""
    if not isinstance(a, dict):
        return None
    aid = str(a.get("id") or "").strip()
    start = _num(a.get("startTime"))
    end = _num(a.get("endTime"))
    if not aid or start is None or end is None or end <= start:
        return None
    tz = _tz(str(a.get("timeZone") or ""))
    st = _local(int(start), tz)
    et = _local(int(end), tz)
    sm = _summary(a)
    dist = _first(sm, "com.huawei.continuous.distance.total",
                  ("distance", "distance_total", "total"))
    cal = _first(sm, "com.huawei.continuous.calories.burnt.total",
                 ("calories_total", "calories", "total"))
    hr_avg = _first(sm, "com.huawei.continuous.exercise_heart_rate.statistics", ("avg",))
    hr_max = _first(sm, "com.huawei.continuous.exercise_heart_rate.statistics", ("max",))
    ascent = None
    for (name, field), v in sm.items():
        if "altitude" in name and field in ("ascent", "gain", "total", "altitude"):
            ascent = v
            break
    pace = None
    ps = (a.get("activitySummary") or {}).get("paceSummary") or {}
    if isinstance(ps, dict):
        pace = _num(ps.get("avgPace"))
    dur = _num(a.get("activeTime"))
    dur_s = (dur / 1000.0) if dur and dur > 0 else (end - start) / 1000.0
    if (pace is None or pace <= 0) and dist and dist > 100 and dur_s > 0:
        pace = round(dur_s / (dist / 1000.0), 1)
    kind = _kind(int(_num(a.get("activityType")) or 0), str(a.get("desc") or ""))
    return {
        "activity_id": aid,
        "date": st.strftime("%Y-%m-%d"),
        "start_ts": st.strftime("%Y-%m-%d %H:%M:%S"),
        "type": kind,
        "name": str(a.get("name") or a.get("desc") or "华为运动记录")[:80],
        "duration_s": round(dur_s, 1),
        "distance_m": round(dist, 1) if dist is not None else None,
        # 华为的 Calories 就是 kcal，和佳明同口径
        "calories": round(cal, 1) if cal is not None else None,
        "avg_hr": round(hr_avg, 1) if hr_avg is not None else None,
        "max_hr": round(hr_max, 1) if hr_max is not None else None,
        "load": None,
        "aerobic_te": None,
        "anaerobic_te": None,
        "pace_s_km": pace,
        "ascent": round(ascent, 1) if ascent is not None else None,
        "source": "huawei_health",
        "raw": json.dumps(a, ensure_ascii=False)[:100000],
    }


def to_rows(records: list[dict]) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for a in records or []:
        r = normalize(a)
        if not r or r["activity_id"] in seen:
            continue
        seen.add(r["activity_id"])
        out.append(r)
    return sorted(out, key=lambda r: r["start_ts"] or "")


# ---------------------------------------------------------------- 入口
def status(home: Path) -> dict:
    """只看本地 token 和配置，不联网。"""
    cloud = HwHealthCloud(home)
    logged = cloud.load()
    c = config()
    return {
        "configured": configured(),
        "logged_in": bool(logged),
        "redirect_uri": c["redirect_uri"],
        "expires_in": (max(0, int(cloud.expires_at - time.time()))
                       if logged and cloud.expires_at else 0),
        "scope": cloud.scope,
    }


def sync(store, home: Path, days: int = 30) -> tuple[int, list[dict]]:
    """拉最近 N 天的运动记录并入库。返回 (条数, 行)。"""
    cloud = HwHealthCloud(home)
    if not cloud.load():
        raise HwHealthAuthError("还没连接华为健康，请先授权")
    end = int(time.time() * 1000)
    start = end - max(1, min(int(days), 365)) * 86400 * 1000
    rows = to_rows(cloud.activities(start, end))
    for r in rows:
        store.upsert_activity(r)
    store.set_meta("last_sync_hwhealth",
                   dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
    return len(rows), rows
