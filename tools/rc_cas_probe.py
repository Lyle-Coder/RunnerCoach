"""探针 2：门户 403 时，老 CAS 登录页能不能把票换出来。

只读副本，不动真实会话。跑法：
    sudo -u runnercoach env PYTHONPATH=/opt/runnercoach python3 /tmp/rc_cas_probe.py
"""
import shutil
import urllib.parse
from pathlib import Path

from garmin_cn.auth import (CONNECT, PORTAL_SERVICE, PORTAL_UA, SSO,
                            GarminCNAuth)

SRC = Path("/opt/runnercoach/users/1/data/session.json")
HOME = Path("/tmp/rc_probe_cas")

shutil.rmtree(HOME, ignore_errors=True)
(HOME / "data").mkdir(parents=True)
shutil.copy(SRC, HOME / "data" / "session.json")

a = GarminCNAuth(HOME)
print("before:", a.verify_state()[0], a.last_verify or "-")

HEADERS = {
    "User-Agent": PORTAL_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

CAS = [
    # 老 CAS 门户：带 CASTGC 访问，正常会 302 到 service?ticket=...
    f"{SSO}/sso/login?clientId=GarminConnect"
    f"&service={urllib.parse.quote(PORTAL_SERVICE, safe='')}",
    # 同一个 CAS，带 GarminConnect 的 hd 参数（网页登录常用）
    f"{SSO}/sso/login?clientId=GarminConnect&locale=zh-CN"
    f"&service={urllib.parse.quote(PORTAL_SERVICE, safe='')}",
    # 直接打 /app（服务地址），有些情况下会自己发新票
    f"{CONNECT}/app",
    # 门户页本身（已知会被 Cloudflare 403，留作对照）
    f"{SSO}/portal/sso/zh-CN/sign-in?clientId=GarminConnect"
    f"&service={urllib.parse.quote(PORTAL_SERVICE, safe='')}",
]

for i, url in enumerate(CAS, 1):
    before = a.net.get_cookie("JWT_WEB")
    try:
        status, _ = a.net.request("GET", url, headers=HEADERS, retries=1)
    except Exception as e:      # noqa: BLE001
        print(f"[{i}] {url[:70]} -> 异常 {type(e).__name__}: {e}")
        continue
    after = a.net.get_cookie("JWT_WEB")
    changed = bool(after) and after != before
    st = a.verify_state()[0]
    print(f"[{i}] status={status} 有新票={changed} verify={st} last={a.last_verify or '-'}")
    if changed and st != "expired":
        print("    命中：这条路能换票")
        a.net.save_session()
        break
