# -*- coding: utf-8 -*-
"""RunnerCoach 平台网关：账号、余额、兑换码、计费、OpenAI 兼容转发。

纯标准库实现（http.server + sqlite3 + urllib），部署零依赖：
    python app.py
    # 或设好环境变量后 systemd/Docker 常驻（见 docker-compose.yml）

架构一句话
----------
App 不直接持有上游 API Key；它用手机号或邮箱验证码登录拿到设备令牌，打这台网关，
网关验令牌、查余额、转发请求给真正的模型商、按 token 用量扣钱。
充值 = 管理员生成兑换码 → 用户在 App 里输入 → 余额增加。

账号与数据安全（防「充值丢失」）
--------------------------------
- 用户以手机号或邮箱注册，设备令牌只是登录态：卸载重装 / 换手机后重新登录，
  余额原样找回；一个账号可绑多台设备，后台可吊销任意设备。
- 余额不是裸数字，而是 append-only 流水（grant/redeem/consume/adjust，
  每笔带 balance_after）推导出来的，列里的 balance 只是缓存；
  管理端 /admin/rebuild 可随时用流水重建，账永远对得上。
- /admin/export 导出全量 JSON、/admin/db 直接下载 SQLite 快照——
  定期异地备份，服务器没了也能恢复。

验证码通道（手机号 / 邮箱二选一，按账号格式自动路由）
--------------------------------------------------------
- 邮箱（推荐，默认）：SMTP_HOST/SMTP_USER/SMTP_PASS 配好即走邮箱发信，
  QQ/163 等个人邮箱开 SMTP 授权码即可，发信免费；不配 SMTP 时进入
  开发模式，验证码打印到日志并随响应回显（仅内测）。
- 手机号：SMS_PROVIDER 三选一
  dev     （默认）验证码打印到服务端日志并随响应返回，仅用于本地/内测
  aliyun  阿里云短信（需 SMS_ACCESS_KEY_ID / SMS_ACCESS_KEY_SECRET /
          SMS_SIGN_NAME / SMS_TEMPLATE_CODE）——按条计费，仅在必须用
          手机号注册时才开
验证码 6 位、5 分钟有效、限尝试 5 次；发送限频：同号 60 秒 1 条、
每天 10 条，同 IP 每天 30 条——验证码通道不能被刷。

计费口径
--------
余额用「微元」（1 元 = 1_000_000 micro）存整数，避免浮点误差。
上游返回 usage 就按实际 token 计；流式响应拿不到 usage 时按输出字符数
粗估（中文约 1 token ≈ 1.5 字符），宁多扣不少扣，误差 10% 以内。

安全
----
- 设备令牌只存 SHA-256，库泄露也换不出原文；
- 管理接口靠 X-Admin-Token（环境变量，启动时必填才能启用）；
- 余额不足直接 402，不欠账运行（超支只可能发生在预检估不准时）；
- 全部余额变动走流水表，对得上账。
"""
from __future__ import annotations

import base64
import threading
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# 组功能是可选模块：文件缺失时网关照常提供账号/余额/AI 转发，
# 只是 /v1/group/* 一律 503。不要让一个新增文件拖垮整个服务。
try:
    import groups as group_api
except Exception as _e:  # noqa: BLE001
    group_api = None
    _GROUPS_IMPORT_ERROR = f"{type(_e).__name__}: {_e}"
else:
    _GROUPS_IMPORT_ERROR = ""

# 远征依赖 groups（共用库与鉴权），所以 groups 起不来它也起不来。
try:
    import expedition as expedition_api
except Exception as _e:  # noqa: BLE001
    expedition_api = None
    _EXPEDITION_IMPORT_ERROR = f"{type(_e).__name__}: {_e}"
else:
    _EXPEDITION_IMPORT_ERROR = ""

# ---------------------------------------------------------------- 配置
UPSTREAM_BASE = os.environ.get("UPSTREAM_BASE", "https://api.deepseek.com/v1").rstrip("/")
UPSTREAM_KEY = os.environ.get("UPSTREAM_API_KEY", "")
UPSTREAM_MODEL = os.environ.get("UPSTREAM_MODEL", "deepseek-chat")
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "")
DB_PATH = os.environ.get("DB_PATH", str(Path(__file__).resolve().parent / "data.db"))
MARGIN = float(os.environ.get("MARGIN", "1.15"))            # 平台加价倍率
# 新用户赠送额度（微元）。**默认 0**：平台额度与支付在资质办下来之前不开放，
# 默认值必须是"关"。要送就显式配 FREE_GRANT=500000。
FREE_GRANT = int(os.environ.get("FREE_GRANT", "0"))
# 平台代理总开关。关掉时 /v1/chat/completions 直接 503 并提示"用自己的 Key"，
# 不留半开状态：不卖额度却还替人转发请求，等于无资质提供生成式 AI 服务。
AI_PROXY = os.environ.get("AI_PROXY", "off").strip().lower() in ("1", "on", "yes", "true")
# 佳明登录中转：允许「哪台设备」替别人登录。
# 佳明的登录页对机房 IP 有人机校验，服务器自己登不进去；只让一台可信设备
# （例如组长那台常开的安卓手机）领任务、在手机流量/家宽上完成登录，再把
# Cookie 交回来。**默认空 = 关闭**，因为这台设备会临时拿到别人的佳明密码。
RC_RELAY_USER = os.environ.get("RC_RELAY_USER", "").strip()
# 可以配多台：`a@x.com,b@y.com`。任务是谁先来领谁拿，多一台就是多一层冗余
# （某台手机被系统冻结时，另一台能接上）。空集合 = 中转完全关闭。
RELAY_USERS = {x.strip().lower() for x in re.split(r"[,;\s]+", RC_RELAY_USER)
               if x.strip()}
HOST = os.environ.get("BIND_HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8300"))

# ── HTTPS（无域名部署方式）──────────────────────────────────────────────
# 没有域名就没有 Let's Encrypt，也不该让 App 走明文 HTTP（令牌会被同网段
# 的人看见）。所以直接用自签证书 + IP SAN：证书里把服务器 IP 写进
# subjectAltName，App 端把这一个证书当成唯一的根，校验照样成立。
# 两个变量任一为空就不启 TLS，本地开发仍然是 http。
TLS_CERT = os.environ.get("RC_TLS_CERT", "").strip()
TLS_KEY = os.environ.get("RC_TLS_KEY", "").strip()
# TLS 握手超时（秒）。这个数字救过命，别调小也别去掉，原因见启动处的注释：
# `wrap_socket` 之后握手发生在 `accept()` 里面，不设超时的话一个不做握手的
# 连接就能把主线程永久卡死，整个网关假死。
TLS_HANDSHAKE_TIMEOUT = 20
# 握手完成之后的请求超时（秒）。AI 代理是流式转发，实测要 300 秒，
# 所以不能沿用握手那个 20 秒——否则长回答会被半路切断。
REQUEST_TIMEOUT = 300
# 开发模式（验证码回显）会让人**登录任意账号**。绑在公网地址上时默认拒绝
# 启动；内网联调确实需要的话显式设 RC_ALLOW_DEV_ECHO=1。
ALLOW_DEV_ECHO = os.environ.get("RC_ALLOW_DEV_ECHO", "") == "1"

# ── 内容包（字体 / 结局插画按需下发）─────────────────────────────────
# 这些东西占了包体的 8%，但大部分人一辈子不会打开远征页。放在服务器上：
# 首包小一截，而且改文案/换插画不用发版。
# 注意：**不是剧情**。剧情（expedition_events.json）也在这台机器上，
# 但走的是 /run/* 接口按幕下发，和这里的静态素材是两回事。
# 放在 server/assets/：**入库**（要版本控制，改错了能回滚），但**不进 APK**。
# 之前它们在 garmin_cn/content/ 里，跟着客户端一起打包，1.7 MB 白送。
CONTENT_DIR = Path(os.environ.get(
    "RC_CONTENT_DIR", str(Path(__file__).resolve().parent / "assets")))
CONTENT_MIME = {
    ".woff2": "font/woff2", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".png": "image/png", ".svg": "image/svg+xml", ".webp": "image/webp",
}
_content_index: dict | None = None      # name → {size, sha256, mime}


# ── APK 分发（只读 http，单独端口）────────────────────────────────────
# 为什么单独一个明文端口：手机端用系统 DownloadManager 下载安装包，它只信
# 系统根证书，我们这张自签证书它不认（握手直接失败）。而 APK 本身是公开物，
# 安装时 Android 会校验签名，明文传输的风险只是"下载到什么"，不是"泄露什么"。
# 元数据（版本号、SHA256）仍走 8443，加密通道上取，取到再用。
# 0 = 关闭这个端口。
APK_PORT = int(os.environ.get("RC_APK_PORT", "0") or 0)
# ── 代码包（覆盖式更新）──────────────────────────────────────────────
# APK 里带完整代码，这里下发的是「补丁包」：只含变更过的 .py，解压到客户端
# 私有目录后挂在 garmin_cn.__path__ 最前面，包里的同名模块就被盖掉。
# 为什么是 .py 而不是 .pyc：pyc 的魔数和解释器版本绑死，哪天真升了 Python，
# 旧包会**静默**失效；源码包一样大，还能直接 diff。
# 没下过 / 校验不过 / 目录坏掉 → 客户端一律回落到包内那份，不能因为更新
# 挂了就打不开。
CODEPACK_DIR = Path(os.environ.get(
    "RC_CODEPACK_DIR", str(Path(__file__).resolve().parent / "codepack")))

# 界面覆盖包（只有 CSS）：目录分开，和代码包各自发布、各自回滚
UIPACK_DIR = Path(os.environ.get(
    "RC_UIPACK_DIR", str(Path(__file__).resolve().parent / "uipack")))

APK_DIR = Path(os.environ.get("RC_APK_DIR",
                              str(Path(__file__).resolve().parent / "apk")))

# 每日看板静态目录（site/index.html、site/card.png，由 daily.bat 生成）
SITE_DIR = Path(os.environ.get("RC_SITE_DIR",
                               str(Path(__file__).resolve().parent.parent / "site")))

SMS_PROVIDER = os.environ.get("SMS_PROVIDER", "dev")        # dev / aliyun
SMS_KEY_ID = os.environ.get("SMS_ACCESS_KEY_ID", "")
SMS_KEY_SECRET = os.environ.get("SMS_ACCESS_KEY_SECRET", "")
SMS_SIGN = os.environ.get("SMS_SIGN_NAME", "")
SMS_TEMPLATE = os.environ.get("SMS_TEMPLATE_CODE", "")

# ── 客户端平台入口（可选）：由服务端统一决定 App 该连哪个地址 ──
# App 出厂内置了一个引导入口，但业务地址每次启动前后会来问一次
# GET /v1/client/config。换域名、轮换分享码只改这两个值并重启容器，
# 不必重新发版；留空则客户端继续用出厂内置值。
CLIENT_PLATFORM_BASE = os.environ.get("RC_PUBLIC_BASE", "").strip().rstrip("/")
# 静态下载专用的 CDN 域名（如 https://dl.runnercoach.cn）。只影响「安装包从哪下」，
# 不影响任何接口地址——`/v1/*` 里混着动态 JSON，那些必须回源，不能被缓存。
# 不配就是空串，行为与以前完全一致。
CDN_BASE = os.environ.get("RC_CDN_BASE", "").strip().rstrip("/")
CLIENT_SHARE_CODE = os.environ.get("RC_SHARE_CODE", "").strip()

# ── 临时关闭（维护态）：RC_SERVICE_CLOSED=1 时认证/问答/支付一律快速拒绝 ──
# 容器停掉后，公网隧道由 tools/maintenance_server.py 顶在 8300；两边文案必须逐字一致。
# 这个开关保证即使容器被误启动，也不会重新开放邮箱发信或上游模型调用。
SERVICE_CLOSED = os.environ.get("RC_SERVICE_CLOSED", "").strip().lower() \
    in ("1", "true", "yes", "on")
SERVICE_CLOSED_MESSAGE = "平台服务已关闭（维护中）：邮箱认证、大模型问答与在线充值均已停用"
CLOSED_OPEN_PATHS = ("/health", "/v1/client/config", "/", "/index.html",
                     "/dashboard", "/card.png")

# ── 在线支付（可选）：未配置时 /v1/orders 返回 503，兑换码通道不受影响 ──
# demo 模式用于测试完整下单→到账→扣费链路，admin/orders/pay 模拟到账
PAY_PROVIDER = os.environ.get("PAY_PROVIDER", "")            # '' / demo / wechat_native
WXPAY_MCHID = os.environ.get("WXPAY_MCHID", "")              # 商户号
WXPAY_APPID = os.environ.get("WXPAY_APPID", "")              # 公众号/开放平台 appid
WXPAY_APIV3_KEY = os.environ.get("WXPAY_APIV3_KEY", "")      # APIv3 密钥（32 位）
WXPAY_CERT_SERIAL = os.environ.get("WXPAY_CERT_SERIAL", "")  # 商户证书序列号
WXPAY_KEY_PATH = os.environ.get("WXPAY_PRIVATE_KEY_PATH", "")  # apiclient_key.pem 路径
WXPAY_NOTIFY_URL = os.environ.get("WXPAY_NOTIFY_URL", "")    # 回调地址，须 https
ORDER_EXPIRE = int(os.environ.get("ORDER_EXPIRE", "1800"))   # 订单有效期（秒）

# 邮箱验证码（推荐：零成本，QQ/163 开 SMTP 授权码即可）
SMTP_HOST = os.environ.get("SMTP_HOST", "")                 # 如 smtp.qq.com
SMTP_PORT = int(os.environ.get("SMTP_PORT", "465"))         # 465=SSL / 587=STARTTLS
SMTP_USER = os.environ.get("SMTP_USER", "")                 # 发件邮箱
SMTP_PASS = os.environ.get("SMTP_PASS", "")                 # SMTP 授权码（不是登录密码）
# 显示的发件人，留空就用 SMTP_USER。顺手把模板里的中文占位值当空处理——
# "你的发件邮箱@qq.com" 这种如果被当成真地址，报错会是一句看不懂的 501。
_smtp_from_raw = os.environ.get("SMTP_FROM", "").strip()
SMTP_FROM = (SMTP_USER if (not _smtp_from_raw or "@" not in _smtp_from_raw)
             else _smtp_from_raw)

# 单价表：元 / 百万 token，只列平台实际会跑的模型
# deepseek-flash 取高峰价（闲时减半），按贵的扣不会亏
PRICE_PER_1M = {
    "deepseek-flash": (2.0, 8.0),       # V4.1-Flash：原生多模态（支持读图）
    "deepseek-chat": (2.0, 8.0),
    "deepseek-reasoner": (4.0, 16.0),
}
DEFAULT_PRICE = (2.0, 8.0)

_PHONE_RE = re.compile(r"^1\d{10}$")
# 邮箱校验：够用即可（本地部分 @ 域名，域名至少带一个点），不做完整 RFC 解析
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def account_kind(account: str) -> str | None:
    """识别账号类型：phone / email / None（不认识）。"""
    if _PHONE_RE.match(account):
        return "phone"
    if _EMAIL_RE.match(account) and len(account) <= 254:
        return "email"
    return None


def _price(model: str) -> tuple[float, float]:
    return PRICE_PER_1M.get(model, DEFAULT_PRICE)


def _micro(v: float) -> int:
    return int(round(v * 1_000_000))


def _mask(account: str) -> str:
    """脱敏显示：手机号 138****5678；邮箱 runner***@qq.com。"""
    if len(account) == 11 and account.isdigit():
        return account[:3] + "****" + account[7:]
    if "@" in account:
        local, _, domain = account.partition("@")
        return (local[:2] if local else "*") + "***@" + domain
    return account or "匿名设备"


# ---------------------------------------------------------------- 短信
class SmsError(Exception):
    pass


def _aliyun_sms(phone: str, code: str) -> None:
    """阿里云短信 Dysmsapi RPC 签名请求（纯标准库实现）。"""
    params = {
        "AccessKeyId": SMS_KEY_ID,
        "Action": "SendSms",
        "Format": "JSON",
        "PhoneNumbers": phone,
        "RegionId": "cn-hangzhou",
        "SignName": SMS_SIGN,
        "SignatureMethod": "HMAC-SHA1",
        "SignatureNonce": secrets.token_hex(16),
        "SignatureVersion": "1.0",
        "TemplateCode": SMS_TEMPLATE,
        "TemplateParam": json.dumps({"code": code}, separators=(",", ":")),
        "Timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "Version": "2017-05-25",
    }
    enc = lambda s: urllib.parse.quote(str(s), safe="-_.~")  # noqa: E731
    query = "&".join(f"{enc(k)}={enc(v)}" for k, v in sorted(params.items()))
    string_to_sign = "GET&%2F&" + enc(query)
    sig = base64_hmac_sha1(SMS_KEY_SECRET + "&", string_to_sign)
    url = f"https://dysmsapi.aliyuncs.com/?Signature={enc(sig)}&{query}"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        raise SmsError(f"短信服务请求失败：{type(e).__name__}: {e}") from None
    if data.get("Code") != "OK":
        raise SmsError(f"短信发送失败：{data.get('Code')} {data.get('Message', '')}".strip())


def base64_hmac_sha1(key: str, msg: str) -> str:
    import base64
    return base64.b64encode(
        hmac.new(key.encode("utf-8"), msg.encode("utf-8"), hashlib.sha1).digest()).decode()


def send_sms(phone: str, code: str) -> None:
    if SMS_PROVIDER == "aliyun":
        if not (SMS_KEY_ID and SMS_KEY_SECRET and SMS_SIGN and SMS_TEMPLATE):
            raise SmsError("短信未配置完整（需要 SMS_ACCESS_KEY_ID/SECRET/SIGN_NAME/TEMPLATE_CODE）")
        _aliyun_sms(phone, code)
    else:  # dev
        print(f"  [sms:dev] {phone} 验证码 {code}", file=sys.stderr, flush=True)


def disk_stats() -> tuple[float, float]:
    """根分区的 (已用百分比, 剩余 GB)。

    给 /health 用：磁盘快满时先清理再排查，比等服务写不进去再找人快。
    读不到就返回 0，不让健康检查因为这一项挂掉。
    """
    try:
        import shutil as _sh
        u = _sh.disk_usage("/")
        return (round(u.used / u.total * 100, 1) if u.total else 0.0,
                round(u.free / 1073741824, 1))
    except Exception:      # noqa: BLE001
        return (0.0, 0.0)


def smtp_ready() -> bool:
    return bool(SMTP_HOST and SMTP_USER and SMTP_PASS)


def verify_mail(to: str, code: str):
    """组装验证码邮件。**送达率相关的头一个都不能省**：

    - `Message-ID` / `Date`：smtplib 不会替你加，缺这两个是常见的垃圾特征
      （QQ、163 尤其明显——这直接决定用户能不能在收件箱里看见它）；
    - 纯文本 alternative：只有 HTML 的邮件垃圾分更高，纯文本客户端还会显示空白；
    - `Reply-To`：noreply 是单向地址，但缺了它有些网关会判「不可回复」而加分。

    这些不改内容，只让同一条邮件更容易进收件箱。
    """
    from email.header import Header
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email.utils import formataddr, formatdate, make_msgid

    plain = (f"RunnerCoach\n\n你的登录验证码：{code}\n\n"
             "5 分钟内有效。不是本人操作请忽略本邮件。\n")
    body = (
        f"<div style=\"font-family:-apple-system,sans-serif;max-width:420px;margin:0 auto\">"
        f"<h2 style=\"color:#1a7f5e\">RunnerCoach</h2>"
        f"<p>你的登录验证码：</p>"
        f"<p style=\"font-size:30px;font-weight:700;letter-spacing:6px;color:#111\">{code}</p>"
        f"<p style=\"color:#888\">5 分钟内有效。不是本人操作请忽略本邮件。</p></div>")
    msg = MIMEMultipart("alternative")
    msg.attach(MIMEText(plain, "plain", "utf-8"))     # 纯文本在前：客户端优先挑它
    msg.attach(MIMEText(body, "html", "utf-8"))
    msg["Subject"] = Header(f"RunnerCoach 验证码 {code}", "utf-8")
    msg["From"] = formataddr((str(Header("RunnerCoach", "utf-8")), SMTP_FROM))
    msg["To"] = to
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=SMTP_FROM.split("@")[-1] or None)
    msg["Reply-To"] = SMTP_FROM
    return msg


def send_email(to: str, code: str) -> None:
    """SMTP 发验证码邮件（纯标准库 smtplib）。未配置 SMTP 时走开发模式回显。"""
    if not smtp_ready():
        print(f"  [email:dev] {to} 验证码 {code}", file=sys.stderr, flush=True)
        return
    import smtplib

    msg = verify_mail(to, code)
    try:
        if SMTP_PORT == 465:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=15) as s:
                s.login(SMTP_USER, SMTP_PASS)
                s.sendmail(SMTP_FROM, [to], msg.as_string())
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as s:
                s.starttls()
                s.login(SMTP_USER, SMTP_PASS)
                s.sendmail(SMTP_FROM, [to], msg.as_string())
    except Exception as e:  # noqa: BLE001
        raise SmsError(f"邮件发送失败：{type(e).__name__}: {e}") from None


# ---------------------------------------------------------------- 存储
def init_db() -> None:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY,
            phone TEXT UNIQUE NOT NULL,              -- 账号：手机号或邮箱；匿名兼容账号为 ''
            balance INTEGER NOT NULL DEFAULT 0,      -- 微元（流水推导的缓存）
            -- 账号昵称：建组 / 入组时的默认名字。没有它的话每建一个组都要
            -- 重新想一次「我在这个组叫什么」，而同一个人本来就叫那个名字。
            nickname TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL,
            revoked INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS devices(
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            name TEXT DEFAULT '',
            token_hash TEXT UNIQUE NOT NULL,
            created_at INTEGER NOT NULL,
            last_seen INTEGER NOT NULL DEFAULT 0,
            revoked INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS ledger(
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL,
            ts INTEGER NOT NULL,
            kind TEXT NOT NULL,                      -- grant/redeem/consume/adjust
            amount INTEGER NOT NULL,                 -- 微元，带符号
            balance_after INTEGER NOT NULL,
            ref TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_ledger_user ON ledger(user_id, id);
        CREATE TABLE IF NOT EXISTS codes(
            code TEXT PRIMARY KEY,
            amount INTEGER NOT NULL,
            batch TEXT DEFAULT '',
            used_by_user INTEGER, used_at INTEGER
        );
        CREATE TABLE IF NOT EXISTS usage_log(
            id INTEGER PRIMARY KEY,
            user_id INTEGER, ts INTEGER, model TEXT,
            prompt_tokens INTEGER, completion_tokens INTEGER,
            cost INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS orders(
            id INTEGER PRIMARY KEY,
            out_trade_no TEXT UNIQUE NOT NULL,   -- 商户订单号，微信侧唯一
            user_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,             -- 微元（实付金额）
            status TEXT NOT NULL DEFAULT 'created',  -- created/paid/expired
            channel TEXT DEFAULT '',             -- wechat_native / demo
            code_url TEXT DEFAULT '',            -- Native 二维码链接
            transaction_id TEXT DEFAULT '',      -- 微信支付单号
            created_at INTEGER NOT NULL,
            paid_at INTEGER,
            ledger_id INTEGER                    -- 到账流水 id（对账用）
        );
        CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id, id);
        CREATE TABLE IF NOT EXISTS sms_pending(
            phone TEXT PRIMARY KEY,
            code_hash TEXT NOT NULL,
            expires_at INTEGER NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            sent_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sms_log(
            id INTEGER PRIMARY KEY,
            phone TEXT NOT NULL, ip TEXT DEFAULT '', ts INTEGER NOT NULL
        );
        """)
    _migrate_users()


class Gate(Exception):
    """带 HTTP 状态码的业务异常，统一转成 JSON 响应。"""

    def __init__(self, code: int, message: str):
        self.code = code
        self.message = message


@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        # WAL 只是并发优化。Windows Docker 的宿主机挂载卷上，宿主进程也在
        # 写同一个库时这条 PRAGMA 会偶发 disk I/O error，结果所有接口 500。
        # 拿不到 WAL 就退回默认 rollback journal，不能让一个优化拖垮服务。
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            pass
        yield conn
        conn.commit()
    finally:
        conn.close()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _migrate_users() -> None:
    """老库补 nickname 列。CREATE TABLE IF NOT EXISTS 不会改已有表。"""
    with db() as c:
        cols = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
        if "nickname" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN nickname TEXT NOT NULL DEFAULT ''")


def _auth(headers) -> sqlite3.Row:
    """验证设备令牌，返回 device 行（JOIN users）。"""
    raw = headers.get("Authorization") or ""
    token = raw[7:].strip() if raw.lower().startswith("bearer ") else ""
    # 公网分享网关会改写 Authorization（实测 Bearer 值被替换，网关收到的是
    # 另一个令牌，于是余额/下单/问答全部 401）。客户端因此同时带一个自定义头，
    # 这里优先采信它；内网直连、自建网关两者一致，行为不变。
    alt = (headers.get("X-Platform-Token") or "").strip()
    if alt:
        token = alt
    if not token:
        raise Gate(401, "缺少 Bearer 令牌")
    with db() as c:
        row = c.execute("""
            SELECT d.id AS dev_id, d.user_id, d.name AS dev_name, d.revoked AS dev_revoked,
                   d.last_seen, u.phone, u.balance, u.revoked, u.nickname
            FROM devices d JOIN users u ON u.id=d.user_id WHERE d.token_hash=?
        """, (_hash(token),)).fetchone()
    if not row or row["dev_revoked"] or row["revoked"]:
        raise Gate(401, "令牌无效或已吊销")
    if int(time.time()) - int(row["last_seen"] or 0) > 3600:
        with db() as c:
            c.execute("UPDATE devices SET last_seen=? WHERE id=?", (int(time.time()), row["dev_id"]))
    return row


def _admin(headers) -> None:
    if not ADMIN_TOKEN:
        raise Gate(503, "网关未配置 ADMIN_TOKEN，管理接口关闭")
    got = headers.get("X-Admin-Token") or ""
    if not got or not secrets.compare_digest(got, ADMIN_TOKEN):
        raise Gate(403, "管理令牌错误")


def _ledger(c, user_id: int, kind: str, amount: int, ref: str = "") -> int:
    """记一笔流水并把 users.balance 缓存同步到新值，返回 balance_after。

    必须在调用方的事务里执行——流水和余额永远同事务落库。
    """
    cur = c.execute("SELECT balance FROM users WHERE id=?", (user_id,)).fetchone()
    after = int(cur["balance"]) + amount
    c.execute("UPDATE users SET balance=? WHERE id=?", (after, user_id))
    c.execute("INSERT INTO ledger(user_id,ts,kind,amount,balance_after,ref) VALUES(?,?,?,?,?,?)",
              (user_id, int(time.time()), kind, amount, after, ref))
    return after


def _charge(user_id: int, model: str, pt: int, ct: int) -> int:
    """按用量扣费，返回本次花费（微元）。

    扣到负数是刻意的：中途掐断用户的回答比超支几分钱伤害更大，
    负余额会在 /v1/me 和后台列表里直接暴露，管理员再处理。
    """
    pin, pout = _price(model)
    cost = int((pt * pin + ct * pout) / 1_000_000 * MARGIN * 1_000_000)
    cost = max(cost, 1)
    with db() as c:
        after = _ledger(c, user_id, "consume", -cost, f"{model} {pt}+{ct}tok")
        c.execute("INSERT INTO usage_log(user_id,ts,model,prompt_tokens,completion_tokens,cost)"
                  " VALUES(?,?,?,?,?,?)", (user_id, int(time.time()), model, pt, ct, cost))
    return cost


def _balance_of(user_id: int) -> int:
    with db() as c:
        return c.execute("SELECT balance FROM users WHERE id=?", (user_id,)).fetchone()["balance"]


# ---------------------------------------------------------------- 验证码（手机号 / 邮箱）
def api_sms_send(body: dict, ip: str) -> dict:
    """发送验证码。account 是手机号或邮箱，按格式自动选通道。

    兼容旧字段名 phone；接口路径 /v1/sms/send 沿用未改，客户端零成本升级。
    """
    raw = str(body.get("account") or body.get("phone") or "").strip()
    account = raw.lower() if "@" in raw else raw
    kind = account_kind(account)
    if kind == "phone":
        if not _PHONE_RE.match(account):
            raise Gate(400, "手机号格式不对（大陆 11 位）")
        # 短信走 dev 时验证码会回显在响应里：那等于谁都能登录任意手机号的账号。
        # 邮箱通道配好之后手机号本来也用不上，索性直接关掉这条路，
        # 而不是留一个"只有内测知道怎么用"的暗门。
        if SMS_PROVIDER == "dev" and not ALLOW_DEV_ECHO:
            raise Gate(400, "手机号登录未开通，请用邮箱接收验证码。")
    elif kind == "email":
        pass                                   # account_kind 已校验
    else:
        raise Gate(400, "请输入正确的手机号或邮箱")
    now = int(time.time())
    with db() as c:
        # 60 秒限频看 sms_log（验证码登录成功会删 sms_pending，不能用它的 sent_at）
        last = c.execute("SELECT MAX(ts) t FROM sms_log WHERE phone=?", (account,)).fetchone()["t"]
        if last and now - last < 60:
            raise Gate(429, "发送太频繁，一分钟后再试")
        day = now - now % 86400
        n_acc = c.execute("SELECT COUNT(*) n FROM sms_log WHERE phone=? AND ts>=?",
                          (account, day)).fetchone()["n"]
        n_ip = c.execute("SELECT COUNT(*) n FROM sms_log WHERE ip=? AND ts>=?",
                         (ip, day)).fetchone()["n"]
        if n_acc >= 10:
            raise Gate(429, "该账号今天验证码次数用完了")
        if n_ip >= 30:
            raise Gate(429, "该网络今天验证码次数用完了")
        code = f"{secrets.randbelow(1_000_000):06d}"
        c.execute("INSERT INTO sms_pending(phone,code_hash,expires_at,sent_at) VALUES(?,?,?,?) "
                  "ON CONFLICT(phone) DO UPDATE SET code_hash=excluded.code_hash,"
                  " expires_at=excluded.expires_at, attempts=0, sent_at=excluded.sent_at",
                  (account, _hash(code), now + 300, now))
        c.execute("INSERT INTO sms_log(phone,ip,ts) VALUES(?,?,?)", (account, ip, now))
    if kind == "email":
        try:
            send_email(account, code)
        except SmsError as e:
            raise Gate(502, str(e)) from None
        dev = not smtp_ready()
        out = {"ok": True, "ttl": 300, "channel": "email"}
        if dev:
            out["dev_code"] = code
            out["notice"] = "开发模式：服务端未配置 SMTP，验证码仅供调试，上线前配置 SMTP_HOST/USER/PASS"
        return out
    try:
        send_sms(account, code)
    except SmsError as e:
        raise Gate(502, str(e)) from None
    out = {"ok": True, "ttl": 300, "channel": "sms"}
    if SMS_PROVIDER == "dev":                    # 仅开发模式回显验证码
        out["dev_code"] = code
        out["notice"] = "开发模式：验证码仅供调试，上线前切换 SMS_PROVIDER=aliyun"
    return out


def api_auth(body: dict, ip: str) -> dict:
    """验证码登录：新账号自动注册并赠送 FREE_GRANT，老号直接登录。

    账号是手机号或邮箱；返回设备令牌——令牌只是登录态，余额在账号上，
    换机重登不丢。
    """
    raw = str(body.get("account") or body.get("phone") or "").strip()
    account = raw.lower() if "@" in raw else raw
    code = str(body.get("code") or "").strip()
    dev_name = str(body.get("device_name") or "")[:40]
    # 昵称只在**新号**时写入，老号不覆盖：登录接口不知道用户是不是有意改名，
    # 每次登录都刷一遍会把他在别处改过的名字打回去。
    nick = str(body.get("nickname") or "").strip()[:16]
    if account_kind(account) is None:
        raise Gate(400, "请输入正确的手机号或邮箱")
    if not code:
        raise Gate(400, "请输入验证码")
    now = int(time.time())
    with db() as c:
        row = c.execute("SELECT * FROM sms_pending WHERE phone=?", (account,)).fetchone()
        if not row or row["expires_at"] < now:
            raise Gate(401, "验证码已过期，请重新发送")
        if row["attempts"] >= 5:
            raise Gate(429, "尝试次数过多，请重新发送验证码")
        if not secrets.compare_digest(row["code_hash"], _hash(code)):
            c.execute("UPDATE sms_pending SET attempts=attempts+1 WHERE phone=?", (account,))
            raise Gate(401, "验证码不对")
        c.execute("DELETE FROM sms_pending WHERE phone=?", (account,))
        u = c.execute("SELECT * FROM users WHERE phone=?", (account,)).fetchone()
        if u is None:
            cur = c.execute("INSERT INTO users(phone,balance,nickname,created_at)"
                            " VALUES(?,?,?,?)", (account, 0, nick, now))
            user_id = cur.lastrowid
            after = _ledger(c, user_id, "grant", FREE_GRANT, "新用户赠送")
            created = True
        else:
            if u["revoked"]:
                raise Gate(403, "账号已被停用，请联系管理员")
            user_id, after, created = u["id"], u["balance"], False
        token = "rc_" + secrets.token_urlsafe(24)
        c.execute("INSERT INTO devices(user_id,name,token_hash,created_at,last_seen)"
                  " VALUES(?,?,?,?,?)", (user_id, dev_name or "RunnerCoach", _hash(token), now, now))
    return {"ok": True, "token": token, "created": created,
            "balance": after / 1e6, "phone_masked": _mask(account)}


# ---------------------------------------------------------------- 业务
def api_device(row: sqlite3.Row | None, body: dict) -> dict:
    """给账号加一台设备（多机共用一个余额）。

    带令牌调用 = 给当前账号加新设备；不带令牌 = 兼容旧版 App 的匿名设备，
    创建 phone='' 的孤立账号（后台可手工并入正式账号）。
    """
    name = str(body.get("name") or "")[:40]
    now = int(time.time())
    token = "rc_" + secrets.token_urlsafe(24)
    with db() as c:
        if row is not None:
            user_id = row["user_id"]
        else:
            # 匿名账号 phone='' 唯一：已存在就复用（不再重复赠送，避免撞 UNIQUE）
            u = c.execute("SELECT id FROM users WHERE phone=''").fetchone()
            if u:
                user_id = u["id"]
            else:
                cur = c.execute("INSERT INTO users(phone,balance,created_at) VALUES('',0,?)", (now,))
                user_id = cur.lastrowid
                _ledger(c, user_id, "grant", FREE_GRANT, "匿名设备赠送")
        c.execute("INSERT INTO devices(user_id,name,token_hash,created_at,last_seen)"
                  " VALUES(?,?,?,?,?)", (user_id, name or "RunnerCoach", _hash(token), now, now))
        balance = c.execute("SELECT balance FROM users WHERE id=?", (user_id,)).fetchone()["balance"]
    return {"ok": True, "token": token, "balance": balance / 1e6}


def api_route_plan(row: sqlite3.Row, body: dict) -> dict:
    """路线规划（App / 脚本用）。

    鉴权只决定「以谁的身份检索」——共享路网上一人一份偏好，`user` 传的是
    用户 id 的字符串形式，规划进程靠它给「我跑过的边」打折。
    """
    import route_svc

    payload = dict(body or {})
    payload["user"] = str(row["user_id"])
    return route_svc.plan(payload)


def api_route_import(row: sqlite3.Row, body: dict) -> dict:
    """把 GPX 并进共享路网（App / 网页共用）。只在规划进程里改图。"""
    import base64

    import route_svc

    try:
        blob = base64.b64decode((body or {}).get("gpx") or "")
    except Exception:            # noqa: BLE001
        return {"ok": False, "error": "GPX 内容传坏了"}
    if not 0 < len(blob) <= 8 * 1024 * 1024:
        return {"ok": False, "error": "文件为空或超过 8 MB"}
    return route_svc.raw("import", {"gpx": base64.b64encode(blob).decode("ascii"),
                                    "user": str(row["user_id"])}, timeout=90)


def api_me(row: sqlite3.Row) -> dict:
    now = int(time.time())
    month_start = now - now % 2_592_000
    with db() as c:
        used = c.execute("SELECT COALESCE(SUM(cost),0) s FROM usage_log"
                         " WHERE user_id=? AND ts>=?", (row["user_id"], month_start)).fetchone()["s"]
        devices = c.execute("SELECT id,name,last_seen,revoked FROM devices"
                            " WHERE user_id=? ORDER BY id DESC", (row["user_id"],)).fetchall()
    return {"ok": True, "phone_masked": _mask(row["phone"]),
            "nickname": str(row["nickname"] or ""),
            "balance": row["balance"] / 1e6, "currency": "CNY",
            "used_month": used / 1e6,
            "devices": [{"id": d["id"], "name": d["name"],
                         "last_seen": d["last_seen"], "revoked": bool(d["revoked"])}
                        for d in devices]}


def _relay_ok(row: sqlite3.Row) -> bool:
    """这台设备有没有资格当中转。

    必须显式配 `RC_RELAY_USER`（可写多个邮箱，逗号分隔）——中转会拿到
    **别人**的佳明密码，不能"谁登录谁就能领"。配了之后只认这些账号名下的设备。
    """
    if not RELAY_USERS:
        return False
    return str(row["phone"] or "").strip().lower() in RELAY_USERS


def api_relay_pull(row: sqlite3.Row) -> dict:
    """中转机领一个待登录任务。没有任务就返回 job=None，别让它空转重试。

    能不能领有两层：白名单（`RC_RELAY_USER`）里的是常开中转机；其他人必须
    在某个组里自己开了「帮队友刷新」，而且只能领同组队友的任务。都没开的
    直接 403，客户端记下来就不再空问了。
    """
    uid = int(row["user_id"])
    sup = _relay_ok(row)
    if not sup:
        try:
            import groups as G

            if not G.is_relay_worker(uid):
                raise Gate(403, "这台设备不是中转机")
        except Gate:
            raise
        except Exception:      # noqa: BLE001 - 组服务挂了就当没资格
            raise Gate(403, "这台设备不是中转机")
    import webapp

    job = webapp.relay_claim(uid, super_ok=sup)
    return {"ok": True, "job": job}


def api_relay_push(row: sqlite3.Row, body: dict) -> dict:
    """中转机交回结果：成功带 Cookie，失败带原因。

    资格不再只看白名单：组内志愿机也要能交。但交的时候校验「这条任务是不是
    你领的」（`relay_finish(worker=...)`），否则任何设备猜个 job_id 就能把
    别人的任务刷成完成。
    """
    uid = int(row["user_id"])
    if not _relay_ok(row):
        try:
            import groups as G

            if not G.is_relay_worker(uid):
                raise Gate(403, "这台设备不是中转机")
        except Gate:
            raise
        except Exception:      # noqa: BLE001
            raise Gate(403, "这台设备不是中转机")
    import webapp

    try:
        job_id = int(body.get("job_id") or 0)
    except (TypeError, ValueError):
        raise Gate(400, "job_id 不合法")
    if not job_id:
        raise Gate(400, "缺 job_id")
    if body.get("ok"):
        webapp.relay_finish(job_id, cookies=body.get("session"), worker=uid)
    else:
        webapp.relay_finish(job_id, error=str(body.get("error") or "中转登录失败"),
                            worker=uid)
    return {"ok": True}


def api_web_session(row: sqlite3.Row, body: dict) -> dict:
    """接收手机 App 回传的佳明登录态，供网页版复用。

    为什么需要它
    ------------
    2026-11 佳明把登录迁到 SSO Portal 后，机房 IP 访问 `sso.garmin.cn/portal/*`
    会被 Cloudflare 挑战（403 + cf-mitigated: challenge），服务器**没法代登录**。
    但 `connect.garmin.cn/gc-api` 不受影响——只要手上有一份有效 JWT_WEB，
    同步照跑。所以让能过 CF 的设备（手机 App）登录一次，把 Cookie 交上来。

    只收 Cookie 列表，不碰密码；写进该用户的独立目录，0600。
    """
    import webapp

    raw = body.get("session")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raise Gate(400, "session 不是合法 JSON")
    if not isinstance(raw, list) or not raw:
        raise Gate(400, "session 必须是非空数组")
    names = {str(c.get("name") or "") for c in raw if isinstance(c, dict)}
    if "JWT_WEB" not in names:
        raise Gate(400, "这份登录态里没有 JWT_WEB，不是佳明会话")
    uid = int(row["user_id"])
    home = webapp._home(uid)
    (home / "data").mkdir(parents=True, exist_ok=True)
    path = home / "data" / "session.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    # 记一笔「手机刚推过」：预热逻辑看到就让路，别和 App 互踢会话
    webapp.note_device_push(uid)
    webapp.enqueue(uid)
    return {"ok": True, "cookies": len(raw)}


def api_set_nickname(row: sqlite3.Row, body: dict) -> dict:
    """改账号昵称。组内昵称是另一件事（group_members.alias），互不影响。"""
    nick = str(body.get("nickname") or "").strip()[:16]
    if not nick:
        raise Gate(400, "昵称不能为空")
    with db() as c:
        c.execute("UPDATE users SET nickname=? WHERE id=?", (nick, row["user_id"]))
    return {"ok": True, "nickname": nick}


def api_delete_account(row: sqlite3.Row, body: dict) -> dict:
    """注销账号：删设备、清空登录标识、删掉小组里的数据。

    为什么不是物理删 users 行：订单和流水要留痕（哪怕内测期没有付费）。
    但**账号本身必须消失**——把 phone 换成不可反查的占位、昵称清空、
    所有设备令牌作废，用户拿原手机号再登录会是一个全新的空账号。
    """
    if str(body.get("confirm") or "") != "1":
        raise Gate(400, "要注销得先勾确认")
    uid = int(row["user_id"])
    # 小组那边先过闸：组长且组里还有人 → 409，前端会把这句显示出来
    import groups as G
    try:
        G.purge_user(uid)
    except G.GroupError as e:
        raise Gate(e.code, e.message) from None
    with db() as c:
        c.execute("UPDATE devices SET revoked=1 WHERE user_id=?", (uid,))
        c.execute("DELETE FROM usage_log WHERE user_id=?", (uid,))
        c.execute("UPDATE users SET phone=?, nickname='', revoked=1, balance=0 WHERE id=?",
                  (f"deleted-{uid}@deleted.invalid", uid))
    return {"ok": True}


def api_redeem(row: sqlite3.Row, body: dict) -> dict:
    code = str(body.get("code") or "").strip().upper()
    if not code:
        raise Gate(400, "请输入兑换码")
    with db() as c:
        cr = c.execute("SELECT * FROM codes WHERE code=?", (code,)).fetchone()
        if not cr:
            raise Gate(404, "兑换码不存在")
        if cr["used_by_user"]:
            raise Gate(409, "兑换码已被使用")
        c.execute("UPDATE codes SET used_by_user=?, used_at=? WHERE code=?",
                  (row["user_id"], int(time.time()), code))
        after = _ledger(c, row["user_id"], "redeem", cr["amount"], f"码 {code}")
    return {"ok": True, "added": cr["amount"] / 1e6, "balance": after / 1e6}


# ---------------------------------------------------------------- 在线支付
# 充值三通道：兑换码（人工发码）→ demo（全链路测试）→ wechat_native（正式）。
# 订单唯一入账口是 _order_set_paid：先占位更新状态再写流水，天然防重复回调。
def _order_no() -> str:
    return "RC" + time.strftime("%Y%m%d%H%M%S") + secrets.token_hex(4).upper()


def _wx_sign(message: str) -> str:
    """SHA256withRSA（调 openssl 命令行，网关保持零第三方依赖）。"""
    key = Path(WXPAY_KEY_PATH)
    if not key.is_file():
        raise Gate(503, f"微信支付私钥不存在：{key}")
    r = subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(key)],
                       input=message.encode(), capture_output=True)
    if r.returncode != 0:
        raise Gate(503, "签名失败：" + r.stderr.decode("utf-8", "replace")[:150])
    return base64.b64encode(r.stdout).decode()


def _wx_native_create(out_no: str, yuan: int) -> str:
    """微信 Native 下单，返回二维码链接 code_url。"""
    if not (WXPAY_MCHID and WXPAY_APPID and WXPAY_APIV3_KEY
            and WXPAY_CERT_SERIAL and WXPAY_KEY_PATH):
        raise Gate(503, "微信支付配置不完整（MCHID/APPID/APIV3_KEY/CERT_SERIAL/PRIVATE_KEY）")
    if not WXPAY_NOTIFY_URL.startswith("https://"):
        raise Gate(503, "WXPAY_NOTIFY_URL 必须是 https 回调地址")
    payload = {"appid": WXPAY_APPID, "mchid": WXPAY_MCHID,
               "description": "RunnerCoach 额度充值",
               "out_trade_no": out_no,
               "time_expire": time.strftime(
                   "%Y-%m-%dT%H:%M:%S+08:00",
                   time.gmtime(int(time.time()) + ORDER_EXPIRE + 8 * 3600)),
               "notify_url": WXPAY_NOTIFY_URL,
               "amount": {"total": yuan * 100, "currency": "CNY"}}
    body = json.dumps(payload, ensure_ascii=False)
    ts = str(int(time.time()))
    nonce = secrets.token_hex(8)
    sig = _wx_sign(f"POST\n/v3/pay/transactions/native\n{ts}\n{nonce}\n{body}\n")
    req = urllib.request.Request("https://api.mch.weixin.qq.com/v3/pay/transactions/native",
                                 data=body.encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header("Authorization",
                   f'WECHATPAY2-SHA256-RSA2048 mchid="{WXPAY_MCHID}",'
                   f'nonce_str="{nonce}",signature="{sig}",'
                   f'timestamp="{ts}",serial_no="{WXPAY_CERT_SERIAL}"')
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise Gate(502, "微信下单失败：" + e.read().decode("utf-8", "replace")[:200]) from None
    except Exception as e:  # noqa: BLE001
        raise Gate(502, f"微信下单失败：{type(e).__name__}: {e}") from None
    if not data.get("code_url"):
        raise Gate(502, "微信下单未返回 code_url")
    return data["code_url"]


def api_order_create(row: sqlite3.Row, body: dict) -> dict:
    try:
        yuan = int(body.get("amount"))
    except (TypeError, ValueError):
        raise Gate(400, "amount 必须是整数（元）") from None
    if not 1 <= yuan <= 500:
        raise Gate(400, "单笔限额 1~500 元")
    no = _order_no()
    if PAY_PROVIDER == "wechat_native":
        code_url = _wx_native_create(no, yuan)
    elif PAY_PROVIDER == "demo":
        code_url = "demo://pending"              # admin/orders/pay 模拟到账
    else:
        raise Gate(503, "在线支付与平台额度暂未开放。请在自己的"
                        "「模型服务」里填 API Key 直连使用（例如 DeepSeek），"
                        "或先用 App 的自带功能。")
    with db() as c:
        cur = c.execute("INSERT INTO orders(out_trade_no,user_id,amount,status,channel,"
                        "code_url,created_at) VALUES(?,?,?,?,?,?,?)",
                        (no, row["user_id"], yuan * 1_000_000, "created",
                         PAY_PROVIDER, code_url, int(time.time())))
        oid = cur.lastrowid
    out = {"ok": True, "order_id": oid, "out_trade_no": no, "amount": yuan,
           "status": "created", "channel": PAY_PROVIDER, "expire_in": ORDER_EXPIRE}
    if code_url and PAY_PROVIDER != "demo":
        out["code_url"] = code_url
    if PAY_PROVIDER == "demo":
        out["notice"] = "demo 通道：admin/orders/pay 可模拟到账"
    return out


def api_order_query(row: sqlite3.Row, body: dict) -> dict:
    try:
        oid = int(body.get("order_id") or 0)
    except (TypeError, ValueError):
        raise Gate(400, "order_id 不对") from None
    now = int(time.time())
    with db() as c:
        o = c.execute("SELECT * FROM orders WHERE id=? AND user_id=?",
                      (oid, row["user_id"])).fetchone()
        if not o:
            raise Gate(404, "订单不存在")
        if o["status"] == "created" and o["created_at"] + ORDER_EXPIRE < now:
            c.execute("UPDATE orders SET status='expired' WHERE id=? AND status='created'",
                      (oid,))
            o = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        bal = c.execute("SELECT balance FROM users WHERE id=?",
                        (row["user_id"],)).fetchone()["balance"]
    out = {"ok": True, "order_id": oid, "status": o["status"],
           "amount": o["amount"] / 1e6, "channel": o["channel"],
           "balance": bal / 1e6}
    if o["status"] == "paid":
        out["paid_at"] = o["paid_at"]
    return out


def _order_set_paid(order_id: int, transaction_id: str) -> dict:
    """订单唯一入账口：状态从 created 一次性翻到 paid 并写流水（幂等）。"""
    with db() as c:
        o = c.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if not o:
            raise Gate(404, "订单不存在")
        if o["status"] == "paid":
            return {"ok": True, "status": "paid", "duplicate": True,
                    "balance": c.execute("SELECT balance FROM users WHERE id=?",
                                         (o["user_id"],)).fetchone()["balance"] / 1e6}
        cur = c.execute("UPDATE orders SET status='paid', transaction_id=?, paid_at=? "
                        "WHERE id=? AND status='created'",
                        (transaction_id, int(time.time()), order_id))
        if cur.rowcount != 1:
            raise Gate(409, "订单状态已变化（可能已过期），请联系管理员核对")
        after = _ledger(c, o["user_id"], "topup", o["amount"],
                        f"订单 {o['out_trade_no']} {transaction_id}".strip())
        ledger_id = c.execute("SELECT id FROM ledger WHERE user_id=? ORDER BY id DESC LIMIT 1",
                              (o["user_id"],)).fetchone()["id"]
        c.execute("UPDATE orders SET ledger_id=? WHERE id=?", (ledger_id, order_id))
    return {"ok": True, "status": "paid", "amount": o["amount"] / 1e6,
            "balance": after / 1e6}


def _wx_verify_and_decrypt(body: bytes, headers) -> dict:
    """验签（平台证书）+ AES-256-GCM 解密回调报文。需要 cryptography。"""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
        from cryptography.hazmat.primitives.hashes import SHA256
        from cryptography.exceptions import InvalidSignature
    except ImportError:
        raise Gate(503, "服务端缺少 cryptography，无法验证支付回调") from None
    ts = headers.get("Wechatpay-Timestamp") or ""
    nonce = headers.get("Wechatpay-Nonce") or ""
    serial = headers.get("Wechatpay-Serial") or ""
    sig = headers.get("Wechatpay-Signature") or ""
    if not (ts and nonce and serial and sig):
        raise Gate(400, "回调缺少微信签名头")
    if abs(time.time() - int(ts or 0)) > 300:
        raise Gate(400, "回调时间戳过期")
    cert_pem = _wx_platform_cert(serial)                    # bytes (PEM)
    pub = load_pem_public_key(cert_pem)
    try:
        pub.verify(base64.b64decode(sig),
                   f"{ts}\n{nonce}\n".encode() + body + b"\n",
                   PKCS1v15(), SHA256())
    except InvalidSignature:
        raise Gate(401, "回调验签失败") from None
    res = body and json.loads(body.decode("utf-8", "replace")).get("resource") or {}
    plain = AESGCM(WXPAY_APIV3_KEY.encode()).decrypt(
        res.get("nonce", "").encode(),
        base64.b64decode(res.get("ciphertext") or ""),
        (res.get("associated_data") or "").encode())
    return json.loads(plain.decode("utf-8"))                # {"out_trade_no","transaction_id","trade_state",…}


_WX_CERTS: dict[str, bytes] = {}                             # serial -> PEM


def _wx_platform_cert(serial: str) -> bytes:
    """拉取并解密微信平台证书（按 serial 缓存）。"""
    if serial in _WX_CERTS:
        return _WX_CERTS[serial]
    ts = str(int(time.time()))
    nonce = secrets.token_hex(8)
    sig = _wx_sign(f"GET\n/v3/certificates\n{ts}\n{nonce}\n\n")
    req = urllib.request.Request("https://api.mch.weixin.qq.com/v3/certificates", method="GET")
    req.add_header("Authorization",
                   f'WECHATPAY2-SHA256-RSA2048 mchid="{WXPAY_MCHID}",'
                   f'nonce_str="{nonce}",signature="{sig}",'
                   f'timestamp="{ts}",serial_no="{WXPAY_CERT_SERIAL}"')
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode())
    except Exception as e:  # noqa: BLE001
        raise Gate(502, f"拉取微信平台证书失败：{type(e).__name__}: {e}") from None
    for item in data.get("data", []):
        res = item.get("encrypt_certificate", {})
        pem = AESGCM(WXPAY_APIV3_KEY.encode()).decrypt(
            res.get("nonce", "").encode(),
            base64.b64decode(res.get("ciphertext") or ""),
            (res.get("associated_data") or "").encode())
        _WX_CERTS[item.get("serial_no", "")] = pem
    if serial not in _WX_CERTS:
        raise Gate(400, f"平台证书 {serial} 不在列表中")
    return _WX_CERTS[serial]


def api_wechat_notify(body: bytes, headers) -> dict:
    if PAY_PROVIDER != "wechat_native":
        raise Gate(503, "支付通道未启用")
    res = _wx_verify_and_decrypt(body, headers)
    if res.get("trade_state") != "SUCCESS":
        return {"code": "SUCCESS", "message": f"忽略 {res.get('trade_state')}"}
    with db() as c:
        o = c.execute("SELECT id FROM orders WHERE out_trade_no=?",
                      (res.get("out_trade_no", ""),)).fetchone()
    if not o:
        raise Gate(404, "回调订单不存在")
    _order_set_paid(o["id"], res.get("transaction_id", ""))
    return {"code": "SUCCESS", "message": "OK"}


def admin_orders(body: dict) -> dict:
    limit = min(int(body.get("limit") or 50), 200)
    with db() as c:
        rows = c.execute("SELECT o.id,o.out_trade_no,o.amount,o.status,o.channel,"
                         "o.transaction_id,o.created_at,o.paid_at,u.phone "
                         "FROM orders o LEFT JOIN users u ON u.id=o.user_id "
                         "ORDER BY o.id DESC LIMIT ?", (limit,)).fetchall()
    return {"ok": True, "pay_provider": PAY_PROVIDER or "（未配置）",
            "orders": [{"id": r["id"], "no": r["out_trade_no"],
                        "amount": r["amount"] / 1e6, "status": r["status"],
                        "channel": r["channel"], "account": _mask(r["phone"]),
                        "transaction_id": r["transaction_id"],
                        "created_at": r["created_at"], "paid_at": r["paid_at"]}
                       for r in rows]}


def admin_order_pay(body: dict) -> dict:
    """人工确认到账：收款码收款的兜底通道，也是 demo 模式的模拟到账。"""
    try:
        oid = int(body.get("order_id") or 0)
    except (TypeError, ValueError):
        raise Gate(400, "order_id 不对") from None
    with db() as c:
        o = c.execute("SELECT id,status FROM orders WHERE id=?", (oid,)).fetchone()
    if not o:
        raise Gate(404, "订单不存在")
    return _order_set_paid(oid, "MANUAL")


def _upstream_call(upstream_body: dict):
    """发请求到上游，返回 (resp | None, raw_error | None)。流式时 resp 可逐行读。"""
    req = urllib.request.Request(UPSTREAM_BASE + "/chat/completions",
                                 data=json.dumps(upstream_body, ensure_ascii=False).encode("utf-8"),
                                 method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {UPSTREAM_KEY}")
    try:
        return urllib.request.urlopen(req, timeout=300), None
    except urllib.error.HTTPError as e:
        return None, (e.code, e.read().decode("utf-8", "replace")[:400])
    except Exception as e:
        return None, (502, f"{type(e).__name__}: {e}")


def api_chat(row: sqlite3.Row, body: dict, handler) -> None:
    """非流式走 JSON 响应；流式直接在 handler 上写 SSE，函数不返回值。"""
    if not UPSTREAM_KEY:
        raise Gate(503, "网关未配置上游 API Key")

    model = UPSTREAM_MODEL                       # 客户端传什么都不采信
    upstream_body = {k: v for k, v in body.items() if k != "model"}
    upstream_body["model"] = model
    streaming = bool(upstream_body.get("stream"))
    if streaming:
        upstream_body["stream_options"] = {"include_usage": True}

    # 预检：最大输出成本远超余额时直接拒绝，防止单请求欠下大额
    max_out = int(upstream_body.get("max_tokens") or 1200)
    pout = _price(model)[1]
    worst = _micro(max_out * pout / 1e6 * MARGIN)
    if row["balance"] >= 0 and worst > row["balance"] * 20 + _micro(0.5):
        raise Gate(402, "余额不足，请用兑换码充值")

    resp, err = _upstream_call(upstream_body)
    if err:
        raise Gate(err[0], f"上游错误：{err[1][:200]}")

    if not streaming:
        with resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        usage = data.get("usage") or {}
        cost = _charge(row["user_id"], model, int(usage.get("prompt_tokens") or 0),
                       int(usage.get("completion_tokens") or 0))
        data["x_billing"] = {"cost_cny": cost / 1e6, "balance_cny": _balance_of(row["user_id"]) / 1e6}
        handler._json(data, 200)
        return

    # 流式：上游一行 SSE 就立刻写一行，结束（含 [DONE]）后结算
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Connection", "close")
    handler.end_headers()

    ct_chars = 0
    usage_frame = None
    try:
        with resp:
            for line in resp:
                text = line.decode("utf-8", "replace").rstrip("\n").rstrip("\r")
                if text.startswith("data:"):
                    payload = text[5:].strip()
                    if payload == "[DONE]":
                        handler.wfile.write(b"data: [DONE]\n\n")
                        break
                    try:
                        obj = json.loads(payload)
                    except Exception:
                        obj = None
                    if obj:
                        if obj.get("usage"):
                            usage_frame = obj["usage"]
                        for ch in obj.get("choices") or []:
                            ct_chars += len((ch.get("delta") or {}).get("content") or "")
                handler.wfile.write((text + "\n\n").encode("utf-8"))
                handler.wfile.flush()
    finally:
        try:
            handler.wfile.flush()
        except Exception:
            pass
    if usage_frame:
        pt = int(usage_frame.get("prompt_tokens") or 0)
        ct = int(usage_frame.get("completion_tokens") or 0)
    else:
        pt = 600                                 # 粗估：系统提示 + 上下文的常见量级
        ct = int(ct_chars / 1.5)
    _charge(row["user_id"], model, pt, ct)


# ---------------------------------------------------------------- 管理端
def admin_codes(body: dict) -> dict:
    amount = _micro(float(body.get("amount") or 0))
    count = max(1, min(200, int(body.get("count") or 10)))
    batch = str(body.get("batch") or time.strftime("%Y%m%d%H%M"))[:40]
    if amount <= 0:
        raise Gate(400, "amount 必须大于 0")
    codes = []
    with db() as c:
        for _ in range(count):
            code = "RC-" + "-".join(secrets.token_hex(2).upper() for _ in range(2))
            c.execute("INSERT INTO codes(code,amount,batch) VALUES(?,?,?)", (code, amount, batch))
            codes.append(code)
    return {"ok": True, "amount_cny": amount / 1e6, "batch": batch, "codes": codes}


def admin_topup(body: dict) -> dict:
    amount = _micro(float(body.get("amount") or 0))
    if amount <= 0:
        raise Gate(400, "amount 必须大于 0")
    with db() as c:
        if body.get("account_id"):
            r = c.execute("SELECT * FROM users WHERE id=?", (int(body["account_id"]),)).fetchone()
        elif body.get("phone"):
            r = c.execute("SELECT * FROM users WHERE phone=?",
                          (str(body["phone"]).strip(),)).fetchone()
        else:
            raise Gate(400, "需要 account_id 或 phone")
        if not r:
            raise Gate(404, "账号不存在")
        after = _ledger(c, r["id"], "adjust", amount, str(body.get("note") or "管理员加额"))
    return {"ok": True, "account": r["id"], "balance_cny": after / 1e6}


def admin_accounts() -> dict:
    with db() as c:
        rows = c.execute("""
            SELECT u.id, u.phone, u.balance, u.created_at, u.revoked,
                   COALESCE(SUM(lg.cost),0) spent,
                   (SELECT COUNT(*) FROM devices d WHERE d.user_id=u.id AND d.revoked=0) ndev
            FROM users u LEFT JOIN usage_log lg ON lg.user_id=u.id
            GROUP BY u.id ORDER BY u.id DESC LIMIT 500
        """).fetchall()
    return {"ok": True, "accounts": [
        {"id": r["id"], "phone_masked": _mask(r["phone"]), "balance_cny": r["balance"] / 1e6,
         "spent_cny": r["spent"] / 1e6, "devices": r["ndev"],
         "created_at": r["created_at"], "revoked": bool(r["revoked"])} for r in rows]}


def admin_ledger(body: dict) -> dict:
    user_id = int(body.get("user_id") or 0) or None
    limit = max(1, min(2000, int(body.get("limit") or 200)))
    with db() as c:
        if user_id:
            rows = c.execute("SELECT * FROM ledger WHERE user_id=? ORDER BY id DESC LIMIT ?",
                             (user_id, limit)).fetchall()
        else:
            rows = c.execute("SELECT * FROM ledger ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return {"ok": True, "entries": [dict(r) for r in rows]}


def admin_rebuild() -> dict:
    """用流水重建所有余额缓存——账本是对的，缓存只是加速。"""
    with db() as c:
        rows = c.execute("SELECT id FROM users").fetchall()
        for r in rows:
            s = c.execute("SELECT COALESCE(SUM(amount),0) s FROM ledger WHERE user_id=?",
                          (r["id"],)).fetchone()["s"]
            c.execute("UPDATE users SET balance=? WHERE id=?", (s, r["id"]))
    return {"ok": True, "rebuilt": len(rows)}


def admin_export() -> dict:
    """全量数据导出（JSON）——备份 / 迁移用。"""
    with db() as c:
        out = {}
        for t in ("users", "devices", "ledger", "codes", "usage_log"):
            out[t] = [dict(r) for r in c.execute(f"SELECT * FROM {t}").fetchall()]
    out["exported_at"] = int(time.time())
    return {"ok": True, **out}


def admin_revoke(body: dict) -> dict:
    dev_id = int(body.get("device_id") or 0)
    with db() as c:
        r = c.execute("SELECT user_id FROM devices WHERE id=?", (dev_id,)).fetchone()
        if not r:
            raise Gate(404, "设备不存在")
        c.execute("UPDATE devices SET revoked=1 WHERE id=?", (dev_id,))
    return {"ok": True, "device_id": dev_id, "user_id": r["user_id"]}


# ---------------------------------------------------------------- HTTP 壳
class Handler(BaseHTTPRequestHandler):
    server_version = "rc-gateway/0.2"

    def setup(self) -> None:
        """连接进来的第一件事：握手，然后把超时换成请求超时。

        握手必须在**工作线程**里做，不能在 accept 里做——accept 跑在主线程，
        它一卡整个网关就没了（见启动处的注释）。这里每个连接一个线程，
        卡住最多 TLS_HANDSHAKE_TIMEOUT 秒，不影响其他连接。
        """
        if isinstance(self.request, ssl.SSLSocket):
            try:
                self.request.settimeout(TLS_HANDSHAKE_TIMEOUT)
                self.request.do_handshake()
            except (OSError, ssl.SSLError):
                # 扫描器、探活、客户端中途放弃都走这里。直接关掉这个连接，
                # 不当成服务端错误（下面 handle_error 也会把这类 traceback 吞掉）。
                try:
                    self.request.close()
                except OSError:
                    pass
                raise ConnectionAbortedError("TLS 握手失败") from None
        try:
            # 握手那次 20 秒是专门卡握手的；请求本身可能很长（AI 代理流式
            # 转发实测 300 秒），所以进来之后要放开。
            self.request.settimeout(REQUEST_TIMEOUT)
        except OSError:
            pass
        super().setup()

    def handle_error(self, request, client_address) -> None:
        """握手失败、连接被重置：不打 traceback。

        端口扫描一天能来几十个，全打成 traceback 会把真错误淹掉。
        """
        exc = sys.exc_info()[1]
        if isinstance(exc, (ssl.SSLError, ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)

    def _service_closed(self) -> bool:
        """维护态守卫：探活/配置下发/看板静态仍可访问，业务接口一律快速拒绝。

        放在所有业务逻辑之前，保证关闭期间不读数据库、不发 SMTP、不调上游模型。
        """
        if not SERVICE_CLOSED:
            return False
        if self.path.split("?")[0] in CLOSED_OPEN_PATHS:
            return False
        # 把请求体读干净再回绝，否则隧道客户端可能撞上 BrokenPipe 收不到响应
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if 0 < n <= 2 * 1024 * 1024:
                self.rfile.read(n)
        except (ValueError, OSError):
            pass
        self._json({"ok": False, "service": "closed",
                    "error": SERVICE_CLOSED_MESSAGE}, 400)
        return True

    def _send_apk(self, name: str) -> None:
        """加密端口上的安装包下载。

        8088 那条明文端口是给「浏览器手动下」和旧版客户端兜底的；App 内部的
        更新走这里——系统下载管理器认不了自签证书，但 Python 认（内置 CA）。
        走加密端口还能顺手解决 networkSecurityConfig 禁明文那条限制。
        """
        base = os.path.basename(name)
        if (not base or base != name or ".." in base
                or not base.lower().endswith(".apk")):
            return self._json({"ok": False, "error": "没有这个文件"}, 404)
        f = APK_DIR / base
        if not f.is_file():
            return self._json({"ok": False, "error": "没有这个文件"}, 404)
        st = f.stat()
        size = st.st_size
        # App 内更新走的就是这条（Python 下载 + 内置证书）。文件名带版本，
        # 内容不会变 → 永久缓存；ETag 兜住「同名重发」的意外。
        etag = '"%x-%x"' % (size, st.st_mtime_ns)
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.end_headers()
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.android.package-archive")
        self.send_header("Content-Length", str(size))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            with f.open("rb") as fh:
                while True:
                    chunk = fh.read(256 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True

    def _send_uipack(self, name: str) -> None:
        """界面覆盖包下载。只有 CSS，体积几十 KB。"""
        base = os.path.basename(name)
        if not base or base != name or not base.endswith(".zip"):
            return self._json({"ok": False, "error": "没有这个文件"}, 404)
        f = UIPACK_DIR / base
        if not f.is_file():
            return self._json({"ok": False, "error": "没有这个文件"}, 404)
        data = f.read_bytes()
        # 界面包/代码包都用版本号命名（ui-<ver>.zip），同版本内容不会变。
        # 以前写的是 no-store：每次启动都整包回源，上了 CDN 也命中不了。
        etag = '"%s"' % hashlib.sha256(data).hexdigest()[:16]
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.end_headers()
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True

    def _send_basemap(self, path: str) -> None:
        """取高德底图 → 风格化 → 原样回 PNG。参数全部白名单校验。"""
        data = api_basemap(path)
        if isinstance(data, dict):
            return self._json(data, 400)
        etag = '"%s"' % hashlib.sha256(data).hexdigest()[:16]
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.end_headers()
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.end_headers()
        self.wfile.write(data)

    def _send_code(self, name: str) -> None:
        """代码包下载。只认目录里真实存在的 .zip，不做路径拼接。"""
        base = os.path.basename(name)
        if not base or base != name or not base.endswith(".zip"):
            return self._json({"ok": False, "error": "没有这个文件"}, 404)
        f = CODEPACK_DIR / base
        if not f.is_file():
            return self._json({"ok": False, "error": "没有这个文件"}, 404)
        data = f.read_bytes()
        # 文件名就是版本号（code-2.1.35-11.zip），同版本内容不会变。
        # 以前是 no-store：每台设备每次启动都整包 1.3 MB 回源，CDN 命中不了。
        # ETag 用内容哈希，同名重发时缓存会自动失效（客户端还会校验 sha256）。
        etag = '"%s"' % hashlib.sha256(data).hexdigest()[:16]
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.end_headers()
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass
        self.close_connection = True

    def _send_content(self, name: str) -> None:
        """按需下发的素材（字体 / 结局插画）。

        只认素材目录里真实存在、且扩展名在白名单里的文件——不做路径拼接。
        带上 ETag：客户端第二次带上 If-None-Match 就能拿 304，省掉重复的
        1.5 MB 传输。
        """
        base = os.path.basename(name)
        if not base or base != name or base.startswith("."):
            return self._json({"ok": False, "error": "没有这个文件"}, 404)
        mime = CONTENT_MIME.get(Path(base).suffix.lower())
        f = CONTENT_DIR / base
        if not mime or not f.is_file():
            return self._json({"ok": False, "error": "没有这个文件"}, 404)
        data = f.read_bytes()
        etag = '"%s"' % hashlib.sha256(data).hexdigest()[:16]
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.end_headers()
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "public, max-age=604800")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass
        self.close_connection = True

    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if self.protocol_version >= "HTTP/1.1":
            self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass
        self.close_connection = True

    def _file(self, data: bytes, filename: str, ctype: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    def _static(self, data: bytes, ctype: str) -> None:
        """内联展示（无附件头）：每日看板经公网中转站转发时用。"""
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    def _manage(self, method: str) -> None:
        """组长网页后台（/manage*）。

        表单是 `application/x-www-form-urlencoded`，不能走 `_read_body`
        ——那个只吃 JSON，喂表单会 400。所以这里自己读一遍请求体，
        并且在 do_POST 里必须**排在** `body = self._read_body()` 之前，
        否则流已经被读走，这里只能拿到空字符串。
        """
        import manage as M

        u = urllib.parse.urlsplit(self.path)
        p = u.path.rstrip("/")
        # /w 是成员视角的只读 Web 端，和 /manage（组长工具）共用这一套
        # 「表单 + Cookie」的读取逻辑。两者的差别只在渲染模块。
        is_web = p == "/w" or p.startswith("/w/")
        path = (p or "/w") if is_web else (p or "/manage")
        query = urllib.parse.parse_qs(u.query)
        form: dict = {}
        if method == "POST":
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            raw = self.rfile.read(n) if n else b""
            form = urllib.parse.parse_qs(raw.decode("utf-8", "replace"),
                                        keep_blank_values=True)
        cookie = self.headers.get("Cookie")
        try:
            if is_web:
                import web as W

                if method == "POST":
                    # 带上真实 IP：加入小组有「同一 IP 每天 30 次」的限流，
                    # 传字面量 "web" 会让全站共用一个配额（登录发码踩过）。
                    _ip = (self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
                           or self.client_address[0])
                    code, body, ctype, extra = W.handle_post(path, form, cookie, _ip)
                else:
                    code, body, ctype, extra = W.handle_get(path, query, cookie)
            else:
                fn = M.handle_post if method == "POST" else M.handle_get
                code, body, ctype, extra = fn(path, form if method == "POST" else query,
                                              cookie)
        except Exception as e:      # noqa: BLE001 - 后台白屏比报错更难查
            code, body = 500, f"后台出错：{type(e).__name__}: {e}".encode("utf-8")
            ctype, extra = "text/plain; charset=utf-8", {}
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # 后台页面永远不要缓存：成员名单和审核数随时在变
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            if body:
                self.wfile.write(body)
        except BrokenPipeError:
            pass
        self.close_connection = True

    def _read_body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        # 4 MB：分享链接要把一张 1080 宽的 PNG 以 base64 传上来（约 3.4 MB）。
        # 别的接口远用不到这么多，但这一条上限对所有 /v1、/api 生效，
        # 统一放宽比给一条路由单开读取简单，也少一处会漏的地方。
        if n > 4 * 1024 * 1024:
            raise Gate(413, "请求过大")
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise Gate(400, f"body 不是合法 JSON：{e}")
        if not isinstance(obj, dict):
            raise Gate(400, "body 必须是 JSON 对象")
        return obj

    def do_GET(self) -> None:  # noqa: N802
        try:
            if self._service_closed():
                return
            if self.path == "/health":
                if SERVICE_CLOSED:
                    return self._json({"ok": False, "service": "closed",
                                       "model": UPSTREAM_MODEL, "email": False,
                                       "chat": False, "sms": False, "pay": False,
                                       "message": SERVICE_CLOSED_MESSAGE})
                channel = "email" + ("" if smtp_ready() else "（开发模式）")
                if not smtp_ready():
                    channel = "email(dev)/sms:" + SMS_PROVIDER
                _dp, _df = disk_stats()
                return self._json({"ok": True, "model": UPSTREAM_MODEL,
                                   "sms": SMS_PROVIDER, "email": smtp_ready(),
                                   "channel": channel, "service": "open",
                                   # 磁盘水位：每周发版 +22 MB，堆到满会影响写入
                                   "disk_pct": _dp, "disk_free_gb": _df,
                                   # 这两个字段是给部署自检看的：
                                   # dev_echo=true 表示验证码明文回显（不能上公网），
                                   # tls=true 表示这条连接已经是 HTTPS
                                   "dev_echo": _dev_echo(),
                                   "tls": bool(TLS_CERT),
                                   # 平台额度/支付没开时是 false，客户端据此
                                   # 只显示"自配 Key"
                                   "ai_proxy": AI_PROXY,
                                   "pay": PAY_PROVIDER != ""})
            _p0 = self.path.split("?")[0]
            if _p0 == "/app" or _p0.startswith("/app/"):
                import webapp
                return webapp.handle_get(self)
            # 2.1.12：新版界面整体下线。以前发出去的 `/next/...` 链接回首页，
            # 不留 404（旧书签、聊天记录里的地址还指着它）。
            if _p0 == "/next" or _p0.startswith("/next/"):
                self.send_response(302)
                self.send_header("Location", "/app")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            if _p0 == "/api" or _p0.startswith("/api/"):
                import api
                return api.handle(self)
            # 公开分享页：不登录也能看，但页面带 noindex，内容只有那张图
            if _p0 == "/s" or _p0.startswith("/s/"):
                import sharepage
                return sharepage.handle(self)
            if self.path.split("?")[0] == "/v1/app/latest":
                return self._json(api_app_latest())
            if self.path.split("?")[0] == "/v1/code/latest":
                # `?base=2.0.3` 让老 APK 拿到「给它那个版本打的最新包」。不带
                # 参数＝老客户端，走 latest.json（行为完全不变）。
                _q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                return self._json(api_code_latest(
                    (_q.get("base") or [""])[0]))
            if self.path.split("?")[0].startswith("/v1/code/"):
                return self._send_code(self.path.split("?")[0][len("/v1/code/"):])
            if self.path.split("?")[0] == "/v1/basemap":
                # 底图代理：客户端把「高德 static 图」的原始参数发过来，
                # 服务端取图 + 转「透明底路网」再回传。手机端没有 Pillow，
                # 自己做不了这一步（ModuleNotFoundError: No module named 'PIL'）。
                return self._send_basemap(self.path)
            if self.path.split("?")[0] == "/v1/ui/latest":
                _q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                return self._json(api_ui_latest((_q.get("base") or [""])[0]))
            if self.path.split("?")[0].startswith("/v1/ui/"):
                return self._send_uipack(
                    self.path.split("?")[0][len("/v1/ui/"):])
            if self.path.split("?")[0].startswith("/v1/apk/"):
                return self._send_apk(self.path.split("?")[0][len("/v1/apk/"):])
            if self.path.split("?")[0] == "/v1/content/index":
                return self._json(api_content_index())
            if self.path.split("?")[0].startswith("/v1/content/"):
                return self._send_content(self.path.split("?")[0][len("/v1/content/"):])
            if self.path == "/v1/client/config":
                # 公开接口：只回「App 该连哪」，不含任何密钥。App 校验为 https 后才采用。
                return self._json({"ok": True,
                                   "platform_base": CLIENT_PLATFORM_BASE,
                                   "platform_share_code": CLIENT_SHARE_CODE,
                                   "service": "closed" if SERVICE_CLOSED else "open",
                                   "source": ("server" if CLIENT_PLATFORM_BASE
                                              else "builtin")})
            if self.path.split("?")[0].startswith("/v1/group"):
                # 批注照片是二进制，不能走 _groups（那条路只吐 JSON）。
                # 放在前面单列：走 JSON 分发的话只能 base64，多三成流量。
                _m = re.match(
                    r"^/v1/group/(\d+)/route/(\d+)/note/(\d+)/img$",
                    self.path.split("?")[0])
                if _m:
                    if group_api is None:
                        raise Gate(503, f"组功能未启用（{_GROUPS_IMPORT_ERROR}）")
                    _data, _ctype = group_api.note_image(
                        _auth(self.headers), int(_m.group(1)),
                        int(_m.group(2)), int(_m.group(3)))
                    self.send_response(200)
                    self.send_header("Content-Type", _ctype)
                    self.send_header("Content-Length", str(len(_data)))
                    # 私有缓存：这是组内可见的照片，不该被任何中间层存下来
                    self.send_header("Cache-Control", "private, max-age=3600")
                    self.end_headers()
                    try:
                        self.wfile.write(_data)
                    except BrokenPipeError:
                        pass
                    return
                return self._groups("GET")
            _mp = self.path.split("?")[0]
            if (_mp == "/manage" or _mp.startswith("/manage/")
                    or _mp == "/w" or _mp.startswith("/w/")):
                return self._manage("GET")
            if self.path == "/v1/me":
                return self._json(api_me(_auth(self.headers)))
            if self.path == "/admin/accounts":
                _admin(self.headers)
                return self._json(admin_accounts())
            if self.path == "/admin/export":
                _admin(self.headers)
                return self._json(admin_export())
            if self.path == "/admin/db":
                _admin(self.headers)
                Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
                # 先 checkpoint 保证快照完整
                with db() as c:
                    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                return self._file(Path(DB_PATH).read_bytes(), "gateway-snapshot.db",
                                  "application/x-sqlite3")
            # 每日看板（公网中转站的 / 与 /card.png 会转发到这里，取最新生成结果）
            key = self.path.split("?")[0]
            if key in ("/", "/index.html", "/dashboard"):
                page = SITE_DIR / "index.html"
                if page.is_file():
                    return self._static(page.read_bytes(), "text/html; charset=utf-8")
                raise Gate(404, "看板尚未生成：先在本机运行 daily.bat")
            if key == "/card.png":
                card = SITE_DIR / "card.png"
                if card.is_file():
                    return self._static(card.read_bytes(), "image/png")
                raise Gate(404, "一图流尚未生成：先在本机运行 daily.bat")
            raise Gate(404, "没有这个接口")
        except Gate as e:
            self._json({"ok": False, "error": e.message}, e.code)

    def do_POST(self) -> None:  # noqa: N802
        try:
            if self._service_closed():
                return
            # 网页后台收的是表单，必须在 _read_body 之前分出去
            _mp = self.path.split("?")[0]
            if (_mp == "/manage" or _mp.startswith("/manage/")
                    or _mp == "/w" or _mp.startswith("/w/")):
                return self._manage("POST")
            if _mp == "/app" or _mp.startswith("/app/"):
                import webapp
                return webapp.handle_post(self)
            # 教练页（`aiui`）的写动作是 `POST /ai/<action>`——页面代码和 App
            # 共用一份，所以路径也得共用。不认这条会回 405，页面显示
            # 「服务返回的不是 JSON（HTTP 405）」。
            if _mp.startswith("/ai/"):
                import webapp
                return webapp.handle_post(self)
            # 新手引导的「知道了 / 跳过」：页面和 App 是同一份（`ui.page` 注入），
            # 所以路径也得共用 —— 只有 `/app*` 走 webapp 的话，这两个请求会
            # 掉到最后的 404，表现成「引导关得掉、刷新又回来」。
            if _mp in ("/__guide/ack", "/__guide/done"):
                import webapp
                return webapp.handle_post(self)
            if _mp == "/api" or _mp.startswith("/api/"):
                import api
                return api.handle_post(self)
            if _mp == "/v1/route/import":
                # GPX 走 base64，比通用 4 MB 上限大：单独读，最多 12 MB
                # （≈8 MB 的 .gpx）。**必须排在 `_read_body()` 之前**——那个
                # 函数只吃 JSON 且读完就没了，再读一次只能拿到空字节。
                # 旧代码在下面又调了一次 `_read_body()`，还引用了没赋值的
                # `row`（NameError → 500），App 导入从来没成功过。
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = 0
                if not 0 < n <= 12 * 1024 * 1024:
                    return self._json({"ok": False,
                                       "error": "文件为空或超过 8 MB"}, 400)
                raw_body = b""
                left = n
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    raw_body += chunk
                    left -= len(chunk)
                try:
                    payload = json.loads(raw_body.decode("utf-8") or "{}")
                except Exception:          # noqa: BLE001
                    payload = {}
                return self._json(api_route_import(_auth(self.headers),
                                                   payload or {}))
            body = self._read_body()
            ip = self.headers.get("X-Forwarded-For", "").split(",")[0].strip() \
                or self.client_address[0]
            if self.path.split("?")[0].startswith("/v1/group"):
                return self._groups("POST", body)
            if self.path == "/v1/sms/send":
                return self._json(api_sms_send(body, ip))
            if self.path == "/v1/auth":
                return self._json(api_auth(body, ip))
            if self.path == "/v1/device":
                # 带令牌 = 给账号加设备；不带 = 旧版匿名兼容
                try:
                    row = _auth(self.headers)
                except Gate:
                    row = None
                return self._json(api_device(row, body))
            if self.path == "/v1/route/plan":
                row = _auth(self.headers)
                return self._json(api_route_plan(row, body))
            if self.path == "/v1/me/nickname":
                return self._json(api_set_nickname(_auth(self.headers), body))
            if self.path == "/v1/web/session":
                return self._json(api_web_session(_auth(self.headers), body))
            if self.path == "/v1/relay/pull":
                return self._json(api_relay_pull(_auth(self.headers)))
            if self.path == "/v1/relay/push":
                return self._json(api_relay_push(_auth(self.headers), body))
            if self.path == "/v1/account/delete":
                return self._json(api_delete_account(_auth(self.headers), body))
            if self.path == "/v1/redeem":
                return self._json(api_redeem(_auth(self.headers), body))
            if self.path == "/v1/orders":
                return self._json(api_order_create(_auth(self.headers), body))
            if self.path == "/v1/order/query":
                return self._json(api_order_query(_auth(self.headers), body))
            if self.path == "/v1/wechat/notify":
                return self._json(api_wechat_notify(body, self.headers))
            if self.path == "/v1/chat/completions":
                if not AI_PROXY:
                    return self._json({
                        "ok": False,
                        "error": "平台额度未开放。请在 App 右上角 ⚙「模型服务」里"
                                 "填自己的 API Key（例如 DeepSeek），直连使用。",
                        "code": "proxy_disabled"}, 503)
                row = _auth(self.headers)
                return api_chat(row, body, self)   # 流式时直接写完响应
            if self.path == "/admin/codes":
                _admin(self.headers)
                return self._json(admin_codes(body))
            if self.path == "/admin/topup":
                _admin(self.headers)
                return self._json(admin_topup(body))
            if self.path == "/admin/ledger":
                _admin(self.headers)
                return self._json(admin_ledger(body))
            if self.path == "/admin/rebuild":
                _admin(self.headers)
                return self._json(admin_rebuild())
            if self.path == "/admin/revoke":
                _admin(self.headers)
                return self._json(admin_revoke(body))
            if self.path == "/admin/orders":
                _admin(self.headers)
                return self._json(admin_orders(body))
            if self.path == "/admin/orders/pay":
                _admin(self.headers)
                return self._json(admin_order_pay(body))
            raise Gate(404, "没有这个接口")
        except Gate as e:
            if not self.headers_sent():
                self._json({"ok": False, "error": e.message}, e.code)
        except Exception as e:  # noqa: BLE001
            if not self.headers_sent():
                self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)

    def do_PATCH(self) -> None:  # noqa: N802
        try:
            if self._service_closed():
                return
            body = self._read_body()
            if self.path.split("?")[0].startswith("/v1/group"):
                return self._groups("PATCH", body)
            raise Gate(404, "没有这个接口")
        except Gate as e:
            self._json({"ok": False, "error": e.message}, e.code)

    def _groups(self, method: str, body: dict | None = None) -> None:
        """组接口统一入口。鉴权仍走 _auth，不另建一套令牌。

        `/v1/group/{id}/run/*` 是远征，走另一个模块——它和群组是两件事，
        但共用同一个库。分流放在这里而不是丢给 groups 再 404 兜底，
        是因为「404 之后重试」会让每次远征请求都白跑一遍路由。
        """
        if group_api is None:
            raise Gate(503, f"组功能未启用（{_GROUPS_IMPORT_ERROR}）")
        path = self.path.split("?")[0]
        if re.search(r"/v1/group/\d+/run(/|$)", path):
            if expedition_api is None:
                raise Gate(503, f"远征未启用（{_EXPEDITION_IMPORT_ERROR}）")
            payload, code = expedition_api.handle(method, self.path, self.headers,
                                                  body or {}, _auth)
        else:
            payload, code = group_api.handle(method, self.path, self.headers,
                                             body or {}, _auth)
        self._json(payload, code)

    def headers_sent(self) -> bool:
        # 流式转发中途出错时响应头已经发出去，只能断开连接而不是再发一个 JSON
        return getattr(self, "_rc_headers_sent", False)

    def send_response(self, code, message=None):  # noqa: A003
        self._rc_headers_sent = True
        self._rc_code = int(code)
        super().send_response(code, message)

    def log_message(self, fmt, *args) -> None:
        # 畸形/裸 TLS 请求会在 parse_request 阶段就抛错，此时 self.path / self.headers
        # 还没建好；老代码 `self.path.split(...)` 会再抛一次 AttributeError，
        # 每条扫描请求于是打出两段 traceback（2026-12-19 日志里成片 AttributeError）。
        p = str(getattr(self, "path", "") or "").split("?")[0]
        if not p:
            sys.stderr.write("  %s - %s\n" % (
                self.address_string(), (fmt % args) if args else str(fmt)))
            return
        # 媒体请求最容易「日志里有请求、页面却没内容」：状态码和**真实**客户端
        # 都要记。Caddy 在前面反代，`address_string()` 恒为 127.0.0.1，
        # 真正的来源只在 X-Forwarded-For 里（2026-11-29 视频放不出来，
        # 就是靠这一段才看清手机到底拿到了 206 还是 303）。
        if p.startswith("/app/data/"):
            _hdr = getattr(self, "headers", None)
            xff = ""
            if _hdr is not None:
                xff = (_hdr.get("X-Forwarded-For") or "").split(",")[0].strip()
            sys.stderr.write("  %s %s %s %s\n" % (
                self.address_string(), getattr(self, "_rc_code", "-"), p, xff))
            return
        sys.stderr.write("  %s %s\n" % (self.address_string(), p))


# ---------------------------------------------------------------- APK 分发
def _apk_host() -> str:
    """从已配置的公开地址里取主机名（APK 走明文端口，主机与业务同一个）。"""
    base = (CLIENT_PLATFORM_BASE or "").strip().rstrip("/")
    if "://" in base:
        base = base.split("://", 1)[1]
    return base.split("/")[0].split(":")[0]


def api_content_index() -> dict:
    """素材清单：名字、大小、sha256。客户端靠它判断本地缓存要不要更新。

    sha256 只在第一次请求时算一遍然后缓存在内存里；素材是发版时才变的，
    每次请求都读 1.7 MB 去算哈希，纯属浪费。
    """
    global _content_index
    if _content_index is None:
        idx = {}
        if CONTENT_DIR.is_dir():
            for f in sorted(CONTENT_DIR.iterdir()):
                if not f.is_file():
                    continue
                mime = CONTENT_MIME.get(f.suffix.lower())
                if not mime:
                    continue
                data = f.read_bytes()
                idx[f.name] = {"size": len(data),
                               "sha256": hashlib.sha256(data).hexdigest(),
                               "mime": mime}
        _content_index = idx
    return {"ok": True, "files": [dict(name=k, **v) for k, v in _content_index.items()]}


def api_basemap(path: str) -> bytes | dict:
    """高德底图代理 + 透明化。

    为什么放服务端：手机端的 Chaquopy 里没有 Pillow，`_stylize` 在设备上直接
    ModuleNotFoundError，于是「有的活动底图深、有的浅灰」。服务端有 PIL，
    处理一次后客户端把结果缓存到 data/basemaps，后续都走本地缓存。

    参数与 `basemap.static_url` 完全一致（location/zoom/size/scale/key），
    只放行这些，防止被当成任意 URL 代理。
    """
    import urllib.parse as _up
    import urllib.request as _ur
    from garmin_cn import basemap as B

    q = _up.parse_qs(_up.urlsplit(path).query)
    loc = (q.get("location") or [""])[0]
    zoom = (q.get("zoom") or [""])[0]
    size = (q.get("size") or [""])[0]
    scale = (q.get("scale") or ["2"])[0]
    key = (q.get("key") or [""])[0]
    try:
        # 高德 static 的 location 是「经度,纬度」，和 static_url 一致，别写反
        lon, lat = (float(v) for v in loc.split(","))
        zoom_n = int(float(zoom))
        w_txt, h_txt = size.split("*")
        w_n, h_n = int(w_txt), int(h_txt)
        scale_n = int(float(scale))
    except Exception:
        return {"ok": False, "error": "参数不合法"}
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return {"ok": False, "error": "坐标越界"}
    if not (1 <= zoom_n <= 19):
        return {"ok": False, "error": "zoom 越界"}
    if not (32 <= w_n <= 2048 and 32 <= h_n <= 2048):
        return {"ok": False, "error": "尺寸越界"}
    if scale_n not in (1, 2):
        return {"ok": False, "error": "scale 只能是 1 或 2"}
    if not key or len(key) < 8:
        return {"ok": False, "error": "缺少高德 Key"}

    ident = hashlib.sha1(
        f"{lat:.6f},{lon:.6f},{zoom_n},{w_n},{h_n},{scale_n}".encode()).hexdigest()[:20]
    # 目录带风格化版本：曲线一改就换目录，旧的那批（偏暗）不会被继续返回
    cache_dir = B.CACHE / f"proxy-s{B.STYLE_REV}"
    cache = cache_dir / f"{ident}.png"
    if cache.is_file():
        try:
            return cache.read_bytes()
        except Exception:
            pass

    url = (f"{B.API}?location={lon:.6f},{lat:.6f}&zoom={zoom_n}"
           f"&size={w_n}*{h_n}&scale={scale_n}&key={key}")
    try:
        req = _ur.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with _ur.urlopen(req, timeout=20) as resp:
            raw = resp.read()
    except Exception as e:      # noqa: BLE001
        return {"ok": False, "error": f"取图失败：{type(e).__name__}"}
    if not raw.startswith(b"\x89PNG"):
        return {"ok": False, "error": "高德没返回图片"}
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(raw)
        # 服务端有 Pillow，就地转透明路网（失败则退回原图，不影响出图）
        B._stylize(cache)
        return cache.read_bytes()
    except Exception as e:      # noqa: BLE001
        return {"ok": False, "error": f"底图处理失败：{type(e).__name__}"}


def api_code_latest(base: str = "") -> dict:
    """最新代码包的元数据。没发布过就 ok=False，客户端按「没有更新」处理。

    `base` 是客户端当前 APK 的版本号。**为什么需要它**：代码包是覆盖式的，
    只该盖在同一个 APK 版本上。以前只有一个 `latest.json`，于是「发一次新版
    APK」就等于「老设备从此收不到任何代码包」——它们会一直看到「线上包适配
    X，当前 Y」，界面还看不出原因。

    现在发布脚本会按 base 各存一份索引（`by-base/<版本>.json`），客户端带上
    自己的版本就能拿到「给自己的那份」。没带参数时仍然回 `latest.json`（老
    客户端行为不变）；带了 base 但那份索引不存在时虽然仍读 `latest.json`，
    只要 base 对不上就回 `ok=False`——不把别的版本打的包塞给它。
    """
    meta_path = CODEPACK_DIR / "latest.json"
    if base:
        cand = CODEPACK_DIR / "by-base" / f"{os.path.basename(base)}.json"
        if cand.is_file():
            meta_path = cand
    if not meta_path.is_file():
        return {"ok": False, "error": "还没有发布过代码包"}
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception as e:      # noqa: BLE001
        return {"ok": False, "error": f"latest.json 读不出来：{type(e).__name__}"}
    fname = str(meta.get("file") or "")
    if not fname or not (CODEPACK_DIR / fname).is_file():
        return {"ok": False, "error": "代码包文件不存在"}
    # base 必须严格匹配：没有对应版本的索引时会回落到 latest.json，
    # 于是「2.1.89 的 App」会被塞一份给 2.1.86 打的包 —— 那边的 Python 更旧，
    # 相当于把已修好的代码原地降级（底图/模板修复全丢）。没有对应包就当「没更新」。
    want_base = os.path.basename(base or "")
    got_base = os.path.basename(str(meta.get("base_version") or ""))
    if want_base and got_base and want_base != got_base:
        return {"ok": False,
                "error": f"没有适配 {want_base} 的代码包（最新是给 {got_base} 的）"}
    return {"ok": True,
            "version": str(meta.get("version") or ""),
            "file": fname,
            "size": int(meta.get("size") or 0),
            "sha256": str(meta.get("sha256") or ""),
            "notes": str(meta.get("notes") or "")[:400],
            "published": str(meta.get("published") or ""),
            # 部分包（只含几个模块）也允许发布，但客户端要按不同标准校验：
            # 整包必须有 appapi.py，部分包只要求「至少一个模块」。
            "partial": bool(meta.get("partial")),
            # 客户端据此判断「这个包能不能装在我这个 APK 上」
            "base_version": str(meta.get("base_version") or ""),
            # 客户端带 base 来问时，告诉它这份是给谁的（诊断/日志用）
            "asked_base": base,
            # 走加密端口：下载是 Python 干的，它信任内置那张证书。
            # 不像 APK 那样受系统下载管理器限制。
            "url": f"/v1/code/{fname}"}


def api_ui_latest(base: str = "") -> dict:
    """界面覆盖包的清单。没有就是 ok=False（客户端当「没有更新」）。

    和代码包一样按 `base` 分索引：界面覆盖只对得上同一个 APK 版本的 DOM 结构。
    没有对应索引时回落 `latest.json`，客户端自己判断 `base_version`。
    """
    meta_path = UIPACK_DIR / "latest.json"
    if base:
        cand = UIPACK_DIR / "by-base" / f"{os.path.basename(base)}.json"
        if cand.is_file():
            meta_path = cand
    if not meta_path.is_file():
        return {"ok": False, "error": "还没有发布过界面包"}
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception as e:      # noqa: BLE001
        return {"ok": False, "error": f"latest.json 读不出来：{type(e).__name__}"}
    fname = str(meta.get("file") or "")
    if not fname or not (UIPACK_DIR / fname).is_file():
        return {"ok": False, "error": "界面包文件不存在"}
    return {"ok": True,
            "version": str(meta.get("version") or ""),
            "size": int(meta.get("size") or 0),
            "sha256": str(meta.get("sha256") or ""),
            "base_version": str(meta.get("base_version") or ""),
            "notes": str(meta.get("notes") or "")[:400],
            "published": str(meta.get("published") or ""),
            "asked_base": base,
            "url": f"/v1/ui/{fname}"}


def api_app_latest() -> dict:
    """最新安装包的元数据。没发布过就 ok=False，客户端按「不提示」处理。

    `url` 指向明文端口：手机端用系统下载管理器，不认自签证书。
    `sha256` 是给下载后核对用的（脚本发布时算好写进 latest.json）。
    """
    meta_path = APK_DIR / "latest.json"
    if not meta_path.is_file():
        return {"ok": False, "error": "还没有发布过安装包"}
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"latest.json 读不出来：{type(e).__name__}"}
    fname = str(meta.get("file") or "")
    if not fname or not (APK_DIR / fname).is_file():
        return {"ok": False, "error": "安装包文件不存在"}
    # 优先用公开域名：443 由 Caddy 反代到 8088，证书是 Let's Encrypt，
    # 浏览器和系统下载管理器都认。只有没配 `RC_PUBLIC_BASE` 时才退回
    # 「IP + 明文端口」——那条路在 targetSdk 34 上会被明文策略拦掉。
    _pub = (CLIENT_PLATFORM_BASE or "").strip().rstrip("/")
    _cdn = CDN_BASE if CDN_BASE.startswith("https://") else ""
    if _cdn:
        # 走 CDN：文件名带版本号，边缘缓存一年，回源从「每人每次 23 MB」
        # 降到「每个节点一次」。两条 URL 都给绝对地址——
        #   * 新客户端：url_tls 直接用（CDN 是公共 CA 证书，内置信任链认）；
        #   * 旧客户端：update.py 把「非 / 开头」的 url_tls 当无效值置空，
        #     于是 apk_fetch 回落 `url`，同样落在 CDN 上。不用重装 APK。
        url = f"{_cdn}/apk/{fname}"
        _tls = url
    elif _pub.startswith("https://"):
        url = f"{_pub}/apk/{fname}"
        _tls = f"/v1/apk/{fname}"
    elif APK_PORT:
        url = f"http://{_apk_host()}:{APK_PORT}/apk/{fname}"
        _tls = f"/v1/apk/{fname}"
    else:
        url = ""
        _tls = f"/v1/apk/{fname}"
    return {"ok": True,
            # 加密地址：App 内部更新走这条（系统下载管理器不认自签证书，
            # 明文又会被 networkSecurityConfig 拦，所以只能 Python + TLS）
            "url_tls": _tls,
            "version": str(meta.get("version") or ""),
            "version_code": int(meta.get("version_code") or 0),
            "file": fname,
            "url": url,
            "size": int(meta.get("size") or 0),
            "sha256": str(meta.get("sha256") or ""),
            "notes": str(meta.get("notes") or "")[:900],
            "published": str(meta.get("published") or "")}


class ApkHandler(BaseHTTPRequestHandler):
    """只读、只认 /apk/<名字>.apk。没有目录列表、没有别的路径。"""

    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):        # 别把每个字节都写进日志
        pass

    def _send(self, code: int, body: bytes, ctype: str = "text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        self.close_connection = True

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if not path.startswith("/apk/"):
            return self._send(404, b"not found")
        name = path[len("/apk/"):]
        if name == "latest":
            # 官网 / 网页版下载按钮固定指向这里：每次发版 publish_apk.py 会更新
            # latest.json，不用再回头改静态页里写死的版本号（以前写死 v2.0.2，
            # 之后每次发版都 404）。302 跳真实文件名，不缓存跳转本身。
            try:
                meta = json.loads(
                    (APK_DIR / "latest.json").read_text(encoding="utf-8"))
                real = str(meta.get("file") or "")
            except (OSError, ValueError):
                real = ""
            if (not real or "/" in real or "\\" in real or ".." in real
                    or not real.lower().endswith(".apk")
                    or not (APK_DIR / real).is_file()):
                return self._send(404, b"not found")
            self.send_response(302)
            self.send_header("Location", "/apk/" + real)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            return
        if (not name or "/" in name or "\\" in name or ".." in name
                or not name.lower().endswith(".apk")):
            return self._send(404, b"not found")
        f = APK_DIR / name
        if not f.is_file():
            return self._send(404, b"not found")
        st = f.stat()
        size = st.st_size
        # 文件名带版本（RunnerCoach-v2.1.35-release.apk），内容不会变 → 可以永久缓存，
        # 给 CDN / 浏览器一个「别再问」的信号。ETag 兜住「同名重发」这种意外：
        # 缓存层看到 ETag 变了会自动取新的。
        etag = '"%x-%x"' % (size, st.st_mtime_ns)
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.end_headers()
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.android.package-archive")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command == "HEAD":
            self.close_connection = True
            return
        try:
            with f.open("rb") as fh:
                while True:
                    chunk = fh.read(256 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True


class _Server(ThreadingHTTPServer):
    """监听队列 128，不是 `socketserver` 默认的 5。

    默认值 5 是**单机玩具的默认**：accept 循环和所有工作线程抢同一把 GIL，
    工作线程一忙，accept 就排不上，队列瞬间填满 → 内核直接丢掉新到的 SYN，
    客户端看到的是「连接被重置 / SSLEOFError」。2026-11-28 实测：8 并发还
    正常，16 个同时打开页面就丢 2 条——而这正是「一个群里跑完比赛同时点开」
    的形状。CPU 和内存都还很闲，卡的只是这 5 个坑位。

    必须是类属性：`TCPServer.__init__` 里 `server_bind()` 就调
    `socket.listen(request_queue_size)` 了，构造完再赋值已经晚了一步。
    """

    daemon_threads = True
    request_queue_size = 128


def _start_apk_server() -> ThreadingHTTPServer:
    srv = _Server(("0.0.0.0", APK_PORT), ApkHandler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _dev_echo() -> bool:
    """邮箱验证码是否会明文回显（没配 SMTP 就会）。

    短信 dev 模式不在这里算——那条路已经在 send 里直接关掉了（400），
    不存在回显。把两者混在一起会让"只配了邮箱"的正常部署被护栏挡在门外，
    而真正危险的那条路反而没关。
    """
    return not smtp_ready()


def _loopback_bind() -> bool:
    return HOST in ("127.0.0.1", "localhost", "::1")


def _tls_context():
    """自签证书 + IP SAN 的服务器上下文。只在 RC_TLS_CERT 配了时用。"""
    import ssl

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(TLS_CERT, TLS_KEY or None)
    return ctx


def main() -> int:
    # 先拦最危险的一种启动方式：绑在公网、验证码却明文回显。那样等于
    # 把「登录任意账号」公布在互联网上，一条 curl 就能复现。
    if _dev_echo() and not _loopback_bind() and not ALLOW_DEV_ECHO:
        print(f"× 拒绝启动：邮箱验证码会明文回显，而服务绑在 {HOST}:{PORT}。")
        print("  任何拿到地址的人都能登录任意账号，读到他们小组的数据。")
        print("  修法：配 SMTP_HOST / SMTP_USER / SMTP_PASS（QQ 邮箱授权码，免费）")
        print("  只在内网联调、且明确接受风险时：RC_ALLOW_DEV_ECHO=1")
        return 2
    init_db()
    if group_api is not None:
        group_api.init_db()
    if expedition_api is not None:
        expedition_api.init_db()
    try:
        import webapp
        webapp.init()
        webapp.start_worker()
    except Exception as e:      # noqa: BLE001 - 网页版坏了不能让整个网关起不来
        print(f"  ！网页版模块未启用：{type(e).__name__}: {e}")
    try:
        import route_svc
        r = route_svc.start_worker()
        print(f"  路线规划 {r.get('addr')}" if r.get("ok")
              else f"  ！路线规划未启用：{r.get('error')}")
    except Exception as e:      # noqa: BLE001 - 同上，规划坏了不该挡登录
        print(f"  ！路线规划未启用：{type(e).__name__}: {e}")
    srv = _Server((HOST, PORT), Handler)
    srv.daemon_threads = True
    if TLS_CERT:
        # 关键：**accept 阶段不握手**。
        # wrap_socket 默认 do_handshake_on_connect=True，握手就发生在
        # `srv.socket.accept()` 里面——而这时 ThreadingMixIn 还没来得及为这个
        # 连接开线程，等于用主线程去等一个陌生客户端的 ClientHello。任何一个
        # 连上却不发数据的端口扫描/探活，都能把整个网关永久卡死。
        # 2026-11-20 线上就是这样：进程 active、端口 LISTEN、Recv-Q 涨到 6，
        # 服务器连自己的 /health 都超时。
        # 改成 accept 立刻返回，握手放到 Handler.setup 里（每个连接一个线程），
        # 卡住也只占一个线程，最多 TLS_HANDSHAKE_TIMEOUT 秒。
        try:
            srv.socket = _tls_context().wrap_socket(
                srv.socket, server_side=True, do_handshake_on_connect=False)
        except Exception as e:  # noqa: BLE001
            print(f"× TLS 起不来（证书/私钥不匹配，或权限不足）：{type(e).__name__}: {e}")
            return 2
    scheme = "https" if TLS_CERT else "http"
    print(f"√ RunnerCoach 网关 {scheme}://{HOST}:{PORT}")
    if APK_PORT:
        try:
            _start_apk_server()
            print(f"  安装包下载 http://{HOST}:{APK_PORT}/apk/  （明文，只读）")
        except OSError as e:
            print(f"  ！安装包端口 {APK_PORT} 起不来：{e}")
    print(f"  上游 {UPSTREAM_BASE} · 模型 {UPSTREAM_MODEL} · 加价 {MARGIN}×")
    if smtp_ready():
        print(f"  邮箱验证码 {SMTP_USER} → {SMTP_HOST}:{SMTP_PORT}")
    else:
        print("  邮箱验证码 未配置 SMTP（开发模式：验证码回显）")
    # 短信走 dev 时手机号通道是关的（见 /v1/sms/send），别再打印"验证码回显"
    # ——那句话现在不成立，会让人以为可以拿手机号登录。
    if SMS_PROVIDER == "dev":
        print("  手机号登录 关闭（SMS_PROVIDER=dev，用邮箱登录）")
    else:
        print(f"  短信通道 {SMS_PROVIDER}")
    print(f"  管理 {'已启用（ADMIN_TOKEN 已配置）' if ADMIN_TOKEN else '未配置 ADMIN_TOKEN，管理接口关闭'}")
    print(f"  数据库 {DB_PATH}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
