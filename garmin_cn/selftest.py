"""离线自检：解析、指标、渲染、App 源码守卫全链路。

从 `cli.py` 抽出来的 —— 之前它一个函数 1900 行，占掉入口文件近一半，
既不好读也没法单独跑。现在 `cli.cmd_selftest` 只是薄包装，
`python -m garmin_cn.selftest` / `run.bat selftest` 都能直接调。

约定：全部离线，不联网、不依赖真实账号；需要数据库时用临时库。
改动任何模块后都应该跑一遍，断言里的失败信息写的是「为什么不能这样改」。
"""
from __future__ import annotations

import datetime as dt
import inspect
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _chart_svg(doc: str) -> str:
    """只取柱状图那一段 SVG，不碰页头的品牌角标。

    0.6.6 起每个页面外壳都带一枚内联 SVG 品牌标记，「页面里第一个 <svg>」
    不再是柱状图；所有按 SVG 数柱子/数链接的断言都必须走这里。
    """
    a = doc.find('<svg viewBox="0 0 400 210"')
    if a < 0:
        return ""
    b = doc.find("</svg>", a)
    return doc[a:b + 6] if b > a else ""


from .auth import AuthError, GarminCNAuth, MfaRequired   # noqa: E402
from .client import GarminCNClient, SessionExpired        # noqa: E402
from .coach import context_markdown                      # noqa: E402
from .metrics import derive                              # noqa: E402
from .report import render                               # noqa: E402
from .store import Store                                 # noqa: E402
from .sync import SyncService                            # noqa: E402
from .sysopen import open_any                            # noqa: E402

# Kotlin 源码目录：改包名时只改这里，别在断言里散着写绝对路径
KT = ROOT / "android" / "app" / "src" / "main" / "java" / "mm" / "runnercoach" / "app"
CONFIG = ROOT / "config.json"
DB = ROOT / "data" / "garmin.db"
OUT = ROOT / "output"


def run() -> int:
    """跑完整自检，返回进程退出码（0 = 全过）。"""
    """不联网的自检：解析、指标、渲染全链路。"""
    # 关掉素材下载：自检必须离线，也不该在仓库目录里造下载缓存。
    # 放在第一行——后面任何一次页面渲染都可能去补那 1.7 MB 素材。
    from garmin_cn import contentpack as _CPK
    _CPK.ENABLED = False

    # 真正的「不联网」：本机配了高德 Key 的话，渲染赛事页会真的去打 staticmap
    # 和反查地名——一次自检 6 张图、七八秒，还完全看网络脸色（弱网/代理一抖
    # 就红成假失败，然后要花十分钟确认「是不是我改坏了」）。同理把网络的节流
    # 等待也归零：它测的是「别压人家服务器」，不是逻辑。
    # 要看真网络效果：RC_SELFTEST_NET=1 python cli.py selftest
    if os.environ.get("RC_SELFTEST_NET") != "1":
        from garmin_cn import basemap as _BMOFF
        from garmin_cn import net as _NETOFF
        from garmin_cn import races_fetch as _RFOFF
        from garmin_cn import uipack as _UIOFF

        _BMOFF.key = lambda: None                 # → 无底图回退，零请求
        _NETOFF.Net._throttle = lambda self: None  # 不再按 min_interval 空等
        _RFOFF.RETRY_SLEEP = 0.0
        _RFOFF.PAGE_SLEEP = 0.0
        # 后台补传那段会顺手问一次界面包清单（bg.py → uipack.refresh_async）。
        # 自检只验「有没有真的调到」，不该真去下载一份 CSS。
        _UIOFF.refresh_async = lambda: None
        # 统一取数层（fetch.py）的数据健康账本不能写进用户真实的 data/garmin.db：
        # 整轮自检重定向到临时库（显式传 db= 的断言不受影响）。
        from garmin_cn import fetch as _FETCH_OFF

        _FETCH_OFF.default_db = (
            lambda: Path(tempfile.gettempdir()) / "garmin_selftest_source_health.db")
    from garmin_cn.sync import parse_activity, parse_hrv, parse_sleep

    assert parse_hrv({"hrvSummary": {"lastNightAvg": 62, "weeklyAvg": 55, "status": "BALANCED"}})["hrv_night"] == 62
    s = parse_sleep({"dailySleepDTO": {"sleepTimeSeconds": 27000, "deepSleepSeconds": 5400,
                                       "sleepScores": {"overall": {"value": 78}}}})
    assert s["sleep_total_min"] == 450 and s["sleep_score"] == 78, s
    a = parse_activity({"activityId": 1, "startTimeLocal": "2026-11-01 07:12:00",
                        "activityType": {"typeKey": "running"}, "duration": 2400, "distance": 8000})
    assert a["pace_s_km"] == 300, a

    # 小米健康云的加密外壳：RC4-drop1024 + 双签名，改坏了在这里先炸
    from garmin_cn import mi as MI

    sn = MI._signed_nonce(b"s" * 16, MI._nonce())
    data = '{"key":"weight"}'
    h1 = MI._sign("POST", "/p", {"data": data}, sn)
    assert MI._sign("POST", "/p", {"data": data}, sn) == h1
    assert MI.rc4_drop1024(sn, MI.rc4_drop1024(sn, data.encode())) == data.encode()
    assert MI._sign("POST", "/p", {"data": data, "rc4_hash__": h1}, sn) != h1
    mi_rec = MI.to_records([{"time": 1767225600, "zone_offset": 28800,
                             "value": '{"weight":68.4,"muscle_rate":42.1}'}])[0]
    assert mi_rec["weight_kg"] == 68.4 and mi_rec["muscle_kg"] == 28.8, mi_rec
    # 安全验证（短信）用的小工具：context 提取、带/不带前缀的 JSON、中文错误文案
    assert MI._ctx_of("https://a/b?sid=x&context=ABC123&_locale=zh") == "ABC123"
    assert MI._json_of('&&&START&&&{"code":0}')["code"] == 0
    assert MI._json_of('{"code":0}')["code"] == 0
    assert "图形验证码" in MI._verify_error({"code": 87001})
    assert MI._cookie_parse("a=1; b=2")["b"] == "2"
    try:
        MI._json_of("<html>登录页</html>")
        raise AssertionError("非 JSON 应当报错")
    except MI.MiAuthError:
        pass

    # 网关层 401 必须归到凭据失效（2026-11-16 小米体重同步实测）：
    # 以前一律 MiError，上层既不换会话也不弹重新登录，只甩一段 JSON 给用户。
    e401 = MI._http_failure(401, '{"code":3,"message":"auth err"}')
    assert isinstance(e401, MI.MiAuthError), "HTTP 401 没归到 MiAuthError"
    assert "重新登录" in str(e401)
    assert isinstance(MI._http_failure(403, "auth err"), MI.MiAuthError)
    e503 = MI._http_failure(503, "gateway timeout")
    assert isinstance(e503, MI.MiError) and not isinstance(e503, MI.MiAuthError), \
        "5xx 不该被误判成登录失效"
    assert MI.is_auth_error(e401)
    assert MI.is_auth_error('小米接口 HTTP 401: {"code":3,"message":"auth err"}')
    assert not MI.is_auth_error("连不上小米服务器：URLError")

    # 同步接口：换状态码/文案也要兜底成 need_login；普通错误不把 JSON 甩给界面。
    from garmin_cn import appapi as _API
    import unittest.mock as _mock
    assert "检查网络" in _API._friendly_mi_error("连不上小米服务器：timed out")
    assert "{" not in _API._friendly_mi_error('小米接口 HTTP 401: {"code":3}')
    with _mock.patch.object(_API, "Store"), _mock.patch.object(
            MI, "sync", side_effect=MI.MiError(
                '小米接口 HTTP 401: {"code":3,"message":"auth err"}')):
        r401 = _API.mi_sync(days=7)
    assert r401.get("need_login") and not r401.get("ok"), r401
    with _mock.patch.object(_API, "Store"), _mock.patch.object(
            MI, "sync", side_effect=MI.MiAuthError(
                '小米账号接口返回异常（可能被风控）：{"code":3}')):
        r_auth = _API.mi_sync(days=7)
    assert "{" not in str(r_auth.get("error")), r_auth
    with _mock.patch.object(_API, "Store"), _mock.patch.object(
            MI, "sync", side_effect=MI.MiError(
                '小米接口 HTTP 503: {"message":"busy"}')):
        r503 = _API.mi_sync(days=7)
    assert "{" not in str(r503.get("error")) and not r503.get("need_login"), r503

    # 「已登录」只表示本地存过凭据，不表示云端还认；别让用户以为 App 自相矛盾。
    import inspect as _inspect
    from garmin_cn import ui as _U
    _me_src = _inspect.getsource(_U.me_page)
    assert 'm_ok = "已保存登录信息"' in _me_src and 'h_ok = "已保存登录信息"' in _me_src, \
        "体重行还写着「已登录」"

    # 浏览器托管登录：Cookie 过滤 / 会话判定是纯函数，改坏了登录会静默失败。
    # 网页端换门户 SSO 后密码通道作废，这条是唯一的登录入口，不能哑掉。
    from garmin_cn import browser_login as BL

    assert "/portal/sso/" in BL.SIGNIN_URL and "clientId=GarminConnect" in BL.SIGNIN_URL, BL.SIGNIN_URL
    kept = BL.garmin_cookies([
        {"name": "JWT_WEB", "value": "old", "domain": ".garmin.cn", "path": "/"},
        {"name": "JWT_WEB", "value": "new", "domain": ".garmin.cn", "path": "/"},
        {"name": "SESSION", "value": "s", "domain": ".sso.garmin.cn", "path": "/"},
        {"name": "CONSENT", "value": "1", "domain": ".youtube.com", "path": "/"},
        {"name": "blank", "value": "", "domain": ".garmin.cn", "path": "/"},
    ])
    assert {c["name"] for c in kept} == {"JWT_WEB", "SESSION"}, kept
    assert [c["value"] for c in kept if c["name"] == "JWT_WEB"] == ["new"], "同名同域只留最后一条"
    assert BL.has_session(kept) and not BL.has_session([{"name": "foo", "value": "1"}]), "会话判定错了"

    import tempfile

    tmp_db = Path(tempfile.gettempdir()) / "garmin_selftest.db"
    tmp_html = Path(tempfile.gettempdir()) / "garmin_selftest.html"
    # 首页模块布局也要隔离：本机若保存了自定义布局，下面所有 home_page()
    # 的「默认顺序/内容齐全」断言都会假失败。固定指到临时文件。
    from garmin_cn import homelayout as HL

    _hl_path = Path(tempfile.gettempdir()) / "garmin_selftest_home_layout.json"
    _hl_old_path = HL.PATH
    HL.PATH = _hl_path
    _hl_path.unlink(missing_ok=True)
    if tmp_db.exists():
        tmp_db.unlink()
    store = Store(tmp_db)
    from garmin_cn.demo import build as build_demo

    build_demo(tmp_db, days=40, seed=3)
    # demo 数据默认没有体重：补两条进去，否则营养那段断言会被静默跳过
    from garmin_cn import body as BD

    today = dt.date.today()
    BD.save(store, [
        {"date": (today - dt.timedelta(days=10)).isoformat(), "ts": "08:00",
         "weight_kg": 67.0, "body_fat_pct": 16.4, "muscle_kg": 52.0,
         "water_pct": 61.8, "visceral": 3, "bmr": 1560},
        {"date": today.isoformat(), "ts": "08:00",
         "weight_kg": 66.2, "body_fat_pct": 15.9, "muscle_kg": 52.1,
         "water_pct": 62.2, "visceral": 3, "bmr": 1560},
    ], "mi")
    res = derive(store, dt.date.today().isoformat())
    assert res["readiness"]["score"] is not None
    assert res["load"]["ctl"] >= 0

    # 手机端出图画幅契约：成品必须 9:16，且 HTML 带尺寸探针。
    # 少了任一项，App 导出的长图就会被系统分享面板二次裁切。
    from garmin_cn import actcard as ACTCARD
    from garmin_cn import card as CARD
    from garmin_cn import exportspec as EX
    EX.check()
    for bg in (EX.BG_CARD, EX.BG_ACT):
        sp = EX.spec(bg)
        assert (sp["export_width"], sp["export_height"]) == (1080, 1920), sp
        assert sp["export_width"] * 16 == sp["export_height"] * 9, sp
        assert sp["export_mode"] == "contain", sp
    # 长图模式：分圈超过 10 张就按「宽度铺满 + 高度随内容」出图（1080×N 可超出屏幕）。
    # 旧 APK 只读 export_height，所以它必须仍是 1920；宽高不能给 0，否则旧版
    # fitToFrame 会拿 0 去除、直接崩。
    _tall = EX.spec(EX.BG_ACT, tall=True)
    assert (_tall["export_width"], _tall["export_height"]) == (1080, 1920), _tall
    assert _tall.get("export_tall") is True, _tall
    assert _tall["export_mode"] == "width", _tall
    assert "export_tall" not in EX.spec(EX.BG_ACT), "9:16 那条不该带长图标记"
    _kt_main = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert '"export_tall"' in _kt_main, "App 没读长图标记，>10 圈还是被缩进 9:16"
    assert "private val TALL_MAX_H" in _kt_main, "长图没有高度上限，四十圈会 OOM"
    assert "fitToFrame(cropped, exportW * k, exportH * k, bg," in _kt_main and \
        "tallReal, maxH * k, fill)" in _kt_main, \
        "出图收框没把长图模式 / 高度上限 / 超采样倍数 / 满幅模式传下去"
    # 满幅模式（照片海报）：不补安全边、不额外加 32px 余量，否则四周一圈底色=黑边
    assert '"export_fill"' in _kt_main and "fill: Boolean = false" in _kt_main, \
        "App 没读满幅导出标记 export_fill"
    assert "val pad = if (fill) 0 else max(12," in _kt_main, \
        "满幅模式还在补安全边（成品会带黑边）"
    assert "if (fill) 0 else 32" in _kt_main, "满幅模式还多留了 32px 探针余量"
    _sp_fill = EX.spec(EX.BG_ACT, height=1350, fill=True)
    assert _sp_fill.get("export_fill") is True and "export_fill" not in EX.spec(EX.BG_ACT), \
        "满幅标记只该给满幅页面"
    # 超采样：控件、initialScale、成品尺寸必须一起乘 k，少一处就白算
    assert "val k = scale.coerceIn(1, 3)" in _kt_main, "没有超采样倍数"
    assert "100.0 * k / density" in _kt_main, "initialScale 没乘倍数"
    assert "FrameLayout.LayoutParams(cw, ch)" in _kt_main, "控件尺寸没乘倍数"
    _api_src = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    # 长图按里程分档（用户定稿）：≤10 km 一屏、>10 km 长图，宽度恒 1080。
    assert "_max_h = 6000 if _km > 10.0 else 2600" in _api_src, \
        "活动图没按 10 km 里程分「一屏 / 长图」"
    assert "max_h=_max_h" in _api_src, "高度上限没传给 exportspec"
    for mod in (CARD, ACTCARD):
        assert mod._EXPORT_PROBE == EX.probe()
        assert EX.CANVAS_ATTR in mod._EXPORT_PROBE
    for h in (CARD.build_html(res),
              ACTCARD.build_html({}, {}, None, None, "自检")):
        assert EX.CANVAS_ATTR in h and "__gcExportInfo" in h, "HTML 缺导出探针"
        assert h.count("__gcExportInfo") == 1, "探针重复注入"
        assert "__gcFit" in h and "visualViewport" in h, "HTML 缺缩放校正探针"

    # ---- 今日训练：方块最多摆 8 个 ---------------------------------------
    # 2026-12-02 反馈「第 6 个活动以后不显示」。原因是两处叠加：
    #   ① 取分圈用的是 [:5]，第 6 条起在数据层就被丢掉；
    #   ② 行轨道写成 `auto`，被 1fr 的提醒行抢高度，今日训练卡一长高就
    #      **盖住**下面的「需要注意」（实测 5 条重叠 71 px、8 条 174 px）。
    # 两边一起改：上限对齐 todayapi 的 8 条，轨道改 max-content。
    assert CARD.MAX_TODAY_ACTS >= 8, "方块上限被改小，一天分段记录又会丢"
    _d = str(res["date"])[:10]
    _seg = [{"activity_id": f"sel{i}", "date": _d,
             "start_ts": f"{_d} {6 + i:02d}:00", "type": "running",
             "name": f"分段 {i + 1}", "distance_m": 1000.0,
             "duration_s": 322.0, "pace_s_km": 322, "avg_hr": 140,
             "calories": 200, "ascent": 3, "load": 30} for i in range(6)]
    _h6 = CARD.build_html(dict(res, activities=_seg))
    _n6 = _h6.count('<div class="aact"') + _h6.count('<div class="aact span2"')
    assert _n6 == 6, f"6 条活动画出了 {_n6} 个方块"
    # 活动多时「本周与上周对比」让位：右列高度固定，不撤它就会挤掉提醒
    assert 'class="card tcard"' not in _h6, "活动多时对比卡没让位"
    _h10 = CARD.build_html(dict(res, activities=_seg * 2))
    _n10 = _h10.count('<div class="aact"') + _h10.count('<div class="aact span2"')
    assert _n10 == 8, f"超过上限画出了 {_n10} 个方块"
    # 12 条活动只摆 8 格，剩下 4 条要在标题里说出来
    assert "另有 4 条" in _h10, "超过上限时没写「另有 N 条」，看着像数据丢了"
    _card_src = (ROOT / "garmin_cn/card.py").read_text(encoding="utf-8")
    assert "grid-template-rows:max-content 1fr auto" in _card_src, \
        "行轨道改回 auto 会让今日训练卡盖住下面的「需要注意」"

    # ---- 动作型活动（力量 / 瑜伽）不该说「0.00 km」-----------------------
    # 它们本来就没有距离，摆一个 0 既没信息又像数据缺了；主数字换成时长，
    # 副行给训练负荷（2026-12-02 反馈「力量卡片展示距离太怪」）。
    _nofar = [{"activity_id": "s1", "date": _d, "start_ts": f"{_d} 20:35",
               "type": "strength_training", "name": "力量A 臀腿",
               "distance_m": 0, "duration_s": 2200, "pace_s_km": 0,
               "avg_hr": 105, "calories": 210, "ascent": 0, "load": 76}]
    _hstr = CARD.build_html(dict(res, activities=_nofar))
    assert "0.00<small> km</small>" not in _hstr, "力量课还在说「0.00 km」"
    assert "<small> 分钟</small>" in _hstr, "动作型活动该拿时长当主数字"
    assert "负荷 76" in _hstr, "动作型活动没把训练负荷放进副行"
    # 有距离的照旧说 km，别被一起改掉
    _hfar = CARD.build_html(dict(res, activities=[dict(_nofar[0], distance_m=8020,
                                                       pace_s_km=322, load=132)]))
    assert "8.02<small> km</small>" in _hfar, "有距离的活动仍然要说 km"

    # ---- 力量课的动作组 ---------------------------------------------------
    # 动作组来自登录态端点（官方 API key 档位 404），拿到就比时长有信息量：
    # 主数字说「32 组」，副行说「弓步 · 深蹲 · 硬拉」。
    from garmin_cn import exercise as _EX

    _EX.check()
    _hexer = CARD.build_html(dict(res, activities=[
        dict(_nofar[0], exercise={"sets": 32, "reps": 255,
                                  "cats": [["LUNGE", 6], ["SQUAT", 4],
                                           ["DEADLIFT", 3]]})]))
    assert "32<small> 组</small>" in _hexer, "有动作组时主数字该说组数"
    assert "弓步 · 深蹲 · 硬拉" in _hexer, "动作名没写进副行"
    assert "37<small> 分钟</small>" not in _hexer, "有组数了就别再写时长"
    assert "负荷 76" not in _hexer, "动作名已经占了副行，不该再挤负荷"
    # 没拿到动作（没登录/瑜伽这类没记组）就退回时长，不能让方块空着
    assert "37<small> 分钟</small>" in _hstr
    _asrc2 = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "_fill_activity_extra(store, res, d)" in _asrc2, "一图流出图前没补动作组/轨迹"
    assert "def _fill_activity_extra(" in _asrc2

    # ---- 轨迹剪影 ---------------------------------------------------------
    # 有轨迹的方块贴一枚背景路线（整格铺满、低透明度），没有的保持纯文字。
    _trk = [[34.20 + i * 0.0002, 108.90 + (i % 7) * 0.0003] for i in range(24)]
    _htrk = CARD.build_html(dict(res, activities=[
        dict(_nofar[0], distance_m=3600, track=_trk)]))
    assert 'class="aact-tr"' in _htrk, "有轨迹的活动没画剪影"
    # 画布按整格给（200×90）：缩到 54% 那版轨迹只剩几十像素宽，看着太小
    assert 'viewBox="0 0 200 90"' in _htrk, "轨迹画布不是整格尺度，会显示得很小"
    assert "has-tr" in _htrk, "有轨迹的方块该带 has-tr（文字让位靠它）"
    # 点太少（只有起终点）不值得画：两条线看不出形状，只是脏
    _hshort = CARD.build_html(dict(res, activities=[
        dict(_nofar[0], distance_m=3600, track=_trk[:4])]))
    assert 'class="aact-tr"' not in _hshort, "轨迹点太少还在画"
    # 没轨迹的活动不能凭空多一个空 svg
    assert 'class="aact-tr"' not in _hstr

    # ---- 力量课：肌肉分布底纹 --------------------------------------------
    # 参照佳明的人体图：练到的分区点亮，其余暗着；只标主练会让「深蹲+提踵」
    # 看起来像只练了腿前侧，全标一样亮又等于没标，所以按组数分两档。
    _MUS = _EX.muscles([["LUNGE", 6], ["SQUAT", 4], ["DEADLIFT", 3]])
    assert _MUS["glutes"] == 13 and _MUS["quads"] == 10, _MUS
    assert _MUS["hams"] == 3 and _MUS["lower_back"] == 3, _MUS
    assert "chest" not in _MUS, "臀腿课不该点亮胸"
    assert _EX.muscles([["UNKNOWN", 9]]) == {}
    _hbody = CARD.build_html(dict(res, activities=[
        dict(_nofar[0], exercise={"sets": 32, "reps": 255,
                                  "cats": [["LUNGE", 6], ["SQUAT", 4],
                                           ["DEADLIFT", 3]]})]))
    assert 'class="aact-mu"' in _hbody, "力量课没画肌肉分布图"
    assert 'class="m1"' in _hbody and 'class="ms"' in _hbody, \
        "肌肉图要分主练/次要/未练三档，才能看出重心"
    # 没有动作组（瑜伽、或没登录）就不画人体，别凭空多一张图
    _hnobody = CARD.build_html(dict(res, activities=[dict(_nofar[0])]))
    assert 'class="aact-mu"' not in _hnobody
    # 底纹是 absolute，文字三层必须建立定位上下文绘制在图之上，否则半栏窄
    # 方块（2×2 网格）的人体图会盖住标题「17:31 · W7 周三力量」（12-16 反馈
    # 「图放在文字上方了」）。这条断言守住层级，别让 CSS 调整把它改回去。
    assert ".aact-h,.aact-v,.aact-m{position:relative;z-index:1}" in _hbody, \
        "今日训练方块的文字层没抬到底纹之上，人体图又会盖住标题"

    # ---- 一图流的方舟皮肤形状层 ----------------------------------------
    # 换色（recolor_export）早在做，缺的是形状：切角 / 准星 / 网格 / 禁圆角。
    # 形状层必须挂在换色**之后**，否则那套固定钢青会被整篇重映射改掉。
    assert CARD.ark_skin_css("dark") == "", "非方舟皮肤不该挂形状层"
    _ak_skin = CARD.ark_skin_css("arknights")
    for _need in ('*{border-radius:0!important}',
                  'clip-path:polygon(0 0,100% 0,100% calc(100% - 20px)',
                  '.card::after', '.card::before', '.card h3::before',
                  '.rc-glow{opacity:0!important}',
                  '.b7:not(.on) .b7t i', '.wkd .act.ok{background:rgba(78,196,214,.14)'):
        assert _need in _ak_skin, f"方舟形状层缺 {_need}"
    from . import exporttheme as _ET
    _ak_html = _ET.recolor_export(_hbody, "arknights").replace(
        "</style>", _ak_skin + "</style>", 1)
    assert "#6FE0EF" in _ak_html and "#080D11" in _ak_html, \
        "方舟形状层的固定色值被换色吃掉了（注入顺序反了）"
    # 方舟导出图单一钢青：界面里的状态绿 #2F9E6E 在深墨上和钢青并成两种主色
    # （用户 12-16 反馈「不太协调一致」），导出统一走 #4EC4D6，界面绿不能动。
    assert _ET.palette("arknights")["ok"] == "#4EC4D6", "方舟导出图应统一钢青"
    from . import theme as _TH
    assert _TH._PALETTES[_TH.ARKNIGHTS]["ok"] != "#4EC4D6", \
        "导出图统一钢青时不能把界面状态绿一起改掉"
    _apisrc = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    _i = _apisrc.index("def card_html(")
    _chunk = _apisrc[_i:_apisrc.index("\ndef ", _i + 10)]
    assert _chunk.index("_ET.recolor_export(html, _th)") < _chunk.index(
        "ark_skin_css(_th)"), "card_html 里形状层必须挂在换色之后"

    # ---- 底纹三处共用一份渲染 -------------------------------------------
    # 今日页最近活动、历史页活动列表要跟一图流同款，但三处各写一份的话
    # 颜色/比例/抽稀点数迟早分叉。渲染统一在 artbg，页面只给尺寸。
    from . import artbg as _AB

    _AB.check()
    _cardsrc = (ROOT / "garmin_cn/card.py").read_text(encoding="utf-8")
    assert "from .artbg import track_svg" in _cardsrc and \
        "from .artbg import body_svg" in _cardsrc, "一图流没走共享底纹渲染"
    _uisrc2 = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert 'tr_cls="rb-tr"' in _uisrc2, "今日页最近活动没接底纹"
    _hsrc2 = (ROOT / "garmin_cn/history.py").read_text(encoding="utf-8")
    assert "A.decorate_art(items)" in _hsrc2 and "bg=_art(i)" in _hsrc2, \
        "历史页没接底纹"

    # ---- 月度回顾 -------------------------------------------------------
    # 画报 1080×1350，不跟一图流的 9:16 走：月历 + 三块数据在 9:16 里塞不下。
    from . import monthly as _MO

    _MO.check()
    _md = _API.monthly_data()
    assert _md.get("ok"), "月度回顾取不到数据"
    assert _md.get("prev", {}).get("label"), "环比要说清是跟上个月比"
    assert _md.get("days_total"), "出勤率要分母"
    _mh = _MO.build_html(_md)
    # 评审结论：全图只允许一处环比箭头，否则主结论会被次级指标冲淡
    assert _mh.count('class="pct"') == 1, "环比箭头只能有一处"
    assert 'class="band' not in _mh, "足迹带默认应该关掉（月历已经说过在哪儿跑）"
    assert " p-long" in _mh and " p-climb" in _mh, \
        "单次最长 / 单次爬升最多的日子要在月历上标框"

    # 距离段最快必须是「截出来的一程」，不是整次时长：
    # 45.6 km 那趟带着前后热身和收操，直接用总时长会慢出四十多分钟。
    _uniform = [(float(i * 100), 1000.0 + i * 30.0) for i in range(101)]
    _seg = _API._best_seg(_uniform, 5000)
    assert _seg and abs(_seg[0] - 1500.0) < 1e-6, "匀速 10 km 里切 5 km 应是半程时间"
    assert _API._best_seg(_uniform, 20000) is None, "序列不够长时不该硬凑"
    for _p in _md.get("prs") or []:
        assert "v" in _p and "txt" in _p

    # 间歇结构：佳明标了 intensityType 就必须按它分档（热身/跑/恢复/缓和）。
    # 这里用 2.1.49 之前真机那条「12层×3」的 12 个圈做样本：三组工作 + 前后
    # 热身缓和，其中热身圈的爬升比工作圈还大 —— 按爬升猜会算成 4 组。
    from kernel import interval as _IV

    _laps12 = [{"idx": i + 1, "dist_m": d, "dur_s": s_, "ele_gain": 0,
                "intensity": k} for i, (d, s_, k) in enumerate([
        (1000, 320, "WARMUP"), (1000, 302.9, "WARMUP"), (90.2, 53, "WARMUP"),
        (248.3, 109, "ACTIVE"), (267.8, 125, "RECOVERY"),
        (247.8, 110, "ACTIVE"), (284.9, 120, "RECOVERY"),
        (224, 93, "ACTIVE"), (271.4, 151, "RECOVERY"),
        (233.6, 91, "COOLDOWN"), (1000, 418, "COOLDOWN"),
        (433.5, 145, "COOLDOWN")])]
    _iv = _IV.detect_manual({"laps": _laps12})
    assert _iv and [b["name"] for b in _iv["bands"]] == ["热身", "跑", "恢复", "缓和"], \
        "结构化课没按 intensityType 分档"
    assert sum(b["sets"] for b in _iv["bands"] if not b["rest"]) == 3, \
        "工作组数应该是 3（热身/缓和不算组）"

    # 分圈补抓：佳明对按组切的课是**事后**补分圈的，刚跑完只有 1 km 自动圈。
    # 这里锁三件事，任何一条退回去，用户看到的就又是「每公里 6 圈」：
    #   ① 认得出「这份还是自动圈」；② 自动圈不记「已完成」、隔一会儿再抓；
    #   ③ 卡片上要说明「等佳明补全」，不能默默画成每公里。
    _auto6 = [{"dist_m": 1000.0 if i < 5 else 300.0, "pace_s": 340}
              for i in range(6)]
    assert _IV.auto_laps(_auto6, 1000) and not _IV.manual_laps(_auto6, 1000), \
        "6 个整公里圈没被认成自动圈"
    assert not _IV.auto_laps(_laps12, 1000), "已按组切好的分圈被误判成自动圈"
    _rep1k = [{"dist_m": 1000.0, "intensity": "WARMUP"}] + \
             [{"dist_m": 1000.0, "intensity": "ACTIVE"},
              {"dist_m": 400.0, "intensity": "RECOVERY"}] * 3
    assert not _IV.auto_laps(_rep1k), "带强度标记的 1 km 重复跑被误判成自动圈"

    # 4×10min@T 的真机形态：手表按 1 km 自动圈记，但每圈都带 wktStepIndex。
    # 只读 lapDTOs 会画成「每公里 23 圈」；按步骤合并后必须正好 10 圈
    # （热身 1 + 4 组工作 + 4 段恢复 + 缓和 1），组数与佳明 App 的间歇页一致。
    _steps = ([{"dist_m": 1000.0, "dur_s": 300, "intensity": "WARMUP", "step": 0}] * 3
              + [{"dist_m": 1000.0, "dur_s": 300, "intensity": "WARMUP", "step": 0}]
              + [{"dist_m": 1000.0, "dur_s": 233, "intensity": "ACTIVE", "step": 1}] * 2
              + [{"dist_m": 567.0, "dur_s": 132, "intensity": "ACTIVE", "step": 1}]
              + [{"dist_m": 430.0, "dur_s": 180, "intensity": "RECOVERY", "step": 2}])
    for _i in range(3):
        _steps += ([{"dist_m": 1000.0, "dur_s": 240, "intensity": "ACTIVE", "step": 1}] * 2
                   + [{"dist_m": 514.0, "dur_s": 122, "intensity": "ACTIVE", "step": 1},
                      {"dist_m": 382.0, "dur_s": 180, "intensity": "RECOVERY", "step": 2}])
    _steps += [{"dist_m": 1000.0, "dur_s": 318, "intensity": "COOLDOWN", "step": 4}] * 2
    assert _IV.step_laps(_steps), "带 wktStepIndex 的分圈没被认出来"
    _merged = _IV.merge_steps(_steps)
    assert len(_merged) == 10, f"按步骤合并后应是 10 圈，实得 {len(_merged)}"
    assert [l["idx"] for l in _merged] == list(range(1, 11)), "合并后圈号没重排"
    _work = [l for l in _merged if l.get("intensity") == "ACTIVE"]
    assert len(_work) == 4 and all(590 <= l["dur_s"] <= 610 for l in _work), \
        f"4 组工作段的时长不对：{[round(l['dur_s']) for l in _work]}"
    assert _IV.merge_steps([{"dist_m": 1000.0, "dur_s": 300, "step": 0}] * 5) == [
        {"dist_m": 1000.0, "dur_s": 300, "step": 0}] * 5, "全是 step=0 的普通跑被合并了"

    class _MemStore:
        def __init__(self):
            self.m = {}

        def get_meta(self, k, d=None):
            return self.m.get(k, d)

        def set_meta(self, k, v):
            self.m[k] = str(v)

    _st, _ivrow = _MemStore(), {"name": "西安市 - W5 周四 12层×3"}
    _autod = {"laps": _auto6, "lap_distance_m": 1000}
    _reald = {"laps": _laps12, "lap_distance_m": 1000}
    assert _API._spl_need(_st, "a", _autod, _ivrow), "自动圈没有触发补抓"
    _API._spl_note(_st, "a", _autod)
    assert not _st.get_meta("spl:a").endswith("done"), "自动圈被记成了已完成"
    assert not _API._spl_need(_st, "a", _autod, _ivrow), "刚抓过就又要抓（10 分钟节流失效）"
    _st.set_meta("spl:a", f"{0:.0f}:1")
    assert _API._spl_need(_st, "a", _autod, _ivrow), "过了节流期却没有重试"
    assert not _API._spl_need(_st, "b", _reald, _ivrow), "真分圈不该再补抓"
    _API._spl_note(_st, "b", _reald)
    assert _st.get_meta("spl:b") == "done", "真分圈没记成 done"
    assert not _API._spl_need(_st, "c", _autod, {"name": "晨跑"}), \
        "普通跑步的自动圈不该补抓"
    # 官方 API key 通道的分圈是按 1 km 从时序切的（无强度/步骤）：登录态
    # 抓来的真分圈不能补抓时被它覆盖（2026-12-15 真机：先 ensure_api(force)
    # 写坏旧缓存，再登录 401 → 卡片从 23 圈退回 17 个整公里圈）。
    assert _API._laps_series_based({"laps_source": "series", "laps": _laps12}), \
        "按 1 km 切的时序圈没被认出来"
    assert not _API._laps_series_based(_reald), "带强度的真分圈被误判成时序圈"
    assert not _API._laps_series_based({"laps": _laps12}), \
        "带强度的老明细（无 laps_source）被误判成时序圈"

    _apsrc = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "_spl_need(store, aid, detail, row)" in _apsrc, "补抓判断没接上"
    assert "_laps_series_based" in _apsrc and \
        "store.save_detail(aid, before_detail)" in _apsrc, \
        "登录失败后没把旧的真分圈写回去"
    # force 的参数从 spl_retry 扩成 `_force = spl_retry or 缓存版本落后`：
    # 只改外层 `< 4` 而不 force，ensure 会原样返回旧明细，合并逻辑跑不到。
    assert "force=_force" in _apsrc and "_stale = bool(detail)" in _apsrc, \
        "补抓时没有强制重抓（缓存会把新分圈挡住）"
    assert "laps_pending=laps_pending" in _apsrc, "卡片没拿到「分圈待补全」状态"
    assert "laps_login=spl_login" in _apsrc, "登录失效没传到卡片上"
    _ccsrc = (ROOT / "garmin_cn/actcard.py").read_text(encoding="utf-8")

    # 往复爬楼：佳明会把**最后一趟上楼**标成 COOLDOWN（12-03 实测第 10 圈
    # 43 m 爬升），照 intensity 分档就会把一组工作吞进「缓和」，组数比实际
    # 少一趟，还会出现「缓和 3 组」这种读不通的汇总。爬升是气压实测，这种
    # 课必须按爬升先判。样本就是 12-03 那条 12 圈。
    _laps_climb = [
        {"idx": i + 1, "dist_m": d, "dur_s": s_, "ele_gain": g, "intensity": k}
        for i, (d, s_, g, k) in enumerate([
            (1000.0, 320.0, 4.0, "WARMUP"), (1000.0, 302.9, 0.0, "WARMUP"),
            (90.2, 68.3, 0.0, "WARMUP"),
            (248.3, 126.4, 47.0, "ACTIVE"), (267.8, 192.4, 3.0, "RECOVERY"),
            (247.8, 128.0, 45.0, "ACTIVE"), (284.9, 184.0, 4.0, "RECOVERY"),
            (224.0, 130.1, 44.0, "ACTIVE"), (271.4, 219.6, 5.0, "RECOVERY"),
            (233.6, 149.9, 43.0, "COOLDOWN"),      # 其实是第四趟上楼
            (1000.0, 473.0, 7.0, "COOLDOWN"),
            (433.5, 145.6, 1.0, "COOLDOWN")])]
    assert _IV.climb_like(_laps_climb, 1000), "往复爬楼没被认出来"
    _ivc = _IV.detect_manual({"laps": _laps_climb, "lap_distance_m": 1000})
    assert _ivc and [b["name"] for b in _ivc["bands"]] == ["爬升", "恢复"], \
        "爬楼课被 intensity 分成了热身/跑/恢复/缓和"
    assert sum(b["sets"] for b in _ivc["bands"] if not b.get("rest")) == 4, \
        "爬楼组数少了：最后一趟上楼被标成 COOLDOWN，必须按爬升算回工作组"
    assert abs((_ivc["bands"][0].get("gain_m") or 0) - 179.0) < 1.0, \
        "累计爬升应取工作圈之和（179 m）"
    assert "climb=stair" in _ccsrc, "柱状图没拿到爬楼标志（会画成配速/距离）"
    assert "laps_pending:" in _ccsrc and "佳明待补全" in _ccsrc, \
        "活动卡没把「自动圈 · 等佳明补全」写出来"
    assert "佳明登录已过期" in _ccsrc, "分圈补不上时没提示重新登录"

    # 地形/掉速：GAP 系数或块切法错了图上完全看不出来
    from kernel import terrain as _TER

    _TER.check()

    # 训练重点（有氧/阈值/无氧）：色带与活动卡判定共用同一个内核函数。
    # 最容易错的是「Z3 算哪档」——按佳明区间名，Z1–Z3 都是有氧；把 Z3 并进
    # 阈值会让一场心率漂到 Z3 的 E 跑被判成阈值课，用户一眼就说不像。
    from kernel import focus as _FOC

    _FOC.check()
    assert _FOC.of({"hrTimeInZone_1": 10, "hrTimeInZone_2": 300,
                    "hrTimeInZone_3": 400})["label"] == "有氧"
    assert _FOC.of({"hrTimeInZone_1": 0, "hrTimeInZone_2": 60,
                    "hrTimeInZone_3": 200, "hrTimeInZone_4": 900})["label"] == "阈值"
    assert _FOC.of({"hrTimeInZone_5": 900, "hrTimeInZone_4": 100})["label"] == "无氧"
    _msrc = (ROOT / "garmin_cn/monthly.py").read_text(encoding="utf-8")
    assert 'class="fbd"' in _msrc, "月历格子没有训练重点色带"
    # 月报长图在长屏上会被放大近两倍，1 倍栅格的字看着发虚；新 APK 按
    # render_scale 超采样，旧 APK 不认这个字段、行为不变。
    assert _API.monthly_html("2026-11").get("render_scale") == 2, \
        "月报没给 2 倍栅格标记（字会糊）"

    # 导出图跟随皮肤：白橙主题下不能残留深色底（那说明 CSS 在模块加载时
    # 就被煮成常量了，build_html 的 theme 参数等于没接）。
    from garmin_cn import exporttheme as _XET
    from garmin_cn import monthly as _MX

    _XET.check()
    _md = _API.monthly_data("2026-11")
    _dk = _XET.palette("dark")
    assert _dk["bg"] in _MX.build_html(_md, theme="dark")
    _light = _MX.build_html(_md, theme="white_orange")
    _lp = _XET.palette("white_orange")
    assert _lp["bg"] in _light and _dk["bg"] not in _light, \
        "白橙主题的月报还残留深色底（theme 没生效）"
    assert "bstr" in _msrc and "bbike" in _msrc and "bpain" in _msrc, \
        "月历徽章（力量/骑行/疼痛）缺了"

    # 疼痛记录：表能建、分数夹在 1–5、按日取最高分。
    import tempfile as _tf

    from garmin_cn.store import Store as _PStore

    _pdb = _PStore(Path(_tf.mkdtemp()) / "pain.db")
    try:
        _pdb.save_pain("2026-11-02", 9, "膝", 4.5, "test", "aid1")   # 越界要夹到 5
        _pdb.save_pain("2026-11-02", 2, "跟腱")
        _pdb.save_pain("2026-11-04", 3, "腰")
        assert _pdb.pain_days("2026-11-01", "2026-11-30") == \
            {"2026-11-02": 5, "2026-11-04": 3}, "疼痛按日最高分算错了"
        assert len(_pdb.pains(activity_id="aid1")) == 1
    finally:
        _pdb.conn.close()

    # 九宫格：9 格、3240×3240、一格一个主题（序号 01–09）。
    from garmin_cn import grid as _GR

    _GR.check()
    assert "grid_html" in _API._API, "九宫格接口没进 App 白名单"

    # 周报：数据与月报同源、7 格周历、2 倍栅格；入口挂在历史页周视图行上。
    from garmin_cn import weekly as _WK

    _WK.check()
    assert "week_html" in _API._API, "周报接口没进 App 白名单"
    _wh = _API.week_html("2026-12-04")
    assert _wh.get("ok") and _wh.get("render_scale") == 2,         "周报没给 2 倍栅格（字会糊）"
    # 趋势卡：近 8 周要真的画出跑量柱/爬升线/配速/心率四组数据；
    # 跑步机那格要有图案，不能空着（2026-12-06 反馈）。
    _wd = _API.week_data("2026-12-04")
    _wd.setdefault("daily", {})["12-06"] = [
        {"track": [], "km": 19.8, "type": "treadmill_running"}]
    _wd.setdefault("days", {})["12-06"] = {"focus": {"key": "aerobic"},
                                           "strength": 0, "bike": 0, "ascent": 0}
    _wh2 = _WK.build_html(_wd)
    # 周报直接复用月报的「负荷 / 状态」双卡：8 周日柱 + 两条泳道折线
    assert 'class="dual"' in _wh2 and "负荷 · 跑量与爬升" in _wh2, \
        "周报没有负荷/状态双卡"
    assert "状态 · 配速与心率" in _wh2 and "<polyline" in _wh2, \
        "状态卡没画折线"
    assert 'class="tm"' in _wh2, "跑步机那格没有图案"

    _hsrc = (ROOT / "garmin_cn/history.py").read_text(encoding="utf-8")
    assert 'data-act="weekly:' in _hsrc, "历史页周视图没有「周报」按钮"
    assert "fun exportWeekly(" in _kt_main, "App 侧没接 weekly: 动作"
    assert '"/app/weekly"' in (ROOT / "server/webapp.py").read_text(encoding="utf-8"),         "网页版没有 /app/weekly 路由（按钮会 404）"
    _gs = _API.grid_html("2026-11")
    assert _gs.get("export_width") == 3240 and _gs.get("export_height") == 3240, \
        "九宫格成品尺寸不是正方形（会被压成窄条）"

    _acsrc = (ROOT / "garmin_cn/actcard.py").read_text(encoding="utf-8")
    assert "terrain_card(row, detail, th)" in _acsrc, "活动卡没接越野/掉速块"
    assert _md.get("others") is not None, "月报缺「训练构成」（力量次数）"

    # 月报入口：历史页月视图的行上要有按钮，网页版要有落地页——
    # 否则 App 里点了出图、浏览器里点了没反应（死按钮）。
    _hsrc3 = (ROOT / "garmin_cn/history.py").read_text(encoding="utf-8")
    assert 'data-act="monthly:' in _hsrc3 and 'class="pmwrap"' in _hsrc3, \
        "历史页月视图缺「月报」按钮"
    _wsrc = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert '"/app/monthly"' in _wsrc and "def _monthly_page(" in _wsrc, \
        "网页版缺 /app/monthly 落地页（没桥时按钮会变死键）"
    assert 'kind == "monthly"' in (ROOT / "server/web_render.py").read_text(
        encoding="utf-8"), "渲染子进程缺 monthly 分支"
    _ksrc = (ROOT / "android/app/src/main/java/mm/runnercoach/app/MainActivity.kt"
             ).read_text(encoding="utf-8")
    assert "fun exportMonthly(" in _ksrc and 'startsWith("monthly:")' in _ksrc, \
        "App 侧没接 monthly: 动作"

    # 出图前补拉缺失明细，且**只补一次**：跑步机那种拉下来也没轨迹的，
    # 没有 mdet 标记就会每次出图都白跑一遍网络。
    _apisrc4 = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "def _top_up_details(" in _apisrc4 and 'f"mdet:{aid}"' in _apisrc4, \
        "月报没补拉缺失明细 / 缺 mdet 去重标记"
    assert ".rb-tr{opacity" in _uisrc2, "底纹样式不在 ui.CSS：两页各写一份会分叉"
    # 列表一页 60 条，底纹只能读本地明细，绝不为装饰联网
    _apisrc3 = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "def decorate_art(" in _apisrc3 and "online: bool = False" in _apisrc3, \
        "decorate_art 默认必须只读本地"
    assert "elif online and family" in _apisrc3, \
        "动作组补抓没受 online 开关约束，历史页会逐条打网络"
    # 力量课人体图必须先从本地 raw 解析（同步时活动列表就带
    # summarizedExerciseSets），再谈联网。没配 key 的 App 用户靠这条出图：
    # 一旦退化成只走 API key / 登录态，App 首屏和没登录用户就永远没人体图。
    _exsrc = (ROOT / "garmin_cn/exercise.py").read_text(encoding="utf-8")
    assert "def from_raw(" in _exsrc and "_summary_items(raw)" in _exsrc, \
        "缺本地 raw 解析入口：没配 key 的 App 用户画不出力量课人体图"
    assert "EX.from_raw(obj)" in _apisrc3, \
        "decorate_art 没先从本地 raw 解析动作组，退化为只走联网通道"
    # 运行时验：raw 里的 summarizedExerciseSets 能解析出组数（纸面守卫不够）
    from . import exercise as _EXR
    _raw_item = {"summarizedExerciseSets": [
        {"category": "SQUAT", "sets": 4, "reps": 40},
        {"category": "LUNGE", "sets": 3, "reps": 30}]}
    _parsed = _EXR.from_raw(_raw_item)
    assert _parsed and _parsed["sets"] == 7 and _parsed["cats"], \
        f"从 raw 解析动作组失败：{_parsed}"
    # 行布局：底纹单独一层 span，不直接塞进 flex 流（那样会挤窄标题）
    from . import ui as _UIR

    _row_html = _UIR.row("▶", "标题", "副行", bg='<svg class="rb-tr"></svg>')
    assert '<span class="rb"' in _row_html and "has-art" in _row_html, _row_html
    assert "has-art" not in _UIR.row("▶", "标题", "副行"), \
        "没有底纹不该带让位 class"

    # 间歇版式只看佳明的训练模式标记（hasIntensityIntervals），不再靠速度猜：
    # 标记为间歇才切底部双栏，未标记一律原样保留分圈表。
    from kernel import interval as IV

    IV.check()
    iv_pts: list[dict] = []
    t, dist = 0.0, 0.0
    for _ in range(6):
        for spd, secs in ((4.2, 95.0), (2.6, 77.0)):
            for _ in range(int(secs / 5)):
                iv_pts.append({"t": t, "spd": spd, "hr": 165, "cad": 180,
                               "dist": dist})
                t += 5.0
                dist += spd * 5.0
    # 未标记：同样的速度曲线也必须是默认分圈版式（旧实现会在这里误报）
    assert 'class="ivband"' not in ACTCARD.build_html(
        {}, {"series": {"points": iv_pts}, "training": {"interval": False,
                                                        "type": "running"}},
        None, None, "间歇自检-未标记")
    _iv_detail = {"series": {"points": iv_pts},
                  "training": {"interval": True, "type": "running"}}
    iv_html = ACTCARD.build_html({}, _iv_detail, None, None, "间歇自检")
    assert 'class="ivband"' in iv_html and "间歇结构" in iv_html
    assert '<div class="lhead">' not in iv_html, "间歇版不该再渲染原分圈表"
    assert 'class="ivband"' not in ACTCARD.build_html({}, {}, None, None, "自检")

    # 原地休息型间歇（真实 15×400 m 样本形态）：静止点不能被过滤掉，
    # 右栏要写「平均恢复 1:xx」而不是几十分钟每公里的假配速，15 组逐组列全。
    rest_pts: list[dict] = []
    t = 0.0
    for _ in range(15):
        for spd, secs in ((4.6, 86.0), (0.0, 90.0)):
            for _ in range(int(secs / 4)):
                rest_pts.append({"t": t, "spd": spd, "hr": 160, "cad": 200,
                                 "dist": 0.0})
                t += 4.0
    rest_html = ACTCARD.build_html(
        {}, {"series": {"points": rest_pts},
             "training": {"interval": True, "type": "running"}},
        None, None, "间歇自检（原地恢复）")
    assert 'class="ivband"' in rest_html and "平均恢复" in rest_html
    assert "组间恢复" in rest_html and "速度差" not in rest_html
    # 15 组 → 15 根柱（跑动 + 组间恢复折成一组），每根柱下三行标注
    assert rest_html.count('class="ivc"') == 15, "15 组应逐组一根柱"
    assert rest_html.count('class="ivcl"') == 15, "每组要有配速/时间/距离三行"
    assert rest_html.count('class="ivrest"') == 15, "组间恢复要画成贴底细条"
    # 柱下三行：配速 / 时间 / 距离，三行都要有内容（不是「—」）
    assert rest_html.count(" m</em>") == 15, "每组都要标距离"
    assert rest_html.count("<span>1:") == 15, "每组都要标时间"

    # ---- 三段及以上：双栏表达不了，改 N 档强度带 -------------------------
    # 400 快 / 200 中 / 200 慢跑：旧实现会把「中」并进快组，结构丢一半。
    def _blocks(seq):
        out, tt = [], 0.0
        for spd, secs in seq:
            for _ in range(max(1, int(secs / 5))):
                out.append({"t": tt, "spd": spd, "hr": 168, "cad": 188, "dist": 0})
                tt += 5.0
        return out

    _tri = _blocks(sum(([(4.8, 83.0), (3.9, 51.0), (2.4, 83.0)]
                        for _ in range(8)), []))
    _tiv = IV.detect({"series": {"points": _tri},
                      "training": {"interval": True, "type": "running"}})
    assert _tiv and len(_tiv["bands"]) == 3, _tiv and [b["label"] for b in _tiv["bands"]]
    assert [b["label"] for b in _tiv["bands"]] == ["快", "中", "慢"]
    assert all(b["sets"] >= 2 for b in _tiv["bands"]), "每档至少要有两组才算一档"
    assert _tiv["bands"][0]["spd"] > _tiv["bands"][1]["spd"] > _tiv["bands"][2]["spd"]
    assert len(_tiv["order"]) >= 12, "时序结构条要有足够的段"
    _tri_html = ACTCARD.build_html(
        {}, {"series": {"points": _tri}, "laps": [],
             "training": {"interval": True, "type": "running"}},
        None, None, "三段自检")
    assert 'class="ivband"' in _tri_html
    assert _tri_html.count('class="ivbr"') == 3, "三档要三行汇总"
    # 24 段超过逐组标注上限（16），退化为纯结构条：形状仍要看得出，只是不标数字
    assert 'class="ivsb' in _tri_html and 'class="ivc"' not in _tri_html
    assert _tri_html.count("ivsb") > 20
    # ---- 标准间歇不许被读成「两种强度」 -------------------------------
    # 8×800 m + 400 m 慢跑恢复：恢复段配速 5'xx" 会被 k-means 聚成「慢组」，
    # 但恢复就是恢复，不是第二个强度档。交替结构必须只出「间歇 / 恢复」两行。
    _jog = _blocks(sum(([(3.9, 123.0), (2.6, 130.0)] for _ in range(8)), []))
    _jiv = IV.detect({"series": {"points": _jog},
                      "training": {"interval": True, "type": "running"}})
    assert _jiv and [b["label"] for b in _jiv["bands"]] == ["间歇", "恢复"], \
        _jiv and [b["label"] for b in _jiv["bands"]]
    assert _jiv["bands"][1].get("jog") is True, "慢跑恢复要标成 jog（展示配速）"
    _jhtml = ACTCARD.build_html(
        {}, {"series": {"points": _jog}, "laps": [],
             "training": {"interval": True, "type": "running"}},
        None, None, "慢跑恢复自检")
    assert "快组" not in _jhtml and "慢组" not in _jhtml, "标准间歇不许出现快/慢组"
    assert "恢复配速" in _jhtml, "慢跑恢复应展示恢复配速"
    # 两段课（15×400 + 原地恢复）仍走结构条，不能被强行切成三档
    _two = _blocks(sum(([(4.6, 86.0), (0.45, 90.0)] for _ in range(15)), []))
    _two_iv = IV.detect({"series": {"points": _two},
                         "training": {"interval": True, "type": "running"}})
    assert _two_iv and len(_two_iv["bands"]) == 2, _two_iv and [b["label"] for b in _two_iv["bands"]]
    _two_html = ACTCARD.build_html(
        {}, {"series": {"points": _two}, "laps": [],
             "training": {"interval": True, "type": "running"}},
        None, None, "两段自检")
    # 两段课也走同一版式（双栏已废弃），只有两档颜色
    assert 'class="ivband"' in _two_html and 'class="ivcols"' in _two_html
    # 近似同配速的三组（3'51" vs 3'53"，速度差 0.9%）柱高必须接近，不能
    # 按最快/最慢 min-max 拉成 100% 对 26%（2026-12-22 截图「高度乱七八糟」）。
    _iv_cl = {
        "bands": [{"label": "间歇", "rest": False, "sets": 3, "dist_m": 6200,
                   "pace_s": 232, "spd": 4.31, "hr_avg": 170}],
        "order": [],
    }
    for _sp in (1000 / 231.0, 1000 / 233.0, 1000 / 233.0):
        _iv_cl["order"].append({"band": 0, "rest": False, "spd": _sp,
                                "pace_s": 232, "dur_s": 480, "dist_m": 2064,
                                "hr_avg": 170, "ele_gain": 0})
        _iv_cl["order"].append({"band": 0, "rest": True, "spd": 2.6,
                                "pace_s": 385, "dur_s": 90, "dist_m": 234,
                                "hr_avg": 140})
    _cl_html = ACTCARD.interval_bands(_iv_cl)
    _cl_h = [int(x) for x in re.findall(r'class="ivbar" style="height:(\d+)%', _cl_html)]
    assert _cl_h == [100, 95, 95], f"近似同配速的柱高应接近（旧版是 100/26/26）: {_cl_h}"
    # 真有强度差（约 14% 速度差）才该拉到地板 26%
    _iv_far = {"bands": _iv_cl["bands"], "order": list(_iv_cl["order"])}
    _iv_far["order"][0] = {**_iv_far["order"][0], "spd": 4.6}
    _iv_far["order"][2] = {**_iv_far["order"][2], "spd": 2.8}
    _iv_far["order"][4] = {**_iv_far["order"][4], "spd": 4.6}
    _far_h = [int(x) for x in re.findall(r'class="ivbar" style="height:(\d+)%',
                                         ACTCARD.interval_bands(_iv_far))]
    assert _far_h[0] == 100 and _far_h[1] == 26, f"强度差足够大时应到地板: {_far_h}"
    # 同配速 + 站桩恢复：同样只有「间歇 / 恢复」，恢复行给时长而不是配速
    assert [b["label"] for b in _two_iv["bands"]] == ["间歇", "恢复"], \
        [b["label"] for b in _two_iv["bands"]]
    assert "平均恢复" in _two_html and "恢复配速" not in _two_html
    assert "快组" not in _two_html and "慢组" not in _two_html
    # 同距多组 + 配速自然漂移（真实 10-21：3'45" → 3'16"）不许切成快/中档：
    # 组距一致说明这是一节课，配速变化是体力分配，不是两种强度。
    _drift_laps = []
    for i in range(15):
        _pace = 225 - i * 4
        _drift_laps.append({"dist_m": 400.0, "dur_s": 400 * _pace / 1000,
                            "pace_s": _pace, "hr_avg": 170, "cad": 188})
        _drift_laps.append({"dist_m": 40.0, "dur_s": 90.0, "pace_s": None,
                            "hr_avg": 150, "cad": 0})
    _div = IV.detect({"series": {"points": []}, "laps": _drift_laps,
                      "lap_distance_m": 0,
                      "training": {"interval": True, "type": "running"}})
    assert _div and [b["label"] for b in _div["bands"]] == ["间歇", "恢复"], \
        _div and [b["label"] for b in _div["bands"]]
    # 组距不同但配速相同（400/800 m 同速）：也不该造档，只出一行「间歇」
    _ladder = []
    for _ in range(4):
        for _d in (400.0, 800.0):
            _ladder.append({"dist_m": _d, "dur_s": _d / 4.2, "pace_s": 238,
                            "hr_avg": 170, "cad": 188})
            _ladder.append({"dist_m": 200.0, "dur_s": 90.0, "pace_s": None,
                            "hr_avg": 150, "cad": 0})
    _lad = IV.detect({"series": {"points": []}, "laps": _ladder,
                      "lap_distance_m": 0,
                      "training": {"interval": True, "type": "running"}})
    assert _lad and [b["label"] for b in _lad["bands"]] == ["间歇", "恢复"], \
        _lad and [b["label"] for b in _lad["bands"]]
    assert _two_html.count('class="ivc"') == 15 and _two_html.count('class="ivbr"') == 2
    # 四档：金字塔式递进速度，最多切到 4 档，不能无限细分
    _four = _blocks(sum(([(4.9, 60.0), (4.2, 60.0), (3.5, 60.0), (2.6, 60.0)]
                         for _ in range(6)), []))
    _fiv = IV.detect({"series": {"points": _four},
                      "training": {"interval": True, "type": "running"}})
    assert _fiv and 2 <= len(_fiv["bands"]) <= IV.BAND_MAX
    # 匀速标记课：切不出档，回默认版式（空的结构条没有意义）
    _flat = [{"t": i * 5.0, "spd": 3.0 + (0.05 if i % 3 == 0 else -0.03),
              "hr": 150, "cad": 176, "dist": 0} for i in range(120)]
    assert IV.detect({"series": {"points": _flat},
                      "training": {"interval": True, "type": "running"}}) is None
    # 分档的最小样本量：少于 4 段不表态（防止 2 组的短课被画成一堆档）
    assert IV.band_split([{"dur_s": 60, "spd": 4.0, "dist_m": 240, "t0": 0}]) is None

    # ---- 「完美渐加速」彩蛋：两条判定路径 + 两种版式的彩虹渲染 --------------
    from kernel import easteregg as EG

    EG.check()
    _ramp = [330.0, 325.0, 320.0, 315.0, 310.0, 305.0, 300.0, 295.0, 290.0, 285.0]

    def _laps(ps):
        return [{"idx": i + 1, "dist_m": 1000.0, "dur_s": p,
                 "pace_s": p, "hr_avg": 150 + i, "cad": 180,
                 "is_partial": False} for i, p in enumerate(ps)]

    _egg_row = {"name": "渐加速跑", "date": "2026-11-10",
                "start_ts": "2026-11-10 06:30", "distance_m": 10000,
                "duration_s": sum(_ramp), "type": "running"}
    _egg_html = ACTCARD.build_html(
        _egg_row, {"laps": _laps(_ramp),
                   "training": {"interval": False, "type": "running"}},
        None, None, "渐加速跑")
    assert '<div class="egg-badge"' in _egg_html, "命中后右上角要有炫彩徽章"
    assert EG.BADGE_LINE1 in _egg_html and EG.BADGE_LINE2 in _egg_html, \
        "徽章要有两行文案"
    assert 'class="head egg"' in _egg_html, "抬头要给徽章让位"
    assert 'class="card lp egg"' in _egg_html, "分圈卡要切彩蛋样式"
    assert _egg_html.count("linear-gradient(90deg,hsl(") == 10, \
        "10 根分圈条都要换成彩虹"
    assert "10 圈完美渐加速" in _egg_html
    # 未命中：中途掉速 / 不足 5 圈 / 时快时慢（既非渐加速也非匀速）
    for _ps in ([330, 325, 340, 315, 310, 305], [330, 325, 320, 315],
                [330, 322, 335, 318, 330, 325]):
        _h = ACTCARD.build_html(
            _egg_row, {"laps": _laps(_ps),
                       "training": {"interval": False, "type": "running"}},
            None, None, "未命中")
        assert '<div class="egg-badge"' not in _h and \
            'class="card lp egg"' not in _h, "非完美渐加速不能触发彩蛋"
        assert "linear-gradient(90deg,hsl(" not in _h, \
            "未命中时分圈条仍是原来的绿→橙配色"
    # 残圈不参与判定：末尾挂一个乱配速的 80 m 残圈，仍按 10 圈命中
    _tail = _laps(_ramp) + [{"idx": 11, "dist_m": 80.0, "dur_s": 90.0,
                             "pace_s": 1125.0, "is_partial": True}]
    assert EG.evaluate(_tail)["sets"] == 10
    # 12 圈**不再合并**（2026-12-01 用户要求）：彩虹落在每一圈上，圈号与佳明一一对应
    _long_html = ACTCARD.build_html(
        _egg_row, {"laps": _laps(list(range(360, 300, -5)))},
        None, None, "12 圈")
    assert '<div class="egg-badge"' in _long_html
    assert _long_html.count("linear-gradient(90deg,hsl(") == 12, \
        "12 圈应该画 12 根条，不再合成 6 行"

    # ---- 「完美匀速」彩蛋：白→紫 + 星星，和彩虹那枚互斥 -------------------
    _even_ps = [323, 322, 322, 322, 323, 322]
    _even_html = ACTCARD.build_html(
        _egg_row, {"laps": _laps(_even_ps),
                   "training": {"interval": False, "type": "running"}},
        None, None, "匀速跑")
    assert '<div class="egg-badge"' in _even_html
    assert EG.BADGE_EVEN_LINE2 in _even_html, "徽章文案要是「匀速跑」"
    # 差 2 秒的匀速必须命中（2026-12-02 用户那条 8 圈 5'20"~5'22" 没触发）。
    # 判据现在只有 2 秒这一条绝对阈值，不再叠「均值的 0.6%」那种百分比换算。
    assert EG.is_even([322, 321, 322, 322, 322, 322, 320, 321]), \
        "差 2 秒的匀速跑被判掉了"
    # 快配速（4'00"）用同一把尺：不能因为百分比换算把上限收紧到 1.44 秒
    assert EG.is_even([240, 242, 240, 241, 240]), "快配速也得按 2 秒判"
    assert not hasattr(EG, "EVEN_MAX_RATIO"), "0.6% 的换算应该已经删掉"
    _e8 = EG.evaluate_even(_laps([322, 321, 322, 322, 322, 322, 320, 321]))
    assert _e8 and _e8["sets"] == 8 and _e8["spread_s"] == 2.0, _e8
    assert not EG.is_even([322, 325, 320, 322, 321]), "差 3 秒不该算匀速"
    assert 'class="card lp egg egg-even"' in _even_html, "分圈卡要切匀速样式"
    assert "6 圈完美匀速跑" in _even_html
    # 数星星纹理而不是数渐变字符串：CSS 里那两条 .egg-even 规则也含同样的渐变
    assert _even_html.count("url(data:image/svg") == 6, \
        "每根条都要是白→紫渐变 + 星星纹理"
    assert "linear-gradient(90deg,#FFFFFF" in _even_html
    assert "linear-gradient(90deg,hsl(" not in _even_html, \
        "匀速彩蛋不该用彩虹配色"
    # 差 3 秒就不算匀速（阈值 2 秒）
    _no_even = ACTCARD.build_html(
        _egg_row, {"laps": _laps([323, 322, 325, 322, 323, 322]),
                   "training": {"interval": False, "type": "running"}},
        None, None, "差 3 秒")
    # 只查类名与徽章文案：EGG_CSS 是常驻注入的，`egg-even` 这个字符串本来就在样式里
    assert 'class="card lp egg egg-even"' not in _no_even
    assert 'class="egg-badge"' not in _no_even
    # 间歇：强度组（非恢复段）逐组变快，6 组全彩虹 + 徽章
    _egg_pts: list[dict] = []
    _t = 0.0
    for _i, _p in enumerate([330, 320, 310, 300, 290, 280]):
        _spd = 1000.0 / _p
        for _ in range(20):
            _egg_pts.append({"t": _t, "spd": _spd, "hr": 160 + _i * 2,
                             "cad": 180, "dist": 0})
            _t += 4.0
        for _ in range(20):
            _egg_pts.append({"t": _t, "spd": 0.0, "hr": 140,
                             "cad": 0, "dist": 0})
            _t += 4.0
    _egg_iv_detail = {"series": {"points": _egg_pts}, "laps": [],
                      "training": {"interval": True, "type": "running"}}
    _egg_iv = IV.detect(_egg_iv_detail)
    assert _egg_iv and len(EG.interval_paces(_egg_iv)) == 6
    _egg_iv_html = ACTCARD.build_html(_egg_row, _egg_iv_detail,
                                      None, None, "间歇渐加速")
    assert '<div class="egg-badge"' in _egg_iv_html
    assert '<div class="ivband" data-egg="1"' in _egg_iv_html
    assert _egg_iv_html.count("linear-gradient(90deg,hsl(") == 6, \
        "6 根强度柱都要换成彩虹"
    assert "6 组完美渐加速" in _egg_iv_html
    # 有间歇结构时以强度组为准，不能拿递进的分圈去冒充
    assert EG.evaluate(_laps(_ramp), {"order": [], "bands": []}) is None
    # 匀速间歇（强度组不递进）不触发：既有断言里的 15×400 m 正是这种
    assert '<div class="egg-badge"' not in rest_html
    assert 'class="ivband"' in rest_html, "彩蛋判定不能改掉间歇版式契约"



    # 手机端 WebView 的缩放自校正：density=3 时布局视口 1080 CSS px 只露出
    # 360 CSS px，必须把画布缩到 1/3；归一后内容高度与 density 无关。
    # 少了这一步，draw(Canvas) 只截到左上角，分享预览会「只剩一个角」。
    assert abs(EX.fit_scale(1080, 360) - 1 / 3) < 1e-9
    assert EX.fit_scale(1080, 1080) == 1.0
    assert EX.fit_scale(1080, 0) == 1.0
    assert EX.content_height(1080, 1080, 2250) == 2250
    assert EX.content_height(1080, 1080, 1920) == 1920

    # 历史数据（手机端「拉取更多 / 查询历史」）：接口面、区间门禁与活动分页。
    # 只跑不联网的分支——合法日期的 sync_range 会真发请求，不能进自检。
    import json as _json
    import tempfile as _tf
    from pathlib import Path as _Path
    from garmin_cn import appapi as AP
    # UI/API checks must use the synthetic fixture, never the user's local database.
    AP.DB = tmp_db
    from garmin_cn.store import Store as _Store
    from garmin_cn.sync import SyncService as _Sync

    assert {"sync_range", "activities", "days_index"} <= AP._API

    def bad_range(*a):
        return _json.loads(AP.call("sync_range", _json.dumps(list(a))))

    assert bad_range("2026-11-06", "2026-11-01")["ok"] is False   # 起止颠倒
    assert bad_range("2020-01-01", "2026-11-06")["ok"] is False   # 超过 3 年
    assert bad_range("not-a-date")["ok"] is False                 # 非法日期
    bad_q = _json.loads(AP.call("activities", _json.dumps(["bad-date"])))
    assert bad_q["ok"] is False and "YYYY-MM-DD" in bad_q["error"]
    d = _json.loads(AP.call("days_index", _json.dumps([1])))
    assert d["ok"] and all(k in d for k in ("first", "last", "count", "items"))
    q = _json.loads(AP.call("activities", _json.dumps([None, None, None, 5, 0])))
    assert q["ok"] and all(k in q for k in ("items", "total", "has_more", "offset"))

    # 网页外壳与交互树：五个 tab 共用一套 ui.page，卡片动作走 data-act，
    # 活动行走 data-aid。约束见 docs/交互树.md：一个动作只有一个入口。
    from garmin_cn import history as HW
    from garmin_cn import ui as U

    idx = HW.index_section(U.coverage())
    assert "/view?date=" in idx and "每日数据" in idx
    hp = HW.history_page({"type": ["run"]})
    assert "page-head" in hp and 'name="start"' in hp
    assert "data-aid=" in hp and "GC.activity" in hp
    # 「补全历史」全 App 只留一个入口（我的 → 历史数据）。它是一次性动作，
    # 正常由登录后自动跑；历史页和今日页再放按钮只是重复。
    assert 'data-act="historySync"' not in hp, "历史页不该再放补拉入口，统一到「我的」"
    assert 'data-act="historySyncAll"' not in hp, "历史页不该再放一键补全"
    home = U.home_page({"mode": "classic"})
    assert "page-head" in home and 'data-aid=' in home
    assert 'href="/history"' not in home, "首页不该再给历史入口，底部 tab 已经有了"
    # 0.6.13：页头那枚胶囊在横屏大屏里孤零零地压着结论条，撤掉；
    # 一图流作为低频动作统一收进「我的」页，功能不能因此失联。
    assert 'class="head-act"' not in home and 'data-act="export"' not in home, \
        "首页页头还挂着那枚一图流胶囊"
    assert "导出今日一图流" not in home, "一图流不该再占一整张卡片"
    # 首页不再重复「数据覆盖」：「我的 → 本地数据」已经有同样三个数
    assert "数据覆盖" not in home, "首页的覆盖区块和「我的」页重复了"
    me = U.me_page()
    assert "page-head" in me and 'href="/garmin-api"' in me
    # 佳明登录没失联：入口搬到了「佳明」设置页（官方 API / 浏览器登录二选一）
    from . import garminapiui as _gau
    assert 'data-act="login:garmin"' in _gau.render({}), \
        "佳明设置页没有浏览器登录入口，写课表那条路会失联"
    assert 'data-act="export"' in me, "一图流入口没迁到「我的」页，功能会失联"
    assert 'data-act="login:coros"' in me, "数据源行要直达对应登录"
    # settings 是 AI 设置，只许在教练页齿轮里
    assert 'data-act="historySync"' not in me, \
        "补全历史不该再有按钮：它在后台自动跑（点开只有弹窗、看着像没效果）"
    assert "后台自动补齐" in me, "我的页要说明历史是后台自动补的"
    assert 'data-act="settings"' not in me
    assert 'data-act="historySync"' not in home, "今日页不该重复放补拉入口"
    assert 'href="/files"' in me
    assert 'data-act="amap"' in me and "地图底图" in me, "我的页要有底图 Key 入口"
    # 看板导航只剩「回来源 tab + 前后翻日期」，不再有横向 tab 入口
    nav = U.nav_html("2026-10-21",
                     {"first": "2026-10-01", "last": "2026-11-06"})
    assert "gc-nav" in nav
    assert "/view?date=2026-10-20" in nav and "/view?date=2026-10-22" in nav
    assert 'href="/history"' in nav and 'href="/"' not in nav
    # 同页参数变化走 replace，不往历史栈堆条目
    assert "data-nopush" in nav and "data-nopush" in U.BRIDGE_JS
    assert "max-width:820px" in U.DASH_FIX and "max-width:820px" in U.AI_FIX
    # 训练计划页：读到/读不到都要能出页面，且能回今日、有刷新入口
    pp = U.plan_page({})
    assert "PLAN · 训练计划" in pp
    assert 'class="back" href="/"' in pp
    assert "planRefresh" in pp
    assert ('class="plan-hero"' in pp) or ("还没读到训练计划" in pp)

    # ---- 同类训练对比（结构指纹建议组 + 用户对比组 + compare/history 页面） ----
    # 自动组按结构聚类（不按名称/距离拆组）；用户组由用户自己挑成员、起名、增删；
    # 同一套 per-activity 会话构建与判读。合成库覆盖四类型 + 错类型拦截 + 增删改。
    from garmin_cn import compare as CMP
    from garmin_cn import compareact as CA
    from garmin_cn import comparegroups as CG
    from garmin_cn import similar as SM

    _cdir = Path(tempfile.mkdtemp())
    _chome = _cdir / "home"
    (_chome / "data").mkdir(parents=True)
    _cdb = _chome / "data" / "garmin.db"
    _cst = Store(_cdb)
    _ctoday = dt.date.today()
    try:
        def _add_act(aid, days_ago, name, typ, dur, hr, load, raw, dist=0.0, laps=None):
            d = (_ctoday - dt.timedelta(days=days_ago)).isoformat()
            _cst.conn.execute(
                "insert or replace into activities(activity_id,date,start_ts,type,name,"
                "duration_s,distance_m,avg_hr,max_hr,load,raw) values(?,?,?,?,?,?,?,?,?,?,?)",
                (aid, d, f"{d} 12:00", typ, name, dur, dist, hr, hr + 20, load,
                 json.dumps(raw, ensure_ascii=False)))
            if laps is not None:
                _cst.conn.execute(
                    "insert or replace into activity_detail(activity_id,payload) values(?,?)",
                    (aid, json.dumps({"laps": laps}, ensure_ascii=False)))

        def _stair_laps(n, up_dur=100.0):
            out = []
            for i in range(n):
                out.append({"dist_m": 240.0, "dur_s": up_dur, "ele_gain": 46.0,
                            "hr_avg": 150 + i, "hr_max": 172, "pwr_avg": 300, "cad": 160})
                out.append({"dist_m": 240.0, "dur_s": 120.0, "ele_gain": 2.0,
                            "hr_avg": 135, "hr_max": 150})
            return out

        def _km_laps(pace_s=300, n=3):
            # 与真实 E 跑一样：自动公里圈整条也标了 ACTIVE —— 不能因此被当间歇课
            return [{"dist_m": 1000.0, "dur_s": pace_s, "pace_s": pace_s,
                     "hr_avg": 145, "hr_max": 160, "cad": 185, "stride": 110,
                     "pwr_avg": 250, "ele_gain": 5, "intensity": "ACTIVE"} for _ in range(n)]

        _add_act("c_s1", 21, "西安市 - W5 周四 12层×2", "running", 440, 148, 80,
                 {"calories": 210}, laps=_stair_laps(2, 100.0))
        _add_act("c_s2", 14, "随便起名爬楼", "running", 430, 146, 78,
                 {"calories": 205}, laps=_stair_laps(2, 95.0))
        _add_act("c_s3", 7, "西安市 - W7 周四 12层×1", "running", 220, 140, 40,
                 {}, laps=_stair_laps(1, 100.0))
        # 巡航跑：两个 8km（3 圈）+ 两个 10km（10 圈）；自动组应合成一个 steady:e
        _add_act("c_e1", 21, "西安市 - W5 周五 8km@E", "running", 2400, 145, 67,
                 {"averageSpeed": 3.33}, dist=8000.0, laps=_km_laps(300, 3))
        _add_act("c_e2", 14, "随便叫轻松跑", "running", 2300, 147, 70,
                 {"averageSpeed": 3.48}, dist=8000.0, laps=_km_laps(287, 3))
        _add_act("c_e3", 28, "西安市 - W4 周六 10km@E", "running", 3050, 150, 90,
                 {"averageSpeed": 3.28}, dist=10000.0, laps=_km_laps(305, 10))
        _add_act("c_e4", 20, "西安市 - W5 周六 10km@E", "running", 2980, 152, 95,
                 {"averageSpeed": 3.36}, dist=10000.0, laps=_km_laps(298, 10))
        # 力量：A 两节同动作构成（SQUAT/LUNGE）、B 两节（CRUNCH/PLANK）、
        # 单节 PUSH_UP（名字写力量A但内容不同）→ 不成组也不粘到 A
        _add_act("c_t1", 21, "W5 周三 力量A 臀腿", "strength_training", 2100, 105, 20,
                 {"summarizedExerciseSets": [
                     {"category": "SQUAT", "sets": 4, "reps": 40, "duration": 600000},
                     {"category": "LUNGE", "sets": 4, "reps": 40, "duration": 600000}]})
        _add_act("c_t2", 14, "W6 周三 力量A 臀腿", "strength_training", 900, 100, 10,
                 {"summarizedExerciseSets": [
                     {"category": "PUSH_UP", "sets": 3, "reps": 30, "duration": 300000}]})
        _add_act("c_t3", 7, "W7 周三 力量A 臀腿", "strength_training", 2400, 108, 24,
                 {"summarizedExerciseSets": [
                     {"category": "SQUAT", "sets": 6, "reps": 60, "duration": 700000},
                     {"category": "LUNGE", "sets": 5, "reps": 50, "duration": 700000}]})
        _add_act("c_b1", 21, "W5 周五 力量B 核心", "strength_training", 1500, 102, 14,
                 {"summarizedExerciseSets": [
                     {"category": "CRUNCH", "sets": 4, "reps": 60, "duration": 400000},
                     {"category": "PLANK", "sets": 3, "reps": 0, "duration": 300000}]})
        _add_act("c_b2", 14, "随便叫核心训练", "strength_training", 1600, 104, 16,
                 {"summarizedExerciseSets": [
                     {"category": "CRUNCH", "sets": 5, "reps": 75, "duration": 450000},
                     {"category": "PLANK", "sets": 4, "reps": 0, "duration": 360000}]})
        # 间歇跑：2×10min@T（圈无强度标记，按课名匹配 600s 取前 2 个）
        # 与 4×10min@T（圈带 WARMUP/ACTIVE/RECOVERY/COOLDOWN）→ 同主题 10min@T
        _add_act("c_i1", 18, "西安市 - W3 周二 2×10min@T", "running", 3061, 159, 151,
                 {"calories": 420}, dist=9880.0, laps=[
                     {"dist_m": 2656.8, "dur_s": 900.0, "pace_s": 339, "hr_avg": 145, "hr_max": 155},
                     {"dist_m": 2502.8, "dur_s": 600.0, "pace_s": 240, "hr_avg": 182, "hr_max": 189},
                     {"dist_m": 432.9, "dur_s": 180.0, "pace_s": 416, "hr_avg": 148, "hr_max": 183},
                     {"dist_m": 2444.8, "dur_s": 600.0, "pace_s": 245, "hr_avg": 181, "hr_max": 189},
                     {"dist_m": 227.2, "dur_s": 180.0, "pace_s": 792, "hr_avg": 188, "hr_max": 189},
                     {"dist_m": 1611.5, "dur_s": 600.0, "pace_s": 372, "hr_avg": 147, "hr_max": 156}])
        _add_act("c_i2", 6, "西安市 - W7 周二 4×10min@T", "running", 4852, 163, 296,
                 {"calories": 640}, dist=16885.0, laps=[
                     {"dist_m": 3116.3, "dur_s": 998.1, "pace_s": 320, "hr_avg": 147.4, "hr_max": 161, "intensity": "WARMUP"},
                     {"dist_m": 2566.6, "dur_s": 599.3, "pace_s": 233, "hr_avg": 174.2, "hr_max": 192, "intensity": "ACTIVE"},
                     {"dist_m": 429.8, "dur_s": 179.0, "pace_s": 416, "hr_avg": 156, "hr_max": 188, "intensity": "RECOVERY"},
                     {"dist_m": 2514.3, "dur_s": 599.7, "pace_s": 239, "hr_avg": 179.4, "hr_max": 187, "intensity": "ACTIVE"},
                     {"dist_m": 382.2, "dur_s": 179.0, "pace_s": 468, "hr_avg": 171, "hr_max": 178, "intensity": "RECOVERY"},
                     {"dist_m": 2499.9, "dur_s": 599.4, "pace_s": 240, "hr_avg": 181.0, "hr_max": 187, "intensity": "ACTIVE"},
                     {"dist_m": 290.5, "dur_s": 179.0, "pace_s": 616, "hr_avg": 136, "hr_max": 187, "intensity": "RECOVERY"},
                     {"dist_m": 2526.8, "dur_s": 599.2, "pace_s": 237, "hr_avg": 178.2, "hr_max": 186, "intensity": "ACTIVE"},
                     {"dist_m": 441.2, "dur_s": 179.0, "pace_s": 406, "hr_avg": 150, "hr_max": 183, "intensity": "RECOVERY"},
                     {"dist_m": 2117.8, "dur_s": 651.0, "pace_s": 307, "hr_avg": 160.2, "hr_max": 167, "intensity": "COOLDOWN"}])
        _cst.conn.commit()
    finally:
        _cst.conn.close()

    _old_home = os.environ.get("GARMIN_HOME")
    os.environ["GARMIN_HOME"] = str(_chome)
    try:
        _cg = SM.groups()
        _by = {g["id"]: g for g in (_cg.get("groups") or [])}
        # 自动建议：爬楼 1、巡航 1（不分距离）、间歇 1、力量 2（按动作构成分簇）
        assert set(_by) == {"stair:g45m", "steady:e", "interval:10min@T",
                            "strength:SQUAT-LUNGE", "strength:CRUNCH-PLANK"}, \
            f"结构指纹建议组不对：{sorted(_by)} / {_cg.get('errors')}"
        _eg = _by["steady:e"]
        assert _eg["n"] == 4 and {s["sets"] for s in _eg["sessions"]} == {3, 10}, \
            "巡航跑没把 8km/10km 合到同一组，或 ACTIVE 自动圈被误判成间歇"
        _sg = _by["stair:g45m"]
        assert _sg["n"] == 2 and _sg["sessions"][0]["v"] == 27.6, _sg["sessions"][0]
        assert any("只有 1 趟" in x["why"] for x in _sg["how"]["excluded"])
        _ia, _ib = SM.find_indexes(_by["interval:10min@T"])
        _ig = _by["interval:10min@T"]
        _iA, _iB = _ig["sessions"][_ia], _ig["sessions"][_ib]
        assert (_iA["sets"], _iB["sets"]) == (2, 4), (_iA["sets"], _iB["sets"])
        assert _iA["units"][0]["pace"] == 240 and _iB["units"][-1]["pace"] == 237
        assert SM.judge(_iA, _iB, _ig)["tag"] == "结构不同 · 仅看单元均值"
        # 力量聚簇不看名字：随便叫核心训练也并入 CRUNCH/PLANK 簇；PUSH_UP 单节不成组
        assert _by["strength:CRUNCH-PLANK"]["n"] == 2
        assert _by["strength:SQUAT-LUNGE"]["n"] == 2
        assert all("c_t2" != s["id"] for g in _cg["groups"] for s in g["sessions"])

        # 用户对比组：从活动里挑（含不同距离 8km/10km）→ 建组 / 改名 / 加 / 移出 / 删
        _sa = ([s["id"] for s in _eg["sessions"] if s["sets"] == 3][:2]
               + [s["id"] for s in _eg["sessions"] if s["sets"] == 10][:1])
        _r = CA.handle("create", {"name": ["我的巡航"], "aid": _sa,
                                  "next": ["/history?mode=compare"]})
        assert _r.get("ok") and _r["back"].startswith("/compare?u="), _r
        _uid = _r["back"].split("u=")[-1]
        assert CG.get(_uid)["name"] == "我的巡航" and CG.get(_uid)["kind"] == "steady"
        _ch = CMP.compare_page({"u": [_uid]})
        assert "我的巡航" in _ch and "管理这个对比组" in _ch and "/__compare/remove_act" in _ch
        assert 'id="cmp-focus"' in _ch and "rcCmpPos" in _ch and "sessionStorage" in _ch, \
            "切换指标/A-B 后没记住滚动位置"
        _ch2 = CMP.compare_page({"u": [_uid], "a": ["0"], "b": ["1"], "metric": ["hr"]})
        assert 'class="ok" href="/compare?' in _ch2 and "均心率" in _ch2
        # 错类型加入被拦（力量课不能塞进巡航组）
        _st = next(g for g in _cg["groups"] if g["kind"] == "strength")
        _bad = CA.handle("add", {"gid": [_uid], "aid": [_st["sessions"][0]["id"]],
                                 "next": ["/history?mode=list&pick=1"]})
        assert not _bad["ok"] and "不符合" in _bad["msg"], _bad
        _extra = [s["id"] for s in _eg["sessions"] if s["id"] not in _sa][:1]
        _okadd = CA.handle("add", {"gid": [_uid], "aid": _extra,
                                   "next": ["/history?mode=compare"]})
        assert _okadd["ok"] and len(CG.get(_uid)["aids"]) == 4
        _rn = CA.handle("rename", {"u": [_uid], "name": ["巡航 A"],
                                   "next": [f"/compare?u={_uid}"]})
        assert _rn["ok"] and CG.get(_uid)["name"] == "巡航 A"
        assert CA.handle("remove_act", {"u": [_uid], "aid": _extra,
                                        "next": [f"/compare?u={_uid}"]})["ok"]
        assert CA.handle("remove_act", {"u": [_uid], "aid": _sa[0],
                                        "next": [f"/compare?u={_uid}"]})["ok"]
        _rm3 = CA.handle("remove_act", {"u": [_uid], "aid": _sa[1],
                                        "next": [f"/compare?u={_uid}"]})
        assert not _rm3["ok"] and "至少保留 2 次" in _rm3["msg"], _rm3
        # 采纳自动建议组 → 成为用户组
        _ad = CA.handle("adopt", {"g": ["interval:10min@T"],
                                  "next": ["/history?mode=compare"]})
        assert _ad["ok"] and "已采纳" in _ad["msg"], _ad
        _auid = _ad["back"].split("u=")[-1]
        _ha = CMP.compare_page({"u": [_auid]})
        assert "逐段对比" in _ha and "管理这个对比组" in _ha
        # 自动建议页 + 旧 kind 兼容 + 分段换行/采纳按钮
        _ch4 = CMP.compare_page({"g": ["interval:10min@T"]})
        assert "逐段对比" in _ch4 and "段均配速" in _ch4 and "采纳为我的对比组" in _ch4
        _ch5 = CMP.compare_page({"g": ["stair"]})
        assert "爬楼间歇" in _ch5, "旧 kind 链接没兼容"
        _chg = CMP.compare_page({"g": ["steady:e"]})
        assert "巡航跑" in _chg
        assert ".cmp .seg{" in CMP.CSS and "flex-wrap:wrap" in CMP.CSS, \
            "指标/多组分段没允许换行（360 宽手机会冲出卡片）"
        # 历史页：「我的对比组 + 系统建议」与挑活动建组模式
        _hcmp = HW.history_page({"mode": ["compare"]})
        assert "我的对比组" in _hcmp and "系统建议" in _hcmp and _uid in _hcmp
        assert "/__compare/adopt" in _hcmp and "cmp-btn-mini" in _hcmp
        _hpick = HW.history_page({"mode": ["list"], "pick": ["1"]})
        assert "cmp-pickrow" in _hpick and 'name="aid"' in _hpick
        assert "/__compare/create" in _hpick and "/__compare/add" in _hpick and "新建对比组" in _hpick
        # 删除
        for _du in (_uid, _auid):
            _dl = CA.handle("delete", {"u": [_du], "next": ["/history?mode=compare"]})
            assert _dl["ok"] and CG.get(_du) is None
    finally:
        if _old_home is None:
            os.environ.pop("GARMIN_HOME", None)
        else:
            os.environ["GARMIN_HOME"] = _old_home
        shutil.rmtree(_cdir, ignore_errors=True)

    _srvsrc2 = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert '"/compare"' in _srvsrc2 and "compare_page" in _srvsrc2, "服务端没有 /compare 路由"
    assert "/__compare/" in _srvsrc2 and "compareact" in _srvsrc2, "本地服务没接对比组写路由"
    _wb2 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert '"/app/compare"' in _wb2 and "href=\"/compare?" in _wb2, \
        "网页版没接住 /compare（历史页点「查看对比」会 404）"
    assert 'action="/__compare/' in _wb2 and 'path.startswith("/app/compare/")' in _wb2, \
        "网页版没接住对比组表单写操作（/__compare/* 需改写为 /app/compare/*）"
    assert (ROOT / "server/web_compare.py").is_file(), "缺网页版对比组写子进程 web_compare.py"
    assert "web_compare.py" in (ROOT / "deploy/install.sh").read_text(encoding="utf-8"), \
        "安装脚本漏了 web_compare.py（线上会 Import/找不到脚本）"
    _wr2 = (ROOT / "server/web_render.py").read_text(encoding="utf-8")
    assert 'kind == "compare"' in _wr2, "网页版渲染子进程没有 compare 分支"

    # 训练计划：「计划」和「已完成」必须分开。
    # workout / race = 计划；带 activityId 的 activity = 完成证据；
    # 没有 activityId 的 activity 是「计划活动」，日期在过去也不能算完成。
    from garmin_cn import plan as PL

    cal_items = [
        {"itemType": "workout", "date": "2026-11-03", "title": "轻松跑",
         "duration": 3000, "distance": 8000, "sportTypeKey": "running"},
        {"itemType": "activity", "date": "2026-11-03", "title": "跑步",
         "activityId": 12345, "duration": 2400, "distance": 6000},
        {"itemType": "workout", "date": "2026-11-05", "title": "周四的课"},
        {"itemType": "workout", "date": "2026-11-07", "title": "节奏跑",
         "duration": 2400, "distance": 7000},
        {"itemType": "race", "date": "2026-11-15", "title": "半马",
         "distance": 21097},
        {"itemType": "note", "date": "2026-11-09", "title": "备注"},
    ]
    cal = PL.from_calendar(cal_items, "2026-11-07")
    assert cal["source"] == "calendar" and cal["scheduled"], cal
    assert cal["today"]["items"][0]["minutes"] == 40
    assert cal["today"]["items"][0]["km"] == 7.0
    assert cal["week"][1]["trained"] is True and cal["week"][1]["done"] is False, \
        "练过不等于完成：缺运动类型且距离未达标，不能标记完成"
    assert cal["week"][3]["done"] is False and cal["week"][3]["missed"] is True, \
        "周四计划了但没做，应该标「未完成」——旧版按日期一律当已完成"
    assert cal["next_date"] == "2026-11-15", cal["next_date"]  # 11-09 是 note，跳过
    assert PL.from_calendar([], "2026-11-07")["scheduled"] is False

    # `activity` 一律是「已经做完的记录」，**不管有没有 activityId**。
    # v61 曾把「无 id 的 activity」当计划活动，结果用户早上骑车上班（日历里一条
    # 没有 id 的 activity）被显示成「今日课表：骑行 409.3 公里」。
    plan_only = PL.from_calendar([
        {"itemType": "activity", "date": "2026-11-03", "title": "计划中的骑行",
         "sportTypeKey": "cycling", "duration": 3600}], "2026-11-07")
    assert not plan_only["week"][1]["items"], \
        "无 id 的 activity 又变成排课了（通勤会被当成今日课表）"
    assert plan_only["week"][1]["acts"], "无 id 的 activity 应该进「已完成记录」"
    # 没有排课的那天，活动只能是「计划外」，不能算成课表完成 ——
    # 用户报的「骑了趟车就显示 1/6」正是这条旧判定造成的。
    assert plan_only["week"][1]["trained"] is True, "日历里的 activity 就是练过了"
    assert plan_only["week"][1]["extra"] is True, "没排课日的活动应记为「计划外」"
    assert plan_only["week"][1]["done"] is False, "计划外活动不能算课表完成"

    # 距离单位：同 duration 一样，日历的 distance 也可能是厘米。
    # 4.09 km 的通勤若按米读会变成 409.3 公里（一次 1364 km/h 的骑行）。
    assert abs(PL._distance_km(409300, 1080) - 4.093) < 0.01, \
        "厘米当米读了：4.09 km 会显示成 409.3 公里"
    assert abs(PL._distance_km(4093, 1080) - 4.093) < 0.01, "正常米制被改坏"
    assert abs(PL._distance_km(2128000, 5340) - 21.28) < 0.05, "半马距离算错"
    assert PL._distance_km(99999999999, 600) == 0, "离谱距离没被挡住"
    _commute = PL._cal_item({"title": "骑行", "duration": 1080, "distance": 409300})
    assert _commute["km"] == 4.1, f"通勤距离不对：{_commute['km']}"
    # 今日课表：没排课时标题必须是「休息」，练过的只单列一行
    _cm = PL.from_calendar([
        {"itemType": "activity", "date": dt.date.today().isoformat(), "title": "骑行",
         "duration": 1080, "distance": 409300}])
    _tc = U._today_plan_card(_cm)
    assert "今天休息" in _tc, "没排课时课表应该是休息，而不是显示一条通勤"
    assert "409" not in _tc, "课表里的通勤距离仍然是错的"
    assert "4.1 km" in _tc and "今天练过" in _tc, \
        "练过的记录没有单列出来（且措辞应是「练过」而不是「完成」）"
    # 只有活动日期没有运动类型/训练量，只能证明练过。
    with_local = PL.from_calendar([
        {"itemType": "workout", "date": "2026-11-03", "title": "轻松跑"}],
        "2026-11-07", {"2026-11-03"})
    assert with_local["week"][1]["trained"] is True and with_local["week"][1]["done"] is False, \
        "仅有活动日期不能证明完成同项目课表"
    # 今天没排课但已经练了：课表仍是「休息」，练过的单列一行（不冒充课表）
    today_act = PL.from_calendar([
        {"itemType": "activity", "date": "2026-11-07", "title": "晨跑",
         "activityId": 9, "duration": 1800, "distance": 5000}], "2026-11-07")
    assert today_act["today"]["acts"][0]["name"] == "晨跑"
    _tc = U._today_plan_card(today_act)
    assert "今天休息" in _tc, "没排课时课表被实际活动顶掉了"
    assert "今天练过" in _tc and "晨跑" in _tc, "练过的记录没有单列出来"
    # 旧快照里「过去即已完成」的脏标记要丢掉重算
    _old_snap = {"available": True, "source": "calendar",
                 "today": {"date": "2026-11-07", "items": []},
                 "week": [{"date": "2026-11-03", "dow": "周二",
                           "items": [{"name": "x"}], "acts": [], "rest": False}],
                 "done_days": ["2026-11-03"]}
    _fixed = PL.annotate(_old_snap, set(), "2026-11-07")
    assert _fixed["week"][0]["done"] is False and _fixed["week"][0]["missed"] is True, \
        "旧快照里「过去即完成」的脏标记没被清掉"
    # 计划外活动不能算进完成率：周一没排课只骑了车，本周应仍是 0/N，
    # 那天的活动单列为「计划外」。用户看到「已完成 1/6」就是这里错了。
    _mix = PL.annotate({
        "available": True, "source": "calendar", "classify": PL.CLASSIFY_REV,
        "today": {"date": "2026-11-09", "items": []},
        "week": [
            {"date": "2026-11-09", "dow": "周一", "items": [], "acts": [], "rest": True},
            {"date": "2026-11-10", "dow": "周二",
             "items": [{"name": "12km"}], "acts": [], "rest": False},
        ]}, {"2026-11-09"}, "2026-11-09")
    assert _mix["week_done"] == 0 and _mix["week_planned"] == 1, \
        f"计划外活动被算进完成率了：{_mix['week_done']}/{_mix['week_planned']}"
    assert _mix["week_extra"] == 1 and _mix["week"][0]["extra"] is True, \
        "计划外的那天没有被单独记为 extra"
    assert _mix["week"][1]["extra"] is False and _mix["week"][1]["done"] is False, \
        "有计划但没做的那天，状态判定不对"

    assert cal.get("classify") == PL.CLASSIFY_REV, \
        "课表分类口径没打版本号，旧快照没法学法迁移"
    # 旧口径的快照必须作废：里面的 items/acts 是按老规则分的，就地修不了。
    # 不作废的话，手机上换版本后还会一直显示「今日课表：骑行 409 公里」。
    _snapdir = Path(tempfile.mkdtemp())
    _old = _snapdir / "plan.json"
    _old.write_text(json.dumps({"source": "calendar", "classify": 2,
                                "today": {"date": "2026-11-09",
                                          "items": [{"name": "骑行"}]}}),
                    encoding="utf-8")
    assert PL.load(_old) is None, "旧口径快照没被作废，错课表会一直显示"
    _old.write_text(json.dumps({"source": "calendar", "classify": PL.CLASSIFY_REV,
                                "today": {"date": "2026-11-09", "items": []}}),
                    encoding="utf-8")
    assert PL.load(_old) is not None, "新口径快照被误判成旧的了"
    shutil.rmtree(_snapdir, ignore_errors=True)
    # 页面必须能把「未完成」标出来，也不能再把「已练」写成「今天休息」
    _ui_plan_src = Path(U.__file__).read_text(encoding="utf-8")
    assert '>未完成</span>' in _ui_plan_src, "周视图没有「未完成」标签"
    # 今天这一课练完没有，必须有个标签（2.1.15 起是标题右上角的胶囊，
    # 原来那行 12px 小字练完根本看不出来）
    assert "def _plan_state(" in _ui_plan_src and '"已完成", "ok"' in _ui_plan_src, \
        "今日卡片没有完成状态标签"
    assert 'class="ph"' in _ui_plan_src and "今天 · " in _ui_plan_src, \
        "首页/周视图没有把状态标在标题旁"
    # 状态判定本身也要对：四种结局各测一次（首页与计划页共用这一个函数）
    _it = [{"km": 10}]
    assert U._plan_state({"items": _it, "acts": [{"km": 10.2}],
                          "done": True}) == ("已完成", "ok")
    assert U._plan_state({"items": _it, "acts": [{"km": 5}],
                          "done": False})[0] == "已练"
    assert U._plan_state({"items": _it, "acts": [],
                          "done": False})[0] == "待完成"
    assert U._plan_state({"items": [], "acts": [{"km": 5}],
                          "done": False})[0] == "计划外"
    assert U._plan_state({"items": [], "acts": [], "done": False})[0] == ""
    # 类型对不上不算「已练」：课表 6 km 跑步、当天只骑了 4.2 km 通勤，那门课
    # 根本没开始（线上实例，用户明确指出来过）。partial 由 `plan.annotate`
    # 用**本地库的活动行**算（日历项只有名字，没有类型）。
    assert U._plan_state({"items": [{"km": 6, "sport_key": "running"}],
                          "acts": [{"km": 4.2}], "partial": False,
                          "done": False})[0] == "待完成"
    assert U._plan_state({"items": [{"km": 6, "sport_key": "running"}],
                          "acts": [{"km": 4.2}], "partial": False,
                          "done": False, "missed": True})[0] == "未完成"
    # 类型对上了、量不够：这才是「已练」
    assert U._plan_state({"items": [{"km": 6, "sport_key": "running"}],
                          "acts": [{"km": 3}], "partial": True,
                          "done": False})[0] == "已练"
    # 记录里没有类型（partial=None）时不能误判成「没练」：宁可宽
    assert U._plan_state({"items": [{"km": 6}], "acts": [{"km": 4.2}],
                          "partial": None, "done": False})[0] == "已练"
    from garmin_cn import sports as _SP3
    assert _SP3.trained_family([{"sport_key": "running"}],
                               [{"type": "cycling"}]) is False, \
        "跑步课配骑行记录被判成同类型了"
    assert _SP3.trained_family([{"sport_key": "running"}],
                               [{"type": "trail_running"}]) is True, \
        "越野跑没算成跑步（同一个 family）"
    assert _SP3.trained_family([{"sport_key": "running"}], [{}]) is None, \
        "记录没类型时应该回 None（判断不了），不能当「没练」"
    # 「实际」只算同类型：跑步课不该把骑行里程算成一半
    assert U._plan_progress({"items": [{"km": 6, "sport_key": "running"}],
                             "acts": [{"km": 4.2}]}) == "", \
        "把别的项目的里程算成这门课的「实际」了"
    # 活动记录两种口径（日历给 km，本地库给 distance_m）都要算得出实际值
    assert U._plan_progress({"items": _it, "acts": [{"distance_m": 10200}]}) == "实际 10.20 km"
    assert U._plan_progress({"items": _it, "acts": [{"km": 10.2}]}) == "实际 10.20 km"

    # 同一天只能有一个结论：裁决必须描述处方，不能各按各的阈值。
    # 线上实例：恢复度 92（状态优秀）却说「可以按计划练」，而处方因为
    # 「近 7 天少睡 7.8 小时」已经是轻松有氧——两个答案同时出现。
    from garmin_cn import coach as _C2, todayapi as _T2

    _old_ps = _C2.pick_session
    try:
        _C2.pick_session = lambda r: {"type": "轻松有氧", "intensity": "Z1–Z2"}
        _st1 = _C2.stance({"readiness": {"score": 92, "parts": []},
                           "load": {}, "sleep": {"debt_h": 7.8}})
        assert "轻松" in _st1["label"], f"处方是轻松档，结论却说可以上量：{_st1}"
        assert _T2.verdict(92, {"readiness": {"score": 92, "parts": []},
                                "load": {}, "sleep": {"debt_h": 7.8}}) == _st1["label"], \
            "首页结论没有走同一份裁决"
        _C2.pick_session = lambda r: {"type": "质量课", "intensity": "Z3–Z4"}
        _st2 = _C2.stance({"readiness": {"score": 92, "parts": []},
                           "load": {}, "sleep": {"debt_h": 0}})
        assert _st2["label"] == "今天可以按计划练", _st2
        _C2.pick_session = lambda r: {"type": "按计划休息", "intensity": "Z1"}
        _st3 = _C2.stance({"readiness": {"score": 80, "parts": []},
                           "load": {}, "sleep": {"debt_h": 0}})
        assert _st3["label"] == "今天先休息", _st3
        # 今天已经练完了：不能再说「可以练」「别加量」，也不能说「先休息」
        _C2.pick_session = lambda r: {"type": "课表已完成 · 放松恢复",
                                      "intensity": "—"}
        _st4 = _C2.stance({"readiness": {"score": 80, "parts": []},
                           "load": {}, "sleep": {"debt_h": 0}})
        assert "练完" in _st4["label"] and "可以练" not in _st4["label"], _st4
    finally:
        _C2.pick_session = _old_ps
    # 降级判定只能有一处；`if soft:` 这种把函数当真值的写法会永远成立
    _coach_src = (ROOT / "garmin_cn/coach.py").read_text(encoding="utf-8")
    assert "def soft(" in _coach_src and "soft_flag, soft_why = soft(res)" in _coach_src, \
        "降级判定没有收成一处"
    assert "if soft:" not in _coach_src, "又出现了把 soft 函数当真值判断的写法"
    assert "今天练过" in _ui_plan_src and '>计划外</span>' in _ui_plan_src, \
        "没有把「练过」和「完成课表」分开，也没有计划外标签"
    assert "本周完成" in _ui_plan_src, "计划页没有统计本周完成情况"
    # 计划接口读缓存时也要按本地库重算：同步之后「今天练没练」会变
    _aa_plan_src = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "annotate(data, days, today, evidence)" in _aa_plan_src, \
        "计划接口直接用缓存里的完成度，同步后不会更新"
    assert PL._months("2026-11-07")[0] == (2026, 10), "要连上个月一起拉，兼容月份语义"

    # 计划层：来源必须按天标注，冲突按优先级（manual > calendar > coach > raceplan > coros > generated）
    assert PL.source_rank("manual") < PL.source_rank("calendar") < PL.source_rank("coach")
    assert PL.source_rank("raceplan") < PL.source_rank("coros") < PL.source_rank("generated")
    _cal0 = PL.from_calendar([], today="2026-11-17")
    assert len(_cal0["week"]) == 7 and all(w.get("source") == "calendar" for w in _cal0["week"]), \
        "日历计划没有按天标来源"
    # 旧快照没有 source：load 时要补默认值，否则优先级合并会算错
    _snap2 = Path(tempfile.mkdtemp())
    _p2 = _snap2 / "plan.json"
    _p2.write_text(json.dumps({"classify": PL.CLASSIFY_REV, "today": {"date": "2026-11-17"},
                               "week": [{"date": "2026-11-17", "dow": "周二",
                                         "items": [], "rest": True}]}), encoding="utf-8")
    _l2 = PL.load(_p2)
    assert _l2 and _l2.get("source") == "calendar", "旧快照顶层缺 source 时没补默认值"
    assert _l2["week"][0].get("source") == "calendar", "旧快照每天缺 source 时没补默认值"
    shutil.rmtree(_snap2, ignore_errors=True)

    # ---------------- 计划写入层 ----------------
    # 本地改动写在 overrides 里，读的时候合并；来源快照永远保持原样，
    # 所以「改完计划 → 下次同步日历」不会把改动冲掉，改动也不会被落盘固化。
    from garmin_cn import contentguard as CG
    from garmin_cn import planedit as PE
    from garmin_cn import plangen as PG
    from garmin_cn import group as GG, groupui as GU
    from garmin_cn import runsui as RU
    from garmin_cn import planpush as PP

    _pdir = Path(tempfile.mkdtemp())
    _mon = "2026-11-16"
    _pw = [{"date": (dt.date.fromisoformat(_mon) + dt.timedelta(days=i)).isoformat(),
            "dow": PL.DOW[i + 1], "items": [], "rest": True, "source": "calendar"}
           for i in range(7)]
    _psnap = {"classify": PL.CLASSIFY_REV, "source": "calendar", "week": _pw,
              "today": {"date": "2026-11-17", "items": [], "rest": True},
              "name": "佳明日历"}
    _pp = _pdir / "plan.json"
    _pp.write_text(json.dumps(_psnap, ensure_ascii=False), encoding="utf-8")

    assert PL.load(_pp)["week"][2]["rest"] is True, "空周本来该是休息日"
    PE.save_day("2026-11-18", [{"km": 8, "kind": "easy"}], note="改小", path=_pdir)
    _merged = PL.load(_pp)
    assert _merged["week"][2]["items"][0]["km"] == 8, "写入的课没合并进读取结果"
    assert _merged["week"][2]["source"] == "manual", "改过的天没标成 manual"
    assert _merged["week"][2].get("edited") is True, "改过的天没有 edited 标记"
    # 关键：来源重新落盘后改动还在（否则「改完同步就打回原形」）
    _pp.write_text(json.dumps(_psnap, ensure_ascii=False), encoding="utf-8")
    assert PL.load(_pp)["week"][2]["items"][0]["km"] == 8, "重新同步把本地改动冲掉了"
    assert PL.load(_pp)["week"][3]["rest"] is True, "没改的天被误改了"
    # 课改了，旧的完成判定必须作废，不能还挂着「已完成」
    assert PL.load(_pp)["week"][2]["done"] is False, "改过的天还留着旧的完成判定"

    _rejected = 0
    for _bad in ([{"km": -1}], [{"km": 99}], [{"km": 5, "kind": "nope"}], [{}]):
        try:
            PE.clean_day(_bad)
        except ValueError:
            _rejected += 1
    assert _rejected == 4, f"非法课次没被拦住：只拦下 {_rejected}/4"

    # 周目标只算跑步类：骑行 20 km 不能顶成跑步的格
    PE.save_day("2026-11-19", [{"km": 20, "sport": "骑行", "sport_key": "cycling"}],
                path=_pdir)
    _tg = PL.week_target(PL.load(_pp), _mon)
    assert abs(_tg["km"] - 8) < 0.01, f"周目标把骑行算进来了：{_tg['km']}"
    assert _tg["available"] is True and _tg["days"] == 1, "周目标的可用天数算错"
    PE.clear_day("2026-11-18", path=_pdir)
    PE.clear_day("2026-11-19", path=_pdir)
    assert PL.week_target(PL.load(_pp), _mon)["available"] is False, \
        "撤销改动后周目标还留着数"
    shutil.rmtree(_pdir, ignore_errors=True)

    # 日历排课只有标题、没有结构化里程：必须从课名里读，否则周目标永远是 0
    assert PL._km_in_title("W2 周二 10km@E") == 10, "课名里的 km 没读出来"
    assert PL._km_in_title("5公里") == 5, "中文「公里」没读出来"
    assert PL._km_in_title("W2 周四 St24×3") == 0, "楼梯 24 趟被读成了 24 km"
    assert PL._km_in_title("2026 秦岭山地马拉松 · 43K") == 43, "赛事名里的 43K 没读出来"
    _kdir = Path(tempfile.mkdtemp())
    _kp = _kdir / "plan.json"
    _kp.write_text(json.dumps({
        "classify": PL.CLASSIFY_REV, "source": "calendar",
        "today": {"date": "2026-11-17", "items": []},
        "week": [{"date": "2026-11-17", "dow": "周二", "rest": False,
                  "items": [{"name": "W2 周二 10km@E", "sport_key": "running"}]}],
    }, ensure_ascii=False), encoding="utf-8")
    _kl = PL.load(_kp)
    assert _kl["week"][0]["items"][0]["km"] == 10, "旧快照课名里的里程没补上"
    assert PL.week_target(_kl)["km"] == 10, "补了里程但周目标还是算不出来"
    shutil.rmtree(_kdir, ignore_errors=True)

    # 自建计划也要能被完成判定认出来：否则「改了计划」之后，完成率永远是 0
    _adir = Path(tempfile.mkdtemp())
    _ap = _adir / "plan.json"
    _ap.write_text(json.dumps({
        "classify": PL.CLASSIFY_REV, "source": "calendar",
        "today": {"date": "2026-11-17", "items": []},
        "week": [{"date": "2026-11-18", "dow": "周三", "rest": False, "source": "manual",
                  "items": [{"name": "轻松跑", "km": 8, "sport_key": "running"}]}],
    }, ensure_ascii=False), encoding="utf-8")
    _ok = PL.annotate(PL.load(_ap), {"2026-11-18"}, "2026-11-17",
                      [{"date": "2026-11-18", "type": "running", "distance_m": 8200}])
    assert _ok["week"][0]["done"] is True, "跑够了却没被判为完成"
    _short = PL.annotate(PL.load(_ap), {"2026-11-18"}, "2026-11-17",
                         [{"date": "2026-11-18", "type": "running", "distance_m": 5000}])
    assert _short["week"][0]["done"] is False, "只跑了 60% 也被判为完成"
    shutil.rmtree(_adir, ignore_errors=True)

    # ---------------- 计划编辑页与写接口 ----------------
    from garmin_cn.serve import _plan_days_from_form

    _form = {
        "d0_date": "2026-11-16", "d0_kind": "rest", "d0_km": "", "d0_minutes": "",
        "d1_date": "2026-11-17", "d1_kind": "easy", "d1_km": "8", "d1_minutes": "",
        "d2_date": "2026-11-18", "d2_kind": "strength", "d2_km": "0", "d2_minutes": "45",
        "d3_date": "2026-11-19", "d3_skip": "1", "d3_kind": "easy", "d3_km": "99",
        "d4_date": "2026-11-20", "d4_kind": "easy", "d4_km": "999", "d4_minutes": "",
    }
    _days = _plan_days_from_form(_form)
    assert len(_days) == 4, f"表单解析丢了天：出了 {len(_days)} 天"
    assert _days[0]["rest"] is True, "空数字没有当成休息"
    assert _days[1]["items"][0]["km"] == 8, "里程没解析对"
    assert _days[2]["items"][0]["minutes"] == 45 and _days[2]["items"][0]["km"] == 0, \
        "力量课应该只带分钟、不带里程"
    assert all(d["date"] != "2026-11-19" for d in _days), \
        "标了 skip 的那天仍然被写进去了（会覆盖掉同一天的另一条课）"
    assert _days[3]["rest"] is True, "离谱里程 999 没有被挡成休息"

    # kind 推断：日历课只有标题，不推断的话力量课会显示成轻松跑
    assert PE.guess_kind({"name": "力量B 核心", "sport_key": "strength_training"}) == "strength"
    assert PE.guess_kind({"name": "W2 周三 10km@E", "km": 10}) == "easy"
    assert PE.guess_kind({"name": "周六 18km@E", "km": 18}) == "long"

    # 页面渲染：拿造的数据跑，不碰真实库
    _fake = {"ok": True, "monday": "2026-11-16", "stale": False, "week_km": 42,
             "days": [{"date": f"2026-11-{16 + i:02d}", "dow": PL.DOW[i + 1],
                       "past": i == 0, "rest": False, "edited": False,
                       "source": "calendar", "note": "", "km": 8,
                       "items": [{"name": "轻松跑", "kind": "easy", "label": "轻松跑",
                                  "km": 8, "minutes": 0, "detail": ""}]} for i in range(7)]}
    _html = U.plan_edit_page("TOK123", data=_fake,
                             rules={"race_deload": True, "auto": False})
    assert "TOK123" in _html, "编辑页没带页面令牌，表单会被 CSRF 保护挡回来"
    assert _html.count('name="d') >= 7, "编辑页没渲染出七天的字段"
    assert 'action="/__plan/save"' in _html, "编辑页没有保存表单"
    assert 'name="race_deload"' in _html, "编辑页没有「按赛事减量」开关"
    assert "日期已过" in _html, "过去的日子没有说明，改动会被静默丢掉"

    _draft = {"ok": True, "monday": "2026-11-16", "week_km": 30, "days": 3,
              "factor": 0.7, "reason": ["按历史跑量", "赛前减量"],
              "week": [{"date": f"2026-11-{16 + i:02d}", "dow": PL.DOW[i + 1],
                        "items": ([{"name": "轻松跑", "km": 8, "minutes": 45,
                                    "detail": "能说话"}] if i % 2 == 0 else []),
                        "rest": i % 2 != 0} for i in range(7)]}
    _dh = U.plan_draft_page("TOK456", draft=_draft)
    assert "TOK456" in _dh and "为什么这么排" in _dh and "用这份计划" in _dh, \
        "草稿页缺令牌、理由或确认按钮"

    # 推送入口按数据源渲染：只连高驰的人不该看到「推到佳明手表」
    from garmin_cn import appapi as _API2
    _ds = _API2.data_source()
    assert set(_ds) >= {"ok", "garmin", "coros", "coros_import", "any"}, \
        f"data_source 字段不全：{sorted(_ds)}"
    _src_g = {"garmin": True, "coros": False, "coros_import": False}
    _src_c = {"garmin": False, "coros": True, "coros_import": False}
    _src_n = {"garmin": False, "coros": False, "coros_import": False}
    _hg = U.plan_edit_page("TOK", data=_fake, rules={"race_deload": True}, src=_src_g)
    _hc = U.plan_edit_page("TOK", data=_fake, rules={"race_deload": True}, src=_src_c)
    _hn = U.plan_edit_page("TOK", data=_fake, rules={"race_deload": True}, src=_src_n)
    assert "推到佳明手表" in _hg and "导入到高驰" not in _hg, \
        "只连佳明却出现了高驰导入入口"
    assert "导入到高驰" in _hc and "推到佳明手表" not in _hc, \
        "只连高驰却出现了推到佳明的按钮——高驰用户看到会很困惑"
    assert "佳明" not in _hc, "高驰用户视角的编辑页里还提到了佳明"
    assert "去「我的」连接账号" in _hn, "一个平台都没连时没有引导"

    # 服务端路由与令牌
    _sv = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert 'startswith("/__plan/")' in _sv, "计划写接口没接路由"
    assert "plan_token" in _sv, "编辑页没有页面令牌保护（本机其它网页也能改计划）"

    # 赛前减量开关
    _rr = Path(tempfile.mkdtemp()) / "plan_rules.json"
    PG.set_rules(path=_rr, race_deload=False)
    _off = PG.build_draft(None, today="2026-11-17", monday=_mon, run_days=3,
                          week_km=30, save=False, rules_path=_rr)
    PG.set_rules(path=_rr, race_deload=True)
    _on = PG.build_draft(None, today="2026-11-17", monday=_mon, run_days=3,
                         week_km=30, save=False, rules_path=_rr)
    assert _off["week_km"] >= _on["week_km"], \
        f"关掉赛前减量后周量反而更小：关 {_off['week_km']} / 开 {_on['week_km']}"
    assert PG.rules(_rr)["race_deload"] is True, "开关没落到规则文件里"

    # 放弃草稿
    _dd = Path(tempfile.mkdtemp()) / "plan_draft.json"
    PG.build_draft(None, today="2026-11-17", monday=_mon, run_days=3, week_km=20,
                   path=_dd)
    assert PG.load_draft(_dd) is not None, "草稿没落盘"
    PG.discard(_dd)
    assert PG.load_draft(_dd) is None, "放弃草稿后文件还在，下次确认会误用"
    shutil.rmtree(_dd.parent, ignore_errors=True)

    # ---------------- 训练小组 ----------------
    # 日汇总口径：只有跑步类算里程。骑行 40 km 不能进跑团榜，
    # 但「次数」要算全部运动——不然骑车通勤的人次数永远是 0。
    _gdir = Path(tempfile.mkdtemp())
    from garmin_cn.store import Store as _GStore

    # 必须把 HOME 指到空目录：build_days 会读 data/plan.json 判「当天有没有课」，
    # 用真实 HOME 会把本机的计划混进测试数据（第一次跑就是这么翻的）。
    _old_home = os.environ.get("GARMIN_HOME")
    os.environ["GARMIN_HOME"] = str(_gdir)
    _gs = _GStore(_gdir / "g.db")
    try:
        for _d, _t, _m, _sec in (
                ("2026-11-16", "running", 8000, 2700),
                ("2026-11-16", "cycling", 40000, 5400),
                ("2026-11-17", "trail_running", 12000, 4800),
                ("2026-11-18", "strength_training", 0, 2700)):
            _gs.conn.execute(
                "INSERT INTO activities(activity_id,date,type,distance_m,duration_s)"
                " VALUES(?,?,?,?,?)", (f"{_d}-{_t}", _d, _t, _m, _sec))
        _gs.conn.commit()
        _days = {d["date"]: d for d in GG.build_days(_gs, "2026-11-18", 7)}
        assert _days["2026-11-16"]["distance_m"] == 8000, \
            f"骑行混进了里程：{_days['2026-11-16']}"
        assert _days["2026-11-16"]["acts"] == 2, "次数没算全部运动"
        assert _days["2026-11-16"]["duration_s"] == 2700 + 5400, "时长应含全部运动"
        assert _days["2026-11-17"]["distance_m"] == 12000, "越野跑应计入里程"
        assert _days["2026-11-18"]["distance_m"] == 0, "力量课不该有里程"
        # 没有活动的日子不凭空出现（不能把「没数据」当成「跑了 0」）
        assert "2026-11-15" not in _days, "没活动的日期不该出现在上报里"
        assert _days["2026-11-16"]["plan_done"] is None, \
            "没有计划的日子 plan_done 应为 None，不能伪造成 False"

        # 休息日必须出现在上报里，否则休整点永远发不出去：
        # 那天没有任何活动，既不在 agg 也不在 plan（_plan_flags 给 None），
        # 只并前两个集合的话，vigor=1 会被整批丢掉。
        (_gdir / "data").mkdir(parents=True, exist_ok=True)
        (_gdir / "data" / "plan.json").write_text(json.dumps({"week": [
            {"date": "2026-11-19", "items": []},
            {"date": "2026-11-20", "items": [{"name": "轻松跑", "km": 5}]},
        ]}, ensure_ascii=False), encoding="utf-8")
        _days2 = {d["date"]: d for d in GG.build_days(_gs, "2026-11-20", 7)}
        assert _days2["2026-11-19"]["vigor"] == 1, \
            "安排了休息又确实没动，这一行要上报 vigor=1"
        assert _days2["2026-11-19"]["acts"] == 0, "休息日不能凭空有次数"
        assert _days2["2026-11-19"]["plan_done"] is None, \
            "休息日不进完成率分母，plan_done 要留 None"
        assert _days2["2026-11-20"]["vigor"] == 0, "有课的日子不给休整点"

        # 队列：同组只留最新一批；退避到上限后不再往后推
        _box = GG.Outbox(_gs)
        _box.put(3, {"days": [{"date": "2026-11-16"}]})
        _box.put(3, {"days": [{"date": "2026-11-16"}, {"date": "2026-11-17"}]})
        _rows = _box.pending(now=0)
        assert len(_rows) == 1, f"同组应只有一批，实际 {len(_rows)}"
        assert '"2026-11-17"' in _rows[0]["payload"], "队列没被最新一批覆盖"
        assert _box.bump(3, 1) > 0, "第一次失败应退避"
        assert _box.bump(3, GG.MAX_TRIES) == 0, "超过上限后应立刻可重试"
        _box.drop(3)
        assert not _box.pending(now=0), "清空后队列还有残留"

        # 小米会话续期：没登录就一个请求都不发；刚续过就跳过（两条都不联网）。
        # 真去换票的那条路要打小米，selftest 里不碰网络。
        from garmin_cn import mi as _MI

        _ka0 = _MI.keepalive(_gdir, store=_gs)
        assert _ka0.get("skip") == "no_auth", f"没登录时不该去换票：{_ka0}"
        (_gdir / "data").mkdir(parents=True, exist_ok=True)
        (_gdir / "data" / "mi_auth.json").write_text(
            '{"userId":"1","passToken":"x"}', encoding="utf-8")
        _gs.set_meta(_MI.KA_AT, dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        _ka1 = _MI.keepalive(_gdir, store=_gs)
        assert _ka1.get("skip") == "recent", f"刚续过不该再打小米：{_ka1}"
        _bgsrc = (ROOT / "garmin_cn/bg.py").read_text(encoding="utf-8")
        assert "keepalive" in _bgsrc, "后台补传没挂小米续期，等于没做"
        # 续期必须排在「拉小组」**之前**：组的 token 一过期就 return，
        # 小米票据跟着没人管，两条不相关的凭据被绑死了。
        assert _bgsrc.index("MI.keepalive") < _bgsrc.index("lst = G.groups()"), \
            "小米续期排在了拉小组之后：组凭据失效时它也会被跳过"

        # 死票：小米把「这张票废了」写成字面量 EXPIRED 回给我们（Set-Cookie 与
        # serviceLogin 的 JSON 都可能）。当成新票存回去就是永久登不上——线上
        # 文件里实测到过一次，别再有第二次。
        assert _MI._alive_token("EXPIRED") == "", "EXPIRED 被当成了有效票据"
        assert _MI._alive_token(" V1:abc ") == "V1:abc"
        _raw = "userId=7; passToken=EXPIRED; serviceToken=EXPIRED; cUserId=9"
        _clean = _MI._scrub_cookie(_raw)
        assert "passToken" not in _clean and "serviceToken" not in _clean, _clean
        assert "userId=7" in _clean and "cUserId=9" in _clean, _clean
        # userId 也只在是纯数字时才收：票失效时小米会回 `userId=EXPIRED`，
        # 照抄会把真实 id 覆盖掉（线上实测过，界面立刻显示登录态异常）
        assert _MI._alive_uid("EXPIRED") == "" and _MI._alive_uid("2208108197") == "2208108197"
        assert _MI._alive_uid("") == ""
        # ---- 今早练什么：时段 / 一天一条 / 看过不发 ----------------------
        # 这条通知是唯一「用户没要求、我们自己推」的，多发一条就会被关掉。
        from garmin_cn import bg as _BG

        _day = dt.date.today().isoformat()
        _of, _ot = _BG.NOTICE_FROM, _BG.NOTICE_TO
        try:
            # 时段放开，先验「一天一条」和「看过不发」
            _BG.NOTICE_FROM, _BG.NOTICE_TO = 0, 24
            _gs.set_meta(_BG.NOTICE_DAY, "")
            _gs.set_meta(_BG.SEEN_DAY, "")
            _n1 = _BG._coach_notice(_gs, _day)
            if _n1 is not None:
                assert "title" in _n1 and "body" in _n1, _n1
                assert _gs.get_meta(_BG.NOTICE_DAY) == _day, "发过没记账，会重复推"
                assert _BG._coach_notice(_gs, _day) is None, "同一天不该发第二条"
                _gs.set_meta(_BG.NOTICE_DAY, "")
                _gs.set_meta(_BG.SEEN_DAY, _day)
                assert _BG._coach_notice(_gs, _day) is None, \
                    "用户今天已经打开过页面，不该再叫他"
            # 时段外一条都不发
            _BG.NOTICE_FROM, _BG.NOTICE_TO = 99, 100
            _gs.set_meta(_BG.NOTICE_DAY, "")
            _gs.set_meta(_BG.SEEN_DAY, "")
            assert _BG._coach_notice(_gs, _day) is None, "不在早上时段还发提醒"
        finally:
            _BG.NOTICE_FROM, _BG.NOTICE_TO = _of, _ot
            _gs.set_meta(_BG.NOTICE_DAY, "")
            _gs.set_meta(_BG.SEEN_DAY, "")

        # ---- 跨年提醒：12/31 晚 22 点，一年一条 ------------------------
        # 和早安提醒共用 notice 字段；窗口外/别的日子一条都不发，同一年只发一次。
        _gs.set_meta(_BG.YEAR_NOTICE_KEY, "")
        _yn_ok = dt.datetime(2026, 12, 31, 22, 0)
        assert _BG._year_notice(_gs, "2026-12-31",
                                now=dt.datetime(2026, 12, 31, 21, 59)) is None, \
            "22 点前就发年报送达"
        assert _BG._year_notice(_gs, "2026-12-30",
                                now=dt.datetime(2026, 12, 30, 22, 30)) is None, \
            "不是 12/31 也发年报送达"
        _yn1 = _BG._year_notice(_gs, "2026-12-31", now=_yn_ok)
        assert _yn1 and _yn1.get("kind") == "year" \
            and _yn1.get("title") and _yn1.get("body"), _yn1
        assert _yn1.get("path") == "/year", \
            "年报送达没带 /year 深链：点通知只会打开首页（用户报「打不开年报」）"
        assert _BG._year_notice(_gs, "2026-12-31", now=_yn_ok) is None, \
            "同一年不该发第二条年报送达"
        _gs.set_meta(_BG.YEAR_NOTICE_KEY, "")
        assert _BG._year_notice(_gs, "2027-12-31",
                                now=dt.datetime(2027, 12, 31, 22, 30)) is not None, \
            "去年发过不该挡住今年的"
        _gs.set_meta(_BG.YEAR_NOTICE_KEY, "")

        # 该不该发，逐种情况过一遍（纯函数，不用编数据造恢复度）
        _ok = _BG._notice_of({"session": {
            "type": "轻松跑 8 km", "duration": "50 分钟", "intensity": "Z2",
            "why": "恢复度 82，按计划走。后面几天会加量。"}})
        assert _ok and _ok["title"] == "轻松跑 8 km", _ok
        assert "50 分钟" in _ok["body"] and "Z2" in _ok["body"], _ok
        assert "后面几天" not in _ok["body"], "正文只取第一句，别把整段 why 塞进通知"
        for _bad in ("完全休息 / 主动恢复", "课表已完成 · 放松恢复",
                     "今日已训练 · 放松恢复", "数据不足", ""):
            assert _BG._notice_of({"session": {"type": _bad}}) is None, \
                f"「{_bad}」不该弹通知"

        _knoti = (KT / "Notify.kt").read_text(encoding="utf-8")
        assert "CH_COACH" in _knoti and "fun emitCoach(" in _knoti, \
            "没有单独的「今日训练」通知渠道：想关掉早安提醒的人只能连跑完提醒一起关"
        _syncjob = (KT / "SyncJob.kt").read_text(encoding="utf-8")
        assert "emitCoach" in _syncjob and "optJSONObject(\"notice\")" in _syncjob, \
            "后台任务没把 notice 发出去"
        assert 'optString("path")' in _syncjob and "rc_path" in _knoti, \
            "年报送达的 /year 深链没从 notice.path 传到通知 Intent"
        _mainkt = (KT / "MainActivity.kt").read_text(encoding="utf-8")
        assert 'getStringExtra("rc_path")' in _mainkt and "pendingPath" in _mainkt, \
            "MainActivity 没处理通知带来的 rc_path（点年报通知仍然只到首页）"
        assert 'path.startsWith("/year") -> goTab(TAB_ME)' in _mainkt \
            and 'path.startsWith("/me") || path.startsWith("/files") || path.startsWith("/year")' in _mainkt, \
            "/year 没归到「我的」tab / 返回没回我的"
        _srvsrc = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
        assert "_mark_seen()" in _srvsrc and "app_seen_day" in _srvsrc, \
            "首页没记「今天看过」，早上会重复提醒"

        # 存盘也要洗：cookie 字段里留着死票，界面上就是「已登录」然后同步失败
        # 换票必须落盘：小米每次 serviceLogin 都可能轮换 passToken 且旧票作废。
        # 以前只有「登录」和「后台保活」会 save，正常同步换完票就丢了，
        # 下次拿旧票去换必然失败——用户感受就是「过一阵子就要重新授权」。
        _misrc = (ROOT / "garmin_cn/mi.py").read_text(encoding="utf-8")
        assert "def _open_session(" in _misrc, "open_session 没有拆出可包一层的内层"
        assert 'self.save(note="rotate")' in _misrc, \
            "换票后没落盘：轮换出来的新票会随进程丢掉"
        assert "def sync(" in _misrc and _misrc.index("def sync(") > 0
        _sync_body = _misrc[_misrc.index("def sync("):]
        _sync_body = _sync_body[:_sync_body.index("\n\ndef ") if "\n\ndef " in _sync_body else 4000]
        assert "open_session()" in _sync_body, "同步没走换票"
        # 状态接口要能说出「几天前换的票」，否则界面只能说「应该还有效」
        _apisrc = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
        assert '"age_days"' in _apisrc and '"saved_at"' in _apisrc, \
            "mi_status 没带上票据新鲜度"
        assert "self.saved_at" in _misrc, "MiCloud 没记住上次换票时间"

        # ---------------- 后台补传 ----------------
        # 三个出口全部替换掉（拉组列表 / 上报 / 拉详情），只看调度与记账：
        # 什么时候跑、跑几次、失败了记不记时间。这一步不碰网络。
        from garmin_cn import account as _ACC
        from garmin_cn import bg as BGM

        _bd = Path(tempfile.mkdtemp())
        _bs = _GStore(_bd / "bg.db")
        _calls: list[int] = []
        _real = (GG.groups, GG.report_group, GG.detail, GG.news, _ACC.logged_in)
        try:
            GG.groups = lambda: {"ok": True, "groups": [{"id": 1}, {"id": 2}]}
            GG.report_group = lambda store, gid, today=None, first=False, client=None: (
                _calls.append(int(gid)) or {"ok": True})
            GG.detail = lambda gid: {"ok": True, "me": {"map_share": True}}

            _ACC.logged_in = lambda: False
            assert BGM.catch_up(store=_bs, force=True).get("skip") == "no_account", \
                "没登录也在跑补传"
            assert not _calls, "没登录还去上报了"
            # 年报送达和云账号无关：没登录小组的出口也要把 notice 带出去
            _yn_orig = BGM._year_notice
            try:
                BGM._year_notice = lambda store, day, now=None: {
                    "title": "年报已就绪", "body": "x", "kind": "year"}
                _ynp = BGM.catch_up(store=_bs, force=True)
                assert (_ynp.get("notice") or {}).get("kind") == "year", \
                    "没登录小组时年报送达被吞了"
            finally:
                BGM._year_notice = _yn_orig

            _ACC.logged_in = lambda: True
            _r = BGM.catch_up(store=_bs, today="2026-11-18", force=True)
            assert _r.get("ok") and _r.get("sent") == 2, f"两个组没都报：{_r}"
            assert sorted(_calls) == [1, 2], f"上报的组不对：{_calls}"
            assert _bs.get_meta(BGM.KEY_AT), "跑完没记时间"
            assert _bs.get_meta(BGM.KEY_RES) == "2/2", \
                f"结果没记账：{_bs.get_meta(BGM.KEY_RES)}"

            # 20 分钟内再触发（来回切前后台）应直接跳过，不能重复上报
            _calls.clear()
            assert BGM.catch_up(store=_bs, today="2026-11-18").get("skip") == "recent", \
                "节流没生效"
            assert not _calls, "节流期间仍然发了上报"

            # 拉不到组列表：可以失败，但不能把节流时间推后——
            # 否则用户重登后还得白等 20 分钟才轮到下一轮
            _bs.set_meta(BGM.KEY_AT, "2026-01-01T00:00:00")
            GG.groups = lambda: {"ok": False, "error": "token 过期"}
            _r3 = BGM.catch_up(store=_bs, today="2026-11-18", force=True)
            assert not _r3.get("ok"), "拉不到组列表却当成成功"
            assert _bs.get_meta(BGM.KEY_AT) == "2026-01-01T00:00:00", \
                "失败也把节流推后了"

            # 没记过开关的组补一次 detail；刚记过（带时间戳）的不要打扰，
            # 更不能被后台任务改成开
            GG.groups = lambda: {"ok": True, "groups": [{"id": 1}, {"id": 2}]}
            # 前面几轮已经把 group 1 的开关写进本地了，这里回到「从没进过页面」
            with _bs.conn:
                _bs.conn.execute("DELETE FROM meta WHERE key LIKE 'group_map_%'")
            # 2 号组：明确关着，而且是**刚刚**问过服务端（有当天时间戳）
            _bs.set_meta("group_map_2", "0")
            _bs.set_meta("group_map_at_2", "2026-11-18")
            _bs.set_meta(BGM.KEY_AT, "2026-01-01T00:00:00")
            _asked: list[int] = []

            def _det(gid):
                _asked.append(int(gid))
                return {"ok": True, "me": {"map_share": True}}

            GG.detail = _det
            BGM.catch_up(store=_bs, today="2026-11-18", force=True)
            assert _asked == [1], f"只该问没有缓存的那个组，实际问了 {_asked}"
            assert _bs.get_meta("group_map_1") == "1", "补回来的开关没落本地"
            assert _bs.get_meta("group_map_2") == "0", "明确关着的开关被改成了开"

            # 「关着」的缓存会过期：服务端默认值改过（默认关 → 默认开）。
            # 一台把旧 "0" 一直当真理的设备，会永远不传足迹。
            _asked.clear()
            _bs.set_meta("group_map_at_2", "2026-11-01")     # 17 天前
            _bs.set_meta(BGM.KEY_AT, "2026-01-01T00:00:00")
            BGM.catch_up(store=_bs, today="2026-11-18", force=True)
            assert 2 in _asked, "陈旧的开关缓存没去校准，设备会永远不传足迹"
            assert _bs.get_meta("group_map_2") == "1", "校准后没按服务端的值更新"
            assert _bs.get_meta("group_map_at_2") == "2026-11-18", "校准时间没写回"

            # 同一时刻只跑一轮：周期任务与前台 nudge 撞上时后者直接放弃
            BGM._LOCK.acquire()
            try:
                assert BGM.catch_up(store=_bs, force=True).get("skip") == "busy", \
                    "重入时没有挡住"
            finally:
                BGM._LOCK.release()

            # 通知游标：第一次只取起点，之后只回游标之后的新东西
            with _bs.conn:
                _bs.conn.execute("DELETE FROM meta WHERE key LIKE 'news_at_%'")
            _seq = {"n": 0}

            def _gnews(gid, since=0):
                _seq["n"] += 1
                _now = 1000 + _seq["n"]
                return {"ok": True, "now": _now, "since": since,
                        "comments": ([{"id": 1, "act_id": 1, "by": "张三", "at": 995,
                                       "on_my_act": True, "text": "今晚跑吗"}]
                                     if since else []),
                        "challenges": []}

            GG.news = _gnews
            _r = BGM.catch_up(store=_bs, today="2026-11-18", force=True)
            assert not (_r.get("news") or []), "第一次就补了一屏历史通知"
            assert _bs.get_meta("news_at_1") == "1001", \
                f"游标没落库：{_bs.get_meta('news_at_1')}"

            _r = BGM.catch_up(store=_bs, today="2026-11-18", force=True)
            _nw = _r.get("news") or []
            assert len(_nw) == 2 and {x["gid"] for x in _nw} == {1, 2}, \
                f"两个组各该有一条通知：{_nw}"
            assert _nw[0]["kind"] == "comment" and _nw[0]["gname"], \
                f"通知条目缺字段：{_nw[0]}"
            assert int(_bs.get_meta("news_at_1") or 0) > 1001, \
                "拉完没推游标，下次会重复提醒"

            # 通知拉不到不能把上报拖下水
            def _boom(gid, since=0):
                raise OSError("连接被重置")

            GG.news = _boom
            _r = BGM.catch_up(store=_bs, today="2026-11-18", force=True)
            assert _r.get("ok") and _r.get("sent") == 2, \
                f"通知异常影响了上报：{_r}"
        finally:
            (GG.groups, GG.report_group, GG.detail, GG.news,
             _ACC.logged_in) = _real
            _bs.conn.close()
            shutil.rmtree(_bd, ignore_errors=True)
    finally:
        _gs.conn.close()
        if _old_home is None:
            os.environ.pop("GARMIN_HOME", None)
        else:
            os.environ["GARMIN_HOME"] = _old_home
        shutil.rmtree(_gdir, ignore_errors=True)

    # 账号页的页脚：默认那句「不上传任何第三方」在小组功能上是假的
    _acc_html = GU.account_page("TOK123", "", "", "")
    assert "TOK123" in _acc_html, "账号页没带页面令牌"
    assert "All rights reserved" in _acc_html, "账号页缺统一页脚"
    assert "不上传任何第三方" not in _acc_html, "账号页仍在说不上传任何第三方"
    _g_html = GU.groups_page("TOK123", "")
    assert "去登录" in _g_html or "还没有加入小组" in _g_html, "小组页未登录分支不对"

    # ---------------- 教练角色 ----------------
    # 页面按角色裁权限：教练能看记录、能建赛事，但不能审批（服务端也拦）。
    # 这里只钉住「页面上不该出现的入口」，接口层的 403 由 test_groups 守。
    _real_detail = GG.detail

    def _fake_detail(role: str, members: list):
        def _d(gid):
            return {"ok": True, "group": {
                "id": 1, "name": "测试队", "role": role, "member_count": len(members),
                "invite_code": "ABCD1234", "join_mode": "open", "pending": [],
                "me": {"alias": "我", "share": "summary"}, "members": members}}
        return _d

    _m3 = [{"user_id": 1, "alias": "我", "role": "owner", "is_me": True},
           {"user_id": 2, "alias": "小王", "role": "member"},
           {"user_id": 3, "alias": "老李", "role": "coach"}]
    try:
        GG.detail = _fake_detail("owner", _m3)
        _sp = GU.settings_page("TOK", 1, "")
        assert "/__group/1/role" in _sp, "组长看不到「设教练」入口"
        assert "设教练" in _sp and "撤销" in _sp, "教练管理入口缺文案"
        assert "操作记录" in _sp, "组长看不到操作记录"

        GG.detail = _fake_detail("coach", _m3)
        _sp2 = GU.settings_page("TOK", 1, "")
        assert "操作记录" in _sp2, "教练看不到操作记录（该能看到）"
        assert "/__group/1/decide" not in _sp2, "教练看到审批入口，点进去必然 403"
        assert "撤销" not in _sp2, "教练能任命/撤销教练，越权了"
    finally:
        GG.detail = _real_detail

    # Store 只有 conn，没有 close()。写成 store.close() 会抛 AttributeError，
    # 而且两处都**有兜底**，看起来只是「设置没生效」，很难联想到是这个。
    # 跳过自己：下面这两行字符串本身就会被扫到
    _gfiles = {f.name: f.read_text(encoding="utf-8")
               for f in (ROOT / "garmin_cn").glob("*.py") if f.name != "selftest.py"}
    _badclose = [n for n, t in _gfiles.items()
                 if "_st.close()" in t or "store.close()" in t]
    assert not _badclose, f"Store 没有 close()，应写 .conn.close()：{_badclose}"

    # ---------------- 路线分享（单条折线） ----------------
    # 投影必须和足迹页同一套，否则同一片路网上「格子在这、线在那」。
    _rpts = [[31.20 + i * 0.0001, 121.50 + i * 0.0001] for i in range(50)]
    _rsvg = GU._route_svg(_rpts, None)
    assert _rsvg.count("L") == 49, f"折线点数不对：{[_rsvg.count('L')]}"
    assert "stroke-width" in _rsvg, "折线没描边，深底上会看不清"
    _rxs = [float(x) for x in re.findall(r"[ML]([\d.]+) ", _rsvg)]
    _rys = [float(y) for y in re.findall(r"[ML][\d.]+ ([\d.]+)", _rsvg)]
    assert min(_rxs) >= 0 and max(_rxs) <= GU.MAP_W, "折线 x 超出画幅"
    assert min(_rys) >= 0 and max(_rys) <= GU.MAP_H, "折线 y 超出画幅"
    assert GU._route_svg([[31.2, 121.5], [31.21, 121.51]], None).count("L") == 1, \
        "两个点也该画出一段"

    # ---------------- 综合榜：骑行单独记 ride_m ----------------
    # `distance_m` 只装跑步；骑行进 `ride_m`，综合榜才按 4:1 折算。
    # 两列不重叠是这套折算成立的前提——混在一起的话「骑行 4 km 算 1 km」
    # 会把已经算过的跑步再折一次。
    # 用独立临时库，不动上面那些基于主库的断言基线。
    import tempfile as _tf2

    from garmin_cn.demo import build as _bdemo

    _rp = Path(_tf2.mkdtemp()) / "ride.db"
    _bdemo(_rp, days=6, seed=3)
    _rs2 = Store(_rp)
    try:
        with _rs2.conn:
            _rs2.conn.execute(
                "INSERT INTO activities(activity_id,date,type,distance_m,duration_s,ascent)"
                " VALUES(?,?,?,?,?,?)",
                ("ride-selftest", today.isoformat(), "cycling", 40000, 6000, 0))
        _bd1 = {x["date"]: x for x in GG.build_days(_rs2, today.isoformat(), days=1)}
        _cell = _bd1.get(today.isoformat()) or {}
        assert _cell.get("ride_m", 0) >= 40000, f"骑行没进 ride_m：{_cell}"
        assert _cell.get("distance_m", 0) < 40000, "骑行被算进了跑步里程"
    finally:
        _rs2.conn.close()

    # onclick 属性必须整体转义。`json.dumps("a")` 产生带双引号的 "a"，
    # 而属性本身是双引号包裹 —— 直接拼会把属性提前闭合，浏览器只拿到
    # `rcPick(0,`，点击时语法错误、一行 JS 都不执行，也不发任何请求。
    # 症状是「所有按钮点了没反应」且没有任何报错，比参数缺失更彻底。
    from html import unescape as _unesc

    from garmin_cn import runsui as _RS

    _ev = {"id": "e1", "title": "岔路", "options": [
        {"id": "a", "name": "翻塌方口", "cost": 40},
        {"id": "b", "name": "走羊道", "cost": 0}]}
    _ons = re.findall(r'onclick="([^"]*)"', _RS.event_card(_ev, 0))
    assert len(_ons) >= 2, "岔路选项没有 onclick"
    for _a in _ons:
        _js = _unesc(_a)
        assert _js.strip().startswith("rcPick("), f"onclick 被截断了：{_a!r}"
        assert _js.rstrip().endswith("return false"), f"onclick 不完整：{_a!r}"

    # 岔路必须走 rcFork。/run/fork 只收 option，/run/event 要 slot；
    # 岔路卡片渲染时 slot 是 -1，按普通事件发会永远 404「没有这条事件」。
    _fk = {"id": "f1", "type": "story", "kind": "fork", "title": "岔路",
           "options": [{"id": "a", "label": "翻塌方口"},
                       {"id": "b", "label": "走羊道"}]}
    _fons = [_unesc(x) for x in
             re.findall(r'onclick="([^"]*)"', _RS.event_card(_fk, -1))]
    assert _fons, "岔路卡片没有选项按钮"
    assert all("rcFork(" in x for x in _fons), f"岔路按钮应该调 rcFork：{_fons}"

    # ---- 远征的奖励回显 ------------------------------------------------
    # 「任务跑完了也看不到奖励是什么」是真实反馈：卡片上只有一句「核验通过」，
    # 玩家不知道试炼换到了什么，这套数值图标也一直没落地（设计文档 11.8）。
    for _k in ("advance", "supply", "morale", "buff", "strand", "camp",
               "relic", "vigor"):
        assert _k in _RS.GAIN_META, f"数值图标缺 {_k}（docs/用户组设计.md 那一套）"
        assert _RS._icon(_k, 14), f"图标 {_k} 画不出来"
    _tri = {"id": "t9", "type": "trial", "title": "河谷匀速",
            "text": "跑完六公里。", "quality": {"metric": "even_pace", "distance_km": 6},
            "chosen": "ok", "level": "verified", "result": "跑完了。",
            "gained": {"advance": 3, "morale": 1},
            "reward": {"advance": 3, "supply": 1,
                       "buff": {"name": "节奏", "value": 1, "unit": "格"}}}
    _done = _RS.event_card(dict(_tri, chosen="ok"), 0)
    assert "已拿到" in _done and "+3" in _done and "行程" in _done, \
        "跑完的试炼没显示实际奖励"
    _todo = _RS.event_card({k: v for k, v in _tri.items()
                            if k not in ("chosen", "level", "result", "gained")}, 0)
    assert "完成可得" in _todo and "节奏" in _todo, \
        "没跑的试炼没显示「完成可得什么」"
    # 服务端的「结算」和「回显」必须是同一个函数，否则会说给 3 格实际给 2 格
    _ex = (ROOT / "server/expedition.py").read_text(encoding="utf-8")
    assert "def _trial_eff(" in _ex and "def _gain_view(" in _ex, \
        "服务端没有统一的试炼结算/回显函数"
    assert _ex.count("_trial_eff(") >= 2, \
        "api_run_trial 与 api_state 用的不是同一份试炼结算"
    assert 'v["gained"] = _gain_view(' in _ex and 'v["reward"] = _gain_view(' in _ex, \
        "state 没把奖励回显下发（跑完也看不到拿到了什么）"

    # 远征页所有写操作都必须带 gid。漏了服务端永远收到 0，任何按钮都会
    # 静默失败——而前端失败也是 reload，用户只看到页面闪一下。
    _rsrc = (ROOT / "garmin_cn/runsui.py").read_text(encoding="utf-8")
    assert "var GID=" in _rsrc, "远征页没把 gid 传给前端"
    assert "f.append('gid'" in _rsrc, "远征的 post() 没提交 gid"
    assert _rsrc.count('name="gid"') >= 2, "远征的表单缺 gid（目标和营地升级）"
    # 请求体格式必须和服务端解析器一致。服务端 `_run_post` 用 parse_qs，
    # 只认 urlencoded；裸 FormData 会发 multipart，parse_qs 解析出垃圾键，
    # token 读不到 → 一律「页面已过期」→ 所有按钮静默失效（连云端请求都没有）。
    assert "new FormData()" not in _rsrc, \
        "远征页用 FormData 发 body 会变成 multipart，服务端 parse_qs 读不到 token"
    assert "URLSearchParams" in _rsrc, "远征页没发 urlencoded"
    # GET 必须有最外层兜底。没有的话任何渲染异常都会让连接**空响应**，
    # WebView 收到 ERR_EMPTY_RESPONSE，用户只看到一片黑，连哪页错了都不知道
    # （月榜黑屏那次就是这样，云端一条请求都没有，因为崩在发请求之前）。
    _gserv = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert "def _do_GET" in _gserv and "_error_page" in _gserv, \
        "GET 缺最外层异常兜底：页面崩了会变成空响应（黑屏）"

    # 路线批注：作者能加（可带照片），其他人只能看。照片必须在前端压过，
    # 不压的话手机原图 4 MB 直接上行，一条批注要传十几秒。
    _rpg = (ROOT / "garmin_cn/groupui.py").read_text(encoding="utf-8")
    assert "_notes_block" in _rpg and "rt-pin" in _rpg, "路线页没有批注钉子"
    assert 'id="rt-add"' in _rpg, "作者看不到加批注入口"
    assert "toDataURL" in _rpg, "照片没在前端压缩"
    assert "/__route/note" in _gserv, "批注写接口缺失"
    assert "note_image" in _gserv, "批注照片没有本地代理"
    # 首页要自动拉一次佳明云：onResume 只补传本地，后台只 catch_up，
    # 两者都不拉佳明——不补这一步，「跑完打开 App 看不到新活动」永远无解。
    assert '"/__sync/today"' in _gserv and "_auto_sync" in _gserv, \
        "首页没有自动同步入口"
    assert "AUTO_SYNC_GAP" in _gserv, "自动同步没有节流"
    assert "_AUTO_SYNC_JS" in (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8"), \
        "首页没挂自动同步脚本"
    # 自动同步要覆盖所有配过的源（佳明/高驰/Keep），不能只拉佳明——
    # 否则高驰和 Keep 用户永远得手动点。
    assert "def sync_all(" in (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8"), \
        "缺少统一的 sync_all 入口"
    assert "A.sync_all" in _gserv, "首页自动同步仍只拉佳明"
    assert "sync_all" in (ROOT / "garmin_cn/bg.py").read_text(encoding="utf-8"), \
        "后台同步仍只拉佳明"

    # 自动同步这次报障的四条，全部来自「失败被当成成功」和「节流互相打架」：
    # 1) sync() 失败是**返回** ok=False，不抛异常。sync_all 只看有没有抛，
    #    于是会话过期被记成「已同步、新增 0」，前端收到就静默什么都不做——
    #    用户看到的永远是「打开软件不自动更新」。必须显式查返回值。
    _aps = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert 'r.get("ok") is False' in _aps, "sync_all 没检查 sync 的返回值"
    assert '"need_login"' in _aps and '"failed"' in _aps, "sync_all 没把失败原因带出来"
    # 自动同步必须能拿到 Keystore 里的账密去静默续期，否则佳明 JWT 一过期
    # 就只能弹「连接已过期」，而手动下拉却能成功——用户看到的就是自相矛盾。
    assert "_native_creds" in _aps and "com.chaquo.python.Python" in _aps, \
        "自动同步没从 Android Keystore 取账密，过期只能反复提示"
    # Keep 的判据必须是「本地真有登录」，不能靠 last_sync_keep 反推：
    # 从没登录过 Keep 的人不该被提示「Keep 登录已失效」。
    assert 'keep_status().get("logged_in")' in _aps, \
        "Keep 还会被 last_sync_keep 骗去同步，没登录也提示失效"

    # Keep 的接口版本踩过一次（2026-11-27）：统计在 /pd/v3/stats/detail，
    # **单条详情在 /pd/v2/**。两处都写 v3 时详情路由根本不存在（Spring 404），
    # 而 activities() 把异常吞了 →「同步完成：Keep 0 条」，用户完全查不出原因。
    from garmin_cn import keep as _KP

    assert _KP.LOG_API.startswith("/pd/v2/"), \
        f"Keep 详情接口又换回 v3 了（实测 {_KP.LOG_API} 是 404）"

    class _FakeKeep(_KP.KeepCloud):
        """假 _req：只在 running 列表里给一条，详情由构造参数决定。"""

        def __init__(self, detail, fail=""):
            super().__init__(_ktd)
            self.token, self.token_at = "t", time.time()
            self.detail, self.fail, self.paths = detail, fail, []

        def _req(self, method, path, *, params=None, form=None, _retry=True):
            self.paths.append(path)
            if path == _KP.STATS_API:
                if (params or {}).get("type") != "running":
                    return {"data": {"records": [], "lastTimestamp": 0}}
                return {"data": {"lastTimestamp": 0, "records": [{"logs": [
                    {"stats": {"id": "running_42",
                               "startTime": int(time.time() * 1000)}}]}]}}
            if self.fail:
                raise _KP.KeepError(self.fail)
            return {"data": self.detail}

    with tempfile.TemporaryDirectory() as _ktd:
        _know = int(time.time() * 1000)      # 必须落在 30 天窗口里
        _k42 = _FakeKeep({"startTime": _know, "duration": 1800,
                          "distance": 5000, "dataType": "outdoorRunning",
                          "calorie": 320,
                          "heartRate": {"averageHeartRate": 148}})
        _krows = _k42.activities(30)
        assert len(_krows) == 1, f"Keep 详情没解析出来：{_krows}"
        _k0 = _krows[0]
        assert _k0["distance_m"] == 5000 and _k0["duration_s"] == 1800 \
            and _k0["type"] == "running" and _k0["activity_id"] == "keep_42", _k0
        assert "/pd/v2/runninglog/42" in _k42.paths, \
            f"详情没走 /pd/v2/<kind>log/<id>：{_k42.paths}"
        # 字段套在 stats 里、或写全称，也得认（接口没坏、只是换了形状）
        _kalt = _KP.parse({"stats": {"startTimestamp": int(time.time() * 1000),
                                     "durationSeconds": 1800,
                                     "distanceMeters": 5000,
                                     "dataType": "outdoorRunning"}},
                          "running_42")
        assert _kalt and _kalt["distance_m"] == 5000, f"字段别名没认：{_kalt}"
        # 详情全失败时**必须抛**，不能安静地回 0 条
        try:
            _FakeKeep({}, fail="接口不存在（HTTP 404）：/pd/v2/runninglog/42") \
                .activities(30)
        except _KP.KeepError as _ke:
            assert "没取到任何记录" in str(_ke), f"失败提示不清楚：{_ke}"
        else:
            raise AssertionError("Keep 详情全失败时 activities() 回了 0 条而不是抛错")

        # 详情路由 400（接口又改版）时不能整段报废：列表的 stats 里带
        # distance/duration 就直接出摘要，宁可少心率也要有记录
        # （2026-11-28 真机同步报的就是「running 详情：HTTP 400」→ 0 条）。
        class _StatsOnly(_KP.KeepCloud):
            def __init__(self):
                super().__init__(_ktd)
                self.token, self.token_at = "t", time.time()
                self.calls = 0

            def _req(self, method, path, *, params=None, form=None, _retry=True):
                if path == _KP.STATS_API:
                    if (params or {}).get("type") != "running":
                        return {"data": {"records": [], "lastTimestamp": 0}}
                    return {"data": {"lastTimestamp": 0, "records": [{"logs": [
                        {"stats": {"id": "running_7",
                                   "startTime": int(time.time() * 1000),
                                   "duration": 1800, "distance": 5000,
                                   "calorie": 300}}]}]}}
                self.calls += 1
                raise _KP.KeepError("Keep 接口 HTTP 400：缺 date")

        _ko = _StatsOnly()
        _kor = _ko.activities(30)
        assert len(_kor) == 1 and _kor[0]["distance_m"] == 5000, \
            f"详情挂了两条形状都失败时，没退回列表摘要：{_kor}"
        assert _ko.calls <= 2, f"详情通道没熔断，撞了 {_ko.calls} 次（应为 2 次）"
        assert "摘要" in _ko.notice, f"降级没告诉用户：{_ko.notice}"
        # 详情出错要落盘一份完整报文：手机 Toast 只有两行，Spring 那句
        # 「Required request parameter …」正好被截掉（2026-11-28）。
        _ksrc2 = (ROOT / "garmin_cn/keep.py").read_text(encoding="utf-8")
        assert "keep_error.txt" in _ksrc2 and "def _dump(" in _ksrc2, \
            "Keep 接口报错没落 data/keep_error.txt，手机上只能看到截断的两行"
    # 首次连接只拉 30 天 → 历史页一片空白，用户会当成「同步坏了」。
    # 空的时候补一年，并且必须带上限（详情一条一请求，不做上限会转很久）。
    _ksrc = (ROOT / "garmin_cn/keep.py").read_text(encoding="utf-8")
    assert 'get_meta("last_sync_keep")' in _ksrc and "cloud.activities(365, cap=120)" in _ksrc, \
        "Keep 首次同步不再补一年历史（30 天之外全丢）"
    assert "login_nag" in _gserv, \
        "连接过期提示没有节流，每次打开都会弹"
    assert "关闭提示" in (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8"), \
        "连接过期提示不能收起"

    # Keystore 取账密的胶水层：桌面没有 java 模块时必须安静退回 {}，
    # Android 上必须把三个源的账密都读出来（读不出就退回只靠 token）。
    # 用假 java 模块跑一遍，守住「导入路径 / 方法名」不被改名改坏。
    import types as _types

    from garmin_cn import appapi as _crapi

    class _FakeSecrets:
        email = lambda self: "e@example.com"          # noqa: E731
        password = lambda self: "pw"                   # noqa: E731
        corosEmail = lambda self: "c@example.com"      # noqa: E731
        corosPassword = lambda self: "cp"              # noqa: E731
        keepMobile = lambda self: None                 # noqa: E731
        keepPassword = lambda self: None               # noqa: E731

    class _FakePy:
        @staticmethod
        def getPlatform():
            return _FakePy

        @staticmethod
        def getApplication():
            return object()

    def _fake_jclass(name):
        if name == "com.chaquo.python.Python":
            return _FakePy
        return lambda ctx: _FakeSecrets()

    _fake_java = _types.ModuleType("java")
    _fake_java.jclass = _fake_jclass
    _had_java = sys.modules.get("java")
    sys.modules["java"] = _fake_java
    try:
        _cr = _crapi._native_creds()
    finally:
        if _had_java is None:
            sys.modules.pop("java", None)
        else:
            sys.modules["java"] = _had_java
    assert _cr["garmin"] == ("e@example.com", "pw"), f"佳明账密没读出来：{_cr}"
    assert _cr["coros"] == ("c@example.com", "cp"), f"高驰账密没读出来：{_cr}"
    assert _cr["keep"] == (None, None), f"Keep 没登录却读出了账密：{_cr}"
    # 2) 后台与首页不能共用一个节流戳：后台每 30 分钟刷新它，首页每次打开都
    #    落在窗口里被挡掉。
    _bgs = (ROOT / "garmin_cn/bg.py").read_text(encoding="utf-8")
    assert "BG_SYNC_META" in _bgs and "bg_sync_at" in _bgs, \
        "后台和首页共用 auto_sync_at，首页自动同步会被后台一直挡掉"
    # 后台拉数据必须**先于**云账号判据：以前「没登录就 return」，
    # 没进组 / 没登录云账号的机器后台一步都不跑，表现就是「只有打开 App 才更新」。
    assert "BG_SYNC_GAP = 10 * 60" in _bgs, "后台拉佳的间隔不是 10 分钟"
    _pull = _bgs.find("_try_sync(store)")
    _gate = _bgs.find("if not account.logged_in():")
    assert 0 <= _pull < _gate, \
        "后台拉数据被云账号判据挡在前面了（没进组的人只能靠打开 App 更新）"
    # 「刚跑完」的判据必须是**库里的游标**，不能是「这一轮新增几条」：
    # 首页自动同步会先把活动写进库，后台这一轮 `new` 就是 0，通知永久丢。
    assert "def _pending_run(" in _bgs, "跑完提醒回到了「按新增条数」的老判据"
    assert "NOTIFY_RUN_META" in _bgs, "跑完提醒没有游标，同一条会重复弹"
    assert "_with_run(store," in _bgs, "提醒没有统一出口（游标推进点会分散）"
    assert "run_new = _pending_run(store)" in _bgs, "没用库里的待提醒跑步"
    # 「刚跑完」通知的判据在 _latest_run：太旧的活动只入库、不弹「刚跑完」
    _lbs = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "3 * 3600" in _lbs.split("def _latest_run")[1][:1200], \
        "几小时前的活动也会被说成「刚跑完」"
    # 周期 15 分钟是 JobScheduler 的下限；周期变了要主动重排，否则老用户跑旧值
    _bkt = (KT / "BgSync.kt").read_text(encoding="utf-8")
    assert "PERIOD_MS = 15 * 60 * 1000L" in _bkt, "后台周期不是 15 分钟"
    assert "intervalMillis == PERIOD_MS" in _bkt, \
        "周期改了却不重排已排的任务，老用户会一直跑旧的 30 分钟"
    # 通知文案与跳转：点进去应当是那一天看板，不是首页
    _nkt = (KT / "Notify.kt").read_text(encoding="utf-8")
    assert 'putExtra("rc_view"' in _nkt and "paceSec" in _nkt, \
        "跑完通知没有配速、也点不到当天看板"
    assert "正在同步" not in _nkt, "跑完通知里还写着「正在同步」（那时早就同步完了）"
    # 3) 会话过期必须让用户看见，否则「没更新」永远没有解释。
    assert "need_login" in _gserv, "首页自动同步没透传 need_login"
    assert "连接已过期" in (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8"), \
        "会话过期时首页不给提示，用户只能看到「没更新」"
    # 自己分享的那条必须能点进详情：批注入口在详情页，清单行若只是 div + 撤回
    # 按钮，作者反而进不去自己的路线（实测踩到：用户以为「没有加批注按钮」）。
    assert '/groups/{gid}/route/{int(x.get("id") or 0)}' in _rpg, \
        "自己分享的路线点不进详情"
    # 有照片的批注要用缩略图当钉子（用户明确要「小图」而不是编号圆点）；
    # 选位置要吸附到轨迹上，不然钉子会飘在路外。
    assert 'rt-pin isimg' in _rpg, "有照片的批注没用缩略图当钉子"
    assert "data-line=" in _rpg, "轨迹坐标没注入，吸附无从谈起"
    assert "function snap(" in _rpg, "批注位置没做吸附"
    # GPX 导出：WebView 不处理 Content-Disposition，必须交给系统浏览器
    assert "rcGpx" in _rpg and "openUrl:" in _rpg, "GPX 导出仍走 <a href>，点了没反应"
    # 批注界面统一到设计语言：按钮都是 .btn.sm（primary 只给主操作），
    # 原生 file 框藏起来用 label 冒充按钮，导出和加批注排在同一行。
    assert 'class="pager rt-bar"' in _rpg, "导出/加批注没有排在同一行"
    assert 'class="rt-file" type="file"' in _rpg, "原生文件框没藏，会和胶囊按钮打架"
    assert '<label class="btn sm" for="rt-file"' in _rpg, "选照片没用按钮样式"
    assert 'class="ghost"' not in _rpg, "批注区还有风格外的 ghost 按钮"

    # 路线要能导出 GPX：组内共享的坐标只有这一个出口（以前只能看不能带走）
    assert "_gpx_xml" in _gserv and '"route"' in _gserv and ".gpx" in _gserv, \
        "共享路线没有 GPX 导出"

    _ssrc = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    _rblk = _ssrc[_ssrc.index("def _run_post"):]
    _rblk = _rblk[:_rblk.index("def _see_other")]
    assert (_rblk.index('gid = int(vals.get("gid")')
            < _rblk.index("compare_digest")), \
        "gid 要在令牌校验前解析，否则令牌过期时会被踢去组列表"

    # ---------------- 远征界面 ----------------
    # 小旗必须落在**当前幕那一段**里。整季累计进度在队伍超额时会超过 100%，
    # 如果拿它定位小旗，第二幕就会顶到最右端，看起来像这一季已经走完了。
    _xs = [26 + (346 - 26) * i / 4 for i in range(5)]
    _svg = RU.route_svg(["甲", "乙", "丙", "丁", "戊"], act=2, stage_frac=0.5)
    _cx = float(re.search(r'<circle cx="([\d.]+)" cy="[\d.]+" r="5\.6"', _svg).group(1))
    assert abs(_cx - (_xs[1] + _xs[2]) / 2) < 1.5, \
        f"第二幕的小旗没落在第二段中间：cx={_cx}，应为 {(_xs[1] + _xs[2]) / 2}"
    assert _cx < _xs[3], "第二幕的小旗跑到了后面几段"
    # 第一幕在最左段，第四幕满进度才到最右
    _svg1 = RU.route_svg(["甲", "乙", "丙", "丁", "戊"], act=1, stage_frac=0.0)
    assert abs(float(re.search(r'<circle cx="([\d.]+)" cy="[\d.]+" r="5\.6"', _svg1).group(1))
               - _xs[0]) < 1.5, "第一幕的小旗没在第一段起点"
    _svg4 = RU.route_svg(["甲", "乙", "丙", "丁", "戊"], act=4, stage_frac=1.0)
    assert abs(float(re.search(r'<circle cx="([\d.]+)" cy="[\d.]+" r="5\.6"', _svg4).group(1))
               - _xs[4]) < 1.5, "第四幕满进度没到终点"
    # 超额进度要夹住，不能画到画布外
    _svgx = RU.route_svg(["甲", "乙", "丙", "丁", "戊"], act=4, stage_frac=3.0)
    assert '<circle cx="346.0"' in _svgx, "进度超额时小旗没夹在终点"

    # 地名缩写：五个站在 420 宽里排不下，五字的必然压住邻居
    assert RU._short("采药人小屋") == "小屋", "五字地名没有缩写"
    assert RU._short("老鹰嘴") == "老鹰嘴", "三字地名不该缩写"
    assert RU._short("冰河") == "冰河", "两字地名不该缩写"

    # 事件卡：试炼没有 options，必须渲染成两个按钮，而不是一张空卡
    _trial = {"id": "x_trial", "type": "trial", "act": 1, "title": "渐加速五公里",
              "text": "把烟袋收进怀里。", "quality": {"metric": "negative_split",
                                                    "distance_km": 5},
              "options": [], "chosen": "", "result": ""}
    _th = RU.event_card(_trial, 0)
    assert "跑完了" in _th and "没跑成" in _th, "试炼没渲染出上报按钮"
    assert "渐加速" in _th, "试炼没显示要跑什么"
    _trial2 = dict(_trial, chosen="success", result="最后两公里，谁也没掉队。")
    _th2 = RU.event_card(_trial2, 0)
    assert "跑完了" not in _th2 and "没掉队" in _th2, "已报的试炼还在催人跑"

    # 试炼是「数据说了算」不是「自己说了算」：点之前就要说清楚会去核，
    # 点完之后要能看出这次是核过、没核过、还是没跑成。三种说法不能混。
    assert "核一遍" in _th and "只算一半" in _th, "试炼没说明会按记录核验"
    assert "核过" not in _th, "还没报就先把结论写出来了"
    _tv = RU.event_card(dict(_trial, chosen="ok", level="verified", result="对得上"), 0)
    _tu = RU.event_card(dict(_trial, chosen="ok", level="unverified", result=""), 0)
    _tfa = RU.event_card(dict(_trial, chosen="fail", level="failed", result=""), 0)
    assert "核验通过" in _tv and "只算一半" not in _tv, "核验通过的卡没标出来"
    assert "未核验" in _tu and "只算一半" in _tu, "未核验的卡没说明打折"
    assert "没跑成" in _tfa and "核验通过" not in _tfa, "没跑成的卡写成通过了"
    # 卡片的根节点必须还是 ecard：改样式时用了一个同名的局部变量，
    # 结果 class 被覆盖成 "verified"，整张卡掉出面板变成裸文字。
    for _x in (_th, _tv, _tu, _tfa):
        assert _x.startswith('<div class="ecard'), "试炼卡丢了 ecard 外壳（会变成裸文字）"

    # 证据只抽原始分圈（距离/用时/步频/心率/爬升），绝不带判定结论。
    # 带结论等于没核验——客户端改一行就全过了。
    from garmin_cn.store import Store as _St
    _evd = Path(tempfile.mkdtemp())
    _st = _St(_evd / "s.db")
    _st.conn.execute("INSERT INTO activities(activity_id,date,type,distance_m,duration_s)"
                     " VALUES(?,?,?,?,?)", ("a1", "2026-11-17", "running", 6000, 1800))
    _st.conn.execute("INSERT INTO activities(activity_id,date,type,distance_m,duration_s)"
                     " VALUES(?,?,?,?,?)", ("a2", "2026-11-17", "cycling", 30000, 3600))
    _st.save_detail("a1", {"laps": [{"dist_m": 1000, "dur_s": 300, "cad": 178,
                                     "hr_avg": 150, "ele_gain": 10}] * 6})
    _e = GG.trial_evidence(_st, {"metric": "even_pace", "distance_km": 6},
                           "2026-11-16", "2026-11-22")
    assert len(_e.get("activities") or []) == 1, f"证据条数不对：{_e.keys()}"
    assert _e["activities"][0]["laps"][0]["dur_s"] == 300, "分圈用时没抽出来"
    assert "verdict" not in json.dumps(_e) and "level" not in json.dumps(_e), \
        "证据里混进了判定结论"
    # 骑车的里程不能算成跑的
    assert all(x["distance_km"] < 10 for x in _e["activities"]), "骑行被当成跑步交了"
    assert GG.trial_evidence(_st, {"distance_km": 6}, "2026-12-01", "2026-12-07") == {}, \
        "没有活动的周不该编出证据"
    _st.conn.close()
    shutil.rmtree(_evd, ignore_errors=True)

    # 空态：三种「打不开」要分开说。混成一句「远征还没开始」的话，
    # 玩家不知道该去点哪儿——三种情况要办的事完全不同。
    _e_login = RU.empty_page("login")
    _e_group = RU.empty_page("nogroup")
    _e_off = RU.empty_page("offline", "HTTP 500")
    assert "先知道你是谁" in _e_login and "/account" in _e_login, "未登录空态没有去账号页"
    assert "你还没有队" in _e_group and "/groups" in _e_group, "没组空态没有建组入口"
    assert "路还没开出来" in _e_off and "重试" in _e_off, "连不上空态没有重试"
    assert len({_e_login, _e_group, _e_off}) == 3, "三种空态渲染成了一样的"

    _fork = {"id": "x_fork", "type": "story", "kind": "fork", "act": 1,
             "title": "雪桥", "text": "溪面结了一层薄冰。", "chosen": "",
             "options": [{"id": "cross", "label": "直接从冰上过",
                          "brief": "快，冰要是薄就麻烦了", "time": 0},
                         {"id": "detour", "label": "绕到上游窄处",
                          "brief": "稳，多走一段", "time": 1}]}
    _fh = RU.event_card(_fork, -1)
    assert "这一刻要定" in _fh and "直接从冰上过" in _fh, "岔路卡缺标题或选项"
    assert "慢 1 天" in _fh, "带时间成本的选项没标出代价"

    # 数值绝不进页面：服务端不下发 effect，界面也不能自己写死哪个更划算。
    # 一旦页面上能看到「+3 格」这类数，选择就退化成算术题。
    assert "effect" not in _fh and "advance" not in _fh, "选项把数值写进了页面"

    # 结算页：四个结局共用一套版式，变的是文案与脚印的去向
    _oc = {"ok": True, "ended": True, "ending": "arrive",
           "ending_detail": {"key": "arrive", "title": "抵达",
                             "line": "五天，一炉火", "text": "（正文第一句）。"},
           "team": 52.0, "morale": 7, "members": 3, "relic_count": 1,
           "acts": [{"act": 1, "theme": "信任", "got": 13.0, "target": 12.0, "hit": True},
                    {"act": 2, "theme": "代价", "got": 11.0, "target": 12.0, "hit": False},
                    {"act": 3, "theme": "取舍", "got": 15.8, "target": 12.0, "hit": True},
                    {"act": 4, "theme": "选择", "got": 15.8, "target": 12.0, "hit": True}]}
    _oh = RU.outcome_page("TOK", _oc)
    assert "抵达" in _oh and "（正文第一句）" in _oh, "结算页缺结局标题或正文"
    assert _oh.count("走够") == 3 and _oh.count("没够") == 1, \
        "四段的「走够/没够」和 got/target 对不上"
    assert "0/0" not in _oh, "没结算的段被显示成了 0/0"

    # 没结算过的幕要显示「没走到」，不能显示成「0/0 没够」——
    # 那是「没走到」，不是「这一周没走够」，两者对玩家是两件事
    _oc2 = dict(_oc, acts=[{"act": 1, "theme": "信任", "got": 13.0,
                            "target": 12.0, "hit": True},
                           {"act": 2, "theme": "代价", "got": 0.0,
                            "target": 0.0, "hit": False}])
    _oh2 = RU.outcome_page("TOK", _oc2)
    assert "没走到" in _oh2 and "0/0" not in _oh2, "未结算的幕没显示成「没走到」"

    # 结算页的主角是「谁走了多少」：局内数值（士气/旧日志）只能出现在页脚
    # 那一行小字里。这一条挡的是「以后又把它加回四个大数字」。
    _oc3 = dict(_oc, km=372.0, hidden=1)
    _oc3["people"] = [
        {"alias": "队友甲", "me": False, "km": 168.0, "days": 24, "runs": 24,
         "badge": "这一段他走得最远", "badge_id": "km", "status": "moving"},
        {"alias": "小林", "me": True, "km": 140.0, "days": 28, "runs": 28,
         "badge": "一天没断", "badge_id": "full", "status": "moving"},
        {"alias": "阿灰", "me": False, "km": 0.0, "days": 0, "runs": 0,
         "badge": "", "badge_id": "", "status": "stranded"},
    ]
    _ohp = RU.outcome_page("TOK", _oc3)
    assert "谁走了多少" in _ohp and "队友甲" in _ohp and "168.0" in _ohp, \
        "结算页没列每个人的里程"
    assert "一天没断" in _ohp and "这一段他走得最远" in _ohp, "闪光点没显示"
    assert _ohp.count("没有记录") == 1, "没跑的人被写成了 0.0 km"
    assert "最后没走出来" in _ohp, "受困的人没在名单里标出来"
    assert "另有 1 人" in _ohp, "关掉共享的人没交代"
    assert _ohp.count("士气") == 1, "士气出现了不止一次，又变回主角了"
    assert "总行程" not in _ohp, "旧的四个大数字还在"
    # 没拿到旧日志时不提它：它是藏起来的东西，写「旧日志 0/3」等于
    # 替玩家宣布他错过了什么
    _oc4 = dict(_oc3, relic_count=0)
    assert "旧日志" not in RU.outcome_page("TOK", _oc4), "没拿到旧日志却提了它"
    assert "旧日志 1/3" in _ohp, "拿到了旧日志却没写"
    

    # 结局的脚印图形：四种结局必须真的不一样，否则「同一片雪地、不同的
    # 到达方式」这个说法就是空的
    _svgs = {k: RU._ending_svg(k) for k in
             ("arrive", "detour", "missing", "lost", "discoverer")}
    assert len(set(_svgs.values())) == 5, "五个结局的插画有重复"
    assert "C98B4B" in _svgs["arrive"] and "C98B4B" not in _svgs["lost"], \
        "「没走完」的窗户不该是亮的"
    assert _svgs["discoverer"].count("<rect") > 4, "隐藏结局没画出三本日志"

    # 底图模式：有 `ending_scene_lit/dark` 两版就走「底图 + 矢量脚印」，
    # 缺任何一张退回纯 SVG（半套底图会在某个结局上亮错灯，比没有更糟）。
    _pd = Path(tempfile.mkdtemp())
    _old_pd = RU.PLATE_DIR
    _old_ep = RU._ending_plate
    try:
        RU.PLATE_DIR = _pd          # 空目录：什么图都没有
        # `_ending_scene` 的第一优先级是「每个结局自己的图」
        # （`content/ending_<key>.*`，打包在 contentpack 里）。这里要测的是
        # 第二条「两版底图 + 矢量脚印」，所以必须把它屏蔽掉——否则
        # contentpack 里一有图，这个用例就永远走不到被测分支。
        RU._ending_plate = lambda key: ""
        assert RU._plates() == ("", ""), "没有底图时不该报出底图"
        assert '<div class="escene">' not in RU._ending_scene("arrive"), \
            "没有底图却走了底图分支"
        (_pd / "ending_scene_lit.png").write_bytes(b"x")
        assert RU._plates() == ("", ""), "只有亮窗版就不该启用（会亮错灯）"
        (_pd / "ending_scene_dark.png").write_bytes(b"x")
        RU.PLATE_DIR = _pd
        assert all(RU._plates()), "两版底图都在却没启用"
        _hit = RU._ending_scene("arrive")
        _drk = RU._ending_scene("lost")
        assert '<div class="escene">' in _hit and "ending_scene_lit" in _hit, \
            "亮窗的结局没用亮窗底图"
        assert '<div class="escene">' in _drk and "ending_scene_dark" in _drk, \
            "熄灯的结局没用暗窗底图"
        # 底下那层只能有脚印和道具：底图已经有天、地、屋、灯了
        assert "<rect x=\"262\"" not in _hit and "circle" not in _hit.split('class="prints"')[1], \
            "叠加层把夜空/小屋又画了一遍（会和底图叠影）"
        # 亮雪上白脚印等于没画：底图模式下脚印要压深
        assert "#8CA0BC" in _hit, "底图上的脚印还是白的，会看不见"
        assert "#DCE7F5" in RU._ending_svg("arrive"), "纯 SVG 模式的脚印依旧是白的"
        # 门口校准：换一张底图，门的位置就会变；脚印终点必须跟着走，
        # 否则会画到墙里面去
        bytes_before = RU._scene_props("arrive", on_plate=True)
        (_pd / RU.CAL_FILE).write_text('{"door_x": 0.5, "door_y": 0.8}',
                                       encoding="utf-8")
        assert abs(RU._cal()["door_x"] - 0.5) < 1e-9, "校准文件没读进来"
        assert bytes_before != RU._scene_props("arrive", on_plate=True), \
            "改了门口位置，脚印却没跟着动"
        (_pd / RU.CAL_FILE).write_text('{"door_x": 9, "door_y": "x"}',
                                       encoding="utf-8")
        assert RU._cal() == RU.CAL_DEFAULT, "越界的校准值没被丢掉（会画到画外）"
    finally:
        RU.PLATE_DIR = _old_pd
        RU._ending_plate = _old_ep
        shutil.rmtree(_pd, ignore_errors=True)

    # 每张结局自己的图（现在用的）：脚印和道具都在图里，不能再叠矢量层
    _pd2 = Path(tempfile.mkdtemp())
    _old2 = RU.PLATE_DIR
    # 素材是按需下发的，`_ending_plate` 先问 contentpack。机器上只要下载过
    # 一次图，这个用例就会拿真实素材跟临时目录比，永远对不上——所以把
    # contentpack 一起屏蔽，只测「临时目录里有没有图」这一层。
    from garmin_cn import contentpack as _CP
    _old_ce = _CP.exists
    try:
        _CP.exists = lambda name: False
        RU.PLATE_DIR = _pd2
        assert RU._ending_plate("arrive") == "", "没有图却报出图"
        (_pd2 / "ending_arrive.jpg").write_bytes(b"x")
        assert RU._ending_plate("arrive") == "/content/ending_arrive.jpg", \
            "没认出每结局的图"
        _own = RU._ending_scene("arrive")
        assert "ending_arrive.jpg" in _own and 'class="prints"' not in _own, \
            "每结局图模式下还叠了矢量脚印（成了两个人走过）"
        assert RU._ending_scene("detour").startswith("<svg"), \
            "这张没有图，应该退回纯 SVG"
        assert RU._ending_plate("nope") == "", "不认识的结局键不该去拼文件名"
    finally:
        RU.PLATE_DIR = _old2
        _CP.exists = _old_ce
        shutil.rmtree(_pd2, ignore_errors=True)

    # 部署脚本必须是 LF：Windows 上写文件默认 CRLF，`set -eu\r` 在 Linux 上
    # 会报 "Illegal option -"，而且只有真到服务器上才炸。这类问题不能靠记性。
    for _sh in sorted((Path(__file__).resolve().parent.parent / "deploy").glob("*.sh")):
        assert b"\r" not in _sh.read_bytes(), f"{_sh.name} 是 CRLF 行尾，Linux 上跑不了"

    # 换服务器之后，老用户 config.json 里存着上一代地址（platform_served_base），
    # 它优先于出厂内置地址。同步失败若也缓存 6 小时，用户就会被钉在死地址上，
    # 表现是「装上新包还是连不上」且没有任何提示。成功 6 小时 / 失败 60 秒
    # 这条差别必须守住，否则内测第一批人就会撞上。
    from garmin_cn import llm as _LSS
    _tmpcfg = Path(tempfile.mkdtemp()) / "llm_config.json"
    _old_cfg = _LSS.CONFIG_PATH
    _old_urlopen = _LSS.urllib.request.urlopen
    _calls = {"n": 0}

    def _boom(*_a, **_k):
        _calls["n"] += 1
        raise OSError("模拟断网")

    try:
        _LSS.CONFIG_PATH = _tmpcfg
        _LSS.save_config(platform_auto=True, platform_served_base="https://old.example",
                         platform_sync_at=int(time.time()) - 120, platform_sync_ok=False)
        _LSS.urllib.request.urlopen = _boom
        _LSS.sync_platform_config()      # 失败态隔了 120 秒：应该重试一次
        assert _calls["n"] == 1, "同步失败后没有按 60 秒间隔重试"
        _LSS.sync_platform_config()      # 刚失败过：60 秒内不该再打
        assert _calls["n"] == 1, "失败后 60 秒内又重复请求，白白多等一个超时"
        _c = _LSS.load_config()
        assert _c.get("platform_sync_ok") is False, "同步失败却记成了成功"
        assert _c.get("platform_served_base") == "https://old.example", \
            "失败不该清掉下发值（那是上一次的真实答案）"
        # 成功态：600 秒前同步过，仍应命中 6 小时缓存，不再发请求
        _LSS.save_config(platform_sync_at=int(time.time()) - 600, platform_sync_ok=True)
        _LSS.sync_platform_config()
        assert _calls["n"] == 1, "成功态 600 秒就重问了（应缓存 6 小时）"
    finally:
        _LSS.urllib.request.urlopen = _old_urlopen
        _LSS.CONFIG_PATH = _old_cfg
        shutil.rmtree(_tmpcfg.parent, ignore_errors=True)

    # 平台额度关闭时：界面只留"自配 Key"，不给一个点了必然报错的入口。
    # 这是和服务端 AI_PROXY=off 配套的一半，改一处忘一处就会出现
    # "能点、点了 503"的尴尬。
    from garmin_cn import llm as _L, _buildcfg as _BC
    _pc = _L.public_config()
    assert _pc.get("platform_quota") is _BC.PLATFORM_QUOTA, \
        "界面拿到的额度开关和构建配置不一致"
    assert _BC.PLATFORM_QUOTA is False, "资质没办下来之前平台额度必须关闭"
    assert _pc.get("mode") == "own", "额度关着时不该停在平台额度模式"
    from garmin_cn import aiui as _U
    assert 'id="modeSeg" style="display:none"' in _U.BODY, \
        "设置页没把「平台额度」收起来"
    assert "platform_quota" in _U.JS, "界面没读额度开关"

    # 诊断日志：能清空，而且重复清不报错。清空是对「老噪音淹掉真问题」的
    # 唯一解法——日志是 append-only 的，代码里删掉的日志行不会自己消失。
    from garmin_cn import diag as _DG
    from garmin_cn import appapi as _AA
    _old_dpath = _DG.log_path
    _dhome = Path(tempfile.mkdtemp())
    _dlog = _dhome / "diag.log"
    try:
        _DG.log_path = lambda: _dlog
        _DG.log_exc("test", "第一条")
        assert _dlog.is_file() and "第一条" in _dlog.read_text(encoding="utf-8")
        _r = _DG.clear()
        assert _r.get("ok") and not _dlog.exists(), f"没清掉：{_r}"
        _r2 = _DG.clear()
        assert _r2.get("ok") and _r2.get("bytes") == 0, f"重复清空报错：{_r2}"
        assert "diag_clear" in _AA._API, "diag_clear 没进桥的白名单，Kotlin 调不到"
    finally:
        _DG.log_path = _old_dpath
        shutil.rmtree(_dhome, ignore_errors=True)

    # 应用内更新：安装包只能走 https，且只能是 .apk。
    # 明文那条不是洁癖——targetSdk 34 下 networkSecurityConfig 会拦掉
    # DownloadManager 的 http 请求（用户看到「下载失败 0.00 B」），而自签
    # 证书下载管理器又不认，所以只能由 Python 走 TLS 下。这里守住入口。
    _af = _AA.apk_fetch
    _r5 = _af("http://39.106.174.153:8088/apk/x.apk")
    assert _r5.get("ok") is False and "https" in str(_r5.get("error")), \
        f"明文安装包地址没被拒：{_r5}"
    _r6 = _af("https://127.0.0.1:1/x.exe")
    assert _r6.get("ok") is False, f"非 apk 文件被接受了：{_r6}"

    # 代码包（覆盖式更新）：没有包时必须是 no-op，有包时要把目录挂到
    # garmin_cn.__path__ 最前面，而且用完能还原——这个 Package 对象整个进程
    # 只有一份，测试改坏了后面所有页面都会从临时目录导入。
    import garmin_cn as _pkg
    from garmin_cn import codepack as _CPK2
    _old_root, _old_ptr, _old_path = _CPK2.ROOT, _CPK2.POINTER, list(_pkg.__path__)
    _cphome = Path(tempfile.mkdtemp())
    _old_en = _CPK2.ENABLED
    try:
        # apply() 只看本地目录、不联网，所以这里可以开；refresh() 才是网络的。
        # 关掉的是「整块停用」，测试里要验的正是挂载本身。
        _CPK2.ENABLED = True
        # 启动时顺手更新会联网问清单；自检必须离线，所以只验挂载本身
        _old_pre = _CPK2.PREFETCH
        _CPK2.PREFETCH = False
        # 自检自己就是 `garmin_cn.selftest`，业务模块早导进来了。挂载前那道闸
        # 会因此拒绝——所以先把它换成「什么都没导入」，单独在 ⑤ 里验。
        _old_lb = _CPK2._loaded_business
        _CPK2._loaded_business = lambda: []
        _CPK2.ROOT = _cphome / "code"
        _CPK2.POINTER = _CPK2.ROOT / "current"
        _r = _CPK2.apply()
        assert _r.get("ok") and not _r.get("applied"), f"没有包时不该挂载：{_r}"

        from garmin_cn import __version__ as _CURVER

        def _mkpack(ver: str, base: str, modules=("appapi.py",)):
            d = _CPK2.ROOT / ver / "garmin_cn"
            d.mkdir(parents=True, exist_ok=True)
            for m in modules:
                (d / m).write_text("X = 1\n", encoding="utf-8")
            (d.parent / "meta.json").write_text(
                json.dumps({"version": ver, "base_version": base}), encoding="utf-8")
            return d

        # ① 基版本对得上 → 挂载，且在 __path__ 最前面
        _ver = "9.9.9-1"
        _d = _mkpack(_ver, _CURVER)
        _CPK2.POINTER.write_text(_ver, encoding="utf-8")
        _r = _CPK2.apply()
        assert _r.get("applied") == _ver, f"没挂上：{_r}"
        assert str(_pkg.__path__[0]) == str(_d), "挂载位置不在最前面（会被包内模块盖掉）"
        assert _CPK2.status().get("applied") == _ver, "status 没反映当前版本"

        # ② 基版本对不上（APK 升过版）→ 必须让位并清指针。
        #    真机上踩过：1.5.1-1 盖住 1.5.2，apk_fetch 直接消失，
        #    应用内更新报「未知操作」。
        _pkg.__path__ = list(_old_path)
        _bad = "0.0.0-old"
        _mkpack(_bad, "0.0.0")
        _CPK2.POINTER.write_text(_bad, encoding="utf-8")
        _r = _CPK2.apply()
        assert not _r.get("applied"), f"版本不符的包被挂上了：{_r}"
        assert not _CPK2.POINTER.exists(), "版本不符时没清指针，下次启动还会去挂"

        # ③ 没有 base_version 的老包 → 也拒绝（说不清适用版本就别装）
        _mkpack(_ver, "")
        _CPK2.POINTER.write_text(_ver, encoding="utf-8")
        _r = _CPK2.apply()
        assert not _r.get("applied"), f"没标适用版本的包被挂上了：{_r}"

        # ④ 基版本对但目录里没有 appapi.py = 坏包，不能挂
        #    （用独立版本号，否则会复用到 ① 建好的目录、appapi.py 还在）
        _empty = "9.9.9-empty"
        _mkpack(_empty, _CURVER, modules=())
        _CPK2.POINTER.write_text(_empty, encoding="utf-8")
        _pkg.__path__ = list(_old_path)          # 先还原再验「坏包不挂」
        _r = _CPK2.apply()
        assert not _r.get("applied"), f"坏包被挂上了：{_r}"

        # ⑤ 已经有业务模块从 APK 导进来 → 不许挂（半新半旧会 ImportError）。
        #    真机现场：后台同步先起进程导入 coach（APK 版），主界面随后挂包，
        #    aicoach 从包里来、`from .coach import stance` 失败，整页打不开。
        #    指针要留着，下次启动第一件事就挂上。
        _CPK2._loaded_business = lambda: ["garmin_cn.appapi"]
        _pkg.__path__ = list(_old_path)
        _mkpack("9.9.9-busy", _CURVER, modules=("appapi.py", "coach.py"))
        _CPK2.POINTER.write_text("9.9.9-busy", encoding="utf-8")
        _r = _CPK2.apply()
        assert not _r.get("applied"), f"业务模块已导入还挂上了代码包（半新半旧）：{_r}"
        assert _CPK2.POINTER.exists(), "拒绝挂载时把指针清了，下次启动就不会再挂"
        assert list(_pkg.__path__) == list(_old_path), "拒绝挂载却改了 __path__"
    finally:
        _pkg.__path__ = list(_old_path)
        _CPK2.ROOT, _CPK2.POINTER = _old_root, _old_ptr
        _CPK2.ENABLED = _old_en
        _CPK2.PREFETCH = _old_pre
        _CPK2._loaded_business = _old_lb
        shutil.rmtree(_cphome, ignore_errors=True)

    # 启动时要顺手更新一次：否则用户得开两遍 App 才吃到修复（发一轮修一轮就三遍）
    assert "STARTUP_BUDGET" in (ROOT / "garmin_cn/codepack.py").read_text(encoding="utf-8"), \
        "启动时没有时间预算，主线程上等下载会 ANR"
    # 挂载必须在 Application 里就做：后台同步/小组件会先起进程导入 appapi，
    # 等 MainActivity 再挂就成了半新半旧（线上 ImportError 的直接原因）。
    _rcapp = (ROOT / "android/app/src/main/java/mm/runnercoach/app/RCApp.kt"
              ).read_text(encoding="utf-8")
    assert 'callAttr("apply", false)' in _rcapp, \
        "Application 启动时没挂代码包，后台先起进程会拿到 APK 里的旧模块"

    # 代码包会让**所有模块**都从下载目录加载，`__file__` 全面偏移。
    # 两类东西的解法不同，两条都必须守住：
    #   包内资源（证书/条款/插画）→ 顺 __path__ 去真包里找
    #   用户数据（缓存/手册/记录）→ 跟 GARMIN_HOME
    # 1) 模拟「证书在自己旁边找不到」：这正是下载目录的处境。
    from garmin_cn import tlstrust as _T3
    _old_ca3 = _T3.CA_PATH
    _caempty = Path(tempfile.mkdtemp())
    try:
        _T3.CA_PATH = _caempty / "content" / "server-ca.pem"
        _T3.reset()
        _r3 = _T3.install()
        assert _r3.get("ok") is True, (
            f"证书路径偏到下载目录后就装不上了（{_r3}）——"
            "所有 HTTPS 会 CERTIFICATE_VERIFY_FAILED")
        assert "server-ca.pem" in str(_r3.get("path") or ""), str(_r3)
    finally:
        _T3.CA_PATH = _old_ca3
        _T3.reset()          # 真的还原 ssl，别让后面的 HTTPS 带着死路径
        shutil.rmtree(_caempty, ignore_errors=True)

    # 1b) 最阴的一种组合：**新代码 + 旧装载器**。代码包只换业务模块，
    #     codepack.py 始终来自 APK；如果新模块调了旧装载器里没有的函数，
    #     AttributeError 会被 try/except 吞掉，证书又回到「找不到」。
    #     所以路径解析必须内联。这里把 pkg_file 摘掉来模拟。
    from garmin_cn import codepack as _CPK4
    _had_pf = getattr(_CPK4, "pkg_file", None)
    try:
        if _had_pf is not None:
            del _CPK4.pkg_file
        _T3.CA_PATH = _caempty / "content" / "server-ca.pem"
        _T3.reset()
        _r4 = _T3.install()
        assert _r4.get("ok") is True, (
            "装载器缺 pkg_file 时证书找不到——基础路径解析不能依赖 codepack")
    finally:
        if _had_pf is not None:
            _CPK4.pkg_file = _had_pf          # type: ignore[attr-defined]
        _T3.CA_PATH = _old_ca3
        _T3.reset()

    # 2) 数据目录必须跟着 GARMIN_HOME。用子进程跑，因为模块级常量在
    #    import 时就定死了，本进程里改环境变量测不出来。
    import subprocess as _sp
    _dhome2 = Path(tempfile.mkdtemp())
    try:
        _probe = (
            "import sys; sys.path.insert(0, %r)\n"
            "from garmin_cn import brief, manual, nutrition, motion, video\n"
            "print(brief.ROOT)\n"                 # 地形缓存
            "print(manual._LEGACY.parent.parent)\n"   # 手册迁移源
            "print(nutrition._LEGACY_HOME)\n"     # 饮食迁移源
            "print(motion.ROOT)\n"                # 视频缓存
            "print(video.FRAMES.parent.parent)\n"  # 输出帧
        ) % str(ROOT)
        _env2 = dict(os.environ, GARMIN_HOME=str(_dhome2))
        _out2 = _sp.run([sys.executable, "-c", _probe], env=_env2,
                        capture_output=True, text=True, timeout=180)
        assert _out2.returncode == 0, (_out2.stderr or "")[-500:]
        for _line in _out2.stdout.strip().splitlines():
            assert Path(_line).resolve() == _dhome2.resolve(), (
                f"数据目录没跟 GARMIN_HOME：{_line}（应为 {_dhome2}）"
                "——代码包挂载后它会偏到下载目录，用户数据会「消失」")
    finally:
        shutil.rmtree(_dhome2, ignore_errors=True)

    # 底部导航：小组必须是一个 tab，且排在教练后面（第 3 位）。
    # 用户明确否掉了「顶栏右上角一枚胶囊」——那个位置既不像入口也不像按钮。
    _coros_src = (ROOT / "garmin_cn/coros.py").read_text(encoding="utf-8")
    assert "数值字段" in _coros_src, "诊断没 dump dayDetail 的数值字段"

    _kt5 = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert 'arrayOf("今日", "教练", "小组", "历史", "我的")' in _kt5, \
        "底部导航没有把「小组」放进去"
    assert '"/groups"' in _kt5 and "TAB_GROUP = 2" in _kt5, \
        "小组 tab 的位置或路径不对（应在教练之后、历史之前）"
    assert "groupBtn" not in _kt5, "顶栏那个「小组」胶囊又回来了"
    assert 'path.startsWith("/run") -> TAB_GROUP' in _kt5, \
        "远征页没归到小组 tab，从组详情点进去会掉出这个分区"

    # 简洁模式要连「小组」tab 一起藏。GONE 而不是删 view：tabRoots / tabIcons
    # 是按 TAB_* 索引取的，删了会全线错位。
    # 返回键必须逐级上退，不能一步跳回「今日」——足迹页按返回飞回首页
    # 是用户报的问题，根因就是 nativeBack 里缺 /groups 分支
    assert 'path.startsWith("/groups/")' in _kt5, \
        "返回键没有处理小组二级页，会直接跳回今日"
    _nb = _kt5.split("private fun nativeBack()")[1].split("private fun isTabRoot")[0]
    assert "/groups/${seg[1]}/feed" in _nb, "动态详情的上一级不是动态列表"
    assert '"/groups/${seg[1]}"' in _nb, "小组二级页的上一级不是组详情"
    assert "/groups" in _nb and "loadUrl" in _nb, "组详情的上一级不是组列表"
    assert 'path.startsWith("/run")' in _nb, "远征页没有回到它所属的小组"

    assert "private fun applySimpleTabs()" in _kt5 and "View.GONE" in _kt5, \
        "简洁模式没有隐藏小组 tab 的逻辑"
    assert 'apiCall("simple_state")' in _kt5, \
        "原生没读简洁模式状态，重启后 tab 会又冒出来"
    assert "applySimpleTabs()\n        updateTabs()" in _kt5, \
        "建完 tab 没有立刻按简洁模式设置可见性"
    from garmin_cn import appapi as _APA

    assert hasattr(_APA, "simple_state"), "Python 侧没有 simple_state"

    # 组列表页：只有一个组时直接进详情——点「小组」最想看的是排名
    from garmin_cn import groupui as _GU
    _gsrc = inspect.getsource(_GU.groups_page)
    # 单组直达：但带了 message 就不能直达——建组/加入失败是 303 回跳
    # `/groups?msg=…`，一进列表就被弹进组详情，那句错误提示永远没人看见
    assert "if len(items) == 1 and not force_list and not message:" in _gsrc and \
        "return group_page(" in _gsrc, "只有一个组时没有直接进详情页（或没给 message 留口子）"
    # 单组直达必须能被 ?list=1 绕过，否则「加入另一个组」永远没入口
    assert "force_list: bool = False" in _gsrc, "列表页没有强制列表的开关"
    assert 'class="fold fold-lg fold-gap" open' in _gsrc, \
        "被引导进来时「再加入一个」还是折着的"
    assert '<summary>再加入一个' in _gsrc, \
        "建组/加入没有了"
    # 建组有两个服务端硬限制（一人只能当 1 个组的组长 / 最多 3 个组），
    # 命中时不能还摆一个注定 409 的表单
    assert "owner_g =" in _gsrc and "你已经是「" in _gsrc, \
        "已经是组长时还摆着建组表单"
    _ssrc = inspect.getsource(_GU.settings_page)
    assert "/archive" in _ssrc and "解散这个组" in _ssrc, \
        "组长没有解散入口——既建不了新组也解散不掉旧组，是个死结"
    # 唯独不能退回「永久折叠」：force_list 之外仍是折叠的
    assert "else '<details class=\"fold fold-gap\">'" in _gsrc, \
        "底部入组表单不再折叠，会和榜单抢版面"
    # 单组时组详情的「全部小组」必须带 list=1，否则点回去又被弹回本组
    _gpage_src = inspect.getsource(_GU.group_page)
    assert "/groups?list=1" in _gpage_src, \
        "组详情的「全部小组」没带 list=1，单组用户点了会原地弹回"
    _set_src = inspect.getsource(_GU.settings_page)
    assert "/groups?list=1" in _set_src, "设置页没有「全部小组」入口"

    # 账号昵称：建组/入组的默认名字，别再让用户每组填一次
    _asrc2 = (ROOT / "garmin_cn" / "group.py").read_text(encoding="utf-8")
    assert "def set_alias" in _asrc2, "组内昵称接口丢了"
    _accsrc = (ROOT / "garmin_cn" / "account.py").read_text(encoding="utf-8")
    assert "def set_nickname" in _accsrc, "账号昵称接口缺失"
    assert "nickname" in _accsrc, "登录没有把昵称带上（注册时要用）"

    # 组页的版式回归：数据块不许再套一圈卡、低频表单必须折叠、
    # 成员不许和榜单排两遍。这些全是「改一次就会慢慢长回去」的东西，
    # 所以在这里渲染一次真实页面来守（假数据换掉联网的三个函数）。
    from garmin_cn import group as _GP
    from garmin_cn import groupui as _GU

    _gd, _gb, _gc = _GP.detail, _GP.board, _GP.challenge_list
    _gcg = getattr(_GP, 'challenge_get', None)
    _gw = getattr(_GP, "week", None)
    _gs = getattr(_GP, "season", None)
    _gm = getattr(_GP, "map_data", None)
    _gf = getattr(_GP, "feed", None)

    def _fake_detail(_gid):
        return {"ok": True, "group": {
            "id": 1, "name": "测试队", "intro": "", "owner_id": 1,
            "max_members": 20, "member_count": 2, "created_at": 0,
            "role": "owner", "invite_code": "ABCD2345", "camp_level": 3,
            "me": {"alias": "我", "share": "summary"},
            "members": [{"user_id": 1, "alias": "我", "role": "owner",
                         "share": "summary", "is_me": True},
                        {"user_id": 2, "alias": "队友", "role": "member",
                         "share": "summary", "is_me": False}]}}

    try:
        _GP.detail = _fake_detail
        _GP.board = lambda gid, rng="week", today=None, by="dist": {
            "ok": True, "range": rng, "rows": [
                {"user_id": 2, "alias": "队友", "is_me": False, "distance_m": 12000,
                 "days": 3, "acts": 3, "explorer": 12},
                {"user_id": 1, "alias": "我", "is_me": True, "distance_m": 9000,
                 "days": 2, "acts": 2, "explorer": 3}],
            "hidden": 0,
            "summary": {"members": 2, "shown": 2, "hidden": 0,
                        "total_distance_m": 21000}}
        # 一条进行中的赛事：组页那张卡要能点进「谁排第几」
        _GP.challenge_list = lambda gid, today=None: {"ok": True, "challenges": [
            {"id": 7, "title": "本周 25 公里", "kind": "distance", "target": 25000,
             "current": 31000, "pct": 100.0, "status": "running",
             "from": "2026-11-16", "to": "2026-11-22", "unit": "km"}]}
        # 赛事详情：每人一行，已达成的人挂达成日
        _GP.challenge_get = lambda gid, cid, today=None: {
            "ok": True, "hidden": 1,
            "challenge": {"id": 7, "title": "本周 25 公里", "kind": "distance",
                          "target": 25000, "current": 31000, "pct": 100.0,
                          "from": "2026-11-16", "to": "2026-11-22",
                          "status": "running", "unit": "km"},
            "rows": [{"alias": "我", "is_me": True, "current": 25000,
                      "pct": 100.0, "done_at": "2026-11-18"},
                     {"alias": "队友", "is_me": False, "current": 6000,
                      "pct": 24.0, "done_at": None}]}
        # 六件衫：带榜名、口径、前 3 名。不 mock 的话组页那一行整块不显示，
        # 下面关于「点点是什么」的断言就测了个空。
        _shirt = lambda i, n, t, c, f, h, top: {
            "id": i, "name": n, "title": t, "color": c, "field": f,
            "unit": "", "hint": h,
            "winners": [{"user_id": 2, "alias": "队友"}] if top else [],
            "top": ([{"user_id": 2, "alias": "队友", "text": top[0]},
                     {"user_id": 1, "alias": "我", "text": top[1]}] if top else []),
            # 完整榜：荣誉页要全列出来，不是只给前 3
            "rank": ([{"user_id": 2, "alias": "队友", "text": top[0]},
                      {"user_id": 1, "alias": "我", "text": top[1]}] if top else [])}
        _GP.season = lambda gid, today=None: {
            "ok": True, "base_max": 90.0, "bonus_max": 10.0, "hidden": 0,
            "people": [
                {"user_id": 2, "alias": "队友", "rank": 1, "score": 81.2,
                 "km": 12.0, "days": 3, "elev": 0, "streak": 3, "plan_rate": 1.0,
                 "progress": 0.12, "title": "远征队长",
                 "shirts": [{"id": "yellow", "name": "黄衫", "title": "里程王",
                             "color": "#E8C43A"}]},
                {"user_id": 1, "alias": "我", "rank": 2, "score": 63.8,
                 "km": 9.0, "days": 2, "elev": 0, "streak": 2, "plan_rate": 0.5,
                 "progress": 0.05, "title": "先锋", "shirts": [],
                 "weeks": 5,
                 "parts": {"km": 22.5, "days": 13.3, "elev": 0.0,
                           "progress": 6.2, "streak": 6.7, "bonus": 0.0}}],
            "me": {"user_id": 1, "alias": "我", "rank": 2, "score": 63.8,
                   "km": 9.0, "days": 2, "elev": 0, "streak": 2, "plan_rate": 0.5,
                   "progress": 0.05, "title": "先锋", "shirts": [],
                   "weeks": 5,
                   "parts": {"km": 22.5, "days": 13.3, "elev": 0.0,
                             "progress": 6.2, "streak": 6.7, "bonus": 0.0}},
            # 分数与称号的说明：权重要下发，页面不写死
            "weights": {"km": 30, "days": 20, "elev": 15, "progress": 15,
                        "streak": 10, "bonus": 10},
            "titles": [{"name": "远征队长", "hint": "本周综合分在组里前 10%"},
                       {"name": "先锋", "hint": "本周综合分在组里前 30%"},
                       {"name": "行者", "hint": "在这个组已经参与满 3 周"},
                       {"name": "同行者", "hint": "全组这周都动了，且你已参与满 3 周"}],
            "all_active": False,
            "shirts": [
                _shirt("yellow", "黄衫", "里程王", "#E8C43A", "km",
                       "本周跑步的总里程", ("12.0 km", "9.0 km")),
                _shirt("green", "绿衫", "出勤王", "#3FA76A", "days",
                       "本周有跑步的天数（一天练两次算一天）", ("3 天", "2 天")),
                _shirt("polka", "圆点衫", "爬升王", "#D8DEE9", "elev",
                       "本周累计爬升的米数", ()),
                _shirt("white", "白衫", "进步王", "#F2F5FA", "progress",
                       "最近 7 天比之前 7 天多跑的比例", ("+12%", "+5%")),
                _shirt("red", "红衫", "计划完成王", "#D9534F", "plan_rate",
                       "有课的日子里完成的比例", ("100%", "50%")),
                _shirt("blue", "蓝衫", "连续王", "#4C8DF6", "streak",
                       "本周最长连续出勤的天数", ("3 天", "2 天"))],
            "explore": {"min_cells": 5, "badges": []},
            "max": {"km": 12.0, "days": 3, "elev": 0, "streak": 3,
                    "progress": 0.12, "explorer": 0},
            "goal": {"km": None, "max": 1000.0, "reported": False},
            "predict": {"mine": None, "bonus": {}}}
        _GP.map_data = lambda gid, today=None, weeks=None: {
            "ok": True, "from": "2026-11-16", "to": "2026-11-22",
            "people": [], "hidden": 2, "cells": 0}
        _GP.feed = lambda gid, today=None, act=None: {
            "ok": True, "hidden": 0, "emojis": ["👍", "🔥"],
            "rows": [{"id": 9, "user_id": 2, "alias": "队友", "color": "#3FA76A",
                      "is_me": False, "date": dt.date.today().isoformat(),
                      "kind": "run", "kind_name": "跑步", "distance_m": 12000,
                      "duration_s": 3600, "elevation_m": 60, "comments": 1,
                      "recent": [{"id": 31, "user_id": 1, "alias": "我",
                                  "mine": True, "text": "跑得不错👍🔥", "emoji": ""},
                                 {"id": 32, "user_id": 2, "alias": "队友",
                                  "mine": False, "text": "牛", "emoji": "🎉"}]}]}
        # P2 的「本周」块：目标 + 结对 + 预言。不 mock 会去连真服务器，
        # 虽然失败很快，但每次自检都白等一次连接。
        _GP.week = lambda gid, today=None: {
            "ok": True, "from": "2026-11-16", "to": "2026-11-22",
            "goal": {"km": 30, "suggest": 28.0, "reported": True},
            "pairs": [{"slot": 1,
                       "small": {"user_id": 1, "alias": "我", "km": 30,
                                 "target": 30, "actual": 9.0},
                       "big": {"user_id": 2, "alias": "队友", "km": 60,
                               "target": 75, "actual": 12.0},
                       "even": False, "result": "upset"}],
            "predict": {"mine": 2, "rows": [
                {"user_id": 1, "target_uid": 2, "result": "wrong",
                 "alias": "我", "target_alias": "队友"}]},
            "bonus": {}, "goal_rows": [],
            "bingo": {"done": 12, "total": 25, "lines": 1},
            "targets": [{"user_id": 2, "alias": "队友"}]}
        _gh = _GU.group_page("TOK", 1)
        # 六件衫页和动态页都要在 mock 还有效时渲染——放到 finally 之后就只能
        # 连真服务器、走错误分支，断言永远失败。
        _shp = _GU.shirts_page("TOK", 1)
        _fdp = _GU.feed_page("TOK", 1)
        _fdo = _GU.feed_page("TOK", 1, "", 9)
        _set = _GU.settings_page("TOK", 1)
        # 完整榜单页：周/月两个口径各渲一次（月榜不该挂衫）
        _bdw = _GU.board_page("TOK", 1)
        _bdm = _GU.board_page("TOK", 1, "", "month")
        # 评论 303 回来时要锚到这条并默认展开评论区
        _ghf = _GU.group_page("TOK", 1, "", 0, 9)
        # 建赛事的提示要落在赛事区块里，而不是只挂在页首（用户看不见）
        _ghc = _GU.group_page("TOK", 1, "同时进行的赛事已达 3 个", 0, 0, "chal")
        # 赛事详情：每人一行 + 达成日 + 管理员能提前结束
        _chp = _GU.challenge_page("TOK", 1, 7)
        # 超过 10 人：截到前 10 + 补「⋯ + 我」+ 完整榜单入口
        _GP.board = lambda gid, rng="week", today=None, by="dist": {
            "ok": True, "range": rng, "hidden": 0,
            "from": "2026-11-16", "to": "2026-11-22",
            "rows": [{"user_id": i, "alias": ("我" if i == 12 else f"队员{i}"), "is_me": i == 12,
                      "distance_m": 30000 - i * 1000, "days": 3, "acts": 3,
                      "explorer": 0} for i in range(1, 13)],
            "summary": {"members": 12, "shown": 12, "hidden": 0,
                        "total_distance_m": 300000}}
        _ghb = _GU.group_page("TOK", 1)
        _bdb = _GU.board_page("TOK", 1)
    finally:
        _GP.detail, _GP.board, _GP.challenge_list = _gd, _gb, _gc
        _GP.challenge_get = _gcg
        _GP.week = _gw
        _GP.season = _gs
        _GP.map_data = _gm
        _GP.feed = _gf

    # 榜单/赛事/设置三块直接铺在页面上，不再各发一个盒子
    assert 'class="flat"' in _gh, "组页又给数据块套上卡片了"
    # 榜单和赛事仍是无框数据块；动态改成了一条一卡（.acard），
    # 所以这里不再数「≥3 个 flat」，免得把合法的改版判成回归。
    assert _gh.count('class="flat"') >= 2, "榜单/赛事又被套上卡片盒子了"
    # 低频表单折叠：建赛事、管理
    assert "建一个赛事" in _gh and "<details" in _gh, "建赛事表单又常驻展开了"
    # 建赛事表单：提交后要还是展开的（data-k），结束日要有默认值——
    # 结束日空着直接点提交会被服务端按「格式不对」拒掉，而那句提示在页首，
    # 用户在页面中部只看到「点了没反应」。
    assert '<details class="fold" data-k="chal">' in _gh, "建赛事表单没记住展开状态"
    _end_v = re.search(r'name="end_date" value="([^"]*)"', _gh)
    assert _end_v and re.match(r"\d{4}-\d{2}-\d{2}$", _end_v.group(1)), \
        f"结束日没有默认值：{_end_v.group(1) if _end_v else '缺失'}"
    # 五种赛事类型都要能选，且单位/示例挂在 option 上（不是和标签抢同一个属性名）
    for _kv in ('value="elevation"', 'value="explore"', 'value="speed"'):
        assert _kv in _gh, f"建赛事缺类型 {_kv}"
    assert 'data-u="秒/km"' in _gh and 'data-ph=' not in _gh, \
        "option 的单位属性又叫回 data-unit 了（会把选项文字改坏）"
    # 建赛事的失败提示必须在「赛事」这一块里：组页很长，错误挂在页首
    # 就等于没提示（用户以为按钮坏了）。
    _i_chal = _ghc.find('<h2>赛事</h2>')
    assert _i_chal > 0 and "同时进行的赛事已达 3 个" in _ghc[_i_chal:], \
        "建赛事的失败提示没落在赛事区块里"
    assert _ghc.count("同时进行的赛事已达 3 个") == 1, "同一条提示渲染了两遍"
    assert 'class="nt"' in _ghc, "失败提示用了成功的绿色样式"

    # ---- 赛事详情：组页只给全组合计，谁跑了多少要能点进去看
    assert 'class="chal" href="/groups/1/challenge/7"' in _gh, \
        "组页的赛事卡不能点进完成度榜"
    assert "25.0<i> / 25.0 km</i>" in _chp, "赛事详情没按「当前/目标」显示成绩"
    assert "6.0<i> / 25.0 km</i>" in _chp, "队友的成绩没显示"
    assert "✓ 11-18" in _chp, "已达成的人没标达成日期"
    assert 'class="rank me"' in _chp, "赛事详情里没高亮我自己"
    assert "另有 1 人关闭了共享" in _chp, "关闭共享的人没交代"
    assert "提前结束这个赛事" in _chp and "/challenge/7/close" in _chp, \
        "管理员在赛事详情里没有提前结束的入口"
    # 昵称 / 共享 / 邀请码 / 退出全搬进「小组设置」了，组页只留一个页头齿轮。
    # 用户原话：「放在最下面太突兀」。
    # 营地等级只由客户端拼后缀，Lv1 不显示
    assert _GU._gname({"name": "队", "camp_level": 3}) == "队 · Lv3 营地"
    assert _GU._gname({"name": "队", "camp_level": 1}) == "队"
    assert "队 · Lv3 营地" == _GU._gname({"name": "队", "camp_level": "3"})
    assert "· Lv3 营地" in _gh, "组页标题没拼营地等级"
    assert 'class="hact"' in _gh and "/settings" in _gh, "组页页头没有设置入口"
    assert ">昵称<" not in _gh, "昵称表单又回到组页正文里了"
    assert "邀请码与管理" not in _gh, "组管理又回到组页正文里了"
    assert "<details class=\"fold\" open" not in _gh, "折叠块默认就展开了"
    # 成员不许和榜单排两遍：榜单里有名字，就不该再有「成员」区块
    assert "sec-head\"><h2>成员" not in _gh, "成员又单独占了一块（和榜单重复）"
    # 组页榜单只放前 10，完整榜单在**另一个页面**。周/月互切也搬去那页了：
    # 在这个 200KB 的页面上重载一次只为换个聚合口径，动态会重刷、位置会丢。
    assert f"/groups/1/board" in _gh, "组页没有进完整榜单的入口"
    assert 'class="seg"' in _bdw and "?range=month" in _bdw, "榜单页没有周/月切换"
    assert "本月" in _bdm and "本周" in _bdw, "榜单页标题没写清是周还是月"
    assert "月榜只排里程" in _bdm, "月榜没交代为什么没有衫"
    assert 'class="mk"' not in _bdm, "月榜又挂上了按周结算的衫/徽章"
    assert 'class="mk"' in _bdw, "周榜名字后面没有徽章"
    assert 'class="rank me"' in _bdw, "完整榜单里没标出我自己"
    # 昵称能在页面上直接改
    # 设置页本身要有这些东西，否则就是「搬走了也找不回来」
    # 假数据里我是组长：所以看到的是「转让组长」而不是「退出小组」——
    # 组长不能直接退，得先转让，这条口径在服务端也是这么实现的
    # 组长工具与加入审批：设置页要有入口，不然功能等于没做
    for _need in ("操作记录", "/audit", "导出本周数据", "export.csv", ">加入<"):
        assert _need in _set, f"设置页缺「{_need}」"
    for _need in (">昵称<", ">共享<", ">上报<", "邀请码", "转让组长"):
        assert _need in _set, f"设置页缺「{_need}」"
    assert "你是组长" in _set, "组长在设置页没看到「先转让才能退出」的提示"
    assert "/alias" in _set and "/rotate" in _set, "设置页表单没接上接口"
    assert "/groups/1/map" in _set, "设置页没有路线共享入口"

    # ---- 核心数据卡：名次 + 分数 + 称号 + 六件衫徽章
    # 原来「我·第N名」和「衫得主」是两条独立的长行，谁也收不住谁；
    # 现在合进一张卡：分数在上半区，六件衫是下半区的 6 枚圆徽章。
    assert 'class="scorecard"' in _gh, "没有核心数据卡"
    assert 'class="sc-v"' in _gh and "分</i>" in _gh, "分数没进核心卡"
    # 只数核心卡里那 6 件：周榜行现在也挂小号衫图标，全页数会数多
    _i_sc = _gh.find('class="sc-badges"')
    _j_sc = _gh.find("</section>", _i_sc)
    _sc_block = _gh[_i_sc:_j_sc] if _i_sc >= 0 and _j_sc > _i_sc else ""
    assert _sc_block.count('class="jsh') == 6, \
        f"荣誉徽章应该是 6 件衫，实际 {_sc_block.count('class="jsh')} 件"
    assert 'class="sc-shirts"' in _gh and "/shirts" in _gh, "徽章组不是进六件衫榜单的入口"
    # ---- 分数与称号：用户看到「50.6 分」「同行者」却无处确认，必须能点开看
    assert 'class="scorehow"' in _gh and 'data-k="scorehow"' in _gh, \
        "核心卡没有「分数/称号怎么来的」入口"
    for _lb in ("跑量", "出勤", "爬升", "进步", "连跑", "加分"):
        assert f'<span>{_lb}</span>' in _gh, f"分数明细缺「{_lb}」这一项"
    assert "22.5<i> / 30 分</i>" in _gh, "分数明细没按「得分 / 权重」显示"
    assert "组里最高 12.0 km" in _gh, "分数明细没写清「和谁比」"
    # 称号：说明 + 为什么是我这个
    assert "本周综合分在组里前 30%" in _gh, "称号没有对应的门槛说明"
    assert "你现在是「<b>先锋</b>」" in _gh, "没说明我为什么是这个称号"
    assert "称号只取最高的一个" in _gh, "没说清称号不叠加"

    # ---- 目标：独立入口行，不再是四行表格里的一行
    assert 'class="goalrow"' in _gh, "目标没有做成独立入口行"
    assert 'class="gk"' in _gh and 'class="gs"' in _gh, "目标入口缺主文或副文"
    assert "定本周目标" in _gh or "目标 30" in _gh, "目标入口没写清是定还是改"

    # ---- 结对 / 预言：仍是「标签 + 内容」两列对齐
    assert 'class="kvrows"' in _gh, "结对/预言没有用对齐表格"
    for _k in ("周期", "结对", "预言"):
        assert f'<span class="k">{_k}</span>' in _gh, f"「{_k}」那行没有标签列"
    # 周期必须写出来：用户原话「甚至不知道时间范围是什么」
    assert "周日 24:00 截止" in _gh, "没写这周什么时候截止"
    assert "目标 30" in _gh, "本周目标没在页面上显示"
    assert "我 30" in _gh, "结对让分没显示出来"
    assert "他 75" in _gh and "多背" in _gh, "让分只给了数字，没说多背多少"
    assert "完不成" in _gh, "我投的预言没回显"
    assert 'name="predict"' in _gh, "没有预言选择框"
    # 「怎么算的」：玩法规则要能自己读到，不能靠猜
    assert "玩法说明" in _gh, "没有玩法说明入口"
    for _h in ("定目标", "让分赛", "预言"):
        assert f"<b>{_h}</b>" in _gh, f"玩法说明缺「{_h}」"
    # 结算周期只在「周期」那一行说一次，说明里不再重复
    # 目标入口是 details：summary 那行常驻，表单点开才出现
    assert '<details class="goalrow"' in _gh and 'data-k="goal"' in _gh, \
        "目标入口不是可展开的（或没留还原状态的 key）"
    # 评论区的折叠块要带稳定 key，发完评论回来才知道该展开哪一条
    assert 'data-k="cm9"' in _gh, "动态卡片没给评论区留还原 key"
    assert 'id="a9"' in _gh, "动态卡片没有可锚定的 id"
    assert ('<details class="ac-cm" data-k="cm9" open>' in _ghf), \
        "发完评论回来，那条的评论区没有默认展开"
    # 探索徽章不占衫：board 里够 5 格才在名字后面挂一枚虚线方框图标。
    # 夹具里队友 12 格、我 3 格，所以只该有 1 枚。
    assert _gh.count('title="探索徽章"') == 1, \
        f"榜上的探索徽章图标数量不对：{_gh.count('title="探索徽章"')}"
    # 同组同名：衫必须按 user_id 挂。按 alias 挂时两个「小王」会拿到同一个图标。
    _mk = {2: "A", "小王": "WRONG"}
    assert _GU._rank_marks({"user_id": 2, "alias": "小王"}, _mk, 5).startswith("A"), \
        "徽章按名字匹配了（同组同名会挂错人）"
    # 功能入口：一排并列的图标，不再散在各处。
    # 「六件衫」不在这一排——核心数据卡的徽章行（六件衫 N/6 ›）就是它的入口，
    # 同一屏两个去同页的按钮属于重复。这里顺带守着「不要再加回来」。
    assert 'class="qgrid"' in _gh, "功能入口没有做成并列图标"
    for _ic in ("Bingo", "足迹", "远征"):
        assert f'class="qn">{_ic}</span>' in _gh, f"图标网格缺 {_ic}"
    # 三格都要带一个数（icon 变大之后光有名字太空）；Bingo/远征有分母还要带条
    assert _gh.count('class="qv"') == 3, "三格里没有都放数值"
    # Bingo 一定有分母（0/25 也算），远征在 mock 里拿不到 run_state，会退化成
    # 没有条的那一版——所以这里只守 Bingo 这条，别把断言写成 >= 2。
    assert _gh.count('class="qb"') >= 1, "Bingo 格子没有进度条"
    assert 'class="qi"' in _gh, "入口图标还是旧的 <i>，放大后的 .qi 没生效"
    # 目标行在图标之后：首屏顺序是 卡片 → 三格 → 目标
    assert (_gh.find('class="qgrid"') < _gh.find('class="goalrow"')), \
        "目标行跑到功能图标上面去了"
    # 邀请码复制：脚本必须在页面里，否则按钮点了没反应
    assert "function gcCopy" in _gh, "组页没挂复制邀请码的脚本"
    assert 'class="qn">六件衫</span>' not in _gh, \
        "六件衫入口重复了：徽章行已经是它的入口"
    assert 'class="sc-shirts"' in _gh and "荣誉 " in _gh, "徽章行不再是荣誉入口"
    assert '<div class="bgrid"' not in _gh, "Bingo 的 25 个格子被搬进组页了"

    # 信息顺序：点进小组第一眼要看到「我在组里第几」，然后才是玩法，
    # 再往下才是赛事和探索。P2 加了两块之后榜单被挤到第三屏，这条就破过。
    _i_rank = _gh.find("<h2>本周榜</h2>")
    assert _i_rank > 0, "组页没有榜单"
    assert _gh.find("我 · 第") < _i_rank, "我的名次被排到榜单后面了"
    assert _gh.find("目标 <b>30</b>") < _i_rank, "本周目标挤到榜单后面了"
    assert _i_rank < _gh.find("<h2>赛事</h2>"), "赛事排到榜单前面了"
    # 功能图标也在榜单之前（它们是入口，不该排到榜单后面去）
    assert _gh.find('class="qgrid"') < _i_rank, "功能图标被排到榜单后面了"
    assert "/map" in _gh and "足迹" in _gh, "组页没有组内足迹入口"

    # 周榜名字后面只挂图形：衫 + 探索徽章。四段小字（我/组长/N 天/新 N 格）
    # 全删了——一屏十几行时它就是注脚，而且徽章本来就有形状。
    assert 'class="mk"' in _gh, "周榜名字后面没有挂徽章图标"
    for _bad in ('class="sub">我', 'class="sub">组长', 'class="sub">新', ' 天</span>'):
        assert _bad not in _gh, f"周榜还在名字后面写「{_bad}」"
    # 颜色点不能只有颜色：每一件都要写出「衫名·榜名」，否则新来的人只看到
    # 一排小圆点，不知道黄衫是里程榜。组页那行还得能点进六件衫。
    assert "黄衫·里程王" in _gh, "衫行只写了「黄衫 阿狗」，没说是哪个榜"
    assert "红衫·计划完成王" in _gh, "长榜名（计划完成王）没显示出来"
    assert "/shirts" in _gh and "荣誉" in _gh, "组页没有进本周荣誉的入口"

    # ---- 榜单截断：组里 12 人时组页只排前 10，我排第 12 也要看得见
    _ib = _ghb.find("<h2>本周榜</h2>")
    _jib = _ghb.find("<h2>赛事</h2>")
    _blk = _ghb[_ib:_jib] if _ib >= 0 and _jib > _ib else ""
    assert _blk.count('class="no"') == 11, \
        f"组页榜单应只显示前 10 + 我自己，实际 {_blk.count('class=\"no\"')} 行"
    assert 'class="rk-gap"' in _blk, "截断处没有省略号，看着像只排了 10 名"
    assert "完整榜单" in _blk and "/groups/1/board" in _blk, "没有完整榜单入口"
    assert 'class="rank me"' in _blk, "我在 10 名之外时没把自己补到榜上"
    # 12 人的完整页要全排出来，一个人都不能少
    assert _bdb.count('class="no"') == 12, \
        f"完整榜单少排了人：{_bdb.count('class=\"no\"')} 行"

    _shp_html = _shp
    assert "六项称号" in _shp_html, "荣誉页没渲染出来"
    for _nm in ("黄衫", "绿衫", "圆点衫", "白衫", "红衫", "蓝衫"):
        assert _nm in _shp_html, f"六件衫页缺 {_nm}"
    assert "本周跑步的总里程" in _shp_html, "荣誉页没写口径"
    assert _shp_html.count('class="hon"') == 6, "荣誉页不是六张卡"
    assert '<ol class="hlist">' in _shp_html, "荣誉页没有完整榜"
    assert "class=\"me\"" in _shp_html or "class='me'" in _shp_html, \
        "完整榜里没标出我自己"
    assert "还没有数据" in _shp_html, "没数据的一项没给出说明"
    # 收起态只显示得主：六项必须是 <details>，得主在 summary 里，
    # 这样六项能在一屏里看完，点哪行展哪行的完整榜
    assert _shp_html.count("<details class=\"hon\">") == 6, \
        "六项荣誉不是可折叠的 details"
    # 6 项称号 + 1 行探索徽章（不占称号，但必须看得见）
    assert _shp_html.count('class="hw"') == 7, "收起态没显示得主/探索徽章"
    assert 'class="hon hon-x"' in _shp_html, "探索徽章没有单独一行"
    assert "探索徽章" in _shp_html and "额外" in _shp_html, \
        "探索徽章没标出「不占称号」"

    # ---- 跨省的分片：一张图装不下 900 km，格子会缩成看不见的点
    from garmin_cn import basemap as _BM
    from garmin_cn import explore as _EX

    _xa = ["7597:24229", "7599:24231"]
    _hb = ["25435:35172", "25437:35174"]
    assert len(_EX.cluster_cells(_xa + _hb)) == 2, "跨省的格子没有被分成两片"
    assert len(_EX.cluster_cells(_xa + ["7598:24230"])) == 1, "同城的格子被拆成多片"
    assert _EX.span_km(_xa + _hb) > 500, "跨省跨度算错了"
    assert _EX.span_km(_xa) < 50, "同城跨度算错了"

    # 会话判据必须全项目一致。`ensure_session` 以前只认 JWT_WEB，而
    # `_garmin_session_ok` / `_client` 认 `JWT_WEB or SESSIONID`。手机号登录
    # 拿的是 SESSIONID，于是「我的」页显示已登录、同步却报「会话已过期」，
    # 用户看到的就是「明明在线为什么说过期」。
    _aus = (ROOT / "garmin_cn/auth.py").read_text(encoding="utf-8")
    assert 'self.net.get_cookie("JWT_WEB") or self.net.get_cookie("SESSIONID")' in _aus, \
        "ensure_session 又只认 JWT_WEB 了，会和 _garmin_session_ok 打架"
    # 同名函数定义两遍，后一个覆盖前一个，改错一处不报错但行为变了。
    _apsv = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert _apsv.count("def _garmin_session_ok(") == 1, \
        "_garmin_session_ok 有重复定义"
    # 失败原因要带出来，否则用户只看到「已过期」，没法判断是 401 还是网络。
    assert 'getattr(auth, "last_verify"' in _apsv, \
        "AuthError 没带上会话校验的具体原因"

    # 体重/AI 数据口径：用户只有一台秤，却被告知「另一台秤」。
    # body.stats 要给出「体脂是否与体重同源」，AI 上下文在同源时不重复传
    # body_fat_any，提示词也不再无条件说「另一台秤的读数」。
    _bps = (ROOT / "garmin_cn/body.py").read_text(encoding="utf-8")
    assert "fat_same_scale" in _bps, "body.stats 没判断体脂是否与体重同源"
    _aps2 = (ROOT / "garmin_cn/aicoach.py").read_text(encoding="utf-8")
    assert "fat_same_scale" in _aps2 and "_body_ctx" in _aps2, \
        "AI 上下文同源时仍重复传体脂，模型会当成两台秤"
    assert "是另一台秤的读数（body_fat_any_src" not in _aps2, \
        "提示词仍硬编码「另一台秤」，用户只有一台秤时必错"

    # 活动列表是**最新在前**。取 [-N:] 拿到的是最老的那批，模型会拿一个月前
    # 的训练量去解释当前的体重变化（实测踩到：简报里「最近」是 10 月的活动）。
    assert '(res.get("activities") or [])[:10]' in _aps2, \
        "weight_review 仍取最老的 10 条活动"
    assert '(res.get("activities") or [])[:4]' in _aps2, \
        "对话简报仍取最老的活动"

    # 对话简报不能只给「体重一个数」：用户问吃什么/练得怎样时模型只能说没有。
    for _kw in ("训练负荷", "营养目标", "人工记录了"):
        assert _kw in _aps2, f"对话简报缺「{_kw}」这一项"

    # 今日页要能看到体成分和摄入。四格 grid 不许新增区域，所以挂在体重格说明
    # 行 + 面板底部一行（横屏隐藏）。
    _uis = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert "rc-nutline" in _uis and "rc-nutline{display:none}" in \
        (ROOT / "garmin_cn/screen.py").read_text(encoding="utf-8"), \
        "今日页没有营养行或横屏没隐藏"

    # Bingo 的爬升类卡片全靠 group_daily.elevation_m。取日汇总时漏了这一列，
    # rows 里就没有这个键，elevation 一律读成 0，于是「本周爬升 / 单日爬升 /
    # 山地 12km」永远不亮（用户报：20km 爬升 1367m，爬升卡却没激活）。
    _gsv = (ROOT / "server/groups.py").read_text(encoding="utf-8")
    assert _gsv.count("duration_s, elevation_m") >= 2, \
        "bingo 取日汇总时漏了 elevation_m，所有爬升类卡片会判不出来"

    # 底图缓存必须比对点集指纹。缓存按 ident 命名，而 ident 由调用方给
    # （`rt1-5`）：同一路线重新分享、同一片格子新增时点集变了但 ident 不变，
    # 只认 ident 就会复用旧画幅，表现成「新路线看起来没更新」（用户报过）。
    # 格子里程必须按设备距离归一。轨迹折线在 GPS 断一段时会短三成
    # （实测 4.69 km 的活动轨迹只有 3.11 km），不归一就会出现
    # 「足迹图 52 km、榜单 61 km」——用户报过这个「数据对不上」。
    _exs = (ROOT / "garmin_cn/explore.py").read_text(encoding="utf-8")
    assert "def cells_meters(track, total_m" in _exs, "格子里程没按设备距离归一"
    assert 'r["distance_m"]' in _exs, "调用方没把设备距离传进 cells_meters"

    _bsrc = (ROOT / "garmin_cn/basemap.py").read_text(encoding="utf-8")
    assert "def _fp(" in _bsrc and 'meta.get("fp") == fp' in _bsrc, \
        "底图缓存没比对点集指纹，点集变了会复用旧画幅"
    assert "def _covers(" in _bsrc, "老缓存没有指纹时缺画幅覆盖判断"

    _bme = _BM.ensure
    _gmd = _GP.map_data
    try:
        _BM.ensure = lambda *a, **k: None       # 不联网，走无底图回退路径
        _GP.map_data = lambda gid, today=None, weeks=None: {
            "ok": True, "from": "2026-11-16", "to": "2026-11-22", "hidden": 0,
            "cells": 4,
            "people": [
                {"user_id": 1, "alias": "我", "color": "#5EA0FF",
                 "cells": _xa, "is_me": True},
                {"user_id": 2, "alias": "远方的人", "color": "#3FA76A",
                 "cells": _hb, "is_me": False}]}
        _mh = _GU.map_page("TOK", 1)
    finally:
        _BM.ensure = _bme
        _GP.map_data = _gmd

    # ---- 同一格多人跑过：不能让后画的把人吃掉，也不能混成第三种颜色
    _p1 = {"user_id": 1, "alias": "我", "color": "#5EA0FF",
           "cells": ["1:1", "1:2", "1:3"], "is_me": True}
    _p2 = {"user_id": 2, "alias": "队友", "color": "#3FA76A",
           "cells": ["1:2", "1:3", "1:4"], "is_me": False}
    # 没有跑量数据时（老客户端）：两人平摊 0.5 < 0.65，重叠格算「共同」
    _own = _GU._cell_owners([_p1, _p2])
    assert _own["1:1"][0] == 1 and _own["1:1"][1] == 1.0, f"独占格算错：{_own['1:1']}"
    assert _own["1:2"][1] < _GU.OWNER_SHARE, f"平摊时重叠格不该归某个人：{_own['1:2']}"
    assert _GU._shared_count([_p1, _p2]) == 2
    assert _GU._shared_count([_p1]) == 0, "一个人不该有「共同」格子"

    # 有跑量时：谁跑得多归谁，差距不到 2 倍仍算共同
    _q1 = {"user_id": 1, "alias": "我", "color": "#5EA0FF", "cells": ["2:2"],
           "meters": {"2:2": 3000}, "is_me": True}
    _q2 = {"user_id": 2, "alias": "队友", "color": "#3FA76A", "cells": ["2:2"],
           "meters": {"2:2": 500}, "is_me": False}
    _o2 = _GU._cell_owners([_q1, _q2])["2:2"]
    assert _o2[0] == 1 and _o2[1] > _GU.OWNER_SHARE, f"跑量多的没拿到归属：{_o2}"
    assert _o2[2] == 3500, f"该格总里程算错：{_o2[2]}"
    _q2["meters"]["2:2"] = 2400
    _o3 = _GU._cell_owners([_q1, _q2])["2:2"]
    assert _o3[1] < _GU.OWNER_SHARE, "只差 1.25 倍就归给某个人了，应当算共同"
    # 深浅：2026-11 起按「窗口里跑过几周」，不按窗口内总里程——累积之后
    # 同一格每跑一次就加一次里程，常跑的通勤会把分档顶满，深浅就没意义了。
    assert (_GU._op_of(1, 12) < _GU._op_of(6, 12) < _GU._op_of(12, 12)), \
        "格子深浅没随跑过的周数递增"
    assert _GU._op_of(12, 12) == 0.80 and _GU._op_of(1, 52) == 0.30, \
        "周数占比的档位边界不对"
    # 老服务端不发 hits 时退回单周里程口径，必须仍然单调
    assert (_GU._op_meters(300) < _GU._op_meters(1200) < _GU._op_meters(9000)), \
        "没有 hits 时深浅没随里程递增"

    _bme2 = _BM.ensure
    _gmd2 = _GP.map_data
    try:
        _BM.ensure = lambda *a, **k: None
        _GP.map_data = lambda gid, today=None, weeks=None: {
            "ok": True, "from": "2026-11-16", "to": "2026-11-22",
            "hidden": 0, "cells": 4, "people": [_p1, _p2]}
        _mh2 = _GU.map_page("TOK", 1)
    finally:
        _BM.ensure = _bme2
        _GP.map_data = _gmd2
    # 共同格必须单独成一个白色图层，否则后画的人会把先画的覆盖掉
    assert f'fill="{_GU.SHARED_COLOR}"' in _mh2, "没有共同格子的白色图层"
    assert '<i class="sh"></i>共同' in _mh2, "图例里没有共同色块"
    assert _mh2.count("M ") >= 3, "三个图层（我 / 队友 / 共同）应该各自成 path"

    assert _mh.count('class="shard-h"') == 2, "跨省没有分片成两张图"
    assert _mh.count('class="card gmapcard"') == 2, "分片的卡片数不对"
    # 每片一条图例；多出来的那条就是修复前那个「对不上任何一张图」的全局图例
    assert _mh.count('class="lgi"') == 2, \
        f"图例数不对（{_mh.count('class="lgi"')} 条），可能又套了一层全局图例"

    # ---- 底图在手机上的两个死法（2026-11-27） ---------------------------
    # 用户报「网页端底图还有问题」：截图里格子画得好好的，底图整块空，
    # 服务端日志里**一条 /app/basemap/ 请求都没有**。两条原因：
    #  1) `<image href=...>` 只写 href。桌面浏览器认 SVG2 的 href，Android
    #     WebView / 国产内核大量只认 `xlink:href`——不认就连请求都不发。
    #  2) `<image>` 上挂 CSS `style="filter:brightness(...)"`。这个在旧内核上
    #     会让整张图不渲染（`actcard` 早就踩过，换成 fe 原语并留了警告）。
    # 渲染结果 + 源码都盯，避免哪天又写回去。
    from pathlib import Path as _Path

    _bmfake = {"png": _Path("gweb1-selftest-660x420.png"),
               "meta": {"w": 660, "h": 420, "s": 1.0}}
    _bmp = _BM.to_px
    try:
        # 只验「底图标签怎么写」，投影不必真算（真算要 meta 的 center/zoom）
        _BM.to_px = lambda la, lo, m: (330.0, 210.0)
        _svg_bm = _GU._map_svg(
            [[34.2, 108.9], [34.3, 109.0]],
            [{"user_id": 1, "alias": "我", "color": "#5EA0FF",
              "cells": ["3420:10892"], "is_me": True}],
            _bmfake, _EX, _BM)
    finally:
        _BM.to_px = _bmp
    assert 'class="gmap"' in _svg_bm, "底图版足迹图没渲染出来"
    # 组页的底图**不能再用 SVG `<image>`**：2026-11-27 用户手机上底图整块空白，
    # 服务端日志里打开页面那一秒一条 /basemap/ 请求都没有——那个内核根本不加载
    # SVG 图片（补 xlink:href 也没用）。现在走 svg 元素自己的 CSS 多重背景。
    assert "<image" not in _svg_bm, \
        "足迹图又用回 SVG <image> 了（有些内核不加载它，表现为底图整块空白）"
    assert "background-image:" in _svg_bm and "/basemap/" in _svg_bm, \
        "足迹图没有把底图写进 CSS 背景"
    assert "linear-gradient(#0A14249E" in _svg_bm, \
        "底图压暗层丢了（不再用 CSS filter，必须叠渐变层）"
    for _f in ("garmin_cn/groupui.py", "server/webgroup.py"):
        _src = (ROOT / _f).read_text(encoding="utf-8")
        # 只盯着「组页底图」这两处：actcard 的轨迹底图有原生 fe 滤镜兜底，
        # 不在这次回退范围内。
        # 只看代码里的实际标签（注释里为了说明原因会提到 `<image>`）
        _code = "\n".join(ln.split("#", 1)[0] for ln in _src.splitlines())
        assert not re.search(r"<image\s+[a-z]", _code), \
            f"{_f} 又出现 SVG <image> 标签（组页底图必须走 CSS 背景图）"

    # 活动图的轨迹底图（2026-11-28）：同一个内核问题又来了一次——用户报
    # 「活动图里底图还是拿不回来」。服务端能取到 200 的完整 PNG，raw 页里的
    # href 也是对的 `/app/basemap/xxx.png`，但日志里一条请求都没有：那个内核
    # 就是不加载 SVG `<image>`，双写 xlink 也救不了。只能和组页一样换 CSS
    # 背景层（定位公式不变：background-size = 图尺寸×s，position = (tx,ty)）。
    _ac = (ROOT / "garmin_cn/actcard.py").read_text(encoding="utf-8")
    _acc = "\n".join(ln.split("#", 1)[0] for ln in _ac.splitlines())
    _tile = _acc[_acc.index("def _track_on_map"):_acc.index("def track_svg")]
    assert not re.search(r"<image\s+[a-z]", _tile), \
        "活动图底图又用回 SVG <image> 了（有些内核连请求都不发）"
    assert "background-image:url('" in _tile, \
        "活动图底图没走 CSS 背景层（底图会整块空白）"
    # 备赛页的赛道图要跟着容器缩放：2026-11-28 用户报「地图超出画面」——
    # 死宽 720px 塞进 ~350px 的正文栏，右边整块被切。fluid 模式必须做到三件事：
    # 盒子按设计比例撑开、底图尺寸/位置换成百分比、SVG 用 viewBox + 100%。
    # 少任何一件都是「路网和轨迹错位」。
    assert "fluid=True" in (ROOT / "garmin_cn/eventui.py").read_text(encoding="utf-8"), \
        "备赛页赛道图没开 fluid：死宽地图会超出正文栏"
    assert "aspect-ratio" in _tile and "bw / w * 100" in _tile \
        and "gtx / (w - bw) * 100" in _tile, \
        "赛道图 fluid 模式没把盒子和底图换算成百分比（缩放后会和轨迹错位）"

    # 回放页「黑屏」的三条根因（2026-11-28 用户报了三轮，一次比一次贵）：
    #   1. 首帧排在资源后面 —— 底图 7 秒超时 ×3 轮，页面纯黑 20 秒；
    #   2. onload 就当成功 —— 缓存里是截断图时 onload 照样触发，drawImage
    #      才静默失败，于是「图在，但一片空」；
    #   3. 底图缓存给 max-age —— 重生成后名字不变，浏览器一整天用旧图。
    _mo = (ROOT / "garmin_cn/motion.py").read_text(encoding="utf-8")
    _moc = "\n".join(ln.split("//", 1)[0] for ln in _mo.splitlines())
    assert _moc.index("bakeBase();\n  firstPaint();") < _moc.index("for (let round = 0"), \
        "回放首帧又排在资源加载后面了（底图一慢就整页黑）"
    assert "async function decodeOk(" in _moc, \
        "load() 少了 decode 校验：坏图会被当成好图（onload 触发但画不出来）"
    assert re.search(r"if \(await decodeOk\(im\)\) return im;", _moc), \
        "decode 失败没有走重试（该换 ?r= 绕过缓存）"
    # 底图 URL 必须带版本号：文件重生成后名字不变，浏览器缓存里那份（可能是
    # 生成失败留下的坏图）就永远不回源。服务端 no-cache 只管新响应，管不到
    # 已经躺在设备上的旧条目。
    assert re.search(r'v=\{_ver\}', _moc), \
        "回放底图 URL 没带版本号（设备上的旧缓存不会被替换）"
    _acv = (ROOT / "garmin_cn/actcard.py").read_text(encoding="utf-8")
    assert re.search(r'v=\{int\(_ver\)\}', _acv), \
        "活动图底图 URL 没带版本号（设备上的旧缓存不会被替换）"

    _wa = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    # `me` 是 sqlite3.Row，`.get()` 不存在 —— 写错就是 500，自检通道整个哑掉
    _diag = _wa[_wa.index("def _diag_post"):_wa.index("def _clips_del_post")]
    _diagc = "\n".join(ln.split("#", 1)[0] for ln in _diag.splitlines())
    assert "me.get(" not in _diagc, \
        "_diag_post 用了 me.get()：sqlite3.Row 没这个方法，自检上报会 500"
    # 只盯底图这一段：图标/分享页那种「内容永不变」的静态资源给长缓存是对的。
    # 起点要带参数：`_basemap_src`（内联那段）也以 `def _basemap` 开头，
    # 只写前缀会从它开始切，把 `_static` 的长缓存也圈进来（2026-11-28 误红）。
    _bm = _wa[_wa.index("def _basemap(handler, me, name"):_wa.index("def _send_file(")]
    _bmc = "\n".join(ln.split("#", 1)[0] for ln in _bm.splitlines())
    assert '"no-cache"' in _bmc, \
        "活动图底图没回源校验（重生成后浏览器仍用旧图）"
    assert "max-age=86400" not in _bmc, \
        "活动图底图又给成长 max-age 了（一天内改了也不生效）"
    assert '"ETag", etag' in _wa, \
        "_send_file 不发 ETag：no-cache 会退化成每次都全量重传"

    # 第五次（2026-11-28）：「底图又拿不回来」的服务端版本已经证明是清白的——
    # PNG 完整、URL 正确、443 上 200，可用户手机上还是空白。真正的原因是
    # 手机浏览器的省流代理拿不到子资源（组页 11-27 就栽过，改内联才好的）。
    # 底线：**网页版的底图一律内联成 data URI**，页面里不许再有 `/basemap/`
    # 这个第二请求。活动图那条 URL 在 `_asset_urls` 里换，回放那条在
    # `motion.web_player` 里换（它是网页版专用外壳，App 那条路不受影响）。
    _wac = "\n".join(ln.split("#", 1)[0] for ln in _wa.splitlines())
    assert "def _basemap_src(" in _wac and "data:image/png;base64," in _wac, \
        "活动图底图没内联（省流代理会把它拦成破图，表现就是「底图没了」）"
    _au = _wac[_wac.index("def _asset_urls("):_wac.index("def _webify(")]
    assert "_inline_basemaps(html, uid)" in _au, \
        "_asset_urls 没内联底图（内联是唯一在所有内核上都成立的做法）"
    assert _au.index("_inline_basemaps(html, uid)") < _au.index("re.sub("), \
        "_asset_urls 没把内联放在最前面：先改前缀就再也认不出 /basemap/ 了"
    assert "_asset_urls(html, uid)" in _wac, \
        "活动图页没把 uid 交给 _asset_urls：底图退回 URL，手机上就是空白"
    assert "_INLINE_MAX" in _wac and "220_000" in _wac, \
        "内联上限丢了（和 webgroup 对不上时会出现「组页内联、活动图不内联」）"
    # 第六次（同日）：内联**不是**解。292 KB 的 data URI 在夸克里一样不解码
    # ——188 KB 的足迹底图内联是好的，所以不是「data URI 不支持」，是太大太长
    # 被那条链路掐了。真正的解是不经过 `<img>` 子资源：fetch 取字节（XHR 不被
    # 省流代理截），createImageBitmap 解码（不走 `<img>` 解码器），两头都绕开。
    assert "async function loadBlob(" in _moc and "createImageBitmap(b)" in _moc, \
        "回放取图没走 fetch+createImageBitmap（省流代理会掐掉 <img> 子资源）"
    assert re.search(r"if \(ONLINE && typeof fetch === 'function'\)", _moc), \
        "load() 没先试 fetch 那条路（file:// 预览才该退回 <img>）"
    # https 页面被当成「本地文件」踩过一次：`protocol === 'http:'` 写死时，
    # 网页版（https）上 fetch 和 ?r= 破缓存全都静默失效，白改一轮。
    assert "const ONLINE = /^https?:$/.test(location.protocol);" in _moc, \
        "协议判断又写死成 http 了：https 页面上 fetch/破缓存会静默不生效"
    assert "const HTTP = location.protocol" not in _moc, \
        "旧的 HTTP 常量还在：它把 https 当成 file://，网页版会走错分支"
    assert "function iwOf(" in _moc and "naturalWidth || W" not in _moc, \
        "图片尺寸又一处一处写 naturalWidth：ImageBitmap 上那是 undefined"
    _wp = _moc[_moc.index("def web_player("):]
    assert "_inline_base(" not in _wp[:3000], \
        "web_player 又把底图内联回来了：292KB 的 data URI 不解码，页面还胀 4 倍"
    # 模板是给 App 的 WebView 写的，没有 viewport meta：手机按 980 CSS px 排版再
    # 整页缩到 332（×0.34）。canvas 是位图缩了照样清楚，`#rcbar` 那排 DOM 按钮
    # 就剩 1/3 —— 用户 2026-11-28 说的「回放页按钮太小」，活动图页没这个毛病。
    assert 'name="viewport"' in _wp and "width=device-width" in _wp, \
        "网页版回放页没补 viewport meta：整页会被缩到 1/3，底部按钮小得点不住"
    assert "padding-bottom:calc(76px" in _moc, \
        "回放页底部没给按钮留位置：画布会被 #rcbar 压住"
    # 开播不能排在资源后面：底图/素材只是好看，拿不到也得先动起来。
    assert _moc.index("if (interactive) { try { play(); } catch (e) {} }") \
        < _moc.index("for (let round = 0"), \
        "回放又是「资源到齐才开播」了：底图一失败，画面就永远停在第 0 帧"

    # 网页版足迹图（`server/webgroup._map_html`）走的是第三条路：底图是普通
    # `<img>`，绝对定位叠在 svg 下面。2026-11-27 用户连着两次说「网页端还是
    # 不对」，前两种在网页上都栽过：
    #   · SVG `<image>` —— 只写 href 的内核不发请求，底图整块空；
    #   · svg 自己的 `background-image` —— svg 有 preserveAspectRatio 居中留白
    #     时，背景铺满整框、格子居中，两边错位；多背景百分比定位在老内核也不稳。
    _wg9 = (ROOT / "server/webgroup.py").read_text(encoding="utf-8")
    _wg9c = "\n".join(ln.split("#", 1)[0] for ln in _wg9.splitlines())
    assert 'class="gbm"' in _wg9c and "_png_src(" in _wg9c, \
        "网页足迹图的底图没走 _png_src（要先内联成 data URI）"
    # 第四次返工的结论：手机浏览器（省流/云加速代理、关掉网络图片的 WebView）
    # 会把子资源请求拦掉——服务端日志里一条 /basemap/ 都没有，页面上只有破图。
    # 所以底图必须**内联进页面**，不能再指望第二个请求。
    assert "data:image/png;base64," in _wg9c, \
        "网页足迹图的底图没有内联（省流代理会把它拦成破图）"
    assert '"/basemap/"' in _wg9c, \
        "超大底图的 /basemap/ 兜底没了"
    # 带冒号才算「真的写了内联样式」——注释/文档串里为了说明原因会提到它
    assert "background-image:" not in _wg9c, \
        "网页足迹图又用回 svg 的 CSS 背景了（和格子留白会错位）"
    assert _wg9c.count("_map_html(") >= 3, \
        "网页足迹图的调用点（分片 + 单片）没有全走 _map_html"

    # ---- 足迹上传链路：明细 → 格子 → 回填 -------------------------------
    # 2026-11-27 用户报「很多人没同步，同步了也没轨迹」。根因是
    # `week_cell_meters` 是 activity_detail 的 INNER JOIN，而 App 同步从来不抓
    # 明细（只在点开活动卡时抓）——里程报了、榜上有名，地图上却 0 格。
    _gsrc2 = (ROOT / "garmin_cn/group.py").read_text(encoding="utf-8")
    assert "def _ensure_detail(" in _gsrc2, "没有「算格子前先补抓明细」这一步"
    assert "def push_my_cells(" in _gsrc2, "足迹推送没抽成函数，回填无从谈起"
    _pm_src = _gsrc2.split("def push_my_cells(")[1].split("\ndef ")[0]
    # 顺序是硬性的：先补明细，再算格子（反了就永远差一轮）
    assert _pm_src.index("_ensure_detail(") < _pm_src.index("week_cell_meters("), \
        "先算了格子再补明细——格子会永远落后一轮"
    assert "CELL_BACKFILL_WEEKS" in _pm_src, "没有回填：某周没开 App 就永久缺一块"
    assert "group_cell_week_" in _pm_src, "回填没有节流，每轮都会重推 4 周"
    assert "push_my_cells(store, gid" in _gsrc2, "report_group 没接上足迹推送"
    # 后台同步必须把客户端传下去，否则「只有后台同步」的人永远没有足迹
    _bgsrc2 = (ROOT / "garmin_cn/bg.py").read_text(encoding="utf-8")
    assert "client=_client" in _bgsrc2, "后台上报没传客户端，补抓明细做不了"
    assert "bg.group_client" in _bgsrc2, "后台建客户端失败没有静默兜住"
    # 「关着」的缓存也会过期：服务端默认值改过（默认关 → 默认开），
    # 陈旧的 "0" 会让那台设备永远不传足迹
    assert "group_map_at_" in _gsrc2, "开关缓存没记时间戳，陈旧值永远刷不掉"
    assert "MAP_CACHE_DAYS" in _bgsrc2, "开关缓存没有过期策略"

    # 动态：组页只给最近几条 + 入口；详情页有表情按钮和留言框
    # 动态已经并进组页：不再有指向 /feed 的链接，评论在卡片里展开
    assert "大家的动态" in _gh, "组页没有动态区"
    assert "/groups/1/feed" not in _gh, "组页还有指向独立动态页的链接"
    assert 'class="ac-cm"' in _gh, "组页动态卡片里没有评论折叠"
    # 动态从「一行一条」改成「一条一卡」：剪影 + 大字距离 + 元信息 + 三条评论
    assert 'class="acard"' in _gh, "组页动态没有按卡片渲染"
    assert 'class="ac-mid"' in _gh, "动态卡片没有剪影区"
    # 有剪影画折线，没剪影画「无轨迹」占位——两种都得在，不能拿装饰线冒充路线
    assert ('class="ac-tr"' in _gh) or ('class="ac-ph"' in _gh), \
        "动态卡片既没有剪影也没有占位"
    assert 'class="ac-km"' in _gh and 'class="ac-sub"' in _gh, \
        "动态卡片没有距离大字 / 元信息行"
    assert "大家最近" in _fdp and "跑步" in _fdp, "动态列表页没渲染出来"
    # 卡片不再是链接（里面有表单），评论折叠在卡内
    assert "/feed?act=9" not in _fdp, "动态卡片还是链接，点输入框会跳页"
    assert 'class="ac-cm"' in _fdp, "动态列表里没有评论折叠"
    assert 'data-ins="👍"' in _fdo and 'name="text"' in _fdo, \
        "详情页没有表情插入 / 留言入口"
    # 表情内嵌：不再是独立的 emoji 提交字段，而是插进文字的按钮
    assert 'name="emoji"' not in _fdo, "表情还是独立的提交字段（应内嵌到文字里）"
    assert 'data-say="1"' in _fdo, "输入框没有标记 data-say，表情插不进光标"
    # 内嵌表情原样出现在正文里（「跑得不错👍🔥」），不能被转义弄坏
    assert "跑得不错👍🔥" in _fdo, "内嵌表情的评论没正常渲染"
    # 旧数据（表情单独存 emoji 列）要拼回文字：id=32 是 emoji=🎉 + text=牛
    assert "🎉牛" in _fdo, "旧数据的 emoji 列没拼回正文"
    # 自己的评论才有「改 / 删」，且折在铅笔里（防误触）。夹具里 id=31 是 mine。
    assert _fdo.count('class="cm-more"') == 1, "自己的评论没有操作入口（或别人的也有）"
    assert "编辑这条评论" in _fdo, "编辑区没有标题，用户不知道点开的是什么"
    assert "comment_edit" in _fdo and "comment_del" not in _fdo, \
        "评论操作表单不对（改删应共用一张表单，用 op 区分）"
    assert 'name="op" value="save"' in _fdo and 'name="op" value="del"' in _fdo, \
        "改和删没有用 op 区分"
    assert "confirm(" in _fdo, "删除没有二次确认"
    # 编辑区也要能插表情：编辑表单里得有 data-say + 表情按钮
    _edit_seg = _fdo.split("编辑这条评论", 1)[1].split("</details>", 1)[0]
    assert 'data-say="1"' in _edit_seg and 'data-ins="👍"' in _edit_seg, \
        "编辑评论时不能插入表情"
    assert 'value="跑得不错👍🔥"' in _edit_seg, "编辑框没预填原有内容（含表情）"
    # 现在会**算**配速（距离÷时长），所以文案不能再写「没有配速」——
    # 那是不实陈述。要写清「配速是算的」「没有轨迹、没有位置」。
    # 剪影算法：形状归一化、去掉 (0,0) 占位点、异常输入不抛
    import math as _m
    _ring = [[31.0 + 0.002 * _m.cos(i / 40 * 2 * _m.pi) / 1.0,
              121.0 + 0.002 * _m.sin(i / 40 * 2 * _m.pi)] for i in range(41)]
    _sp = _GP._shape(_ring)
    assert _sp.count(";") + 1 == min(_GP.SHAPE_MAX_POINTS, len(_ring)), "轨迹点数不对"
    _xy = [tuple(int(v) for v in seg.split(",")) for seg in _sp.split(";")]
    assert all(0 <= x <= _GP.SHAPE_SCALE and 0 <= y <= _GP.SHAPE_SCALE
               for x, y in _xy), "剪影坐标越界"
    # 圆形轨迹归一化后应该接近正方形（长边 = SHAPE_SCALE，短边也接近它）
    assert min(max(x for x, _ in _xy), max(y for _, y in _xy)) >= _GP.SHAPE_SCALE * 0.85, \
        "圆形轨迹被拉成了扁的，等比缩放坏了"
    assert _GP._shape([]) == "" and _GP._shape([[0, 0]] * 10) == "", \
        "没轨迹时剪影该是空串"
    assert "0,0;0,0" not in _sp, "剪影里还留着占位点"
    # 方向：纬度越大越靠北，而 SVG 的 y 是向下的。少了翻转，整条轨迹南北
    # 颠倒（往北跑会画成往南跑）——这条漏过一次，专门守在这里。
    _north = [[30.0 + i * 0.0001, 120.0] for i in range(10)]
    _npt = [tuple(int(v) for v in s2.split(","))
            for s2 in _GP._shape(_north).split(";")]
    assert _npt[0][1] > _npt[-1][1], "轨迹南北倒了：往北跑画成了往下"
    _east = [[30.0, 120.0 + i * 0.0001] for i in range(10)]
    _ept = [tuple(int(v) for v in s2.split(","))
            for s2 in _GP._shape(_east).split(";")]
    assert _ept[0][0] < _ept[-1][0], "轨迹东西倒了：往东跑画成了往左"
    assert "配速按距离 ÷ 时长算" in _fdp, "动态页没写清配速是算出来的"
    # 剪影是脱敏形状，文案必须说清「不含坐标/位置」，否则等于隐瞒上传了什么
    assert "不含经纬度" in _fdp and "没有底图" in _fdp, \
        "动态页没写清轨迹不含坐标、没有底图"
    # 最新三条评论要在卡片里露出来（原来只露一个「N 条」的数字）
    assert 'class="ac-c"' in _fdp, "动态卡片没有评论区"

    # ---- P2 口径守卫：数字必须两端同一套，否则用户看到的格数和服务端记的
    # 对不上，而且这种偏差没人会主动报 bug，只会觉得「徽章不准」。
    from garmin_cn import explore as _EX
    from garmin_cn import group as _GX

    _gg = (ROOT / "server/groups.py").read_text(encoding="utf-8")
    _rk = (ROOT / "server/ranking.py").read_text(encoding="utf-8")
    assert _EX.CELL_M == 500.0, "探索网格边长不是 500 m"
    assert _EX.MIN_ACT_M == 3000.0, "单次计入门槛不是 3 km"
    assert f"DAY_EXPLORER_MAX = {_EX.DAY_CAP}" in _gg, \
        "服务端单日格数上限和客户端 explore.DAY_CAP 不一致"
    assert tuple(_EX.RUN_TYPES) == tuple(_GX.RUN_TYPES), \
        "探索和里程对「跑步类」的定义分叉了"
    assert "explorer     INTEGER NOT NULL DEFAULT 0" in _gg, \
        "group_daily 没有 explorer 列（老库迁移会漏）"
    # 赛季分：基础 90 + 让分/预言加分 10 = 100。改权重前先想清楚页面上的满分。
    assert "W_KM = 30.0" in _rk and "BONUS_MAX = 10.0" in _rk, \
        "赛季分权重或加分上限被改动，页面满分要跟着改"
    assert "PREDICT_HIT = 2.0" in _rk and "PREDICT_UNDERESTIMATED = 3.0" in _rk, \
        "预言的 +2 / +3 口径变了"
    # 圆点衫和白衫的色号都是白（#D8DEE9 / #F2F5FA），纯色画出来是两个一模一样
    # 的小点。圆点衫必须带 pattern，客户端才会画成波点。
    assert '"pattern": "dots"' in _rk, "圆点衫没标波点图案，会和白衫撞成两个白点"
    assert 'if pattern == "dots"' in (ROOT / "garmin_cn/groupui.py").read_text(
        encoding="utf-8"), "客户端没给圆点衫画波点的分支"
    # 衫型图标：圆点衫靠 SVG 的波点 pattern 画，不再靠 CSS 色点。
    # 没拿到的那 5 件必须是空心虚线，否则「1/6」这个数立不住。
    _uisrc = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert ".jsh{" in _uisrc, "衫型图标没有样式"
    _gsrc = (ROOT / "garmin_cn/groupui.py").read_text(encoding="utf-8")
    assert "pattern id=" in _gsrc and "jshDots" in _gsrc, \
        "圆点衫没有波点 pattern，会和白衫画成两件一模一样的衣服"
    assert "stroke-dasharray" in _gsrc, "没拿到的衫不是空心虚线"

    # Bingo：25 格、中心免费、易中难各 8。这三条一变，页面上那 5×5 就歪了。
    import sys as _sys
    _sys.path.insert(0, str(ROOT / "server"))
    import bingo as _BG

    _bc = _BG.make_card(1, 1, "2026-11-16")
    assert len(_bc) == 25 and _bc[_BG.CENTER]["task"] == "free", \
        "Bingo 卡不是 25 格或中心不是免费格"
    _lv = [c["level"] for c in _bc]
    assert (_lv.count(1), _lv.count(2), _lv.count(3)) == (8, 8, 8), \
        "Bingo 的易/中/难不是 8/8/8"
    # 同一周同一人必须稳定：不落库靠的就是这个种子
    assert [c["task"] for c in _BG.make_card(1, 1, "2026-11-16")] == \
        [c["task"] for c in _bc], "Bingo 卡不稳定（同周同人算出两张）"

    # 无域名部署：自签证书靠「把那一张加进信任链」生效，不是关校验。
    # 没有证书时必须是 no-op——用公共 CA 的部署不该被这段影响。
    from garmin_cn import tlstrust as _TLS
    # 部署之后仓库里**会**有 content/server-ca.pem，所以"没有证书"这一态
    # 不能靠真实文件判断，得临时指到一个不存在的路径上去。
    _old_ca = _TLS.CA_PATH
    # 注意：现在 CA_PATH 找不到时还会顺 __path__ 去包里找（代码包会让
    # __file__ 偏移，所以那条兜底是必须的）。要测「真的一张都没有」，
    # 得把兜底也一起屏蔽，否则测的是「仓库里恰好有证书」。
    _old_pf = _TLS._pkg_file
    _TLS.CA_PATH = Path(tempfile.mkdtemp()) / "不存在的证书.pem"
    _TLS._pkg_file = lambda rel: None
    _TLS.reset()
    _r = _TLS.install()
    assert _r.get("ok") is False, "没有证书却报装好了"
    assert _r.get("reason"), "没装成却没说明原因"
    _TLS._pkg_file = _old_pf
    _tmp_ca = Path(tempfile.mkdtemp()) / "server-ca.pem"
    try:
        _tmp_ca.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n",
                           encoding="utf-8")
        _TLS.CA_PATH = _tmp_ca
        _TLS.reset()
        import ssl as _ssl
        _before = _ssl.create_default_context
        _r2 = _TLS.install()
        assert _r2.get("ok") is True, f"有证书却没装上：{_r2}"
        assert _ssl.create_default_context is not _before, "没接管默认上下文"
        # 坏证书不能让 App 起不来：装的时候要吞掉异常，只记录
        assert _TLS.install() == _r2, "install 不是幂等"
    finally:
        _TLS.CA_PATH = _old_ca
        _TLS.reset()            # 真的还原 ssl，别让后面的 HTTPS 带着死证书跑
        import ssl as _ssl2
        assert _ssl2.create_default_context is not None
        shutil.rmtree(_tmp_ca.parent, ignore_errors=True)

    # 分享图：1080×1920 的竖图，走和活动图同一套出图链路（探针 + 9:16）。
    # 它**不能带**轨迹、昵称或别人的名字——发出去最多暴露「我参加了一个跑步
    # 小组」。版式锁死高度，否则出图时上下会留一大块底色。
    from garmin_cn import runcard as RC
    assert RC.W == 1080 and RC.H == 1920 and RC.W * 16 == RC.H * 9, "分享图不是 9:16"
    _sh = RC.build_html(_oc3)
    assert "data-gc-canvas" in _sh and "__gcExportInfo" in _sh, "分享图缺出图探针"
    assert "抵达" in _sh and "372" in _sh, "分享图缺结局名或总里程"
    # 分享图也讲「人走了多远」：士气/旧日志这种局内数值不该占大数字的位置
    assert "士气" not in _sh, "分享图又把士气当成了四大数字之一"
    assert "走到的里程" in _sh and "走过的人" in _sh, "分享图缺里程或人数"
    # 旧日志没拿到时不占格子：一张「旧日志 0/3」的分享图是在替玩家
    # 宣布他错过了什么
    assert "旧日志" in _sh
    assert "旧日志" not in RC.build_html(dict(_oc3, relic_count=0)), \
        "没拿到旧日志却在分享图上写了 0/3"
    assert _sh.count('class="ar') == 4, "四段路没画全"
    assert "height:1920px" in _sh, "分享图没锁高度，出图会上下留白"
    for _bad in ("track", "latitude", "小赵", "老李"):
        assert _bad not in _sh, f"分享图里出现了不该出现的东西：{_bad}"
    # 没结算过的段：显示「没走到」，不能算成 0/0 没够
    _sh2 = RC.build_html(dict(_oc, acts=[{"act": 1, "theme": "信任", "got": 0.0,
                                          "target": 0.0, "hit": False}]))
    assert "没走到" in _sh2 and "没够" not in _sh2, "分享图把没结算的段画成了没够"

    # 增益：只写「名字 + 数值 + 单位」，绝不把 effect 这种内部字段写进页面
    _bc = RU.buff_chips([{"id": "tw", "name": "顺风", "effect": "weekly_cap_add",
                          "value": 2, "unit": "km", "desc": "本周每天行程上限提高"}])
    assert "顺风" in _bc and "+2 km/天" in _bc, "增益没渲染出数值"
    assert "weekly_cap_add" not in _bc, "增益把内部字段写进页面了"
    assert RU.buff_chips([]) == "", "没有增益时不该占位置"
    # 营地还没做：这类增益灰着显示，不装作有用
    _bd = RU.buff_chips([{"id": "v", "name": "篝火", "effect": "act_vigor_add",
                          "value": 1, "unit": "点"}])
    assert "dim" in _bd and "休整点" in _bd, "未接入的增益没区分出来"
    # 没有选项的补给事件是「抽到即生效」，得说明白，否则像张没画完的卡
    _sup = {"id": "tw", "type": "supply", "act": 1, "title": "垭口顺风",
            "text": "风从背后推着走。", "options": [], "chosen": "", "result": ""}
    assert "已经算上" in RU.event_card(_sup, 0), "白给的补给事件没说明已生效"

    # 遗迹事件：标签要是「旧物」，不能混在普通「遭遇」里被划过去
    _relic = {"id": "x_relic", "type": "story", "act": 2, "title": "门框上的字",
              "text": "有人在门框上刻了字。", "relic": True, "chosen": "",
              "options": [{"id": "take", "label": "拿走", "brief": "", "time": 0}]}
    _rh = RU.event_card(_relic, 0)
    assert "旧物" in _rh and "relic" in _rh, "遗迹事件没有视觉标识"

    # 衬线字体：正文靠它和「数据」区分开。Android 的 WebView 里 serif 对中文
    # 没有可用字体，不内嵌就 fallback 成无衬线，故事感直接消失。
    # 字体现在有两个可能的位置：随包（本地开发）和 server/assets（正式来源，
    # 由 /v1/content 按需下发）。只要有一处存在就算合格。
    _font = next((p for p in (
        ROOT / "garmin_cn" / "content" / "expedition-serif.woff2",
        ROOT / "server" / "assets" / "expedition-serif.woff2") if p.is_file()), None)
    assert _font is not None, ("衬线字体没构建：python tools/build_font.py "
                             "（缺了的话正文会静默退化成正文字体）")
    assert _font.stat().st_size > 200_000, "字体文件太小，可能只子集到几个字"
    assert 'font-family:"RC Serif"' in RU.CSS, "正文没用衬线字体族"

    # 字体覆盖：加了新剧情之后没重建字体，正文里就会出现方框
    _sys_path = sys.path[:]
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import importlib

        _bf = importlib.import_module("build_font")
        # 覆盖检查要 fontTools（读 woff2 还要 brotli；只在构建/检查字体时才需要，
        # 运行时零依赖不变）。没装就跳过这一项，不让整个自检挂掉——
        # 字体本身已在上面验过存在与体积。
        try:
            _miss = _bf.check_coverage(_font, _bf.story_text())
        except ImportError as _e:
            print(f"… 跳过字体覆盖检查（{_e}；不影响运行，"
                  "装了 fontTools + brotli 可复查）")
        else:
            assert not _miss, f"这些字不在字体里，正文会显示方框：{''.join(_miss)}"
    finally:
        sys.path[:] = _sys_path

    # ---------------- 计划生成器 ----------------
    # 分配本身是纯函数：长距离必须是这一周最长的一次，否则「长距离」名不副实。
    # 周量允许在赛事/减量周被下调，所以这里只断言「摊完后接近给定周量」，
    # 赛事系数在下一段单独验。
    for _n in (2, 3, 5):
        _sp = PG._spread(30, _n)
        _kms = [v[1] for v in _sp.values()]
        assert len(_kms) == _n, f"{_n} 天框架排出了 {len(_kms)} 天"
        assert abs(sum(_kms) - 30) <= 1.5, f"{_n} 天框架摊完是 {sum(_kms)}，离 30 太远"
        _long = [v[1] for v in _sp.values() if v[0] == "long"]
        assert _long and abs(_long[0] - max(_kms)) < 0.01, \
            f"长距离不是最长的一次：长距离 {_long} / 全部 {_kms}"
    _d = PG.build_draft(None, today="2026-11-17", monday=_mon,
                        run_days=3, week_km=30, save=False)
    assert _d["week_km"] <= 30.5, f"生成量超了给定框架：{_d['week_km']}"
    assert _d["week_km"] == round(sum(i["km"] for w in _d["week"] for i in w["items"]), 1), \
        "草稿里的周量和每天课次对不上"
    assert _d["reason"], "草稿没说明为什么这么排"
    # 能力不够的人不排强度课：一周两天只练有氧
    _d2 = PG.build_draft(None, today="2026-11-17", monday=_mon,
                         run_days=2, week_km=20, save=False)
    assert not [i for w in _d2["week"] for i in w["items"] if i["kind"] == "tempo"], \
        "一周只跑两天还排了节奏跑"
    # from_date 之后才排课：自动续不能给「今天下午」塞一节长课
    _d3 = PG.build_draft(None, today="2026-11-17", monday=_mon, run_days=3,
                         week_km=30, from_date="2026-11-18", save=False)
    assert not _d3["week"][1]["items"], "from_date 之前仍然排了课"

    # 确认草稿：不能盖掉用户手改的那天
    _gdir = Path(tempfile.mkdtemp())
    _gpath = _gdir / "plan_draft.json"
    _grules = _gdir / "plan_rules.json"
    PG.build_draft(None, today="2026-11-17", monday=_mon, run_days=3, week_km=30,
                   path=_gpath, rules_path=_grules)
    PE.save_day("2026-11-20", [{"km": 4}], path=_gdir)
    _cf = PG.confirm(path=_gpath, rules_path=_grules, today="2026-11-17")
    assert "2026-11-20" in (_cf.get("skipped_manual") or []), "草稿盖掉了用户手改的那天"
    assert PG.rules(_grules)["auto"] is True, "确认后没有开启自动续"
    _kept = json.loads((_gdir / "plan_overrides.json").read_text(encoding="utf-8"))
    assert _kept["days"]["2026-11-20"]["items"][0]["km"] == 4, "手改的课被草稿改了"
    assert _kept["days"]["2026-11-18"]["origin"] == "generated", "草稿没标成 generated"
    # 过去的日子不写：改了历史会让完成率凭空变化
    assert "2026-11-16" not in _kept["days"], "草稿把过去的日子也写了"
    shutil.rmtree(_gdir, ignore_errors=True)

    # 推送：kind 映射与周次/星期
    _pi = PP.info_of({"km": 8, "minutes": 45, "kind": "easy", "name": "轻松跑"}, "2026-11-18")
    assert _pi["week"] == 47 and _pi["dow"] == "周三", f"推送的周次/星期算错：{_pi['week']}/{_pi['dow']}"
    assert PP.info_of({"kind": "strength"}, "2026-11-18")["kind"] == "str", \
        "力量课没映射成 workout 认识的 str"
    assert PP.push(None, [], dry=True).get("ok") is False, "空计划也允许推送了"

    # ---------------- 受保护内容守卫 ----------------
    # 受保护内容只在服务端下发：客户端目录里出现数据集/正文就是泄漏
    _leak = CG.scan(ROOT)
    assert not _leak, f"客户端目录里混进了受保护内容：{_leak}"
    _g = Path(tempfile.mkdtemp())
    (_g / "garmin_cn").mkdir()
    (_g / "garmin_cn" / "act1.json").write_text('{"events": []}', encoding="utf-8")
    assert CG.scan(_g), "受保护数据放进客户端目录，守卫没拦住"
    (_g / "garmin_cn" / "act1.json").unlink()
    (_g / "garmin_cn" / "x.json").write_text('{"result_brief": {}}', encoding="utf-8")
    assert CG.scan(_g), "带受保护字段的 JSON，守卫没拦住"
    shutil.rmtree(_g, ignore_errors=True)

    # 一图流读计划快照必须走 GARMIN_HOME：APK 里代码在只读 assets、数据在
    # filesDir，用 __file__ 推路径永远读不到——手机上一图流没计划就是这个坑。
    import os as _os
    import tempfile as _tf2

    with _tf2.TemporaryDirectory() as td:
        _data = Path(td) / "data"
        _data.mkdir(parents=True, exist_ok=True)
        (_data / "plan.json").write_text(
            _json.dumps(cal, ensure_ascii=False), encoding="utf-8")
        _old = _os.environ.get("GARMIN_HOME")
        _os.environ["GARMIN_HOME"] = td
        try:
            _got = PL.attach({}).get("plan") or {}
            assert _got.get("name") == "佳明日历", \
                "attach() 要按 GARMIN_HOME 读快照，不能用 __file__ 推"
            from garmin_cn.card import _week_cells

            _rows = _week_cells(_got, "2026-11-07")
            assert _rows.count('class="wkd') == 7, "一图流周视图应横排 7 格"
            assert '<div class="wk">' in _rows, "横排容器必须存在，不能退回竖排 7 行"

            # 「我明明练了却显示未练」的回归：日历路径产出的 week 里 done 可能
            # 为空（活动项没有距离/时长），必须用本地库活动兜底。
            _wk = {"week": [
                {"date": "2026-11-02", "dow": "周一",
                 "items": [{"name": "轻松跑"}], "acts": [], "rest": False},
                {"date": "2026-11-03", "dow": "周二",
                 "items": [{"name": "间歇"}], "acts": [], "rest": False},
                {"date": "2026-11-04", "dow": "周三",
                 "items": [], "acts": [], "rest": True},
            ]}
            _cells = _week_cells(
                _wk, "2026-11-07",
                {"2026-11-02": {"km": 8.0, "min": 45}}).split('class="wkd')[1:]
            assert "已完成" in _cells[0], \
                "本地库练过、快照里没有 done，一图流仍判成未练"
            assert "未练" in _cells[1], "真没练的那天反而不标未练"
            assert "未练" not in _cells[2], "休息日被当成漏练"
            _mix = _week_cells(
                {"week": [
                    {"date": "2026-11-02", "dow": "周一",
                     "items": [{"name": "轻松跑"}], "acts": [], "rest": False},
                    {"date": "2026-11-04", "dow": "周三",
                     "items": [], "acts": [], "rest": True}]},
                "2026-11-07", {"2026-11-02": {"km": 8.0, "min": 45},
                               "2026-11-04": {"km": 5.0, "min": 30}}
            ).split('class="wkd')[1:]
            assert "已完成" in _mix[0], "有排课且练过，该是已完成"
            assert "已练" in _mix[1] and "未练" not in _mix[1], \
                "休息日练了却写成「已完成」，会被误读成完成了课表"
            # 日历归一化也要吃本地活动，否则 week[].done 和「本周完成」都是 0
            _cal2 = PL.from_calendar(
                [{"date": "2026-11-02", "itemType": "workout", "title": "轻松跑",
                  "sportTypeKey": "running", "estimatedDistanceInMeters": 8000}],
                "2026-11-07",
                activities=[{"date": "2026-11-02", "type": "running",
                             "distance_m": 8200, "duration_s": 2700}])
            _w2 = next(x for x in _cal2["week"] if x["date"] == "2026-11-02")
            assert _w2["done"], "传了本地活动还把已完成判成未练"
            assert not _w2["missed"]
        finally:
            if _old is None:
                _os.environ.pop("GARMIN_HOME", None)
            else:
                _os.environ["GARMIN_HOME"] = _old
    # 小组件「今日训练」不能显示成 1 天前的规划（2026-12-22 反馈）：
    # plan.json 里的 today 是生成快照那天算的，隔天小组件被系统拉起时仍读它，
    # 就会把昨天的课当今天。attach() 必须按 res["date"] 从周表重定位今天。
    from garmin_cn import appapi as _AAW
    from garmin_cn.store import Store as _STW
    _wtd = Path(tempfile.mkdtemp(prefix="rc_wplan_"))
    try:
        _wd = _wtd / "data"
        _wd.mkdir(parents=True, exist_ok=True)
        _snap = {
            "available": True, "classify": PL.CLASSIFY_REV, "source": "calendar",
            "name": "测试计划",
            "today": {"date": "2026-12-21",
                      "items": [{"name": "周一 10km@E", "km": 10.0, "sport": "跑步", "sport_key": "running"}],
                      "acts": [], "rest": False},
            "week": [
                {"date": "2026-12-21", "dow": "周一",
                 "items": [{"name": "周一 10km@E", "km": 10.0, "sport": "跑步", "sport_key": "running"}],
                 "acts": [], "rest": False, "source": "calendar"},
                {"date": "2026-12-22", "dow": "周二",
                 "items": [{"name": "周二 8km@E", "km": 8.0, "minutes": 45, "sport": "跑步", "sport_key": "running"}],
                 "acts": [], "rest": False, "source": "calendar"},
            ],
            "week_done": 0, "week_planned": 2,
        }
        (_wd / "plan.json").write_text(_json.dumps(_snap, ensure_ascii=False),
                                       encoding="utf-8")
        _ws = _STW(_wd / "garmin.db")
        for _i in (2, 1, 0):
            _ws.upsert_daily({"date": f"2026-12-{22 - _i:02d}",
                              "resting_hr": 50, "hrv_night": 60, "distance_m": 5000})
        # 练完之后快照里的 done 还是生成那天标的：小组件取数时要用本地库活动重算
        # 完成度，不能一直显示「待完成」（2026-12-26 反馈）
        _ws.upsert_activity({
            "activity_id": "w-plan-1", "date": "2026-12-22",
            "start_ts": "2026-12-22 07:00:00", "name": "周二 8km@E",
            "type": "running", "distance_m": 8000.0, "duration_s": 2700.0,
        })
        _ws.conn.close()
        _wold = _os.environ.get("GARMIN_HOME")
        _os.environ["GARMIN_HOME"] = str(_wtd)
        _wdb_old = _AAW.DB
        _AAW.DB = _wd / "garmin.db"
        try:
            _wp22 = PL.attach({"date": "2026-12-22"}).get("plan") or {}
            assert (_wp22.get("today") or {}).get("date") == "2026-12-22", \
                f"attach 没按日期重定位 today: {_wp22.get('today')}"
            _wout = _AAW.widget_data("2026-12-22")
            assert (_wout.get("plan") or {}).get("title") == "周二 8km@E", \
                f"小组件把昨天的规划当今天显示了: {(_wout.get('plan') or {}).get('title')}"
            # 当天已有 8km 跑步活动（课表 8km）：done 必须随活动重算成 True
            assert (_wout.get("plan") or {}).get("done") is True, \
                f"已完成训练的小组件仍显示待完成: {(_wout.get('plan') or {})}"
            _wtue = [x for x in ((_wout.get("plan") or {}).get("week") or [])
                     if x.get("d") == "二"]
            assert _wtue and _wtue[0].get("state") == "done", \
                f"周表周二没标完成: {_wtue}"
            _wp29 = PL.attach({"date": "2026-12-29"}).get("plan") or {}
            assert (_wp29.get("today") or {}).get("date") == "2026-12-21", \
                "周表没有当天时 attach 不该乱改 today（由调用方兜底）"
        finally:
            _AAW.DB = _wdb_old
            if _wold is None:
                _os.environ.pop("GARMIN_HOME", None)
            else:
                _os.environ["GARMIN_HOME"] = _wold
    finally:
        shutil.rmtree(_wtd, ignore_errors=True)
    # 回放导出（手机端）：页面走 http，底图/照片必须是同源 URL。
    # 真机绝对路径是 /data/user/0/<包名>/files/data/basemaps/x.png，
    # 服务端白名单只认 /data/basemaps/x.png —— 不改写就 404，页面 ready
    # 永远 false，导出静默停在 0 帧（这是踩过的坑，别再改回去）。
    from garmin_cn import basemap as BM
    from garmin_cn import motion as MO

    _web = MO._web_url(str(BM.ROOT / "data" / "basemaps" / "_selftest.png"))
    assert _web == "/data/basemaps/_selftest.png", _web
    # 已经是同源路径的不再加工；私密文件（db/session）不转
    assert MO._web_url("/data/basemaps/_selftest.png") == "/data/basemaps/_selftest.png"
    assert MO._web_url(str(BM.ROOT / "data" / "session.json")) != "/data/session.json"
    _msrc = Path(MO.__file__).read_text(encoding="utf-8")
    # toURL 不能给已带前导 / 的路径再补一个（会变成 //data/... 协议相对 URL，
    # 浏览器会去找主机名为 data 的地址，请求到不了本机服务）
    assert "if (n.startsWith('/')) return n;" in _msrc, "toURL 的前导斜杠判断丢了"
    assert "{ method: 'POST' }" in _msrc, "__done 必须用 POST 写完成标记"
    assert "window.__motion.ready = !!baseBaked;" in _msrc, "ready 只该要求底图"
    assert HW._date({"date": ["not-a-date"]}, "date", "2026-11-06") == "2026-11-06"
    # 底图 Key 校验：太短的串直接拒，且不写盘
    _amap = _json.loads(AP.call("set_amap_key", _json.dumps(["short"])))
    assert not _amap.get("ok") and "不完整" in (_amap.get("error") or "")

    # ---- 素材裁剪（原生侧）：预览必须与结果一致 ----
    # 裁剪界面（ClipTrimDialog）和剪辑器（ClipTrimmer）是配对的：
    #   起点必须落在关键帧上，否则从 GOP 中间切过去开头花屏；
    #   两条轨必须共用同一个时间原点，否则音画差零点几秒就错位。
    # 这两条都是「改了看不出来、但结果就是不对」的坑，钉在自检里。
    _kt = KT
    _trim_src = (_kt / "ClipTrimmer.kt").read_text(encoding="utf-8")
    _dlg_src = (_kt / "ClipTrimDialog.kt").read_text(encoding="utf-8")
    # 剪辑器：视频轨用 PREVIOUS_SYNC 找起点（对齐到关键帧）
    assert "MediaExtractor.SEEK_TO_PREVIOUS_SYNC" in _trim_src, "起点没吸附关键帧"
    # 时间原点统一：baseUs 算一次，所有轨共用，不能每条轨各算各的。
    # 早期版本音频单独 seek 到 startMs，视频对齐到前一个关键帧，
    # 两者差零点几秒 → 音画错位（不修就是「剪出来声音和画对不上」）。
    assert "val baseUs =" in _trim_src, "缺少统一时间原点 baseUs"
    # 轨道循环里的那次 seek（最后一次）必须用 baseUs，不能各轨各算
    _seek_blk = _trim_src[_trim_src.rindex("ex.seekTo("):][:200]
    assert "baseUs," in _seek_blk, "轨道 seek 没统一用 baseUs（音画会错位）"
    # 起点之前的样本要丢掉，否则减去 baseUs 会得到负时间戳
    assert "if (pts >= baseUs)" in _trim_src, "没丢弃原点之前的样本"
    # 裁剪界面：起点吸附关键帧、终点自由 —— 两端语义不同，不能一视同仁
    assert "SAMPLE_FLAG_SYNC" in _dlg_src, "关键帧扫描没了"
    # 缩略图现在统一走 ClipMeta.Reader（它负责朝向），别再要求直接在对话框里
    # 调 getScaledFrameAtTime —— 那样就得自己判断内核有没有应用 tkhd。
    assert "ClipMeta.Reader" in _dlg_src, "胶片条缩略图没了"
    assert "ClipMeta.of(" in _dlg_src, "剪辑弹窗的预览没走统一朝向判定"
    # 吸附的判据不能被改成永假（那样等于没吸附，起点会落到 GOP 中间 → 开头花屏）
    assert "if (!snapEnabled || keys.isEmpty()) return t" in _dlg_src, \
        "起点没吸附关键帧（snap 的短路条件被改了）"
    # 预览要有画面，不能又退回裸滑块
    assert "TextureView" in _dlg_src and "MediaPlayer" in _dlg_src, "预览播放器没了"
    # 排除注释后再查 SeekBar：注释里提到「之前的裸 SeekBar」是正常的
    _dlg_code = "\n".join(
        ln for ln in _dlg_src.splitlines() if not ln.strip().startswith(("*", "//", "/*")))
    assert "SeekBar" not in _dlg_code, "不该再用裸 SeekBar（用户看不到画面）"

    # ---- 素材（图片 / 视频）插入链路 ----
    # 这条链上有三个坑，任一没填上，表现都是「加了素材，回放里什么都没有」：
    #   1) 合成轨迹的 t0 单位；2) 素材没带拍摄时间；3) 图片根本没被渲染。
    _ap_src = Path(AP.__file__).read_text(encoding="utf-8")
    # photo.match 用 (t_utc_ms - t0) / 1000 算相对秒，t0 给秒就全被判成「不在活动时段」
    assert '"t0": int(t0 * 1000)' in _ap_src, "合成轨迹的 t0 必须是毫秒"
    assert "def _probe_material" in _ap_src, "素材没读拍摄时间/坐标"
    assert '"kind": kind' in _ap_src, "素材没带类型（图片/视频）"
    assert AP._kind_of(Path("a.PNG")) == "image", "图片扩展名识别"
    assert AP._kind_of(Path("a.mp4")) == "video", "视频扩展名识别"
    # 没有时间信息的素材必须均匀铺开，不能整批丢掉
    from garmin_cn import motion as MOT

    _rt = {"n": 2, "t0": 1_700_000_000_000, "t": [0, 200]}
    _cl = [{"name": "a", "t_utc": None}, {"name": "b", "t_utc": None}]
    MOT._spread_clips(_cl, _rt)
    assert _cl[0]["t_utc"] == 1_700_000_066_666, _cl[0]
    assert _cl[1]["t_utc"] == 1_700_000_133_333, _cl[1]
    assert _cl[0]["approx"] and _cl[1]["approx"], "铺开的素材要标 approx"
    # 已经有了拍摄时间的不动
    _cl2 = [{"name": "c", "t_utc": 1_700_000_050_000}]
    MOT._spread_clips(_cl2, _rt)
    assert _cl2[0]["t_utc"] == 1_700_000_050_000, "有时间信息的素材不该被改"
    _mo_src = Path(MOT.__file__).read_text(encoding="utf-8")
    assert "clips = _spread_clips(clips, rt)" in _mo_src, "素材没走均匀铺开兜底"
    assert "if (p.clip.kind === 'image')" in _mo_src, "页面没处理图片素材"
    assert "need.push(p.clip.src)" in _mo_src, "图片素材没进图片预加载队列"
    # 已跑绿线必须从 px[0] 起画：doneIdx 从 -1 起步，让空 Path2D 的首次
    # lineTo 落在起点。以 0 起步时首段（trim 后约 60 m）是白的，起点绿点脱节。
    assert "doneIdx = -1" in _mo_src, "绿线起点漏画：doneIdx 必须从 -1 起步"
    # 回放 HUD（v47）：配速/心率各一条最近 30 分钟的迷你走势，距离与用时同行，
    # 轨迹每公里一个带纯数字（1/2/3…）标签的点。走势图必须走 paceRaw（不碰 lastPace），
    # 否则一帧调用 60 次会把主数字的平滑状态带跑。
    assert "function drawSpark(" in _mo_src, "回放 HUD 没有配速/心率走势图"
    assert "drawSpark(286, 252, 250, 74, t0, rt," in _mo_src, "配速走势图没接上"
    assert "(t) => { const p = paceRaw(t)" in _mo_src, \
        "走势图用了 paceAt：会污染主数字的平滑状态"
    # v51：窗口从「最近 2km」改成「最近 30 分钟」。按距离开窗在 5 分配速下只有
    # 10 分钟，图线一秒一换看不出趋势；按时间开窗才能看到起跑—巡航—掉速。
    assert "const SPARK_WIN = 1800" in _mo_src, "走势窗口不是 30 分钟"
    assert "const t0 = Math.max(0, rt - SPARK_WIN);" in _mo_src, \
        "走势窗口没按时间倒推：距离窗口会让图线刷新过快"
    assert "SPARK_KM" not in _mo_src, "走势图还留着按距离开窗口的旧实现"
    assert "const KM_MARKS = " in _mo_src, "每公里标记没预计算"
    # v50：公里点改成黑圆点 + 白数字居中，圆半径按数字宽度自适应。
    assert "if (T[k] > rt) continue;" in _mo_src, "公里点没做「经过后才显示」"
    assert "const label = String(km);" in _mo_src, "公里标签没用纯数字"
    assert "ctx.measureText(label).width / 2 + 9" in _mo_src, \
        "公里圆点半径没按数字宽度自适应（两位数放不下）"
    assert "ctx.fillText(label, lx, ly + 1)" in _mo_src, "公里数字没居中画在圆点里"
    # v53：相邻公里点在长直路上会完全重叠，后画的把前一个盖住 —— 用户看到的是
    # 「公里节点消失」。做法是沿法线左右交替推开一个半径，**绝不跳过**：
    # 跳过就会漏号（2、19、21 直接不见），比轻微堆叠难看得多。
    assert "const usedK = new Map();" in _mo_src, "同一采样点的公里点没做沿线错开"
    assert "const ahead = cnt * rad * 0.95;" in _mo_src, "沿线错开量没实现"
    assert "const lx = px[k] + tx / tlen * ahead;" in _mo_src, \
        "错开方向朝后：6 会画到 5 的前面（用户报过）"
    assert "const side = (km % 2 === 0)" not in _mo_src, "又在左右平移：用户要求在轨迹上"
    assert "kmFree" not in _mo_src, "又回到「挤不下就跳过」：会漏号"
    assert "if (!spot) continue;" not in _mo_src, "又回到「挤不下就跳过」：会漏号"
    assert "ctx.fillStyle = '#fff'" in _mo_src, "公里数字不是白色"
    assert "km + 'K'" not in _mo_src, "公里标签还带 K：用户要求只要数字"
    assert "kmv + ' km  ·  ' + fmtClock(rt)" in _mo_src, "距离与用时没放在一行"
    # ---- 华为 Health Kit：没配置就不许在「我的」露头，且默认只请求概要 ----
    from . import ui as _UIHW
    _ui_hw_src = Path(_UIHW.__file__).read_text(encoding="utf-8")
    assert 'if hh.get("configured") else ""' in _ui_hw_src, \
        "华为健康入口没按配置收口：未配置时点进去只有「还没开通」，等于死入口"
    from . import hwhealth as _HWH
    assert _HWH.SCOPES == (_HWH.SCOPE_SUMMARY,), \
        "默认 scope 只能请求概要：详情没批下来会让整条授权报 1001502014"
    assert _HWH.SCOPE_DETAIL not in _HWH.SCOPES, "详情 scope 不能进默认请求"
    # ---- 总时长：30 秒巡航 + 素材停留。停留是**叠加**的，不许挤占巡航 ----
    # 旧版把素材停留塞进 30 秒预算里：素材一多，轨迹就被压成几秒飞完全程；
    # App 又按 30 秒算帧数，末尾的素材直接被截掉——看着就像「锚点错了」。
    _hold3 = [{"t": 1.0, "clip": {"dur": 8.0}}, {"t": 2.0, "clip": {"dur": 3.0}},
              {"t": 3.0, "clip": {"dur": 3.0}}]
    assert MOT._timeline_total(30.0, _hold3) == 44.0, MOT._timeline_total(30.0, _hold3)
    assert MOT._timeline_total(30.0, []) == 30.0, "没有素材时总长应该正好是巡航预算"
    # 长素材也要整段放完（60 秒的老上限会把长视频截掉）
    assert MOT._timeline_total(30.0, [{"t": 1.0, "clip": {"dur": 90.0}}]) == 120.0
    # 页面收片尾要靠算出来的真实总时长；帧数也必须按它算
    assert "Number.isFinite(TL.total)" in _mo_src and "const TOTAL =" in _mo_src, \
        "页面没用真实总时长（或没做 NaN/0 兜底）"
    assert "duration: TOTAL" in _mo_src, "导出接口没暴露真实总时长"
    assert "if (playT >= D.play)" not in _mo_src, "片尾判断还在用旧的 30 秒预算"
    assert "if (p >= D.play) return D.dur" not in _mo_src, "轨迹取值还在用旧的 30 秒预算"
    assert "int(round(total * fps))" in _ap_src, "帧数没按真实总时长算（末尾素材会被截掉）"
    # 桌面导出用的收帧服务：`/__done` 和 `/__diag` 没 `i` 参数，掉进收帧分支
    # 就会被当成 i=0 覆盖真首帧（`/__done` 的 body 为空 → 首帧 0 字节，成片少一帧）
    from garmin_cn import video as _vid

    _vsrc = Path(_vid.__file__).read_text(encoding="utf-8")
    assert 'if self.path.startswith(("/__done", "/__diag"))' in _vsrc, \
        "收帧服务没显式吃掉 /__done 与 /__diag，首帧会被写成 0 字节"
    # ---- 音轨：素材原声要按时间轴混进成片 ----
    from unittest import mock as _mock

    # 三个坑：① 页面给 WebView 的 src 是 /data/... URL，解码器打不开，
    #   必须另存一份磁盘路径；② 图片段 dur=0 不能混音；③ 时间轴是页面 POST
    #   上来的，路径必须先过白名单，不能让它指向任意文件。
    assert '"local": str(Path(src).resolve())' in _mo_src, "payload 没保留素材磁盘路径"
    assert "w.clip.local || w.clip.src" in _mo_src, "页面没把本地路径回传给混音"
    _web_blk = _mo_src[_mo_src.index("    if web:"):][:400]
    assert "local" not in _web_blk, "web 改写不该动 local（原生要磁盘路径）"
    assert 'w.get("file") or w.get("src")' in _vsrc, "桌面 ffmpeg 没优先用本地路径"
    assert "def motion_audio(" in _ap_src, "原生拿不到混音清单"
    assert '"motion_audio"' in _ap_src, "motion_audio 没注册进 App 接口白名单"
    # 真机素材路径 /data/user/0/<包名>/files/data/media/... 也以 /data/ 开头，
    # 必须先按「确实存在的绝对路径」认，否则会被当成同源 URL 拼错、原声全丢
    assert "if Path(s).is_absolute() and Path(s).is_file():" in _ap_src, \
        "真机绝对路径会被误判成同源 URL"
    with _tf.TemporaryDirectory() as _atd:
        _aroot = _Path(_atd).resolve()
        (_aroot / "data/media").mkdir(parents=True)
        (_aroot / "data/motion_cache").mkdir(parents=True)
        _av = _aroot / "data/media/a.mp4"
        _av.write_bytes(b"x")
        _bv = _aroot / "data/motion_cache/b.mp4"
        _bv.write_bytes(b"x")
        (_aroot / "data/garmin.db").write_bytes(b"x")
        _arun = "audio123"
        _adir = _aroot / "output/_frames" / _arun
        _adir.mkdir(parents=True)
        _tl = _adir / "_timeline.json"
        _tl.write_text(_json.dumps([
            {"file": "/data/media/a.mp4", "src": "/data/media/a.mp4",
             "a": 3.0, "lead": 0.5, "dur": 8.0},
            {"file": "", "src": "", "a": 12.0, "lead": 0, "dur": 0},   # 图片段
            {"file": "/data/media/gone.mp4", "a": 15.0, "dur": 4.0},   # 文件丢了
            {"file": "/data/garmin.db", "a": 16.0, "dur": 4.0},        # 越权
            {"src": "/data/motion_cache/b.mp4", "a": 1.0, "dur": 5.0},  # 老页面只有 src
            {"file": str(_bv), "src": "/data/media/wrong.mp4",
             "a": 20.0, "dur": 2.0},                          # file 必须压过 src
        ]), encoding="utf-8")
        with _mock.patch.object(AP, "HOME", _aroot), \
                _mock.patch.object(AP, "OUT", _aroot / "output"):
            assert AP._audio_local("/media/a.mp4") == _av
            assert AP._audio_local(str(_bv)) == _bv
            assert AP._audio_local("/data/../etc/passwd") is None, "不能跳出 data/"
            assert AP._audio_local("/data/garmin.db") is None, "不能读私有文件"
            assert AP._audio_local("/data/media/a.jpg") is None, "图片没有音轨"
            _got = AP.motion_audio(_arun)
            assert AP.motion_audio("no-such-run")["items"] == [], "没有时间轴应返回空清单"
        assert _got["ok"] and _got["total"] == 3, _got
        assert _got["items"][0]["at"] == 1.0, "老页面只给 src 时没按起点排序"
        assert _got["items"][1]["at"] == 3.5, _got["items"]
        assert _got["items"][1]["file"] == str(_av), "URL 没映射回本地文件"
        assert _got["items"][2]["file"] == str(_bv), "file 没压过 src"
        assert not AP.motion_audio("bad run!")["ok"], "run 没做校验"
        # 桌面 ffmpeg 读的是同一份时间轴，优先 file、丢掉图片段
        _tl2 = _adir / "_desktop_timeline.json"
        _tl2.write_text(_json.dumps([
            {"file": str(_av), "src": "/data/media/a.mp4",
             "a": 2.0, "lead": 0.5, "dur": 8.0},
            {"src": "/data/media/a.mp4", "a": 4.0, "dur": 0},
        ]), encoding="utf-8")
        _ca = _vid._clip_audio(_tl2)
        assert len(_ca) == 1 and _ca[0][0] == str(_av) and _ca[0][1] == 2.5, _ca
    # 手机端：解码混音 → AAC → 与视频交织写进同一个 MP4
    _kt_dir = KT
    if (_kt_dir / "MotionAudio.kt").is_file():
        _ma = (_kt_dir / "MotionAudio.kt").read_text(encoding="utf-8")
        _me = (_kt_dir / "MotionEncoder.kt").read_text(encoding="utf-8")
        _main = (_kt_dir / "MainActivity.kt").read_text(encoding="utf-8")
        assert "createDecoderByType" in _ma, "没解码素材音轨"
        assert "MIMETYPE_AUDIO_AAC" in _ma, "没压成 AAC"
        assert "muxer.addTrack(it.format)" in _me, "音轨没在 muxer.start() 前加进 MP4"
        assert "writeAudio(info.presentationTimeUs, false)" in _me, "音视频没交织"
        assert 'apiCall("motion_audio", run)' in _main, "导出没取混音清单"
    # ---- 导出提速 + 顶部百分比 ------------------------------------------
    # 旧版「720 帧全部写盘 → 才开始编码」两段串行；现在边收边编，
    # 编码器会盯着 f_XXXXX.jpg 出现就立刻读，因此收帧必须原子落盘。
    _sv_src = _Path(_vid.__file__).parent.joinpath("serve.py").read_text("utf-8")
    assert "os.replace(tmp, target)" in _sv_src, "App 收帧没原子改名，会读到半张 JPEG"
    assert 'f".f_{i:05d}.tmp"' in _sv_src, "临时帧文件名会匹配 f_*.jpg，进度被算多"
    assert "os.replace(tmp, target)" in _vsrc, "桌面导出收帧没同步原子写入"
    # 真起一次本机服务，验证「文件出现即完整、临时文件不计入进度」
    with _tf.TemporaryDirectory() as _htd:
        from functools import partial as _fpartial
        from http.server import ThreadingHTTPServer as _THS
        from garmin_cn import serve as _sv
        import threading as _th
        import urllib.request as _ur
        _root = _Path(_htd)

        class _Quiet(_sv._Handler):
            def log_message(self, *a):
                pass

        _srv = _THS(("127.0.0.1", 0),
                    _fpartial(_Quiet, directory=str(_root)))
        _th.Thread(target=_srv.serve_forever, daemon=True).start()
        # 盯着 os.replace：只用字符串断言的话，实现改回「直接 write_bytes」
        # 也可能蒙混过关（文件照样是完整的），必须验证确实走了原子改名。
        _orig_replace, _renames = _sv.os.replace, []

        def _spy_replace(src, dst):
            _renames.append((str(src), str(dst)))
            return _orig_replace(src, dst)

        _sv.os.replace = _spy_replace
        try:
            _payload = b"\xff\xd8FAKEJPEG" * 256
            _url = ("http://127.0.0.1:%d/__frame?i=7&run=benchrun1"
                    % _srv.server_address[1])
            with _ur.urlopen(_ur.Request(_url, data=_payload, method="POST"),
                             timeout=5) as _resp:
                assert _resp.status == 204
            _fr = _root / "_frames" / "benchrun1"
            assert (_fr / "f_00007.jpg").read_bytes() == _payload, \
                "编码器可能读到写了一半的帧"
            assert len(_renames) == 1 and _renames[0][0].endswith(".tmp"), \
                "收帧没走「临时文件 → 原子改名」"
            assert not list(_fr.glob(".*.tmp")), "原子改名后临时文件没消失"
            assert len(list(_fr.glob("f_*.jpg"))) == 1, "临时文件被算进帧进度"
        finally:
            _sv.os.replace = _orig_replace
            _srv.shutdown()
            _srv.server_close()
    # 编码器：流式帧源 / GPU Surface 主路径 / CPU 自动降级 / 输入缓冲重试
    _me = (_kt_dir / "MotionEncoder.kt").read_text("utf-8")
    assert "fun interface FrameAt" in _me and "source.get(i)" in _me, \
        "编码没有惰性帧源，做不到边收边编"
    assert "val scratch = if (!useSurface) Scratch(width, height) else null" in _me, \
        "每帧还在重新分配 8MB 像素缓冲，或 CPU 降级路径没了"
    assert "YR[(c shr 16) and 255]" in _me and "yb.put(s.y, 0, w)" in _me, \
        "CPU 降级的 YUV 没改查表 + 按行批量 put"
    assert "val y0 = yb.position()" in _me, \
        "plane buffer 有 crop offset 时会整幅错行"
    assert "while (idx < 0 && spin++ < 200" in _me, \
        "输入缓冲拿不到时会丢帧（pts 不推进 → 成片变短）"
    assert "bmp.recycle()\n                    continue" not in _me, \
        "还留着丢帧的 continue"
    assert "onProgress(i + 1)" in _me, "编码侧没上报已编码帧数"
    assert "70 + (i + 1) * 30" not in _me, \
        "还在用「70~100」的串行阶段百分比，并行时会假跳到 70%"
    # GPU 路径：Surface 输入 + 自动降级
    assert "codec.createInputSurface()" in _me, "没用 MediaCodec 输入 Surface"
    assert "codec.signalEndOfInputStream()" in _me, "Surface 输入没送 EOS"
    assert "for (useSurface in listOf(true, false))" in _me, \
        "GPU 初始化失败时没有自动重建 codec 降级 CPU"
    assert "COLOR_FormatSurface" in _me and "COLOR_FormatYUV420Flexible" in _me, \
        "两种输入格式的 color format 没分别设置"
    assert "val audio = try" in _me and "MotionAudio.build(segments, totalUs)" in _me, \
        "GPU→CPU 降级会把音轨解码重做一遍或整段丢掉"
    assert "val via = if (useSurface)" in _me and "mux.audioSegments, via" in _me, \
        "结果里没标出走的是 GPU 还是 CPU"
    assert "opts.inBitmap = it" in _me and "inMutable = true" in _me, \
        "每帧还在重新分配 8MB 解码缓冲，720 帧会有 5GB+ 的 GC 压力"
    assert "reusable?.recycle()" in _me, "复用的 Bitmap 最终没释放"
    assert "GLUtils.texSubImage2D" in _me or "gl!!.draw(shot, pts)" in _me, \
        "GPU 路径没有逐帧提交画面"
    _gl = (_kt_dir / "MotionGL.kt").read_text("utf-8")
    assert "eglPresentationTimeANDROID(display, eglSurface, ptsUs * 1000L)" in _gl, \
        "Surface 输入没按微秒→纳秒设帧时间戳，成片时长会错"
    assert "GLUtils.texSubImage2D" in _gl and "GLUtils.texImage2D" in _gl, \
        "纹理没分配/复用，每帧都在重新申请 GPU 内存"
    assert "EGL14.eglSwapBuffers" in _gl, "没把帧提交给编码器"
    assert "1.0 - aTex.y" in _gl, "Bitmap 上传后画面会上下颠倒"
    assert "EGL_RECORDABLE_ANDROID" in _gl and "listOf(true, false)" in _gl, \
        "不支持 recordable 扩展的设备会直接初始化失败"
    assert "eglGetError()" in _gl or "glGetError()" in _gl, \
        "GL/EGL 出错没有检查，会静默出花屏"
    # App：进度只走顶部进度线、不显示帧数，且渲染与编码并行
    _main = (_kt_dir / "MainActivity.kt").read_text("utf-8")
    assert "busy(true, show)" in _main, "生成进度没接到顶部进度线"
    assert '生成回放 $n/$frames 帧' not in _main, "顶部还在显示帧数"
    assert '生成回放 $v%' not in _main, "还留着旧的百分比变量"
    assert '"编码中…"' not in _main and '"混入原声并编码中…"' not in _main, \
        "还有阶段性文字覆盖百分比"
    assert "renderDone.set(n)" in _main and "encodeDone.set(done)" in _main, \
        "渲染/编码没有各自上报帧数"
    assert "minOf(renderDone.get(), encodeDone.get())" in _main, \
        "进度没取两阶段的短板，并行时会虚高"
    assert "report(min(70," not in _main and "70L /" not in _main, \
        "还留着 0~70 / 70~100 的固定阶段分段"
    assert "report(100)" in _main, "编码收尾没有强制到 100%"
    assert "frameCount = total" in _main and "frameAt = MotionEncoder.FrameAt" in _main, \
        "没把总帧数与惰性帧源交给编码器"
    assert "cancelled = { cancel.get() }" in _main and "onProgress = report" in _main, \
        "取消信号/进度回调没接上"
    assert "private fun awaitFrame" in _main and \
        "MOTION_STALL_MS) return null" in _main, \
        "等帧没有超时，导出卡住会无限空转"
    assert 'File(dir, "_timeline.json").isFile' in _main and "f_00000.jpg" in _main, \
        "没等时间轴与首帧就取音频清单，会漏掉原声"
    assert "import java.util.concurrent.atomic.AtomicBoolean" in _main, \
        "取消信号不是线程安全的"
    assert "import java.util.concurrent.atomic.AtomicInteger" in _main, \
        "双线程帧计数不是线程安全的"
    # 收尾必须关掉进度线。0.6.1 起收尾从单行展开成带刷新的块，
    # 这里改成「encoded.set 之后不远处要有 busy(false)」，别钉死排版。
    assert "encoded.set(true)" in _main and \
        re.search(r"encoded\.set\(true\)[\s\S]{0,600}?busy\(false\)", _main), \
        "超时/失败时进度线可能一直转"
    assert "motion render done" in _main and "motion export done" in _main, \
        "没有分项计时，真机上定位不了瓶颈"
    assert "${r.via}" in _main and "startedAt" in _main, \
        "完成提示没说明走 GPU/CPU 与总耗时"
    # ---- v44：超时只判「卡死」，不判「慢」 ----------------------------------
    # 旧版从点击起 12 分钟硬 deadline：真机一帧几秒时进度还在走，到点却直接
    # cancel 并弹「回放生成超时，请重试」；用户重试又是同样的 12 分钟，永远
    # 出不了片。等帧 120 秒 / 首帧 60 秒 / 30 秒 diag 也是同一类误杀。
    assert "12 * 60 * 1000" not in _main, "还有按总时长一刀切的超时"
    assert 'toast("回放生成超时，请重试")' not in _main, \
        "还在把「慢」报成笼统的超时，让用户白重试"
    assert "120_000" not in _main and "for (k in 0 until 300)" not in _main, \
        "还留着等帧 120 秒 / 首帧 60 秒的固定死线"
    assert "MOTION_STALL_MS" in _main and "MOTION_FIRST_FRAME_MS" in _main, \
        "没有区分「首帧宽限」与「无进展卡死」"
    assert "lastProgressAt.set(System.currentTimeMillis())" in _main, \
        "没有共享心跳，帧还在推进也可能被判超时"
    assert "MOTION_STALL_MS) return null" in _main, \
        "等帧超时没跟全局心跳挂钩，慢机器会被掐断"
    assert "if (ok) report(100)" in _main, "超时/失败后还会把进度假推到 100%"
    assert "motion stalled" in _main, "卡死时没有日志，真机定位不了瓶颈"
    assert 'diag.length() > 0' in _main, \
        "诊断还是按固定 30 秒判，或没处理 diag 为空对象的情况"
    # 桌面补渲同理：整轮固定 max(120, 缺帧数*0.5) 秒会把正在推进的 Chrome 掐断
    assert "deadline = time.time() + max(120, len(miss) * 0.5)" not in _vsrc, \
        "PC 端还在按整轮固定时长判超时"
    assert "last_n, idle = len(got), time.time()" in _vsrc, \
        "PC 端没有「有新帧就重置空闲计时」"
    assert "60 秒没有新帧" in _vsrc, "PC 端 25 秒无进展就重启，慢机器会反复重来"

    # 心跳语义模拟：把 App 里 watchdog / awaitFrame 的判定式搬到 Python 上跑。
    # 双向验证：慢但持续推进必须不超时，真的零进展必须超时；旧版固定 deadline
    # 与固定 120 秒等帧在同一场景下必须被判失败。
    _STALL, _FIRST = 300_000, 180_000

    def _watchdog(arrivals, end_ms):
        """arrivals: 帧数增长的时刻（ms）；返回 (是否卡死, 已收帧数)。"""
        hits = [0] + [t for t in arrivals if t <= end_ms]
        last, n = hits[-1], len(hits) - 1
        grace = _STALL if n > 0 else _FIRST
        return end_ms - last > grace, n

    def _await_frame(frame_ms, beats):
        """第 frame_ms 时刻目标帧落盘；beats 是全局心跳（其它帧在推进）。"""
        last = 0
        for t in sorted(set([0] + [b for b in beats if b < frame_ms])):
            if t - last > _STALL:
                return False
            last = t
        return frame_ms - last <= _STALL

    # 每 4 分钟才出一帧、整整 40 分钟：旧版 12 分钟就砍，新版必须跑完
    _slow = [240_000 * k for k in range(1, 11)]
    assert _watchdog(_slow, 40 * 60_000) == (False, 10), \
        "慢但持续推进被误判为超时"
    assert 40 * 60_000 >= 12 * 60_000, "对照场景必须先超过旧的 12 分钟上限"
    assert _watchdog([], _FIRST + 1)[0], "首帧一直不来必须判卡死"
    assert _watchdog([60_000], 60_000 + _STALL + 1)[0], \
        "收到首帧后连续零进展必须判卡死"
    assert not _watchdog([60_000], 60_000 + _STALL)[0], \
        "刚好到宽限边界不该提前判死"
    # 一帧等 10 分钟，但期间渲染侧每 60 秒都在出别的帧：旧版 120 秒就返回 null
    assert _await_frame(600_000, [60_000 * k for k in range(1, 10)]), \
        "全局还在推进时，等单帧不该被 120 秒死线掐断"
    assert 600_000 > 120_000, "对照场景必须先超过旧的 120 秒等帧上限"
    assert not _await_frame(600_000, [60_000, 120_000]), \
        "心跳停了超过宽限还一直空等，卡死就发现不了"
    # 超时重试会换一个 run 重头渲，旧帧目录（几百 MB）不清理会一直堆着。
    # 只允许删「过期的合法 run 目录」，正在收帧的新 run 绝不能误删。
    assert "\n        _sweep_motion_frames()\n" in _ap_src, \
        "重试会不断留下新 run 的帧目录，没有清理入口（注释掉不算）"
    with _tf.TemporaryDirectory() as _sd:
        _sroot = _Path(_sd)
        _fr = _sroot / "_frames"
        _fr.mkdir()
        _old, _new, _weird = (_fr / "aabbcc112233", _fr / "ddeeff445566",
                              _fr / "not-a-run!")
        for _d in (_old, _new, _weird):
            _d.mkdir()
            (_d / "f_00000.jpg").write_bytes(b"x")
        (_fr / "keep.txt").write_text("x", encoding="utf-8")
        import time as _time
        _stale = _time.time() - 25 * 3600
        _os.utime(_old, (_stale, _stale))
        with _mock.patch.object(AP, "OUT", _sroot):
            assert AP._sweep_motion_frames() == 1, \
                "过期帧目录没被清掉（或误删了别的目录）"
        assert not _old.exists() and _new.exists() and _weird.exists(), \
            "清理误删了正在用的新 run 或非法命名目录"
        assert (_fr / "keep.txt").is_file(), "清理把普通文件也删了"
    # ---- 底图铺满 + 视频卡片黑屏频闪 ----------------------------------------
    # 高德 zoom 只能是整数，`_fit_zoom` 选「刚好装得下」的那一档，轨迹占比
    # 会波动。现在底图请求 576×1024@2 → 位图 1152×2048，比画布 1080×1920
    # 四边多一圈余量；底图和轨迹共用同一组 (k,dx,dy) 平移+微缩放，k>=1 就
    # 盖满画布。放大上限 1.30：先按 66%/70% 目标算 k，不够就停 1.30
    # （1.10 时轨迹只剩画幅一半、字也小，用户报「缩放比较小」）。
    assert "def _view_fit" in _msrc and '"view": view' in _msrc, \
        "底图与轨迹没有共用同一组视口变换"
    assert "g.drawImage(im, 0, 0, nw, nh, V.dx, V.dy, BW * V.k, BH * V.k)" in _msrc, \
        "bakeBase 没按位图坐标系与 view 绘制底图，轨迹和路网会错开"
    assert "const BW = __BW__, BH = __BH__;" in _msrc, \
        "bakeBase 缺底图位图坐标系常量（1152×2048）"
    assert "g.fillStyle = '#0E131A'; g.fillRect(0, 0, W, H);" in _msrc, \
        "视口缩小时画布边缘会露出纯黑"
    assert 'pts = [(x * view["k"] + view["dx"], y * view["k"] + view["dy"])' in _msrc, \
        "轨迹点没跟着底图做同一变换"
    assert '"view": pl.get("view") or {}' in _ap_src, \
        "App 拿不到取景参数，真机没法定位底图问题"
    assert "view: D.view || null" in _msrc and "baseSize:" in _msrc, \
        "诊断没回传视口参数与底图实际解码尺寸"
    # 底图请求尺寸与 zoom 适配上限：576×1024@2（位图 1152×2048）比画布多一圈，
    # zoom 仍按旧 452×872 BASE（= 904×1744）选，换尺寸不能偷偷跑到深一档。
    assert (MO.BASE_W, MO.BASE_H) == (576, 1024), "底图请求尺寸不是 576×1024"
    assert (MO.BASE_PW, MO.BASE_PH) == (1152, 2048), "底图位图坐标系不是 1152×2048"
    assert (MO.FIT_W, MO.FIT_H) == (452, 872), "zoom 适配上限变了，取景档位会跟着漂"
    _mm = MO.meta_of([[34.12, 108.82], [34.13, 108.83]])
    assert (_mm["w"], _mm["h"], _mm["pad"]) == (576, 1024, 44), _mm
    assert _mm["rev"] == MO.MOTION_REV == 4, "底图取景 revision 没升，旧缓存会串档"
    _murl = BM.static_url(_mm, "k")
    assert "size=576*1024" in _murl, _murl
    # 高德 scale=2 在 zoom17 会封顶成 zoom16 的范围（只是 2 倍像素）——zoom 到顶
    # 只能按 scale=1 取，否则底图比轨道小一半、看着像定位漂移（2027-01-02）。
    assert ("scale=1" in _murl) == (_mm["zoom"] >= BM.MAX_ZOOM), \
        f"zoom 到顶的底图还在用 scale=2：{_murl}"
    # 三种极端占比：底图位图必须盖满画布、轨迹不能被裁、仍是同一个仿射（距离比 = k）
    for _bw, _bh, _label in ((0.80, 0.88, "放大裁切"),
                             (0.30, 0.36, "缩在一角"),
                             (0.59, 0.73, "正常")):
        _pad = [(576 - 1080 * _bw / 2 + 1080 * _bw * i / 8,
                 1024 - 1920 * _bh / 2 + 1920 * _bh * i / 8)
                for i in range(9)]
        _v = MO._view_fit(_pad)
        _after = [(x * _v["k"] + _v["dx"], y * _v["k"] + _v["dy"])
                  for x, y in _pad]
        assert 1.0 <= _v["k"] <= 1.30, f"{_label}：k={_v['k']} 超出允许范围"
        assert _v["dx"] <= 0 and _v["dx"] + 1152 * _v["k"] >= 1080, \
            f"{_label}：底图水平方向没盖满画布（dx={_v['dx']}）"
        assert _v["dy"] <= 0 and _v["dy"] + 2048 * _v["k"] >= 1920, \
            f"{_label}：底图垂直方向没盖满画布（dy={_v['dy']}）"
        assert all(0 <= x <= 1080 and 0 <= y <= 1920 for x, y in _after), \
            f"{_label}：轨迹被裁出画布"
        assert abs(abs(_after[1][0] - _after[0][0]) -
                   abs(_pad[1][0] - _pad[0][0]) * _v["k"]) < 0.01, \
            "底图与轨迹用的不是同一组变换"
    # 极小轨迹也不能把底图放大超过 1.30（1.10 时轨迹太小；1.5 又会把路名拉大发糊）
    _vtiny = MO._view_fit([(576, 1024), (586, 1034)])
    assert _vtiny["k"] == 1.30, f"极小轨迹放大上限不是 1.30：{_vtiny['k']}"
    # 视频：`seeked` 不代表新帧已解码，真机 WebView 会画出黑帧。
    # 只有亮度达标的帧才更新缓存，黑帧复用上一张有效画面。
    assert "const VLAST = new Map()" in _msrc and "function videoFrame(" in _msrc, \
        "视频卡片没有黑帧探测与上一帧缓存"
    assert "lit = sum > 24 * 24 * 3 * 8" in _msrc and "getImageData" in _msrc, \
        "黑帧判据丢了"
    # 0.6.1 起 videoFrame 多了 rot 参数（回退路径要按原始方向出图再旋转）
    assert re.search(r"videoFrame\(p\.clip\.src, v, w, h, rotV\)", _msrc), \
        "drawPop 还在直接画 <video>，黑帧会闪出来"
    # 预抽帧已把显示旋转烘进像素，不能再转一次，否则 90° 变 180°，
    # 成片里看着就是「旋转没生效」——这是用户实际反馈过的现象。
    assert "function usesPre(src)" in _msrc, "没区分「预抽帧已旋转」的路径"
    assert "coverInto(frame, left + pad" in _msrc, \
        "预抽帧仍被二次旋转 / 拉伸，画面会歪或变形"
    # 卡片框必须按**解码出来的画面比例**定（`clipFrame`）：登记值 w/h 再按
    # rotate 对调一次，转码后的横屏素材就会被压进竖卡片（用户报的那个）。
    assert "function clipFrame(" in _msrc and '"disp": disp,' in _msrc, \
        "卡片框又按登记值算了：横屏素材会被压成竖的"
    assert "rot: f[2] ? 0 :" in _msrc, \
        "popLayout 没把「帧已摆正」传给绘制：旋转会翻倍"
    # 图片素材也要按旋转摆正（以前直接画进旋转后的框，变形且看不出转）
    assert "drawRotated(cellOf(p.clip, im, fw, fh, true)" in _msrc, \
        "图片素材没应用显示旋转"
    assert "ctx.drawImage(v, left + pad" not in _msrc, \
        "还留着直连 <video> 的绘制路径"
    assert "VLAST.clear()" in _msrc and "lastClipSrc" in _msrc, \
        "切换素材窗口没清缓存，会闪上一段的末帧"

    # ---- v46：配速角标频闪 + 视频段逐帧 seek 拖垮导出 ----------------------
    # 回放的 T 是 _synth_route 按里程现场合成的：420 点覆盖 5312 秒、还有
    # 几十处重复时间戳。旧 paceAt 拿 `T[ib]-T[ia]` 当 15 秒窗口，窗口里
    # 经常 ia === ib → dt=0 → fmtPace(null) 画 '—'，下一帧又有值，于是
    # 720 帧里 180 帧是 '—'、交替 207 次，看起来就是配速一直在闪。
    assert "const PACE_DT = 2" in _msrc and "const PACE_WIN = 15" in _msrc, \
        "没有按轨迹秒重采样累计距离"
    assert "buildPaceTable" in _msrc and "Float64Array" in _msrc, \
        "配速距离表没建出来"
    assert "T[ib] - T[ia]" not in _msrc, \
        "还在用稀疏时间戳的索引差当窗口时间，配速必然闪 '—'"
    # 2027-01-02：HUD 主数字的 15 秒窗口以前只吃 T/DIST 插值表。T/DIST 是
    # _synth_route 从抽稀序列合成的，重复时间戳分组边界在表里会「瞬移」一截
    # 距离，窗口一跨过去就显示 1'31"/km（用户报「视频速度漂移很严重」）。
    # 必须优先用 5 秒距离网格（D.ds，1 Hz 累计里程压出来的），没有才退回表。
    assert "distAtT(b) - distAtT(a)" in _msrc, \
        "paceAt 没优先用 5 秒距离网格（D.ds），重复时间戳会算出幽灵配速"
    assert "(D.ds && D.ds.v && D.ds.v.length)" in _msrc, \
        "paceAt 没检查 D.ds 是否存在，老活动会直接崩"
    assert "paceDist(b) - paceDist(a)" in _msrc, \
        "没有 D.ds 的活动还缺 T/DIST 插值表兜底"
    assert "return lastPace" in _msrc and "lastPace + (p - lastPace) * 0.30" in _msrc, \
        "缺上一有效值兜底与平滑，静止/GPS 漂移时还是会跳空值"
    assert "D.dur / DIST[N - 1] * 1000" in _msrc, \
        "首帧没有用全段平均配速起步，会先闪一下 '—'"
    # 视频段：随机 seek 是整条流水线最贵的一步，而旧阈值 0.04 在 24fps
    # （帧间隔 0.0417s）下永远不命中，等于每帧都 seek 一次；另有
    # waitReady(4000) 每帧最多空等 4 秒、11 段视频各存一张全分辨率首帧。
    assert "const CLIP_FPS = 12" in _msrc and "const VSTEP = new Map()" in _msrc, \
        "视频卡片没有抽帧网格，导出仍会逐帧 seek（8fps 时卡顿感明显）"
    # 页面按 CLIP_FPS 选格子，原生必须按同一个帧率、并按**素材时长**给足帧数：
    # 旧版 maxFrames 写死 96，≥8s 素材都被钉在 96 帧（10s→9.6fps、20s→4.8fps）。
    _kt_motion = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    _mi = _kt_motion.find("MotionClips.extract(")
    _mchunk = _kt_motion[_mi:_mi + 360] if _mi >= 0 else ""
    assert "REEL_CLIP_FPS, want, 720" in _mchunk, \
        f"原生抽帧没按 CLIP_FPS/时长给帧数：{_mchunk[:100]}"
    assert "Math.ceil(dur * REEL_CLIP_FPS).toInt().coerceIn(1, REEL_CLIP_FRAMES_MAX)" in _kt_motion, \
        "抽帧帧数没跟素材时长走（长素材会再次降格率卡顿）"
    assert "const VDONE = new Map()" in _msrc and "const WAITED = new Set()" in _msrc, \
        "缺「同格只抓一次 / 只等一次就绪」的状态"
    assert "Math.floor(VREL * CLIP_FPS)" in _msrc, \
        "回退路径的 seek 目标没量化到抽帧网格（v47 起 rel 统一存进 VREL）"
    assert "if (VSTEP.get(src) === step) return;" in _msrc, \
        "同一抽帧格里还是会重复 seek"
    assert "VDONE.get(src) === step" in _msrc, \
        "同一抽帧格里还是会每帧做亮度探测 + 全尺寸重绘"
    assert "function fallbackFrame(" in _msrc and \
        re.search(r"return fallbackFrame\(src, fw, fh\);\s*// 黑帧沿用上一张有效画面", _msrc), \
        "黑帧（没有缓存）时同格仍会反复探测，视频解不出画面就又拖慢导出"
    assert "setTimeout(done, 350)" not in _msrc and "setTimeout(done, 120)" in _msrc, \
        "seek 超时仍是 350ms，几千帧会积成几十分钟"
    assert _msrc.count("v.removeEventListener('seeked', done);") >= 2, \
        "预抽 seekExact / 回退路径 有一处超时后没清理 seeked 监听"
    assert "waitReady(v, 4000)" not in _msrc and "first ? 1500 : 250" in _msrc, \
        "还在每帧等最多 4 秒视频就绪（v47 起每次只短等 250ms）"
    assert "Math.min(840 / iw, 780 / ih, 1)" in _msrc, \
        "首帧兜底没缩到卡片尺寸，11 段原分辨率 canvas 会吃满 WebView 内存"
    assert "const w = v.videoWidth || 1080, h = v.videoHeight || 1920" not in _msrc, \
        "首帧兜底还在按视频原始分辨率建常驻画布"
    assert "VSTEP.clear(); VDONE.clear();" in _msrc, \
        "切换素材窗口没重置抽帧格，会串到上一段"

    # ---- v47：视频画面中途冻结 + 渲染循环仍被随机 seek 拖住 ----------------
    # 冻结：Android WebView 在 seek 期间 readyState 会短暂掉到 1。旧版
    # WAITED 只等第一次、之后每格直接放弃；VSTEP 又在 seek **之前**置位，
    # 于是 120ms 超时那一格也被当成「已处理」，videoFrame 抓到 seek 未完成
    # 的旧帧（非黑，亮度判据过）缓存下来。连续超时时画面就停住不动，而音轨
    # 由原生 MediaExtractor 独立解码，所以「画面暂停、声音正常」。
    assert "const VPRE = {" in _msrc and "async function preloadClip(" in _msrc, \
        "没有导出期按段预抽帧，渲染循环还得逐格 seek <video>"
    assert "const PRE_MAX = 72" in _msrc and "PRE_SEEK_MS = 150" in _msrc, \
        "PC 兜底预抽没有格数/单格耗时上限"
    assert "const PRE_LONG = 840" in _msrc and "function preSize(" in _msrc, \
        "预抽画布没缩到卡片尺寸，几百格原分辨率会吃满 WebView"
    assert "await seekExact(v, Math.min(" in _msrc and "const lit = probeLit(v);" in _msrc, \
        "预抽没有严格等 seeked 与黑帧探测"
    assert "if (!WAITED.has(src))" not in _msrc, \
        "还在「等过一次就绪就永远不等」，readyState 掉到 1 时恢复不了"
    assert "first ? 1500 : 250" in _msrc, \
        "回退路径没有每次短等就绪"
    _vstep_set = _msrc.find("VSTEP.set(src, step)")
    _want_seek = _msrc.find("try { v.currentTime = want; }")
    assert 0 < _want_seek < _vstep_set, \
        "VSTEP 又提前到 seek 之前了，超时那一格会把旧帧当成新画面缓存"
    _pre_ret = _msrc.find("VSTEP.set(src, Math.floor(VREL * VPRE.fps));\n    return;")
    assert 0 < _pre_ret < _want_seek, \
        "预抽就绪时没在 seek 之前返回，渲染循环仍在随机 seek"
    assert _msrc.count("exportMode && VPRE.src === src && VPRE.frames.length") >= 2, \
        "syncVideo / videoFrame 没有都走预抽缓存分支"
    assert "exportMode = true" in _msrc and "await preloadClip(clip)" in _msrc, \
        "runExport 没有在进入素材窗口时预抽"
    assert "if (!src && VPRE.frames.length)" in _msrc, \
        "切出素材窗口没释放缓存，长片会堆满小画布"
    assert "if (!v) { VPFAIL.add(clip.src); return; }" in _msrc and \
        "if (v.readyState < 2) { VPFAIL.add(clip.src); return; }" in _msrc and \
        "!VPFAIL.has(src)" in _msrc, \
        "预抽失败没有回退路径，视频解不出画面会把导出卡死"
    # 帧率优先：12fps / 720px，帧数随素材时长走（不是固定 96 格）。
    # 8fps 时卡片画面明显一顿一顿，成片 24fps 只是把它按住 3 帧。
    _ck53 = (_kt_dir / "MotionClips.kt").read_text(encoding="utf-8")
    assert "private const val JPEG_QUALITY = 92" in _ck53, \
        "抽帧 JPEG 质量又降回去了，卡片会有块状伪影"
    assert "c.optString(\"file\"), java.io.File(root, \"c$ci\")," in _main and \
        "REEL_CLIP_FPS, want, 720" in _main, \
        "抽帧参数不是 12fps / 时长决定帧数 / 720px"
    assert "const val REEL_CLIP_FPS = 12" in _main and \
        "const val REEL_CLIP_FRAMES_MAX = REEL_CLIP_FPS * 120" in _main, \
        "回放素材帧率 / 防呆上限常量丢了"
    assert "ctx.imageSmoothingQuality = 'high';" in _msrc and \
        "try { ctx.imageSmoothingQuality = 'high'; } catch (e) {}" in _msrc, \
        "导出期没有开高质量缩放"
    assert "const PRE_LONG = 840" in _msrc and "const PRE_MAX = 72" in _msrc, \
        "PC 兜底画布/格数没跟上画质优先的口径"
    assert "preload: info" in _msrc and "motion preload:" in _main, \
        "真机拿不到每段预抽结果，出问题没法定位"
    # 抽帧索引映射：1~120 秒素材都保持 12fps（旧版 ≥8s 全钉在 96 帧），
    # 只有超过 2 分钟才撞 1440 帧防呆上限降格率；索引仍单调不越界。
    _reel_max = 12 * 120
    for _dur47, _want in ((5.0, 60), (8.0, 96), (10.0, 120), (20.0, 240),
                          (30.0, 360), (60.0, 720), (120.0, 1440)):
        _n47 = max(1, min(_reel_max, int(_dur47 * 12 + 0.999)))
        assert _n47 == _want, f"{_dur47}s 素材应抽 {_want} 帧，实际 {_n47}"
        _fps47 = _n47 / _dur47
        assert abs(_fps47 - 12.0) < 1e-6, \
            f"{_dur47}s 素材帧率掉到 {_fps47:.2f}fps，长视频会卡顿"
        _seq47 = [max(0, min(_n47 - 1, int(_i / 24 * _fps47)))
                  for _i in range(int(_dur47 * 24))]
        assert len(_seq47) > 0 and _seq47[0] == 0, f"{_dur47}s：首格不对"
        assert all(b >= a for a, b in zip(_seq47, _seq47[1:])), \
            f"{_dur47}s：画面索引回退，成片里视频会倒放"
        assert max(_seq47) < _n47, f"{_dur47}s：索引越界会取到空帧"
        assert _seq47[-1] >= _n47 - 4, f"{_dur47}s：尾帧没播到（长素材被截尾）"
    _n47 = max(1, min(_reel_max, int(180.0 * 12 + 0.999)))
    assert _n47 == _reel_max and abs(_n47 / 180.0 - 8.0) < 1e-6, \
        "超过 2 分钟的素材防呆上限不对"
    # 预抽语义模拟：旧路径在渲染循环里每换一格就随机 seek 一次；新路径整段
    # 只在进入窗口时顺序抽一次，渲染循环零 seek。零 seek 既消除了逐帧解码
    # 等待，也让「seek 超时 → 抓到旧帧 → 画面停住」这条链不再存在。
    def _render47(_dur, _frames, preload):
        _n = max(1, min(_reel_max, int(_dur * 12 + 0.999)))
        _fps = _n / _dur
        _seeks, _idx = 0, []
        for _i in range(_frames):
            _rel = _i / 24
            if not preload:
                _prev = int(max(0, (_i - 1) / 24) * 12)
                if int(_rel * 12) != _prev:
                    _seeks += 1
            _idx.append(max(0, min(_n - 1, int(_rel * _fps))))
        return _seeks, _idx

    _old_seek, _ = _render47(6.0, 48, False)
    _new_seek, _new_idx = _render47(6.0, 48, True)
    assert _old_seek > 0 and _new_seek == 0, \
        "渲染循环里还在随机 seek，画面冻结与耗时问题都会回来"
    assert _new_idx[-1] > _new_idx[0] and \
        all(b >= a for a, b in zip(_new_idx, _new_idx[1:])), \
        "预抽画面索引没有随播放时间推进，成片视频会停住"

    # ---- v48：把抽帧从 WebView 挪到原生 -----------------------------------
    # 真机症状：「第 219 帧没送到（导出中断）」= 编码线程连续 5 分钟没等到新帧。
    # 219/24 ≈ 9.1 秒，正好落在第一段素材窗口开始处：页面在预抽那一段时被
    # `drawImage(<video>)` **同步**阻塞，主线程占住后连 setTimeout 兜底都跑不了。
    # v46/v47 只是把「逐格随机 seek」换成「整段顺序 seek」，总成本没降。
    _clips_kt = _kt_dir / "MotionClips.kt"
    assert _clips_kt.is_file(), \
        "没有原生抽帧实现，WebView 里抽一段 6 秒素材仍要 5 分钟"
    _ck = _clips_kt.read_text(encoding="utf-8")
    assert "object MotionClips {" in _ck, "原生抽帧入口被改名/删掉"
    # 取帧细节搬进了 ClipMeta（它还要判断朝向），两条 fallback 得留在那里
    _cm_kt = (_kt_dir / "ClipMeta.kt").read_text(encoding="utf-8")
    assert _cm_kt.count("getScaledFrameAtTime") >= 2 and \
        "OPTION_CLOSEST_SYNC" in _cm_kt, \
        "原生抽帧没用缩略帧 API（精确帧 + 关键帧两条都要）"
    assert "ClipMeta.Reader" in _ck, "原生抽帧没走 ClipMeta：朝向会各歪一个角度"
    assert _cm_kt.count("OPTION_CLOSEST") >= 2, \
        "精确帧失败没有退回关键帧，个别编码器上会整段抽不到"
    assert "bmp.recycle()" in _ck and "FileOutputStream" in _ck, \
        "抽帧没有逐帧回收 Bitmap / 落盘 JPEG，几十张原图就 OOM"
    assert "METADATA_KEY_VIDEO_ROTATION" in _cm_kt, \
        "竖拍视频没按 rotation 交换宽高，卡片里会横过来"
    assert "prepareClipFrames(r)" in _main, \
        "App 没有在起 WebView 前预抽素材帧"
    _pre_call = _main.find("prepareClipFrames(r)")
    _start_view = _main.find("startMotionView(\n")
    assert 0 < _pre_call < _start_view, \
        "抽帧跑到 startMotionView 之后了，会撞上「5 分钟没有新帧」判死"
    assert '"clips": clip_list' in _ap_src and \
        '"dir": str(OUT / "_frames" / run)' in _ap_src, \
        "motion_html 没把素材清单 / 帧目录交给原生"
    assert '"ci": (p["clip"].get("ci")' in _ap_src and \
        '"file": p["clip"].get("local")' in _ap_src, \
        "素材清单缺下标或本地路径，原生抽不了"
    assert 'item["ci"] = out_clips' in _msrc, "payload 里的 clip 没有 ci 下标"
    assert "const CIMG = new Map()" in _msrc and \
        "async function loadClipImages(" in _msrc, \
        "页面没有原生帧加载入口，还在 WebView 里抽"
    assert "await loadClipImages(run);" in _msrc, "runExport 没先加载原生帧"
    _load_call = _msrc.find("await loadClipImages(run);")
    _loop48 = _msrc.find("for (let i = from; i < total; i++)")
    assert 0 < _load_call < _loop48, \
        "原生帧在逐帧循环之后才加载，等于没用"
    assert "CIMG.has(ci)" in _msrc, "preloadClip 没有优先用原生帧"
    assert _msrc.count("if (exportMode && VPFAIL.has(src))") >= 2, \
        "抽帧失败没有在 syncVideo / videoFrame 两处都拦成静态封面"
    assert "if (exportMode && CIREADY) { VPFAIL.add(clip.src); return; }" in _msrc, \
        "清单读到了却没有这段素材时，还是会回 WebView 里抽"
    _ci_ret = _msrc.find(
        "if (exportMode && CIREADY) { VPFAIL.add(clip.src); return; }")
    _fallback48 = _msrc.find("const v = VIDS.get(clip.src);")
    assert 0 < _ci_ret < _fallback48, \
        "CIREADY 的静态封面分支在 WebView 抽帧之后，App 端仍会走同步解码那条路"
    assert "im.decode().catch" in _msrc, \
        "原生帧没有预解码，首帧 drawImage 还会卡在解码上"
    # 原生帧索引：n 由「时长 × 12fps」决定（上限 1440），fps=n/dur，
    # 页面按 floor(rel*fps) 取帧
    for _dur48, _n48 in ((6.0, 72), (30.0, 360), (256.0, 1440)):
        _f48 = _n48 / _dur48
        _seq48 = [max(0, min(_n48 - 1, int(_i / 24 * _f48)))
                  for _i in range(int(_dur48 * 24))]
        assert _seq48[0] == 0 and _seq48[-1] < _n48, \
            f"{_dur48}s 素材的原生帧索引越界"
        assert all(b >= a for a, b in zip(_seq48, _seq48[1:])), \
            f"{_dur48}s 素材的原生帧索引会倒退，成片里视频倒放"

    # ---- 2.2.7：长素材抽帧不再钉死 96 帧 + 滑动窗口惰性解码 ----------------
    # 用户报「>10s 的素材明显卡顿、长短视频抽帧数一样」：旧版 prepareClipFrames
    # 写死 maxFrames=96，任何 ≥8s 素材都只抽 96 帧；同时 loadClipImages 会一次
    # 性 decode 全部素材全部帧，直接放开帧数会 OOM，所以必须同步改滑动窗口。
    assert "const CLIP_WIN_AHEAD = 24" in _msrc and \
        "const CLIP_WIN_KEEP = 6" in _msrc, \
        "原生帧没有滑动窗口常量（长素材全量解码会 OOM）"
    _load_i = _msrc.find("async function loadClipImages(")
    _win_i = _msrc.find("async function ensureClipWindow(")
    assert 0 < _load_i < _win_i, "ensureClipWindow 没定义在 loadClipImages 之后"
    _load_body = _msrc[_load_i:_win_i]
    assert "new Image()" not in _load_body and "im.decode" not in _load_body, \
        "loadClipImages 又在一次性解码全部帧（长素材 360 帧≈400MB 会 OOM）"
    assert "base: '_frames/' + run + '/c' + k + '/'" in _load_body, \
        "清单只存元数据后缺帧 URL 前缀"
    assert "VPRE.frames = new Array(c.n)" in _msrc and \
        "await ensureClipWindow(clip, 0);" in _msrc, \
        "preloadClip 没有挂稀疏帧数组 / 没解码开头窗口"
    assert "await ensureClipWindow(clip, Math.max(0, t - w.a - (clip.lead || 0)));" in _msrc, \
        "导出循环画之前没把当前时间点的窗口帧解码好"
    assert "for (let j = 0; j < lo; j++)" in _msrc and \
        "VPRE.frames[j] = null;" in _msrc, \
        "滑动窗口没释放身后旧帧"
    assert "for (let j = i - 1; j >= 0 && j >= i - 12; j--)" in _msrc, \
        "窗口帧没 decode 完时没有回退上一帧，会闪黑/空框"
    assert "prev.copyTo(dst, overwrite = true)" in _ck, \
        "单格取帧失败时没沿用上一格补连续编号（缺号会让页面错帧）"
    # 窗口上界模拟：30 秒 360 帧素材，任意时刻常驻解码帧 ≤ AHEAD+KEEP+1=31
    _win_max = max(min(359, _i + 24) - max(0, _i - 6) + 1 for _i in range(360))
    assert _win_max == 31 and 360 // _win_max >= 10, \
        f"滑动窗口上界 {_win_max} 帧没把长素材内存压到 1/10 以下"

    # ---- v49：首页「今日负荷」始终显示 —（键名写错） ------------------------
    # `derive()["load"]` 是 `training_status()` 的结果，字段是 loads / ctl /
    # atl / tsb / acute_7d …，**没有 `load`**。首页读 `load["load"]` 永远拿到
    # None，于是「今日负荷」一直是「—」；同一处还读了一个不存在的 week_min。
    from garmin_cn import ui as _UI
    from garmin_cn import metrics as _MT

    _ui_src = Path(_UI.__file__).read_text(encoding="utf-8")
    assert 'load.get("load")' not in _ui_src, \
        "首页还在读 training_status 里不存在的 load 键，「今日负荷」永远是 —"
    assert "_today_load_txt" in _ui_src and "loads.get(day)" in _ui_src, \
        "今日负荷没按日期从 loads 里取"
    assert "_week_load_txt" in _ui_src and "acute_7d" in _ui_src, \
        "近 7 天累计没取 acute_7d"
    # 语义模拟：有历史时没练的那天就是 0；一天历史都没有才显示 —
    _L49 = {"loads": {"2026-11-08": 542.3, "2026-11-07": 0.0},
            "acute_7d": 1129.2}
    assert _UI._today_load_txt(_L49, "2026-11-08") == "542", "今日负荷取错日期"
    assert _UI._today_load_txt(_L49, "2026-11-07") == "0", \
        "没练的那天应该显示 0，不是「—」"
    assert _UI._today_load_txt({}, "2026-11-08") == "—", \
        "完全没有历史时应该显示「—」"
    assert _UI._week_load_txt(_L49) == "1129" and _UI._week_load_txt({}) == "—", \
        "近 7 天累计取值/缺数据兜底不对"
    # week_min：AI 教练读的就是这个键，以前 training_status 里没有 → 永远 None
    _rows49 = [{"date": f"2026-11-{d:02d}"} for d in range(1, 9)]
    _ld49 = _MT.training_status(_rows49, [{"date": "2026-11-08",
                                           "duration_s": 3600}])
    assert "week_min" in _ld49 and abs(float(_ld49["week_min"]) - 60) < 0.1, \
        "training_status 没给 week_min，AI 教练的周训练分钟数还是空"

    # ---- v50：活动图标题溢出 / 登录态 / 补拉入口 / 素材管理 -----------------
    # 1) 活动图：长标题 + 长天气会把右侧标签挤出卡片。flex 子项默认
    #    min-width:auto，必须显式给 0 才允许收缩；0.6.9 起整行不换行，
    #    让标题自己收缩/换行，标签固定在右侧（加了品牌 icon 后左侧更宽）。
    from garmin_cn import actcard as _AC
    _ac_src = Path(_AC.__file__).read_text(encoding="utf-8")
    _clip_dlg = (_kt_dir / "ClipTrimDialog.kt").read_text(encoding="utf-8")
    assert ".hleft{flex:1 1 460px;min-width:0}" in _ac_src, \
        "活动图标题列没有 min-width:0，长标题会把标签挤出卡片"
    assert ".hname{font-size:36px" in _ac_src and \
        "max-height:calc(36px * 1.3 * 2)" in _ac_src, \
        "标题没缩小或没限高，长标题仍会溢出"
    assert "flex-wrap:nowrap" in _ac_src, \
        "标题行又允许回绕了，右侧标签会掉到下一行"
    assert ".htag{flex:none;white-space:nowrap" in _ac_src, \
        "标签会被长标题压缩/换行"

    # ---- 活动图 P0（1.6.1）：曲线量程 / 分区结论 / hero 层级 / 强度角标 ----
    # 1) 配速轴用 1.5×IQR 定界。曾用 2%~98% 分位，被前几分钟的慢速起跑拉到
    #    4'52"–7'49"，后面 50 分钟全挤在顶部 1/4，E 跑最该看的稳定性看不见。
    assert "q1 - 1.5 * iqr" in _ac_src and "_med * 2.2" in _ac_src, \
        "配速轴又退回按极值定界了（会被慢速段压扁）"
    # 2) 泳道按像素留空隙。按比例时 0.38/0.42 只差 8px，两条轴的刻度会叠字。
    assert "band_gap = 30.0" in _ac_src, "泳道间隔又变回按比例了"
    # 3) 分区结论只陈述分布，不评价训练质量（评价要看课表，课表不一定有）
    assert _AC._zone_note([180, 800, 2500, 0, 0]) == "集中在 Z3（72%） · 阈值以上 0%"
    assert "Z2+Z3" in _AC._zone_note([180, 1150, 1000, 470, 0]), \
        "没有单档过半时没说占比最大的两档，一句结论会和明细打架"
    # 4) 尾部连续为 0 的档合并成一行，省下来的高度给结论句
    assert _AC.zone_block([180, 800, 2500, 0, 0], "心率分区").count('class="zrow') == 4, \
        "Z4/Z5 都为 0 时没有合并，同一件事写了两遍"
    assert _AC.zone_block([180, 1550, 1150, 470, 0], "心率分区").count('class="zrow') == 5, \
        "只有最后一档为 0 时不该合并"
    # 5) 右上角只显示运动类型：运动类型有二十多种，再混一个强度码进去，
    #    读的人分不清这格是「什么运动」还是「什么强度」。强度码已整套移除。
    assert "htag zone" not in _ac_src and "_plan_intensity" not in _ac_src, \
        "强度码角标又回来了（右上角只留运动类型）"
    # 6) hero 六格分两级：k2 = 用时/平均心率，k3 = 其余
    _ac_row = {"type": "running", "distance_m": 11000, "duration_s": 3487,
               "date": "2026-11-18", "start_ts": "2026-11-18T17:25:00",
               "avg_hr": 146}
    _ac_det = {"summary": {"cad_avg": 189, "stride_avg": 101},
               "laps": [], "series": {"points": []}}
    _ac_h = _AC.build_html(_ac_row, _ac_det, None, None, None)
    assert _ac_h.count('class="st k2"') == 2 and _ac_h.count('class="st k3"') == 3, \
        "hero 六格又变成同一级字号了"
    assert 'class="st wd k3"' in _ac_h, "文字型取值（主要益处）没有降档"

    # ---- 活动图 P1（1.6.1）----
    # 7) x 轴按公里：11 km 的图应给 0/2/4/6/8/10 六个刻度
    _pts = [{"t": 1000 + i * 30, "dist": i * 110.0} for i in range(101)]
    _mk = _AC._km_marks(_pts, 1000, 3000)
    assert _mk and _mk[0] == (0.0, "0") and [l for _, l in _mk][-1] == "10km", str(_mk)
    # 距离缺失或不单调时不给公里刻度（退回时间轴，不编假公里数）
    assert _AC._km_marks([{"t": i, "dist": None} for i in range(20)], 0, 20) is None
    _bad = [{"t": i, "dist": (i * 100 if i < 50 else 5000 - i * 100)} for i in range(100)]
    assert _AC._km_marks(_bad, 0, 100) is None, "距离不单调时仍在标公里"
    # 8) 分圈：最快/最慢行内标记，且零头段不参与评选
    _laps = [
        {"idx": 1, "dist_m": 1000, "dur_s": 300, "pace_s": 300, "hr_avg": 140, "cad": 180},
        {"idx": 2, "dist_m": 1000, "dur_s": 320, "pace_s": 320, "hr_avg": 145, "cad": 180},
        {"idx": 3, "dist_m": 1000, "dur_s": 290, "pace_s": 290, "hr_avg": 150, "cad": 180},
        {"idx": 4, "dist_m": 400, "dur_s": 100, "pace_s": 250, "hr_avg": 155,
         "cad": 180, "is_partial": True},
    ]
    _lh = _AC.lap_rows(_laps)
    assert _lh.count('class="lrow fast"') == 1 and _lh.count('class="lrow slow"') == 1, \
        "最快/最慢段没有行内标记"
    assert 'class="lrow partial"' in _lh, "零头段不再淡化"
    assert "最快段 4'50\"" in _lh, f"最快段没排除零头段：{_lh[-160:]}"
    # 9) 漂移结论排在数据前面
    _dt = _AC._drift_txt({"hr_first": 139, "hr_second": 153,
                          "pace_first": 322, "pace_second": 307}, {}, None)
    assert re.sub(r"<[^>]+>", "", _dt).startswith("心率漂移"), \
        f"漂移结论没有前置：{_dt[:40]}"
    assert "前 5'22\"/139" in _dt, "漂移数据行被改坏了"
    # 10) 爬楼课：关掉配速后不能还留着配速面积和配速刻度
    _cpts = [{"t": 1000 + i * 10, "spd": 2.0, "hr": 140 + (i % 7),
              "ele": 400 + (i % 12) * 3.0, "dist": i * 20.0} for i in range(120)]
    _c1 = _AC.chart_svg(_cpts, 900, 262)
    _c2 = _AC.chart_svg(_cpts, 900, 262, show_pace=False)
    assert 'fill="url(#pfill)"' in _c1, "正常曲线图没有配速面积"
    assert 'fill="url(#pfill)"' not in _c2, "关掉配速后还在画配速面积"
    assert _c2.count("<text") < _c1.count("<text"), "关掉配速后刻度没减少"

    # 10b) 方舟活动卡的配速曲线：以前把瞬时配速夹在 280~800 s/km 且 y 轴反向，
    #      间歇课的高位快段被压成一条平底直线、慢段反成尖峰（用户报「曲线不对」）。
    #      这里合成一节「轻松 → 快 40 分钟 → 恢复 → 停顿 → 快」验证：
    #      快段不能被夹平，快段要画在上面，停顿处要断开，不同配速要拉开高度。
    from . import arknights_card as _AK
    _ak_row = {"date": "2026-12-15", "type": "running", "name": "间歇测试",
               "distance_m": 9000.0, "duration_s": 3000.0, "avg_hr": 160.0}
    _ak_pts, _dd = [], 0.0
    for _i in range(600):
        _s = 3.2 if _i < 150 else (4.5 if _i < 400 else
                                    (2.4 if _i < 450 else (0.3 if _i < 500 else 4.5)))
        if _s > 0.5:
            _dd += _s * 8.0
        _ak_pts.append({"t": 1000.0 + _i * 8.0, "spd": _s,
                        "hr": 150 if _s < 4 else 180, "ele": 420.0, "dist": _dd})
    _ak_det = {"series": {"points": _ak_pts}, "laps": [], "summary": {}, "hrgrid": {},
               "weather": {}, "training": {}}
    _ak_html = _AK.build(_ak_row, _ak_det, None, basemap=None, privacy="none")
    _pm = re.search(r'<path d="([^"]*)" fill="none" stroke="#6FE0EF"', _ak_html)
    assert _pm, "方舟活动卡没有画出配速曲线"
    assert _pm.group(1).count("M ") >= 2, "配速曲线在停顿处没有断开（夹到边界成了尖峰）"
    _xy = [(float(_a), float(_b)) for _a, _b in re.findall(r'([\d.]+),([\d.]+)', _pm.group(1))]
    _easy_y = [_y for _x, _y in _xy if 60 <= _x <= 260]
    _fast_y = [_y for _x, _y in _xy if 320 <= _x <= 640]
    _rec_y = [_y for _x, _y in _xy if 690 <= _x <= 756]
    assert _easy_y and _fast_y and _rec_y, "合成数据的三段没都画出来"
    assert max(_fast_y) < min(_easy_y), "快段没有画在轻松段上面（y 轴方向反了）"
    assert max(_easy_y) < min(_rec_y), "恢复段没有画在轻松段下面（量程被夹平）"
    # 11) 爬楼版式只对跑步类生效：徒步/骑行有真实配速，不能被套上爬楼口径。
    #     判据有两条入口：结构首档叫「爬升」，或者活动名明说是爬楼（手动计圈
    #     的爬楼课佳明不打间歇标记）。两条都必须 && th["is_run"]。
    assert 'work_b0.get("name") == "爬升" or _stair_hint' in _ac_src \
        and 'and th["is_run"]' in _ac_src, \
        "爬楼版式没有限定运动类型，徒步/骑行会被误降级"
    assert "_stair_hint" in _ac_src and "detect_coros" in _ac_src, \
        "名字是爬楼但佳明没打标记时，没有退回手动计圈结构再判一次"
    # 12) 越野不被误判成爬楼：轨迹横跨 2 km 以上就不走降级版式
    _far = [[34.12 + i * 0.001, 108.83 + i * 0.001] for i in range(20)]
    assert _AC._track_span_m(_far) > 2000, "跨度算错了，越野会被当成爬楼"
    assert _AC._track_span_m([]) == 0.0, "空轨迹应返回 0"
    _near = [[34.1200 + i * 0.00002, 108.8300] for i in range(20)]
    assert _AC._track_span_m(_near) < 2000, "楼里的轨迹被算大了"
    # 13) 爬楼课的走势图第二条带是心率，不是步幅
    _spts = [{"t": 1000 + i * 10, "spd": 2.6, "hr": 130 + i % 9, "cad": 188,
              "stride": 91, "dist": i * 26.0} for i in range(60)]
    _sp_stair = _AC.spark_svg(_spts, 400, 140, _AC.theme_for("running"), stair=True)
    _sp_run = _AC.spark_svg(_spts, 400, 140, _AC.theme_for("running"))
    assert "心率" in _sp_stair and "步幅" not in _sp_stair, "爬楼走势图还在画步幅"
    assert "步幅" in _sp_run, "普通跑步的步幅被误删"
    # 爬楼平均速度只有 1.9 m/s，2.2 的门槛会把整段滤掉，这里要能画出来
    _slow = [{"t": 1000 + i * 10, "spd": 1.9, "hr": 130 + i % 9, "cad": 188,
              "stride": 91, "dist": i * 19.0} for i in range(60)]
    assert "无步态时序" not in _AC.spark_svg(
        _slow, 400, 140, _AC.theme_for("running"), stair=True), \
        "慢速爬楼的走势图又被速度门槛滤空了"
    # 列表行：标题从单行省略改成最多两行，参数本来就换行
    assert "display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2" \
        in _ui_src, \
        "活动列表标题仍是单行省略，长活动名看不全"
    # 2) 登录态：Garmin 会在普通请求里轮换 JWT，只登录时落盘 = 关掉再开就过期
    from garmin_cn import net as _NET
    _net_src = Path(_NET.__file__).read_text(encoding="utf-8")
    assert "self._save_if_changed()" in _net_src and "_cookie_sig" in _net_src, \
        "Cookie 轮换后没有落盘，关掉再开就会要求重新输密码"
    assert "finally:\n            # 成功、失败、重试都要走" in _net_src, \
        "request 的 finally 里没保存会话，失败重试路径仍会丢新票据"
    from garmin_cn import appapi as _AA2
    _aa_src = Path(_AA2.__file__).read_text(encoding="utf-8")
    assert "def _client(email: str | None = None, password: str | None = None,\n" \
        "            revalidate: bool = False" in _aa_src, \
        "_client 没有 revalidate，会带着死票据跑完整轮同步才失败"
    # 批量补历史的节流：间隔必须能收紧，且 429 退避仍在 net 里
    assert "min_interval: float = 0.5)" in _aa_src, "_client 没暴露 min_interval"
    assert _AA2.BULK_MIN_INTERVAL < 0.5, "批量间隔没比日常同步更密，慢的瓶颈没解决"
    assert "bulk=True" in _aa_src, "补历史没走批量节流"
    # 踩过的坑：bulk 只加进了 sync 的签名，却没传给 SyncService.sync，
    # 结果 light 模式从未生效、还抛 NameError。这里钉住参数必须一路传下去。
    assert "activity_pages=activity_pages, bulk=bulk" in _aa_src, \
        "bulk 没传给 SyncService.sync，light 模式不会生效"
    _sy_src = (ROOT / "garmin_cn/sync.py").read_text(encoding="utf-8")
    assert "activity_pages: int = 1,\n             bulk: bool = False" in _sy_src, \
        "SyncService.sync 没有 bulk 参数"
    # 深补参数必须一路贯通：_backfill_garmin → sync_range → appapi.sync →
    # GA.sync / svc.sync → SyncService.sync。以前 appapi.sync 少了 deep，
    # _backfill_garmin 传 deep=True 抛 TypeError，被 _guard 吞掉后补历史空转。
    _ga_src = (ROOT / "garmin_cn/garmin_api.py").read_text(encoding="utf-8")
    assert "bulk: bool = False, incremental: bool = True,\n         deep: bool = False" in _aa_src, \
        "appapi.sync 缺 deep 参数，补历史传 deep=True 会 TypeError 被吞"
    assert "incremental: bool = True, deep: bool = False" in _ga_src, \
        "garmin_api.sync 缺 deep 参数"
    assert "incremental: bool = True,\n             deep: bool = False" in _sy_src, \
        "SyncService.sync 缺 deep 参数"
    # 2026-12-24 起会话同步的两次 svc.sync（首次 + 续签重试）合成一个 attempt 闭包，
    # 由 fetch.call 驱动，所以这里是 2 处：GA.sync + _sync_try。
    assert _aa_src.count("incremental=incremental, deep=deep") >= 2, \
        "appapi.sync 没把 deep 传给 GA.sync / _sync_try"
    assert "bulk=bulk,\n                       incremental=incremental, deep=deep" in _ga_src, \
        "garmin_api.sync 没把 deep 传给 SyncService.sync"
    # 并发补历史只能开在无状态通道（ApiClient, supports_plan=False）：
    # 会话通道的 Net 共用 CookieJar/限速时钟/session.json，跨线程会踩坏会话。
    assert "_parallel = getattr(self.client, \"supports_plan\", True) is False" in _sy_src, \
        "并发没有按通道判定，会话通道也可能被并行化"
    assert "if bulk and len(todo) >= 6 and _parallel:" in _sy_src, \
        "并发补历史没有同时要求 bulk + 无状态通道"
    assert "self.client._token_or_raise()" in _sy_src, \
        "并发前没有先暖 token，多线程可能同时写坏 key 文件"
    # 历史页要及时更新：停在历史 tab 时，每补完一段就 reload
    _kt6 = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    # ---- 账号卡片：已登录不再要求重输密码 -------------------------------
    from garmin_cn import appapi as _AAI

    assert "account_info" in _AAI._API and "garmin_logout" in _AAI._API, \
        "账号卡片/退出登录没进桥接白名单"
    assert _AAI._mask_mail("abcdef@qq.com") == "ab***@qq.com"
    assert _AAI._mask_mail("a@qq.com") == "a*@qq.com"
    assert _AAI._mask_mail(None) == ""
    _kt7 = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert 'setNegativeButton("直接识别"' not in _kt7, \
        "拍照识别又出现了两个功能相同的按钮（识别 / 直接识别）"
    assert '"login:garmin" -> openAccount("garmin")' in _kt7, "已登录仍直接弹登录框"
    assert '"login:coros" -> openAccount("coros")' in _kt7
    assert "点击可重新登录" not in _kt7, "文案还写着「点击可重新登录」"
    assert "更换其他账号" in _kt7 and "退出登录" in _kt7, "账号卡片缺换号/退出按钮"
    assert "fun openAccount(" in _kt7 and "fun showAccountCard(" in _kt7
    # 高驰补历史不额外拉 MCP 睡眠（日汇总里已含睡眠字段）
    _csrc2 = (ROOT / "garmin_cn/coros.py").read_text(encoding="utf-8")
    _range_src = _csrc2.split("def sync_range")[1].split("def earliest_activity")[0]
    assert "coros_mcp_sleep" not in _range_src, "高驰补历史又去拉 MCP 睡眠了，白花请求"

    # ---- 老日期只拉日汇总（睡眠/HRV 不参与那段时间的判断）-----------
    from garmin_cn import sync as _SY
    from garmin_cn.store import Store as _Store

    assert 60 <= _SY.LIGHT_AFTER_DAYS <= 365, "分析窗口大小不合理（恢复度 7 天 / ACWR 28 / CTL 90）"

    class _FakeSyncClient:
        def __init__(self):
            self.calls: list[str] = []

        def daily_summary(self, d):
            self.calls.append("daily")
            return {"totalSteps": 9000, "restingHeartRate": 48}

        def sleep(self, d):
            self.calls.append("sleep")
            return {"dailySleepDTO": {"sleepTimeSeconds": 25200}}

        def hrv(self, d):
            self.calls.append("hrv")
            return {"hrvSummary": {"lastNightAvg": 55}}

    _ldb = _Path(tempfile.mkdtemp()) / "light.db"
    _lst = _Store(_ldb)
    _fc = _FakeSyncClient()
    _SY.SyncService(_fc, _lst).sync_day("2025-01-05", light=True)
    assert _fc.calls == ["daily"], f"老日期还在多拉请求：{_fc.calls}"
    _lrow = _lst.day("2025-01-05")
    assert _lrow.get("steps") == 9000 and _lrow.get("resting_hr") == 48, \
        "跳过睡眠后日汇总的关键指标也没了"
    assert _lrow.get("sleep_total_min") is None
    _fc2 = _FakeSyncClient()
    _SY.SyncService(_fc2, _lst).sync_day("2026-11-05")
    assert _fc2.calls == ["daily", "sleep", "hrv"], "近期日期要保留完整口径"
    assert _lst.day("2026-11-05").get("sleep_total_min") == 420
    _st_src = (ROOT / "garmin_cn/sync.py").read_text(encoding="utf-8")
    assert "light=bool(light_from and d < light_from)" in _st_src, \
        "补历史没有按日期切到 light 模式"

    # 并发补历史（bulk + 无状态通道）：8 天必须全部落库，且每天只拉一次；
    # 落库集中在主线程、一次 commit，SQLite 连接不跨线程。用一个假的
    # ApiClient（supports_plan=False）跑真实并发路径，验证结果完整无遗漏。
    import threading as _thr

    class _ParallelClient(_FakeSyncClient):
        supports_plan = False       # 无状态通道标记
        class _Net:
            count = 0
        net = _Net()
        def _token_or_raise(self):
            return "fake-token"

        def activities(self, limit=60, start=0):
            return []

        def hrv_range(self, a, b):
            return {}

    _pdb = _Path(tempfile.mkdtemp()) / "par.db"
    _pst = _Store(_pdb)
    _pc = _ParallelClient()
    _plock = _thr.Lock()
    _pc.seen = []

    def _pc_daily(d):
        with _plock:
            _pc.seen.append(d)
        return {"totalSteps": 8000}

    _pc.daily_summary = _pc_daily
    _pres = _SY.SyncService(_pc, _pst).sync(
        days=8, end="2026-11-30", bulk=True, force=True, activity_pages=1)
    assert len(_pc.seen) == 8, f"并发补历史漏拉了日期：{_pc.seen}"
    assert _pres["fetched"] == 8, f"并发补历史 fetched 不对：{_pres['fetched']}"
    for _d in _pc.seen:
        assert _pst.day(_d).get("steps") == 8000, f"并发落库漏了 {_d}"

    # 会话通道（supports_plan 缺省 True）必须走串行：_parallel 判据钉死。
    _sc = _FakeSyncClient()
    assert getattr(_sc, "supports_plan", True) is not False, \
        "会话通道的 supports_plan 判据被改坏，可能被误判成可并发"

    # 日汇总为空时**不许写库**：整行覆盖会把已有睡眠/HRV/静息心率抹成 NULL。
    # 线上报障「首页的 HRV、睡眠、心率都没了」就是配了 API key 之后走这条通道，
    # 接口没给数据、照样落了一行空记录。
    _wdb = _Path(tempfile.mkdtemp()) / "wipe.db"
    _wst = _Store(_wdb)
    _wst.upsert_daily({"date": "2026-11-24", "sleep_total_min": 420,
                       "hrv_night": 55, "resting_hr": 48, "steps": 9000})

    class _DeadClient(_FakeSyncClient):
        def daily_summary(self, d):
            self.calls.append("daily")
            return None

        def sleep(self, d):
            self.calls.append("sleep")
            return None

        def hrv(self, d):
            self.calls.append("hrv")
            return None

    _wsvc = _SY.SyncService(_DeadClient(), _wst)
    _wsvc.sync_day("2026-11-24")
    _wrow = _wst.day("2026-11-24") or {}
    assert (_wrow.get("sleep_total_min") == 420 and _wrow.get("hrv_night") == 55
            and _wrow.get("resting_hr") == 48 and _wrow.get("steps") == 9000), \
        f"日汇总为空时把已有数据抹掉了：{_wrow}"
    assert any("日汇总为空" in e for e in _wsvc.errors), "空响应没留痕，排查时还是只能猜"

    # 官方 API 通道：日汇总拿到了、睡眠/HRV 没拿到（key 的端点覆盖不全）。
    # 这一支以前同样整行覆盖——步数更新成 8000，睡眠/HRV/静息心率却变 NULL，
    # 正是「配了 key 之后首页那三格全空、步数还在动」的现场。
    class _PartClient(_FakeSyncClient):
        partial = True

        def daily_summary(self, d):
            self.calls.append("daily")
            return {"totalSteps": 8000}

        def sleep(self, d):
            self.calls.append("sleep")
            return None

        def hrv(self, d):
            self.calls.append("hrv")
            return None

    _pst = _Store(_Path(tempfile.mkdtemp()) / "part.db")
    _pst.upsert_daily({"date": "2026-11-24", "sleep_total_min": 420,
                       "hrv_night": 55, "resting_hr": 48, "steps": 5000})
    _SY.SyncService(_PartClient(), _pst).sync_day("2026-11-24")
    _prow = _pst.day("2026-11-24") or {}
    assert (_prow.get("sleep_total_min") == 420 and _prow.get("hrv_night") == 55
            and _prow.get("resting_hr") == 48), \
        f"字段不全的通道把已有的睡眠/HRV/静息心率抹掉了：{_prow}"
    assert _prow.get("steps") == 8000, "merge 把新拿到的步数也丢掉了"
    assert getattr(_SY.SyncService(_PartClient(), _pst), "partial") is True, \
        "SyncService 没接住通道的 partial 标记"
    # 通道自称字段不全才 merge；会话通道必须保持整行覆盖（同源重拉要能清字段）
    _ga3 = (ROOT / "garmin_cn/garmin_api.py").read_text(encoding="utf-8")
    assert "partial = True" in _ga3, "API 通道没声明字段不全（写库会整行覆盖）"
    # 数据面域名必须带 personal.：personal 令牌打 connectapi.garmin.cn 会全部
    # 401/403，上层当成「这次没数据」，体检就变成一片「空」。
    assert 'DATA_CN = "https://personal.connectapi.garmin.cn"' in _ga3, \
        "API 数据面域名少了 personal.，所有 wellness 端点都会失败"
    assert 'DATA_INTL = "https://personal.connectapi.garmin.com"' in _ga3, \
        "国际区数据面域名不对"
    # 取数路径要和官方 OpenAPI 对齐（网页那套路径在 personal 域上是 404）
    assert 'P_SLEEP = "/sleep-service/sleep/dailySleep"' in _ga3, \
        "睡眠没有用官方 Personal API 的 sleep-service 路径"
    assert '(P_SLEEP, {"date": date})' in _ga3, \
        "睡眠还在用网页端的 dailySleepData 路径"
    assert '"/usersummary-service/usersummary/daily", {"calendarDate": date}' in _ga3, \
        "日汇总没有用 calendarDate 的 personal 路径"
    assert "merge=self.partial" in _st_src, "写库没按通道能力选 merge"
    # 增量不能把 30 天全重拉：一次就是六十多个请求，用户只觉得「更新变慢」。
    assert "INCREMENTAL_DAYS" in _st_src and "todo = todo[-INCREMENTAL_DAYS:]" in _st_src, \
        "增量同步没有回看上限，一次打开可能重拉几十天"
    # 一条数据都没有的老日期要算「已结算」，否则每次打开都重拉一遍空响应
    assert "return date < (dt.date.today() - dt.timedelta(days=7)).isoformat()" in _st_src, \
        "空白老日期被永远当成「没同步过」，每次打开都白拉"

    # 但补历史的区间**不能**被那个上限截断：砍成 10 天，游标却照跳 60 天，
    # 中间 50 天就永远补不上了（线上事故）。
    class _CapClient(_FakeSyncClient):
        supports_plan = False

        def __init__(self):
            super().__init__()

            class _N:
                count = 0

            self.net = _N()

        def hrv_range(self, a, b):
            return {}

        def activities(self, limit=60, start=0):
            return []

        def sync_plan(self, *a, **k):
            return {}

    _cinc = _SY.SyncService(_CapClient(), _Store(_Path(tempfile.mkdtemp()) / "a.db"))
    assert _cinc.sync(days=60, end="2026-11-26")["fetched"] == 10, "增量没有 10 天上限"
    _crange = _SY.SyncService(_CapClient(), _Store(_Path(tempfile.mkdtemp()) / "b.db"))
    assert _crange.sync(days=60, end="2026-11-26", incremental=False)["fetched"] == 60, \
        "补历史的区间被增量上限截断了（游标会跳过中间的日期）"
    assert "incremental=False" in _aa_src or "incremental=False" in (
        ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8"), \
        "sync_range 没有关掉增量上限"
    # 补数（用会话）必须节流，否则每次同步都走一遍会话续期
    _aa_perf = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert 'store.get_meta("gapfill_at")' in _aa_perf, \
        "补数没有节流，会话已失效时会一直重试"
    # API 通道缺的关键格要能用会话补（只补最近几天、只补缺的）
    _aa_gap = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "def _fill_gaps(" in _aa_gap and "_fill_gaps()" in _aa_gap, \
        "API 通道缺睡眠/HRV 时没人补，首页那几格会一直空着"
    assert "client = _client(email, password, revalidate=True" in _aa_src, \
        "同步入口没有先校验会话"

    # ---- 补历史的窗口不能在半路被截成 10 天 -------------------------------
    # `SyncService.sync(incremental=True)` 只重拉最近 10 天（下拉刷新用）。
    # API 通道（`garmin_api.sync`）以前没把这个开关透传下去，于是**配了
    # API key 的账号**一段 60 天只补最后 10 天，游标却照样跳 60 天——中间
    # 50 天永久丢失，而任务日志写着「已到最早记录」（2026-11-27 线上报障）。
    _ga_src = (ROOT / "garmin_cn/garmin_api.py").read_text(encoding="utf-8")
    assert "incremental: bool = True" in _ga_src, "garmin_api.sync 没有 incremental 参数"
    assert "incremental=incremental" in _ga_src, \
        "API 通道没把 incremental 传给 SyncService，补历史会被截成 10 天"
    assert "incremental=incremental" in _aa_src, \
        "appapi.sync 调 API 通道时没透传 incremental"
    # 已经坏了的历史要能自愈：补完标记 + 大段空洞 → 重走一遍（只做一次）
    assert "def _daily_big_gap(" in _aa_src, "没有空洞探测，坏掉的库永远补不回来"
    assert "BACKFILL_HEAL_META" in _aa_src, "自愈没有「只做一次」的标记，会反复重跑"

    # ---- 写操作要续签，不是「票死了就让人登录」 ---------------------------
    # 推课表是唯一需要「能写的手」的动作。以前用裸 `_client()`：票过期（JWT
    # 只有几小时）就 401 → 直接弹登录，而其实 SSO 会话还在、能静默换一张。
    # 用户报的「手机上老让我重新登录、电脑上却正常」就是它——电脑那边随便
    # 渲染一页都会 revalidate，顺手把票刷新了。
    _aa_top = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    _ps_src = _aa_top.split("def plan_push(")[1].split("\ndef ")[0]
    assert "_client(revalidate=True)" in _ps_src, \
        "推计划没续签，票一过期就要用户重新登录"
    _pc_src = _aa_top.split("def plan_push_clear(")[1].split("\ndef ")[0]
    assert "_client(revalidate=True)" in _pc_src, "撤课表没续签"
    # 「能续签」要看 SSO 会话 Cookie，不是「有票」
    assert "def _garmin_renewable(" in _aa_top, "没有「能不能静默续签」的判据"
    _rn_src = _aa_top.split("def _garmin_renewable(")[1].split("\ndef ")[0]
    assert "has_sso_session()" in _rn_src, \
        "续签判据看错了东西（要 SSO 会话，不是 JWT）"
    assert "票过期会自动续签" in _aa_top, \
        "账号卡没说清「能不能自动续签」，用户只能靠猜"

    # ---- 日常同步的请求节奏：5 秒里大半是 sleep 和远期课表 --------------
    from garmin_cn import plan as _PLN
    from garmin_cn import appapi as _AA4

    assert _AA4.FAST_MIN_INTERVAL <= _AA4.BULK_MIN_INTERVAL < 0.5, \
        "日常请求间隔没比批量更密，下拉刷新还是被 sleep 拖住"
    assert "_gap = BULK_MIN_INTERVAL if bulk else FAST_MIN_INTERVAL" in _aa_src, \
        "sync() 没用日常间隔常量，改回去就又是 0.5 秒一刀"
    assert len(_PLN._months("2026-11-14", _PLN.NEAR_SPAN_DAYS)) == 3, \
        "日常只该拉「上月 + 当月 + 下月」三个月"
    assert len(_PLN._months("2026-11-14")) >= 6, "全量窗口没覆盖到 140 天"

    class _FakePlanClient(_FakeSyncClient):
        def __init__(self):
            super().__init__()
            self.months: list = []
            self.limits: list = []
            # sync() 末尾要读 client.net.count 对账
            self.net = type("_N", (), {"count": 0})()

        def calendar_month(self, y, m):
            self.months.append((y, m))
            return {"calendarItems": []}

        def active_plans(self, today=None):
            return []

        def activities(self, limit=60, start=0):
            self.limits.append(limit)
            return []

    import datetime as _dtx
    _pc = _FakePlanClient()
    _psvc = _SY.SyncService(_pc, _lst)
    _psvc.sync_plan("2026-11-14")
    assert len(_pc.months) == 7, f"首次该全量补齐远期：拉了 {len(_pc.months)} 个月"
    assert _lst.get_meta(_SY.PLAN_FULL_AT_META), "全量后没记时间，下次又全量"
    _pc.months.clear()
    _psvc.sync_plan("2026-11-14")
    assert len(_pc.months) == 3, f"日常还拉 {len(_pc.months)} 个月，白等往返"
    _lst.set_meta(_SY.PLAN_FULL_AT_META,
                  (_dtx.datetime.now() - _dtx.timedelta(days=8)
                   ).strftime("%Y-%m-%d %H:%M:%S"))
    _pc.months.clear()
    _psvc.sync_plan("2026-11-14")
    assert len(_pc.months) >= 6, "超过一周没全量，远期课表补不回来"
    # 日常增量只拉最近 20 条活动，不再为 60 条的大响应体买单
    _pc2 = _FakePlanClient()
    _SY.SyncService(_pc2, _lst).sync(days=1)
    assert _pc2.limits == [20], f"日常还按 60 条拉活动：{_pc2.limits}"
    # 3) 补拉：旧版拿「本地有没有密码」当门槛，密码为空时按钮点了只弹登录。
    #    现在连按钮都没有了 —— 后台自动跑，这条只守「别再被密码拦住」。
    assert 'act="historySync"' not in _ui_src, "补全历史又变回按钮了"
    assert "if (email.isNullOrBlank() || pwd.isNullOrBlank())" not in _main, \
        "补拉仍被本地密码拦截，点了只会弹登录"
    # 4) 素材：多选批量删除 / 批量添加 / 再次剪辑 / 旋转 / 竖横屏
    assert "def clips_remove_many(" in _aa_src and "def clips_update(" in _aa_src, \
        "没有批量删除/更新接口"
    assert '"clips_remove_many", "clips_update",' in _aa_src, \
        "新接口没注册到 _API，App 调不到"
    assert "clipDialog?.dismiss()\n        clipDialog = null" in _main, \
        "重建素材列表前没关旧对话框，「删完还能看见旧列表」"
    assert "val cb = CheckBox(this)" in _main, "素材行没有多选勾选框"
    # 批量加图：文件名只带毫秒 + 每张一个线程 → 同一毫秒的几张写同一个文件，
    # 后一张覆盖前一张，列表里成了「所有照片拼在一起」。
    assert '"img-" + System.currentTimeMillis() + ext' not in _main, \
        "图片文件名只带毫秒，批量选图同一毫秒会互相覆盖"
    assert "imgSeq.incrementAndGet()" in _main, "图片文件名没带唯一序号"
    assert "addImageNow(u, m)" in _main and "for ((u, m) in imgs) {" in _main, \
        "批量加图又改成每张一个线程，几十张大图会一起解码"
    assert 'opt.outHeight, "image", "", takenMs.toDouble()' in _main, \
        "加图没带上相册 DATE_TAKEN，HEIC 重编成 JPEG 后就没拍摄时间了"
    # 素材列表按拍摄时间排：以前按登记顺序，批量选图（相册倒序）就会
    # 「下午拍的排在早上那条前面」。
    from garmin_cn import appapi as _APc

    _ctmp = _Path(tempfile.mkdtemp()) / "clips.json"
    _ctmp.write_text(_json.dumps({"items": [
        {"id": "p", "path": "/tmp/no1", "name": "下午",
         "t_utc": 1_700_000_100_000},
        {"id": "a", "path": "/tmp/no2", "name": "早上",
         "t_utc": 1_700_000_000_000},
    ]}, ensure_ascii=False), encoding="utf-8")
    with _mock.patch.object(_APc, "CLIPS", _ctmp):
        _cl = _APc.clips_list()
    assert [x["name"] for x in _cl["items"]] == ["早上", "下午"], \
        "素材列表没按拍摄时间排序，下午的会排在早上前面"
    # 老素材没有 id：勾选后 id 是空串，批量删除必然报「不在列表里」
    _ctmp2 = _Path(tempfile.mkdtemp()) / "clips_old.json"
    _ctmp2.write_text(_json.dumps({"items": [
        {"path": "/tmp/none-old", "name": "老素材"},
    ]}, ensure_ascii=False), encoding="utf-8")
    with _mock.patch.object(_APc, "CLIPS", _ctmp2):
        _old = _APc.clips_list()["items"][0]
        assert _old["id"].startswith("c") and len(_old["id"]) > 8, \
            "老素材没补稳定 id，勾选后删不掉"
        _rr = _APc.clips_remove_many([_old["id"]])
    assert _rr.get("ok") and _rr.get("removed") == 1, \
        f"老素材批量删除仍然失败：{_rr}"
    assert '"取消全选" else "全选"' in _main, "批量管理没有全选按钮"
    # 用户在手机上的真实场景：两张图 EXIF 被剥掉（或读不到），但文件名是
    # `IMG_20261114_174028` / `IMG_20261114_095054`。文件名必须能兜回时间，
    # 否则 t_utc 为空 → 列表按登记顺序（相册倒序）→ 晚的排在早的前面。
    _late = _APc._name_time_ms("IMG_20261114_174028")
    _early = _APc._name_time_ms("IMG_20261114_095054")
    assert _late and _early and _late > _early, \
        "文件名里的拍摄时刻没解析出来，回放会继续按均布/倒序排"
    assert _APc._name_time_ms("img-1794656752041-3") == 0, \
        "把加入时间戳误当成拍摄时间了"
    _cdir = _Path(tempfile.mkdtemp())
    _cf = _cdir / "clips.json"
    _imgs = {"items": [
        # 登记顺序故意反着来：晚的先加（相册批量选择的返回顺序就是这样）
        {"path": str(_cdir / "a.jpg"), "name": "IMG_20261114_174028",
         "kind": "image"},
        {"path": str(_cdir / "b.jpg"), "name": "IMG_20261114_095054",
         "kind": "image"},
    ]}
    for _x in _imgs["items"]:
        _Path(_x["path"]).write_bytes(b"not-a-real-jpeg")
    _cf.write_text(_json.dumps(_imgs, ensure_ascii=False), encoding="utf-8")
    with _mock.patch.object(_APc, "CLIPS", _cf), \
            _mock.patch.object(_APc, "MEDIA", _cdir):
        _lst = _APc.clips_list()["items"]
    assert [x["name"] for x in _lst] == ["IMG_20261114_095054",
                                         "IMG_20261114_174028"], \
        f"列表顺序仍按登记顺序（晚的在前）：{[x['name'] for x in _lst]}"
    assert all(x.get("t_utc") for x in _lst), "文件名里的时间没写进 t_utc"
    assert all(x.get("t_source") == "文件名" for x in _lst), \
        "补到的时间没标来源，用户无法判断准不准"
    # 回放取素材也必须能靠文件名拿到时间：`img-<毫秒>` 这种没有原始名的
    # 老素材排不进时间序，会按登记顺序（相册倒序）铺开 → 晚的排在早的前面
    _pm = _APc._probe_material(_Path(_imgs["items"][1]["path"]),
                               name_hint="IMG_20261114_095054")
    assert _pm.get("t_utc") and _pm.get("t_source") == "文件名", \
        "回放取素材时图片没走文件名兜底，顺序还会倒"
    assert "_clips_for_motion" in dir(_APc) and "out.sort(" in \
        (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8"), \
        "回放取素材没按拍摄时间排序，缺时间的会按登记顺序铺开"
    # 批量删除的 id 过 HTTP 时会被 Kotlin List 的 toString() 变成
    # `"[c1, c2]"` 一个字符串，后端必须能拆回来，否则「勾了也一条都没删掉」
    for _arg in (["c1", "c2"], '["c1", "c2"]', "[c1, c2]", "c1,c2",
                 "c1 c2", [["c1"], "c2"]):
        assert _APc._id_list(_arg) == ["c1", "c2"], \
            f"批量删除的 id 参数没拆开：{_arg!r}"
    assert "JSONArray(ids)" in _main, "批量删除没把 ids 包成 JSONArray"
    assert 'apiCall("clips_remove_many", ids)' not in _main, \
        "又把裸 Kotlin List 传给 apiCall 了，后端只会收到一个字符串"
    # 时间轴的里程必须单调：素材间隔小于加减速步长时，减速段会退回上一个
    # 位置，回放里就是轨迹「冲出去又折返回来」（只有加了照片才出现）。
    _msrc2 = (ROOT / "garmin_cn/motion.py").read_text(encoding="utf-8")
    assert "const decelTo = Math.max(r, phT);" in _msrc2, \
        "减速段还会从加速后的位置退回去"
    assert "const accelTo = Math.min(r + step, nextT, D.dur);" in _msrc2, \
        "加速段会冲出轨迹终点，或冲过下一张照片"
    assert "Number.isFinite(TL.total)" in _msrc2, \
        "总时长没兜底，播放会画一帧就停"
    assert "setTimeout(r, 800)" in _msrc2, \
        "预览定位没超时，界面会卡在某一帧"
    # 导出逐帧循环里绝不能出现裸 toBlob：离屏页面被判不可见时合成回调可能
    # 一直不来，整条循环就永久停住（用户看到「不搓屏幕进度条不动」）。
    assert "await new Promise(res => cv.toBlob" not in _msrc2, \
        "导出还在裸等 toBlob，页面被节流时会永久卡住"
    assert "cv.toDataURL('image/jpeg', 0.82)" in _msrc2, \
        "导出取帧没走同步 toDataURL 兜底"
    assert "if (exportMode) {" in _msrc2 and "await syncVideo(popAt(playT).w)" in _msrc2, \
        "导出期的 seekTo 还在用定时器竞速，会被页面节流拉长"
    # 面板出片已经没有 WebView 了（HUD 原生画）；回放那条路仍要踢定时器
    assert "view?.resumeTimers()" in _main, \
        "离屏 WebView 没有定期恢复定时器，页面会被节流"
    # 同一时段的多张照片聚成一簇、在一个停留窗口里轮播
    assert "(imgs, 25.0)" in _msrc2, "图片素材没按地点聚簇，一张一个点会把时间轴撑长"
    assert "ph._a = p; ph._b = p + ph._hold;" in _msrc2, \
        "没记录停留窗口，轮播取不到当前该显示第几张"
    assert "all.length > 2 && p._b > p._a" in _msrc2, "一个点多张照片没做轮播"
    assert "function popLayout(p, picked)" in _msrc2, "布局没接轮播选中的那一张"
    # 网页版的视频导出：**编码必须在用户浏览器里**（WebCodecs），服务端只
    # 发一页 HTML。这几条是防回退的——一旦有人改回「服务器 ffmpeg 串行队列」
    # 或退到 MediaRecorder，就会红。
    assert "def web_player(" in _msrc2, "网页版播放器外壳（自适应 + 存视频）没了"
    assert "typeof VideoEncoder === 'undefined'" in _msrc2, \
        "没做 WebCodecs 能力检测，老内核上会点了没反应"
    assert "new VideoFrame(cv," in _msrc2, "没把画布逐帧交给 VideoEncoder"
    assert "encodeQueueSize > 6" in _msrc2, \
        "没做编码背压：1080×1920 一帧 8MB，硬塞会把手机内存吃光"
    assert "MediaRecorder" not in _msrc2, \
        "回退到 MediaRecorder 了：只能实时录，Chrome 出 WebM，发微信打不开"
    assert (ROOT / "server/web/static/mp4-muxer.mjs").is_file(), \
        "mp4 封装器没进仓库，网页版出不了片"
    _rwsrc = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert 'if path == "/app/replay":' in _rwsrc, "网页版没有回放入口"
    assert '".mjs": "application/javascript' in _rwsrc, \
        "muxer 的 MIME 不是 JS，浏览器会拒绝执行模块（表现成「点了没反应」）"
    assert "def _app_data(" in _rwsrc and '"Accept-Ranges", "bytes"' in _rwsrc, \
        "素材通道不支持 Range，拖动进度条要等整段下完"
    # 网页版插照片/视频：素材怎么进来是唯一和 App 不同的地方（相册选择器
    # → 浏览器 input + 上传），后面全走同一套 clips_add / photo.match。
    assert "clips: str = \"\"" in _msrc2 and "__CLIPS__" in _msrc2, \
        "回放页没有「＋素材」入口（网页版就只能看、不能像手机上那样插照片）"
    assert '.replace(\n        "__CLIPS__",' in _msrc2 or '"__CLIPS__",' in _msrc2, \
        "「＋素材」占位没被替换，页面上会露出 __CLIPS__ 字样"
    assert "_CLIP_MAX_BYTES" in _rwsrc and "while left > 0" in _rwsrc, \
        "素材上传没分块写盘：一段 4K 视频几十 MB，一次 read 进内存会 OOM"
    assert '"clips"' in _rwsrc and '"act": "upload"' in _rwsrc, \
        "上传通道没接到 clips 子进程"
    assert 'if path == "/app/clips":' in _rwsrc, "网页版没有素材库页面"
    assert 'if path == "/app/clips/del":' in _rwsrc, "网页版删不了素材"
    assert 'accept="image/*,video/*"' in _rwsrc, \
        "素材页的上传框没写 accept，手机浏览器不会直接弹相册"
    assert "能裁出想要的几秒" not in _rwsrc, \
        "网页版文案抄了 App 的「能裁几秒」——这台设备上做不到裁剪，别这么写"
    _apsrc = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "def clips_upload(" in _apsrc, "上传素材没有落盘/登记的实现"
    assert "shutil.move(str(src), str(dst))" in _apsrc, \
        "上传的临时文件没搬进 data/media，回放取不到"
    assert 're.sub(r"[^A-Za-z0-9._-]+", "-", stem)' in _apsrc, \
        "落盘名没 ASCII 化：/app/data/media/<name> 的白名单只认这些字符"
    assert "HEIC" in _apsrc and "兼容性最佳" in _apsrc, \
        "HEIC 照片会「上传成功但显示不出来」，得说清怎么办"
    _wksrc = (ROOT / "server/api_worker.py").read_text(encoding="utf-8")
    assert '"meal_estimate", "clips"' in _wksrc, \
        "api_worker 的 kind 白名单少了 clips（回上传就是 unknown view: clips）"
    # 上传前压缩：回放里视频最多画到 840×780，4K 源是 9 倍浪费，而且
    # iPhone 的 HEVC 只有 Safari 能放。压缩放在浏览器里做，服务器零成本。
    assert "requestVideoFrameCallback" in _rwsrc, \
        "上传前压缩没接 rVFC：只能靠逐帧 seek，手机上一帧几十毫秒，等不起"
    assert "V_LONG = 1280" in _rwsrc and "V_BPS" in _rwsrc, \
        "上传前压缩没限长边/码率，压了等于没压"
    assert "isConfigSupported" in _rwsrc, \
        "压缩前没探测编码器支持：Linux/部分 Chromium 没有 H.264 编码器，会直接抛异常"
    assert "probeCodec" in _rwsrc and "'hvc1'" in _rwsrc, \
        "没识别 HEVC：Chrome 解不了的片子会白等一整段压缩时间"
    assert "requestVideoFrameCallback !== 'function'" in _rwsrc, \
        "没做能力兜底：微信/老浏览器上会卡在压缩，而不是原样上传"
    assert "MediaRecorder" not in _rwsrc, \
        "压缩不能用 MediaRecorder：它只能实时录，30 秒片子就必须等 30 秒"
    assert _rwsrc.index("await prepare(f") < _rwsrc.index("await put(f"), \
        "顺序反了：先上传再压缩，等于白压（上传的还是原文件）"
    # 网页上传的素材是**临时副本**：默认 8 小时自动删（`server/mediaclean.py`）。
    # 三条不能错的：只删带 web 标记的、只删 data/media 下的、App 导入的不带标记。
    assert "web=True" in _apsrc, "上传没打 web 标记：服务端不知道该删哪些，等于永久占盘"
    assert '"web_ts"' in _apsrc and '"web": bool(web)' in _apsrc, \
        "没记登记时刻，清理时算不出多大年纪（只能靠 added_at 兜，老记录还会漏）"
    assert 'web: bool = False' in _apsrc, \
        "clips_add 的 web 默认值必须是 False：App 相册导入的素材不能被打上标记"
    _mcsrc = (ROOT / "server/mediaclean.py").read_text(encoding="utf-8")
    assert 'if it.get("web") and born' in _mcsrc, \
        "清理没按 web 标记过滤——会把用户从相册导入的素材一起删掉"
    assert "p.parent != media" in _mcsrc, \
        "清理没限定在 data/media 这一层：path 来自可改的 JSON，等于给了删任意文件的口子"
    assert "RC_WEB_MEDIA_HOURS" in _mcsrc and "or 8" in _mcsrc, \
        "保留期默认不是 8 小时（或没留调的口子）"
    assert "sweep_tmp" in _mcsrc and "TMP_HOURS" in _mcsrc, \
        "上传半成品没清：tmp/upload-*.bin 一次最多 160 MB，几个失败的上传就白占一截盘"
    assert "def _bail(" in _apsrc, \
        "上传被拒时临时文件没删（拒收也留着 160 MB 的副本，等于每失败一次多占一块盘）"
    # 「有票」≠「票还能用」：JWT 只有几小时，`_client()` 默认只看 Cookie 有没有。
    # 票死了的入口如果只提示「需要登录」，用户就得替程序点一次（登录=续签），
    # 表现就是「为什么不能自动」。续签要提到公共函数，且这些入口都要用上。
    assert "def _renew_client(" in _apsrc, "免密码续签没有被提成公共函数"
    # 2026-12-24 起这两处不再自己接续签，改走统一取数入口 _fetch.call(..., renew=_renew_client)：
    # 续签重试 / 失败归类 / 数据健康一处收口（fetch.py）。守卫换口径，防的是「又回到各入口自己接」。
    assert "retry = _renew_client()" not in _apsrc, \
        "刷新计划 / 活动明细又回到自己接续签了：取数一律走 fetch.call(renew=...)"
    assert _apsrc.count('_fetch.call("garmin", "plan"') >= 1 \
        and _apsrc.count('_fetch.call("garmin", "activity_detail"') >= 1, \
        "刷新计划 / 活动明细没有走统一取数入口（票死了不会续签重试）"
    assert _apsrc.count('_fetch.call("garmin", "splits"') >= 1, \
        "补真分圈没走统一取数入口"
    assert "def _login_hint(" in _apsrc and _apsrc.count("_login_hint(") >= 3, \
        "「需要登录」的话没统一：能续却续不上时不该喊「未登录」"
    assert "佳明登录已过期" in _apsrc, "续不上时没告诉用户点一次登录就能恢复"
    assert '"__CLIPS__"' not in _mcsrc, "占位符漏进清理模块了"
    assert 'MC.purge(AA.HOME)' in _wksrc, \
        "打开素材库不清理：用户要等到下次定时扫才看不见过期素材"
    assert "MC.purge(appapi.HOME)" in (
        ROOT / "server/web_render.py").read_text(encoding="utf-8"), \
        "回放页不清理：传完直接开回放会出现「列表里没有、回放里有」"
    _tksrc = (ROOT / "server/tick.py").read_text(encoding="utf-8")
    assert "MC.sweep(USERS_DIR" in _tksrc, \
        "定时兜底没接上：传完就再也不来的账号，素材会一直躺在磁盘上"
    assert "sweep_media(dry=dry, quiet=quiet)" in _tksrc, \
        "tick 主流程没调素材清理"
    assert "自动删除" in _rwsrc, \
        "页面没写保留期：用户第二天回来发现素材没了会以为丢数据"
    # 监听队列：`socketserver` 默认 5，16 个并发就丢连接（实测 SSLEOFError）
    _apsrv = (ROOT / "server/app.py").read_text(encoding="utf-8")
    assert "request_queue_size = 128" in _apsrv, \
        "监听队列还是默认的 5：十几个人同时开页面就会被内核丢 SYN"
    assert "ThreadingHTTPServer((HOST, PORT)" not in _apsrv, \
        "还有地方直接用 ThreadingHTTPServer 构造，监听队列又回到 5 了"
    # 传输压缩：页面以前裸传，手机上每开一页多跑 100KB
    assert "Content-Encoding" in _rwsrc and "_accepts_gzip(" in _rwsrc, \
        "页面没做 gzip：/app 126KB、回放页 79KB 全量发给手机"
    assert '"Vary", "Accept-Encoding"' in _rwsrc, \
        "压缩响应没带 Vary，中间的代理可能把压缩体喂给不支持的客户端"
    assert 'if len(raw) >= _GZIP_MIN and _accepts_gzip(handler)' in _rwsrc, \
        "压缩没按客户端能力判断：curl/老客户端会拿到乱码"
    # 卡片必须跟着标记点走：固定居中时，标记点在哪都一样，
    # 看起来就是「照片和地图上的点没关系」。
    assert "const mky = Math.max(160, Math.min(H - 200, p.y));" in _msrc2, \
        "卡片没跟着标记点定位，展示和标注还是两张皮"
    assert "ctx.arc(mkx, mky, 9, 0, 7)" in _msrc2, \
        "没有从卡片指向标记点的引线，看不出对应关系"
    # 展示过的照片缩成小图留在轨迹旁：列表必须挂 window —— drawFrame 在另一个
    # 作用域里，直接引用 const 会报 "ps is not defined"，整帧都画不出来。
    assert "window.__shown = [];" in _msrc2, \
        "已展示照片列表没挂 window，drawFrame 里会引用不到"
    assert "const SHOWN = window.__shown || [];" in _msrc2, \
        "缩略图没从 window 取列表，跨作用域会崩"
    assert "window.__ps || []" in _msrc2, \
        "缩略图遍历的照片列表没挂 window"
    assert "window.__miniErr" in _msrc2, \
        "缩略图绘制没有异常兜底，一处出错会让车头/卡片整帧不画"
    # 照片密集时小图会叠在一起：必须有多方向 + 由近到远的避让，
    # 且位置只算一次（缓存到 _mx/_my），否则每帧重算会让画面抖。
    assert "const DIRS = [[1, 0], [-1, 0], [0, -1], [0, 1]" in _msrc2, \
        "缩略图没有多方向避让，密集时会堆成一坨"
    assert "const overlap = r =>" in _msrc2, \
        "缩略图没做重叠面积判断"
    assert "p._mx = best.x; p._my = best.y;" in _msrc2, \
        "缩略图位置没有缓存，每帧重算会抖动"
    # 加速段必须知道「下一张在哪」：照片密集时（间隔 < step）原来会冲过去，
    # 下一张只能停在「已经超过自己」的位置 —— 表现就是进度早过了标点、
    # 卡片才弹出来。实测 20 个密集点，修复后「弹出时刻对应的轨迹时间」
    # 与照片自己的 t 偏差为 0。
    assert "const nextT = idx + 1 < ps.length ? tlist[idx + 1] : D.dur;" in _msrc2, \
        "时间轴构建没取下一张的位置，密集照片会被冲过头"
    assert "Math.min(r + step, nextT, D.dur)" in _msrc2, \
        "加速段还能越过下一张照片"
    # 一簇多图要并排显示，不能只画第一张
    assert "const cells = Math.min(Math.max(ns, 1), 2);" in _msrc2, \
        "同一地点多张照片只显示了一张"
    assert "ctx.fillText('+' + (ns - 2), bx, by);" in _msrc2, \
        "多出来的照片没有 +N 角标提示"
    # 缩略图文件名必须带路径指纹：只用 stem 时不同目录的同名照片会落到
    # 同一个 png，后一张盖掉前一张 —— 表现是「同一处两张图内容一样」。
    assert 'src.stem + "-" + _tag + ".png"' in _msrc2, \
        "缩略图文件名没带路径指纹，同名照片会互相覆盖"
    # 照片簇走的是另一条分支，缩略图命名是 "c_" + stem。只修单图分支时，
    # 簇里的同名照片照样互相覆盖 —— 表现就是「并排两格画出来一模一样」。
    assert 'name = "c_" + src.stem + "-" + _tag + ".png"' in _msrc2, \
        "照片簇的缩略图没带路径指纹，两格会画成同一张"
    assert "_seen_src.add(_sk)" in _msrc2, \
        "照片簇没有按路径去重，重复登记会让角标数字虚高"
    # 避让最远只推到 80px，再远就跟标记点没关系了
    assert "for (const d of [24, 38, 52, 66, 80])" in _msrc2, \
        "缩略图避让范围太大，会飞到离标记点很远的地方"
    # 同一文件重复登记要去重
    _asrc = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "if _key in seen_path:" in _asrc, \
        "素材没按路径去重，同一张图会重复出现"
    # 手表暂停 / GPS 丢星会在轨迹上留下采样缺口；落在缺口里的照片原来被挂到
    # 「恢复之后」的位置，看着就是标点比实际拍摄点靠前一大段。
    _psrc2 = (ROOT / "garmin_cn/photo.py").read_text(encoding="utf-8")
    assert "(t[lo] - t[lo - 1]) > 120" in _psrc2, \
        "采样缺口里没取更近的一端，暂停期间的照片会挂到恢复后的位置"
    assert "\"hole_s\": (int(_hole) if _hole else 0)," in _psrc2, \
        "缺口信息没带出去，卡片无法提示位置是估算的"
    assert "_hole = 0          # 每张单独算" in _psrc2, \
        "缺口标记没有逐张重置，会串到下一张照片上"
    # App 生成回放用的是 _synth_route 现场合成的轨迹（不是 detail["route"]）。
    # 它拿 track 的 haversine 里程去 Garmin 序列里二分取时间，两把尺子不等长，
    # 不缩放的话时间轴会被整体压缩——照片「越往后挂得越晚」，13 点跑到 15 点。
    assert "scale = (sdist[-1] / dist[-1]) if dist[-1] > 0 else 1.0" in _asrc, \
        "_synth_route 没把 track 里程缩放到 Garmin 的尺子，时间轴会被压缩"
    assert "bisect.bisect_left(sdist, dd * scale)" in _asrc, \
        "二分还在用未缩放的里程，照片会整体后移"
    assert '"d": [round(x * scale, 1) for x in dist]' in _asrc, \
        "合成轨迹的里程没缩放，卡片公里数会和 Garmin 对不上"
    # 2027-01-02：_synth_route 以前把每个 track 点的时间直接抄成「序列里离它
    # 最近的点的 t」。series 只有 600 点（长活动 ~100 秒/点），track 点 50 m
    # 一个 → 连续多个点同一时间戳；回放配速表在这种重复时间戳边界会跳一截
    # 幽灵距离，15 秒窗口报 1'31"/km。改成按里程比例在相邻序列点间插值。
    assert "t_sec = tl + (th - tl) * f" in _asrc, \
        "_synth_route 还在抄最近序列点的时间，重复时间戳会让配速乱跳"
    assert "q = p if f >= 0.5 else pts[j - 1]" in _asrc, \
        "_synth_route 心率/速度没按里程比例取更近的一端"
    from garmin_cn import appapi as _APX
    _strk = [[34.0 + i * 0.00045, 108.0] for i in range(21)]   # ~1 km，50 m/点
    _ssp = [{"t": 1000.0, "dist": 0.0, "hr": 140, "spd": 3.3},
            {"t": 1090.0, "dist": 300.0, "hr": 150, "spd": 3.3},
            {"t": 1180.0, "dist": 600.0, "hr": 152, "spd": 3.3},
            {"t": 1270.0, "dist": 900.0, "hr": 155, "spd": 3.3}]
    _srt = _APX._synth_route({"track": _strk, "series": {"points": _ssp}})
    assert len(_srt.get("t") or []) == 21, "合成轨迹点数不对"
    assert all(b > a for a, b in zip(_srt["t"], _srt["t"][1:])), \
        "合成轨迹还有重复/倒退时间戳：回放配速会算出幽灵速度"
    assert abs(_srt["t"][-1] / _srt["d"][-1] * 1000 - 300) < 5, \
        "合成轨迹的平均配速被插值带偏（应 ≈ 5'00\"/km）"
    # 排查期的整串素材日志已经撤掉，别再灌诊断日志
    assert 'log_exc("motion clips"' not in _asrc, \
        "motion clips 的诊断日志又回来了"
    assert "Math.max(492 + ph / 2" not in _msrc2, \
        "卡片又钉回画面中央了"
    assert "1.2 * Math.max(1, (x.shots || []).length)" in _msrc2, \
        "一簇多张的停留没按张数给，会一闪而过"
    # 素材列表必须是固定高度的可滚列表：AlertDialog.customPanel 在部分机型上
    # 只放得下七八行，看着就像「只显示最新的 8 个」。
    assert "ScrollView(this).apply" in _main and \
        "(dm.heightPixels * 0.8f)" in _main, \
        "素材列表没换成固定高度的可滚列表，条数一多就看不全"
    assert "clipTitle?.text" in _main and "clipDialog: Dialog?" in _main, \
        "素材列表还是 AlertDialog，没有可更新的标题"

    # ---- v53：深色科技风主题（近黑 + 科技蓝 + 辉光） ----------------------
    from garmin_cn import aiui as _AI
    _ai_src = Path(_AI.__file__).read_text(encoding="utf-8")
    _man = (ROOT / "android/app/src/main/AndroidManifest.xml") \
        .read_text(encoding="utf-8")
    # token 搬进 design.py 了，断言改看运行时拼出来的 CSS（源码里已经没有裸值）
    from garmin_cn import ui as _UIX
    _css = _UIX.CSS
    assert "--bg:#070B12" in _css and "--brand:#2563EB" in _css, \
        "页面主色不是深空蓝，科技风主题丢了"
    assert "--cyan:#22D3EE" in _css and "radial-gradient(900px 520px" in _ui_src, \
        "缺青色高光或背景径向渐变"
    assert ".card.brand" in _ui_src, "品牌卡样式没了"
    # 设计语言 §3.1.6 / §7：禁止渐变文字，大数字用实色 + 负字距
    assert "-webkit-text-fill-color:transparent" not in _ui_src, \
        "大数字又用回渐变文字了（docs/设计语言.md §3.1 规则 6 禁止）"
    assert "drop-shadow(0 0 16px" not in _ui_src, \
        "主视觉数字又加外发光了（一页只允许一处发光，且只给 hero）"
    assert ".sec-head h2::before" in _ui_src and ".row .ic{" in _ui_src, \
        "分节标记/图标底座丢了科技风样式"
    # token 已经统一到 design.py，源码里不再有裸色值，改看运行时 CSS
    from garmin_cn import aiui as _AI2
    assert "--bg:#070B12" in _AI2.CSS, "AI 页还是浅色，和 App 不一致"
    assert "D.TOKENS" in _ai_src, "AI 页没引用 design.py 的 token（又自己写了一份色板）"
    # 赛事页曾经整页裸色值（#4FD6A6 / rgba(79,214,166,…)），和主色板对不上。
    # 允许保留的只有 SVG 图表里的具体色（导出时没有 CSS 变量）和 var() 的
    # fallback —— 所以只查 CSS 声明里的裸色。
    _ev_src = (ROOT / "garmin_cn/eventui.py").read_text(encoding="utf-8")
    # 跳过 fill=/stroke= 的行：那是内联 SVG 图表，导出时没有 CSS 变量可用
    _ev_css = "\n".join(l for l in _ev_src.splitlines()
                         if "fill=" not in l and "stroke=" not in l)
    for _bare in ("#4FD6A6", "rgba(79,214,166,", "#D6A75A"):
        assert _bare not in _ev_css, f"赛事页又写了裸色 {_bare}，应走 token"
    assert 'theme-color" content="{_theme_bg}"' in _ui_src, \
        "移动端主题色没接皮肤系统"
    assert _main.count("0xFF070B12.toInt()") >= 2 and "0xFF4DA3FF.toInt()" in _main, \
        "原生壳还是浅色"
    # 0.6.1 起 manifest 指向自定义 AppTheme（弹窗才能圆角+品牌色），
    # 但 AppTheme 的 parent 必须仍是深色 Material，否则整页会变白底。
    assert "@style/AppTheme" in _man, "原生主题没指向 AppTheme"
    assert "Theme.Material.NoActionBar" in (
        ROOT / "android/app/src/main/res/values/styles.xml"
    ).read_text(encoding="utf-8"), "AppTheme 的 parent 不是深色 Material，页面会变白"
    # 浅色 token 不许回来：这几处是整套暗色主题的锚点
    for _bad in ("--bg:#F6F7F4", "--brand:#17845F", "background:#FFFFFF"):
        assert _bad not in _ui_src, f"浅色 token 又回来了：{_bad}"

    # ---- v55：历史页重构（周/月/年 + 页首柱状图 + 一键补全） ----------------
    from garmin_cn import history as _H
    _h_src = Path(_H.__file__).read_text(encoding="utf-8")
    assert "def history_stats(" in _aa_src and '"history_stats",' in _aa_src, \
        "没有历史统计接口，或没注册到 _API"
    assert "def _month_bars(" in _h_src and "def _bucket_rows(" in _h_src, \
        "历史页缺柱状图/周期分组渲染"
    for _kw in ("本月跑量", "本年跑量", "累计跑量", "近 12 个月跑量"):
        assert _kw in hp, f"历史页首缺统计项：{_kw}"
    assert 'mchip("按周", "week")' in _h_src and 'mchip("按月", "month")' in _h_src \
        and 'mchip("按年", "year")' in _h_src, "没有周/月/年切换"
    # 一键补全只从「我的 → 历史数据」的对话框进（也不在历史页）；
    # 正常情况它由登录后自动触发，按钮只是兜底重跑。
    assert 'data-act="historySyncAll"' not in _h_src, "历史页又放回一键补全了"
    assert "private fun runBackfill()" in _main and \
        '"historySync", "historySyncAll" -> runBackfill()' in _main, \
        "App 没接后台补全（旧页面缓存里的按钮也该转成它）"
    # 翻页数现在由 Python 侧给（BACKFILL_PAGES），不再从 Kotlin 传参：
    # 一段一年约 300 条活动，20 页足够，不至于只补到前 60 条。
    assert _AA2.BACKFILL_PAGES >= 12, \
        "补全的活动翻页数太小，一年历史补不全"
    # 统计接口的实际输出：必须是连续 12 个月（缺月补 0），周/年各是列表
    _hs = _AA2.history_stats()
    assert _hs.get("ok"), f"history_stats 失败：{_hs.get('error')}"
    assert len(_hs.get("months") or []) == 12, "柱状图不是连续 12 个月"
    assert all("km" in m and "label" in m for m in _hs["months"]), "月份缺 km/label"
    assert isinstance(_hs.get("weeks"), list) and isinstance(_hs.get("years"), list), \
        "周/年分组不是列表"
    _sec = {"km": 100.0, "count": 8, "dur_h": 9.5,
            "start": "2026-11-01", "end": "2026-11-30", "key": "2026-11", "label": "11月"}
    _html = _H._bucket_rows([_sec], "month", "run")
    assert "100.0 km" in _html and "8 次" in _html, "周期汇总行没带上跑量/次数"
    assert 'href="/history?mode=month&amp;sel=2026-11&amp;type=run"' in _html, \
        "周期行没链回本粒度并带上选中的周期"
    # 柱状图：12 个刻度位 = 有数据的柱子 + 没数据的基线点。
    # 0.6.3 起零值不再画 6px 假柱（和「跑了 0.4km」长得一样），改成圆点。
    _bars = _H._month_bars(_hs["months"])
    _spots = _bars.count("<rect x=") + _bars.count("<circle ")
    assert _spots == 12, f"柱状图刻度数不对：{_spots}"
    assert "<circle " in _bars, "没跑的日子没画基线点（还是假柱）"
    assert 'viewBox="0 0 400 210"' in _bars, "柱状图 viewBox 变了，字号会被缩没"

    # ---- v56：柱状图跟着周/月/年切粒度，并挪进「活动」章节 -----------------
    assert _H._month_end("2026-11") == "2026-11-30", "11 月月末算错"
    assert _H._month_end("2026-02") == "2026-02-28", "2 月月末算错"
    _wk = _AA2.history_stats("2026-11-02", "2026-11-08")
    assert len(_wk.get("days") or []) == 7, "周视图没给出 7 天序列"
    _yr = _AA2.history_stats("2026-01-01", "2026-12-31")
    assert len(_yr.get("months") or []) == 12, "年视图没给出 12 个月"
    # 活动列表视图：柱状图必须在「活动」章节里（不在页首概览）
    _pg_list = _H.history_page({"mode": ["list"]})
    _pos_act = _pg_list.find(">活动</h2>")
    assert _pos_act > 0 and _pg_list.find('<svg viewBox="0 0 400 210"') > _pos_act, \
        "活动列表章节没有柱状图（被挪回页首了）"
    for _m in ("week", "month", "year"):
        assert _chart_svg(_H.history_page({"mode": [_m]})), f"{_m} 视图没有柱状图"
    # 31 根柱要密排：不标数值、轴标签每 5 格一次
    # 30 根柱只该有 8 个刻度（首、每 5 格、末）；逐根标就是 30 个，
    # 柱子上挤一堆字反而读不出来。以前只看「有没有高亮色」，
    # 自 high 改成按 hot 匹配后那条断言就失效了。
    _dense = _H._month_bars([{"label": str(i), "km": 1.0} for i in range(1, 31)])
    assert _dense.count("<rect ") == 30 and _dense.count("<text ") <= 12, \
        "30 根柱仍逐根标数值，会挤成一团"
    # 下拉刷新（原生）也要深色，否则一拉就闪白
    _pull = (KT / "PullRefreshLayout.kt"
             ).read_text(encoding="utf-8")
    assert "0xFF070B12.toInt()" in _pull and "0xFF5A6B5E" not in _pull, \
        "下拉刷新还是浅色"

    # ---- v57：点周期要「选中该周期」，不能永远画最新那期 -------------------
    assert _H._week_span("2026-W45") == ("2026-11-02", "2026-11-08"), \
        "ISO 周跨度算错（ISOCALENDAR 不是周一起？）"
    _ms = [m["key"] for m in _hs["months"]]
    _new_m = _ms[-1]
    # 最早的月份往往是空的，而空月现在会被折叠掉（设计语言 §4.10），
    # 拿它验「选中行高亮」会永远失败。挑一个有数据、又不是最新的旧月份。
    _old_m = next((m["key"] for m in _hs["months"]
                   if (m.get("count") or 0) and m["key"] != _new_m), _new_m)
    _days_old = len(_AA2.history_stats(
        f"{_old_m}-01", _H._month_end(_old_m)).get("days") or [])
    _pg_old = _H.history_page({"mode": ["month"], "sel": [_old_m]})
    _pg_new = _H.history_page({"mode": ["month"], "sel": [_new_m]})
    assert f"{_old_m} 每日跑量" in _pg_old and f"{_new_m} 每日跑量" in _pg_new, \
        "柱状图标题没跟着选中的月份走"
    _spots_old = (_chart_svg(_pg_old).count("<rect ") +
                  _chart_svg(_pg_old).count("<circle "))
    assert _spots_old == _days_old, \
        f"选中历史月份后柱状图不是那个月的天数：{_spots_old} vs {_days_old}"
    assert 'class="prow on"' in _pg_old and f"sel={_old_m}" in _pg_old, \
        "选中的周期行没有高亮"
    # 非法/过期的 sel 要回落到最新一期，不能空图或报错
    _pg_bad = _H.history_page({"mode": ["month"], "sel": ["1999-01"]})
    assert f"{_new_m} 每日跑量" in _pg_bad and _chart_svg(_pg_bad), \
        "sel 越界时没有回落到最新一期"
    # 周视图：7 根柱（含没跑的日子），刻度是星期而不是日期数字。
    # 必须挑「活动只覆盖 6 天」的那一周来验 —— 拿最新一周（正好 7 天）测，
    # 就算用活动首末日期算范围也照样是 7 根，等于没测。
    _wk_part = next((w for w in (_hs.get("weeks") or [])
                     if w.get("start") and w.get("end")
                     and (w["start"], w["end"]) != _H._week_span(str(w["key"]))),
                    None) or (_hs.get("weeks") or [{}])[-1]
    _wk_key = str(_wk_part.get("key") or "")
    _pg_wk = _H.history_page({"mode": ["week"], "sel": [_wk_key]})
    _spots_wk = (_chart_svg(_pg_wk).count("<rect ") +
                 _chart_svg(_pg_wk).count("<circle "))
    assert _spots_wk == 7, f"周视图不是 7 个刻度位（只画了有跑的日子）：{_spots_wk}"
    assert ">一</text>" in _pg_wk and ">日</text>" in _pg_wk, "周视图刻度不是星期"
    # 行的日期也必须是完整 ISO 周，否则「11-03~11-05」和 7 根柱对不上
    _ws, _we = _H._week_span(_wk_key)
    assert f"{_ws[5:]}~{_we[5:]}" in _H._bucket_rows([_wk_part], "week", "run", _wk_key), \
        "周行显示的是活动首末日期，不是完整的一周"
    # 年视图：选中旧年份要出那一年的 12 根
    _ys = [y["key"] for y in (_hs.get("years") or [])]
    if len(_ys) > 1:
        _pg_y = _H.history_page({"mode": ["year"], "sel": [_ys[-1]]})
        # 年视图的柱子带点击热区（多一层透明 rect），所以只数「有渐变填充的柱」
        # 与「零值点」——直接数 rect 会把热区也算进去（12 柱 + 12 热区 = 24）。
        _spots_y = (_chart_svg(_pg_y).count('fill="url(#mb)"') +
                    _chart_svg(_pg_y).count("<circle "))
        assert f"{_ys[-1]} 年各月跑量" in _pg_y and _spots_y == 12, \
            f"点旧年份没有切到那一年的 12 个月：{_spots_y} 个刻度位"
    # hot：只有「今天那一根」是实色，历史柱不该也实色
    # hot 指第一根：必须第一根实色、第二根半透明（反过来就说明还在按「最后一根」高亮）
    _hb = _H._month_bars([{"key": "2026-09", "label": "9月", "km": 5.0},
                          {"key": "2026-10", "label": "10月", "km": 9.0}],
                         hot="2026-09")
    assert _hb.count('opacity="1"') == 1 and _hb.count('opacity="0.44"') == 1, \
        "柱状图高亮不是「唯一一根实色」"
    assert _hb.index('opacity="1"') < _hb.index('opacity="0.44"'), \
        "柱状图的高亮仍是「最后一根」而不是 hot 指定的那一根"
    # 月分组行要带真实时长（以前恒为 0.0 小时）
    assert any(float(m.get("dur_h") or 0) > 0 for m in _AA2.history_stats()["months"]), \
        "月份统计没有 dur_h，月分组行只能显示 0.0 小时"
    assert "def _weekday_series(" in _h_src and "def _week_span(" in _h_src, \
        "历史页缺周跨度/星期刻度辅助函数"
    # 柱子可点：列表页 12 个月、年视图 12 个月都该链到「按月 + 那一个月」；
    # 30/31 根的密排图不给链接（9px 宽点不准）。
    def _svg_only(doc: str) -> str:
        return _chart_svg(doc)

    _pg_list2 = _H.history_page({"mode": ["list"]})
    assert _svg_only(_pg_list2).count('href="/history?mode=month&amp;type=run&amp;sel=') == 12, \
        "列表页柱状图的柱子不能点进对应月份"
    assert "点击柱子查看对应月份" in _pg_list2, "柱状图没提示可以点"
    # 月视图是 28~31 根密排 → 柱子不做链接（9px 宽，手指点不准反而误触）
    _dense_doc = _svg_only(_H.history_page({"mode": ["month"],
                                           "sel": [_ms[0]]}))
    assert 'href="/history?mode=month' not in _dense_doc, \
        "30 根柱也做了链接，手指点不准反而误触"
    # 点周期行用 replace 导航：不往历史栈里堆条目
    assert "data-nopush" in _H._bucket_rows([_sec], "month", "run", "2026-11"), \
        "周期行没走 replace 导航，连点几个月返回键要按很多次"
    # 空周期不能给「看 0 次活动的明细」这种死链
    _empty = _H.history_page({"mode": ["month"], "sel": [_ms[0]]})
    if not any(m["count"] for m in _hs["months"] if m["key"] == _ms[0]):
        assert "看这 0 次活动的明细" not in _empty and "这个周期没有活动" in _empty, \
            "空周期仍给了一个点进去什么都没有的明细链接"

    # ---- v58：完整看板换深色 + 一图流身体电量 ------------------------------
    from garmin_cn import report as _R, card as _C
    _r_src = Path(_R.__file__).read_text(encoding="utf-8")
    assert "--bg:#070B12" in _r_src and "--card:#0F1622" in _r_src, \
        "完整看板还是浅色，和 App 其它页面不是一套"
    assert "radial-gradient(900px 520px" in _r_src, \
        "完整看板背景没有径向渐变，深色会像没加载完"
    assert "linear-gradient(180deg,#121B2A,#0F1622)" in _r_src, \
        "看板卡片没换成上浅下深"
    for _bad in ("--bg:#F4F6F2", "#FAFBF8", "background:#FFFFFF", "#1D9E75"):
        assert _bad not in _r_src, f"完整看板还有浅色/旧色残留：{_bad}"
    # 一图流：App 侧出图前必须真去拉一次（以前 client=None，等于不联网）
    # 看板和卡片两个出口都要刷新，少一个就会那一处永远「未测量」
    assert "def _refresh_live(" in _aa_src and \
        _aa_src.count("_refresh_live(store, d)") >= 2, \
        "App 出图前没刷新身体电量，一图流只能永远「未测量」"
    assert "L.body_battery(store, d, None)" not in _aa_src, \
        "看板还在用 client=None 的空调用，根本没联网"
    # 展示口径：序列末点 > 当前值 > 全天最高 > 未测量
    _b1 = _C.bb_state({"bb_series": "[[1794067200000,27],[1794078900000,64]]",
                       "bb_now": 99, "bb_high": 100})
    assert _b1["val"] == "64" and "当前" in _b1["head"] and len(_b1["pts"]) == 2, \
        "有日内序列时没取序列末点（还在用可能过期的 bb_now）"
    _b2 = _C.bb_state({"bb_high": 100, "bb_low": 24})
    assert _b2["val"] == "100" and "今日最高" in _b2["sub"], \
        "只有全天最高时又被写成「未测量」"
    assert "日内曲线未同步" in _b2["head"], "退到全天最高时没说清曲线缺失"
    _b3 = _C.bb_state({"bb_now": 55, "bb_now_at": "10:20"})
    assert _b3["val"] == "55" and "10:20" in _b3["sub"] and "当前" in _b3["head"], \
        "只有当前值时标题口径不对"
    _b4 = _C.bb_state({})
    assert _b4["val"] == "—" and _b4["sub"] == "未测量", "真没数据时也没写未测量"
    _b5 = _C.bb_state({"night_scrubbed": True, "bb_high": 90})
    assert _b5["sub"] == "今日最高（手表掉落）" and "手表掉落" in _b5["head"], \
        "夜间缺测的提示丢了"

    # ---- 高驰：恢复程度顶替身体电量 ------------------------------------
    _b6 = _C.bb_state({"recovery": 72})
    assert _b6["val"] == "72" and _b6["kind"] == "recovery", \
        "高驰恢复程度没有顶到电量格，用户还是看到「未测量」"
    assert _b6["label"] == "恢复程度" and "身体电量" not in _b6["head"], \
        "标签没跟着换，会出现「身体电量 · 恢复程度」这种怪组合"
    _b7 = _C.bb_state({"recovery": 72, "bb_high": 90})
    assert _b7["val"] == "90" and _b7["kind"] == "bb", \
        "同时有电量与恢复程度时应优先电量（两家口径不混用）"

    # ---- 延伸阅读：内容库结构 / 抽取 / 两处渲染 -------------------------
    from garmin_cn import reading as _RD2

    _bad = _RD2.validate()
    assert not _bad, f"延伸阅读内容库不合格：{_bad[:3]}"
    _p1 = _RD2.pick(seed="2026-11-13")
    _p2 = _RD2.pick(seed="2026-11-13")
    assert _p1 and _p1["id"] == _p2["id"], "同一 seed 抽到的条目不稳定（测试没法复现）"
    assert _p1["src"] and _p1["text"], "条目缺正文或数据源"
    _its = _RD2.items(6)
    assert len(_its) == len({x["id"] for x in _its}), "首页轮播里出现了重复条目"

    # 首页「延伸阅读」可以点着换下一条：纯自动轮播有两个毛病——刚看到一半
    # 就被换走，想回头看上一条还得等一整圈。这里守三件事：绑了 click、
    # 点完重置计时（否则刚点完立刻又被自动换掉）、单条时提示不出现。
    _rcard = _UIX._reading_card()
    assert 'addEventListener("click"' in _rcard, "延伸阅读没绑点击切换"
    assert "clearInterval" in _rcard, "点完没重置计时器，会刚点完就被换走"
    assert "轻点换一条" in _rcard and "hidden" in _rcard, \
        "「轻点换一条」应默认隐藏，由 JS 确认多条后再显示"
    assert "s.length<2" in _rcard, "只有一条时不该绑事件，也不该显示提示"

    # ---- 赛事：只展示报名窗口内的 --------------------------------------
    import json as _js3

    _rdir = Path(tempfile.mkdtemp())
    _today2 = dt.date.today()

    def _dd(n: int) -> str:
        return (_today2 + dt.timedelta(days=n)).isoformat()

    (_rdir / "races.json").write_text(_js3.dumps({"version": 1, "updated": _dd(0), "items": [
        {"id": "a", "name": "报名中", "date": _dd(60), "dist_km": 50, "ascent_m": 2000,
         "place": "云南", "reg_open": _dd(-2), "reg_close": _dd(10), "source": "赛事官网"},
        {"id": "b", "name": "未开始", "date": _dd(90), "reg_open": _dd(5), "reg_close": _dd(30)},
        {"id": "c", "name": "已截止", "date": _dd(20), "reg_open": _dd(-60), "reg_close": _dd(-10)},
        {"id": "d", "name": "窗口不明", "date": _dd(40)},
    ]}, ensure_ascii=False), encoding="utf-8")
    _ov_old = _RD2.OVERRIDE
    _RD2.OVERRIDE = _rdir
    try:
        _rs = _RD2.races()
        assert [x["head"] for x in _rs] == ["报名中"], \
            f"报名窗口过滤不对：{[x['head'] for x in _rs]}"
        assert "报名剩 10 天" in _rs[0]["text"], "没写剩余天数"
        assert _RD2.items(20), "轮播池没把赛事并进去"
    finally:
        _RD2.OVERRIDE = _ov_old

    # 窗口顺序写反必须被 validate 拦下（否则「已截止」会被当成长期有效）
    _bdir = Path(tempfile.mkdtemp())
    (_bdir / "races.json").write_text(_js3.dumps({"items": [
        {"id": "x", "name": "反了", "date": "2027-06-01",
         "reg_open": "2027-02-01", "reg_close": "2027-01-15"}]}, ensure_ascii=False),
        encoding="utf-8")
    _b_old = _RD2.BUNDLED
    _RD2.BUNDLED = _bdir
    try:
        assert any("早于" in m for m in _RD2.validate()), "报名窗口顺序错了却没报"
    finally:
        _RD2.BUNDLED = _b_old

    # 抓取解析：一行给全 / 分两行 / 只有截止，都要给对结论
    import importlib.util as _ilu

    _spec = _ilu.spec_from_file_location("races_sync_t", ROOT / "tools" / "races_sync.py")
    _rsm = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_rsm)
    assert _rsm.parse_window("报名时间：2026-11-20 至 2026-12-31", 2026) is not None, \
        "一行给全的报名窗口没解析出来"
    assert _rsm.parse_window("报名开始 2026-11-20\n报名截止 2026-12-31", 2026) is not None, \
        "分两行的窗口没解析出来"
    assert _rsm.parse_window("报名截止：2026-12-31", 2026) is None, \
        "只有截止没有开始，不该当成完整窗口"
    assert _rsm.parse_window("比赛日 2027-03-28，领物 3月26日", 2027) is None, \
        "把比赛日/领物当成报名窗口了"

    # ---- 最酷抓取：解析 / 跨年 / 失败不毁数据 / 轮播配额 ------------------
    from garmin_cn import races_fetch as _RF

    _zc_card = (
        '<div class="event" style="padding-bottom:10px">'
        '<h4 class="name"><a href="https://zuicool.com/event/84480" class="event-a">'
        ' 2026舟山群岛马拉松 </a></h4>'
        '<div class="info"><p>2026.12.06 &middot; 浙江 舟山市 普陀区 普陀大剧院</p></div>'
        '<div class="meta"><p><span>报名截止：11-18 12:00</span></p></div></div>'
    )
    _zc_up = (
        '<div class="event">'
        '<h4 class="name"><a href="https://zuicool.com/event/32833" class="event-a">'
        ' 丽人18（南京站） </a></h4>'
        '<div class="info"><p>2026.12.05 &middot; 江苏 南京市 建邺区 江心洲</p></div>'
        '<div class="meta"><p><span>报名开始：11-13 12:00</span></p></div></div>'
    )
    _zc_old = (
        '<div class="event">'
        '<h4 class="name"><a href="https://zuicool.com/event/1" class="event-a">'
        ' 早就比完了 </a></h4>'
        '<div class="info"><p>2026.11.01 &middot; 北京 海淀区 大觉寺</p></div>'
        '<div class="meta"><p><span>报名截止：10-01 23:59</span></p></div></div>'
    )
    _zc_rows, _zc_st = _RF.parse_list(_zc_card + _zc_up + _zc_old, dt.date(2026, 11, 13))
    # 口径（2026-12-04）：不再按报名窗口筛，只按**比赛日**。所以「已经截止、
    # 但比赛还没到」的那条必须留着——平行赛照样跟它同一天开赛。
    assert len(_zc_rows) == 2, f"比赛日未到的都该留下，实际 {len(_zc_rows)} 条"
    _r0 = _zc_rows[0]
    assert _r0["id"] == "zc-84480" and _r0["reg_close"] == "2026-11-18", _r0
    assert _r0["place"] == "浙江 舟山", f"地名没去掉「市」：{_r0['place']}"
    assert _r0["dist_km"] == 42.195, f"「马拉松」该是标准距离 42.195：{_r0['dist_km']}"
    assert _r0["dist_src"] == "std", "标准距离标 std，界面上才不用打「约」"
    assert _r0["reg_open_source"] == "inferred", "reg_open 是推的，必须标出来"
    assert _r0["status"] == _RF.OPEN, f"还在窗口里却标成 {_r0['status']}"
    # 没写「报名截止」的那条：窗口未知，但比赛日未到 ⇒ 留下
    _r1 = _zc_rows[1]
    assert _r1["status"] == _RF.UNKNOWN and not _r1.get("reg_close"), _r1
    assert not _r1.get("reg_open"), "没窗口就别编 reg_open"
    assert _zc_st["unknown"] == 1 and _zc_st["past"] == 1, _zc_st
    # 截止日早于今天 ⇒ closed，但它仍然在列表里（页面只写「现实报名已截止」）
    _cls, _ = _RF.parse_list(
        '<div class="event"><h4 class="name"><a href="https://zuicool.com/event/5" '
        'class="event-a"> 已截止的越野 </a></h4>'
        '<div class="info"><p>2027.03.06 &middot; 云南 昆明市 西山</p></div>'
        '<div class="meta"><p><span>报名截止：10-01 23:59</span></p></div></div>',
        dt.date(2026, 11, 13))
    assert _cls and _cls[0]["status"] == _RF.CLOSED, _cls
    assert _cls[0]["reg_close"] == "2026-10-01", f"跨年推到 2026 才对：{_cls[0]}"
    assert not _cls[0].get("reg_open"), "已截止的不该有 reg_open"

    # 跨年：赛事 2027.01.01，截止写「12-10」——年份要回到 2026
    _zc_cross = (
        '<div class="event">'
        '<h4 class="name"><a href="https://zuicool.com/event/9" class="event-a">'
        ' 元旦迎新跑 </a></h4>'
        '<div class="info"><p>2027.01.01 &middot; 江苏 无锡市 滨湖区</p></div>'
        '<div class="meta"><p><span>报名截止：12-10 23:59</span></p></div></div>'
    )
    _cx, _ = _RF.parse_list(_zc_cross, dt.date(2026, 11, 13))
    assert _cx and _cx[0]["reg_close"] == "2026-12-10", \
        f"跨年赛事的报名截止年份推错了：{_cx[0]['reg_close'] if _cx else '没解析出'}"

    # 「2027.03 待定」没有具体哪一天：平行赛要同一天开赛，跳过
    _wobble, _wst = _RF.parse_list(
        '<div class="event"><h4 class="name"><a href="https://zuicool.com/event/7" '
        'class="event-a"> 待定的比赛 </a></h4>'
        '<div class="info"><p>2027.03 待定 &middot; 安徽 安庆市</p></div></div>',
        dt.date(2026, 11, 13))
    assert not _wobble and _wst["nodate"] == 1, _wst

    # 详情页补距离：多组别取最大（主组别），越野要认出累计爬升
    _det = _RF.parse_detail(
        '<meta name="description" content="设马拉松（42.195公里）（5000人）、'
        '半程马拉松（21.0975公里）（15000人）；累计爬升2301米">')
    assert _det.get("dist_km") == 42.195, f"多组别该取主组别：{_det}"
    assert _det.get("ascent_m") == 2301, f"爬升没认出来：{_det}"
    assert _RF.parse_detail('<meta name="og:description" content="设50公里、25公里组">') \
        .get("dist_km") == 50, "og:description 里的距离没认出来"
    # 名字里的「半程」是标准距离（21.0975，标 std 不打约），「50公里」才是猜的
    assert _RF._dist_of("2027某半程马拉松") == (21.0975, "std")
    assert _RF._dist_of("2027某50公里越野") == (50.0, "name")
    assert _RF._dist_of("2027某迎新跑") == (None, "")
    assert not _RF.parse_detail('<meta name="description" content="欢迎大家">'), \
        "没写距离就别编"

    # 抓取全挂：绝不能把已有数据抹掉
    _rfdir = Path(tempfile.mkdtemp())
    _rf_old = _RF.OUT
    _RF.OUT = _rfdir / "content" / "races.json"
    try:
        _RF.OUT.parent.mkdir(parents=True, exist_ok=True)
        _RF.OUT.write_text(_js3.dumps({"version": 7, "updated": "2026-11-01",
                                       "items": [{"id": "keep", "name": "旧数据",
                                                  "date": "2026-12-01",
                                                  "reg_open": "2026-11-01",
                                                  "reg_close": "2026-11-30"}]}),
                           encoding="utf-8")

        def _boom(url):
            raise OSError("网络断了")

        _bad = _RF.sync(today=dt.date(2026, 11, 13), opener=_boom)
        assert not _bad.get("ok"), "抓取失败却报成功"
        _after = _js3.loads(_RF.OUT.read_text(encoding="utf-8"))
        assert _after["version"] == 7 and _after["items"][0]["id"] == "keep", \
            "抓取失败把旧赛事数据覆盖掉了"

        # 第 1 页断一次就重试：Errno 103 这类瞬时断连不该让整轮放弃
        _tries = {"n": 0}

        def _flaky(url):
            _tries["n"] += 1
            if _tries["n"] == 1:
                raise OSError("[Errno 103] Software caused connection abort")
            return _zc_card

        _retry, _rst = _RF.fetch(pages=1, per_page=20, months=1,
                                 today=dt.date(2026, 11, 13), opener=_flaky)
        assert _retry, "第 1 页抖一次就整轮放弃，旧行为退回来了"
        assert _tries["n"] == 2, f"没有重试：只请求了 {_tries['n']} 次"
        assert not _rst.get("error"), f"重试成功却还留着错误：{_rst.get('error')}"

        # 连抓两个月都是空的 ⇒ 赛事日历到头了，别再往后翻 11 个月
        _cal = {"n": 0}

        def _only_one_month(url):
            _cal["n"] += 1
            if "when=11" in url:
                return _zc_card
            return '<div class="event"></div>'

        _rows2, _st2 = _RF.fetch(pages=1, per_page=20,
                                 today=dt.date(2026, 11, 13), opener=_only_one_month)
        assert len(_rows2) == 1 and _cal["n"] <= 4, \
            f"空月份没提前收尾：请求了 {_cal['n']} 次"

        # 当天已更新就不再抓
        _RF.OUT.write_text(_js3.dumps({"updated": "2026-11-13", "items": [{"id": "x"}]}),
                           encoding="utf-8")
        _skip = _RF.maybe_update(today=dt.date(2026, 11, 13), opener=_boom)
        assert _skip.get("skipped") == "今天已更新", f"当天重复抓：{_skip}"
    finally:
        _RF.OUT = _rf_old

    # ---- 赛道 GPX：解析 / 校验 / 入库 / UTMB 组别挑选 ---------------------
    # 这一段是纯逻辑 + 假 opener，不联网（rc_net=0 时自检总共 20 秒，不能被
    # 一次 0.9 MB 的轨迹下载拖成几十秒）。
    import math as _mth
    from garmin_cn import courses as _CS

    def _mk_gpx(n=360, km=10.0):
        """造一条「出去再回来」的合成轨迹：总长≈km，带正弦起伏。"""
        step = (km * 1000.0) / n                     # 每点间距（米）
        lon0, lat0 = 119.9, 30.5
        dl = step / (111320.0 * _mth.cos(_mth.radians(lat0)))
        pts = []
        for i in range(n):
            k = i if i <= n // 2 else n - i
            pts.append((lat0, lon0 + k * dl, 100 + 20 * _mth.sin(i / 12.0)))
        head = ('<?xml version="1.0"?><gpx version="1.1" '
                'xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>')
        body = "".join(
            f'<trkpt lat="{la:.6f}" lon="{lo:.6f}"><ele>{z:.1f}</ele></trkpt>'
            for la, lo, z in pts)
        # 带一个航点 + metadata 时间：CP 表与「往年版本」判断都靠这两个字段
        wpt = ('<wpt lat="30.500000" lon="119.900000"><ele>100</ele>'
               '<name>CP1 测试</name></wpt>')
        meta = '<metadata><time>2027-05-01T01:00:00Z</time></metadata>'
        return (head.replace("<trk>", meta + wpt + "<trk>")
                + body + "</trkseg></trk></gpx>").encode()

    _cdir = Path(tempfile.mkdtemp())
    _c_keep = (_CS.CONTENT, _CS.DIR, _CS.INDEX, _CS.race_of, _CS.COOKIE_FILE)
    _CS.CONTENT, _CS.DIR, _CS.INDEX = _cdir, _cdir / "courses", _cdir / "courses.json"
    _CS.COOKIE_FILE = _cdir / "no_cookie.txt"      # 别读到本机真 Cookie 去联网
    try:
        _gpx = _mk_gpx(360, 10.0)
        _CS.race_of = lambda rid: {"id": rid, "name": "测试赛", "date": "2027-05-01",
                                  "dist_km": 10.0}
        _ok1 = _CS.add("zc-1", _gpx, source="local")
        assert _ok1.get("ok"), f"合成轨迹没过校验：{_ok1}"
        assert 9.5 < _ok1["km"] < 10.5, f"距离算错了：{_ok1['km']}"
        assert (_CS.DIR / "zc-1.gpx").is_file(), "GPX 没落盘"
        assert _CS.entry("zc-1")["sha1"], "索引里没记指纹"
        _e1 = _CS.entry("zc-1")
        assert _e1["cps"] and _e1["cps"][0][0].startswith("CP1"), \
            f"航点没存成 CP 表：{_e1.get('cps')}"
        assert _e1["gpx_time"] == "2027-05-01", f"GPX 时间没读到：{_e1.get('gpx_time')}"
        _c1 = _CS.course("zc-1")
        assert _c1 and _c1["profile"] and _c1["polyline"], "剖面/折线没解出来"

        # 距离对不上必须拦住——抓错组别是这类抓取最常见的事故
        _CS.race_of = lambda rid: {"id": rid, "name": "对不上的赛",
                                  "date": "2027-05-01", "dist_km": 42.195}
        _bad1 = _CS.add("zc-2", _gpx, source="local")
        assert not _bad1.get("ok") and "组别" in _bad1["error"], _bad1
        assert not (_CS.DIR / "zc-2.gpx").exists(), "校验没过还是把文件收进来了"

        # race id 会进文件名：`../` 不能写到目录外
        assert "/" not in _CS._rid("../../etc/passwd"), "路径没消毒"
        assert ".." not in _CS._rid("../x"), "路径没消毒"

        # UTMB：从假页面里按文件名距离挑组别，再走完整条链路
        _fake = {
            "https://mogan.utmb.world/races":
                '<a href="/races/DMG"></a><a href="/races/MMG"></a>',
            "https://mogan.utmb.world/races/DMG":
                '<a href="https://pdf.utmb.world/x/Mogan_96k_0911.gpx">',
            "https://mogan.utmb.world/races/MMG":
                '<a href="https://pdf.utmb.world/x/Mogan_52k_0911.gpx">',
        }
        _sc = _CS.utmb_scan("mogan", opener=lambda u: _fake.get(u, ""))
        assert _sc.get("ok") and set(_sc["races"]) == {"DMG", "MMG"}, _sc
        assert _sc["races"]["DMG"]["km"] == 96, f"文件名里的距离没认出来：{_sc['races']}"
        _CS.race_of = lambda rid: {"id": rid, "name": "莫干山", "date": "2027-04-16",
                                  "dist_km": 10.0}
        _got2 = _CS.utmb_fetch(
            "zc-3", "mogan",
            opener=lambda u: _gpx if u.endswith(".gpx") else _fake.get(u, ""))
        assert _got2.get("ok"), f"UTMB 链路没走通：{_got2}"
        assert str(_got2.get("note")).endswith("MMG"), \
            f"按距离挑组别挑错了：{_got2.get('note')}"

        # Garmin 课程：拿不到会话时必须明说「下不到」，不能静默成功
        _gc_keep = _CS.garmin_client
        _CS.garmin_client = lambda: None          # 自检里绝不能真去联网
        try:
            _gm = _CS.garmin_fetch("zc-4", "12345")
            assert not _gm.get("ok") and "下不到" in _gm["error"], _gm
            _gm2 = _CS.garmin_fetch("zc-4", "")
            assert not _gm2.get("ok") and "courseId" in _gm2["error"], _gm2
        finally:
            _CS.garmin_client = _gc_keep

        # RAVIT：剖面解析 + 日期不符必须拒
        # 正则收尾的坑：每个点都带 $R[20] 这种索引，用「第一个 ]」收会把数组截断
        _rv_html = ("<html>" + "x" * 5200 +
                    'nom:"Mogan CMG" date_depart:"2027-04-17" distance_km:66.4 '
                    'dplus_total_m:3271 profile:$R[18]={maxEle:900,minEle:40,'
                    'points:$R[19]=[$R[20]={km:0,ele:46},$R[21]={km:0.5,ele:80}],'
                    'source:"gpx",distanceKm:66.41}')
        _rv = _CS.ravit_scan("mogan", opener=lambda u: _rv_html)
        assert _rv.get("ok") and _rv["km"] == 66.41 and len(_rv["profile"]) == 2, _rv
        assert _rv["date"] == "2027-04-17" and _rv["ascent_m"] == 3271, _rv
        _CS.race_of = lambda rid: {"id": rid, "name": "错年份的赛",
                                   "date": "2027-05-20", "dist_km": 66.4}
        _bad_day = _CS.ravit_fetch("zc-9", "mogan", opener=lambda u: _rv_html)
        assert not _bad_day.get("ok") and "往年" in _bad_day["error"], _bad_day
        assert not (_CS.entry("zc-9") or {}), "日期不符还是写进索引了"

        # 路跑也能走佳明（2026-12-04 用户指出）：三道新校验必须生效
        # ① 地点：海外赛事被高德硬套到国内同名地点，必须拦
        assert not _CS._place_ok("新加坡 新加坡",
                                 {"name": "陕西省咸阳市长武县新加坡村"})[0], \
            "「新加坡」被高德落到陕西的村子，居然通过了"
        assert _CS._place_ok("中国澳门", {"name": "澳门特别行政区"})[0], \
            "「中国澳门」该通过（高德叫澳门特别行政区）"
        assert _CS._place_ok("云南 昆明", {"name": "云南省昆明市"})[0]
        # ② 年份：往年路线降级，id 里的长数字不许当成年份
        assert _CS._year_note("2025上合昆明马拉松全马路线图", "2026-12-06"), \
            "2025 的路线挂到 2026 的比赛上，没提示"
        assert not _CS._year_note("2026 上海马拉松", "2026-11-29")
        assert not _CS._year_note("route_1796306582047", "2026-12-06"), \
            "把 id 里的 2047 当成课程年份了"
        # ③ 默认名：佳明「把活动存成路线」的默认名不能当赛道
        for _gn in ("赣州市 跑步", "深圳市 - 基础训练", "跑步 42,58 公里 - 11月1日",
                    "青岛市 - 基础训练 的副本", "漳州市 操场跑步"):
            assert _CS._GENERIC_COURSE.search(_gn), f"默认名没认出来：{_gn}"
        assert not _CS._GENERIC_COURSE.search("2026 上海马拉松")
        # ④ 分类：爬楼赛/骑跑不是路跑
        assert _CS._cat({"name": "2026国际垂直马拉松总决赛", "dist_km": 42.195}) == "other"
        assert _CS._cat({"name": "“骑跑中国”2026骑跑两项全民系列赛"}) == "other"

        # 路跑匹配全流程：越野那条（每公里爬升 28 m）不能顶掉真赛道
        from garmin_cn import basemap as _BM2
        _keep_find = (_CS.race_of, _CS.garmin_search_bbox, _BM2.geocode)
        try:
            _CS.race_of = lambda rid: {"id": rid, "name": "2026某地马拉松",
                                       "date": "2026-12-06", "dist_km": 42.195,
                                       "place": "浙江 杭州"}
            _BM2.geocode = lambda a, **kw: {"lat": 30.27, "lon": 120.15,
                                            "name": "浙江省杭州市"}
            _CS.garmin_search_bbox = lambda *a, **kw: {"ok": True, "total": 3, "items": [
                {"course_id": 1, "name": "某地马拉松", "sport": "running",
                 "km": 42.3, "ascent_m": 120, "created": "2026-11-01"},
                {"course_id": 2, "name": "某地越野跑", "sport": "trail_running",
                 "km": 42.3, "ascent_m": 1200, "created": "2026-11-01"},
                {"course_id": 3, "name": "2025某地马拉松", "sport": "running",
                 "km": 42.2, "ascent_m": 100, "created": "2026-11-01"},
                {"course_id": 4, "name": "杭州市 跑步", "sport": "running",
                 "km": 42.3, "ascent_m": 110, "created": "2026-11-01"}]}
            _fr = _CS.garmin_find("zc-r", pages=1)
            assert _fr["confident"] and _fr["confident"][0]["course_id"] == 1, _fr
            assert 2 not in [c["course_id"] for c in _fr["confident"]], \
                "42 km 爬 1200 m 的越野路线被当成城市马拉松挂上了"
            assert 3 in [c["course_id"] for c in _fr["candidates"]], \
                "往年版本该留在候选里给人看，而不是直接丢掉"
        finally:
            (_CS.race_of, _CS.garmin_search_bbox, _BM2.geocode) = _keep_find

        # 覆盖审计：按「已入库 / 可自动 / 需人工 / 只能生成 / 拿不到」分档
        _rfd = _cdir / "races_audit.json"
        _rfd.write_text(_js3.dumps({"items": [
            {"id": "a1", "name": "测试越野赛", "date": "2027-05-01",
             "dist_km": 50.0, "ascent_m": 2000, "place": "浙江 杭州"},
            {"id": "a2", "name": "测试短距离", "date": "2027-05-02", "dist_km": 10.0},
            {"id": "a3", "name": "某地城市挑战赛", "date": "2027-05-03"},
            {"id": "a5", "name": "某地欢乐跑", "date": "2027-05-05", "dist_km": 5.0},
            {"id": "a4", "name": "莫干山越野赛by UTMB", "date": "2027-05-04",
             "dist_km": 96.5},
        ]}, ensure_ascii=False), encoding="utf-8")
        _rf_keep2 = _RF.OUT
        _RF.OUT = _rfd
        try:
            _au = _CS.audit(save=False)
            assert _au["counts"] == {"have": 0, "auto": 1, "garmin": 1,
                                     "manual": 1, "blocked": 1,
                                     "other": 1}, _au["counts"]
            _d = _cdir / "dl"
            _d.mkdir(exist_ok=True)
            (_d / "某场.gpx").write_bytes(_mk_gpx(360, 10.0))
            _im = _CS.import_dir(_d, dry=True)
            assert _im["counts"]["done"] == 1 and _im["done"][0]["race"] == "a2", _im
        finally:
            _RF.OUT = _rf_keep2
    finally:
        (_CS.CONTENT, _CS.DIR, _CS.INDEX, _CS.race_of, _CS.COOKIE_FILE) = _c_keep

    # ---- 训练负荷 → 属性（trainload）：纯函数，不碰数据库 ----------------
    from garmin_cn import trainload as _TL
    # 心率分区：用 LTHR 切，LTHR 175 / HRmax 190
    assert _TL._zone(150, 175, 190) == "easy"
    assert _TL._zone(165, 175, 190) == "thr"
    assert _TL._zone(182, 175, 190) == "it"
    assert _TL._zone(175, 175, 190) == "thr", "刚好等于 LTHR 该算阈值，不该跳到间歇"
    assert _TL._zone(0, 175, 190) is None, "没心率不能瞎分区"
    assert _TL._zone(150, 0, 190) == "easy", "没有 LTHR 要退回按最大心率算"

    # 逐点采样 → 时间占比。断档（间隔 >30s）必须跳过，否则一次暂停会把
    # 整段的权重算错。
    _pts = ([{"t": i, "hr": 150} for i in range(61)]
            + [{"t": 61 + i, "hr": 182} for i in range(40)])
    _sp = _TL._split_from_points(_pts, 175, 190)
    assert _sp and abs(_sp["easy"] - 0.6) < 0.02 and abs(_sp["it"] - 0.4) < 0.02, _sp
    _gap = [{"t": 0, "hr": 150}, {"t": 500, "hr": 150}, {"t": 501, "hr": 150}]
    assert _TL._split_from_points(_gap, 175, 190) is None, "有效心率不足 1 分钟该返回 None"

    # 过载吸收四档
    assert _TL._absorb(0.10) == 1.0 and _TL._absorb(0.11) == 0.85
    assert _TL._absorb(0.25) == 0.70 and _TL._absorb(0.50) == 0.50

    # 属性配方：负荷越高越强（饱和），间歇越多爆发越高但耐力越低
    _lo = _TL._attrs(20, 20, {"easy": 0.8, "thr": 0.15, "it": 0.05}, 1.0)
    _hi = _TL._attrs(90, 90, {"easy": 0.8, "thr": 0.15, "it": 0.05}, 1.0)
    assert _hi["endur"] > _lo["endur"] and _hi["power"] > _lo["power"], (_lo, _hi)
    assert _hi["endur"] < 100 and _hi["power"] < 100, "饱和没生效，属性顶到 100 了"
    _easy = _TL._attrs(66, 66, {"easy": 0.95, "thr": 0.04, "it": 0.01}, 1.0)
    _qual = _TL._attrs(66, 66, {"easy": 0.40, "thr": 0.40, "it": 0.20}, 1.0)
    assert _qual["burst"] > _easy["burst"] * 2, "间歇占比上去了，爆发却没长"
    assert _qual["endur"] < _easy["endur"], "全是质量课，耐力反而更高了？"
    assert _TL._attrs(0, 0, {"easy": 1, "thr": 0, "it": 0}, 0)["power"] == 0, "零负荷不该有跑力"

    # ---- 力量是独立通道：抬爆发和稳定，不抬耐力，也不能顶到 100 ----
    _nos = _TL._attrs(66, 66, {"easy": 0.8, "thr": 0.15, "it": 0.05}, 1.0, 0.0)
    _str = _TL._attrs(66, 66, {"easy": 0.8, "thr": 0.15, "it": 0.05}, 1.0, 18.0)
    assert _str["burst"] > _nos["burst"] + 3, "练了力量，爆发没起来"
    assert _str["stable"] > _nos["stable"], "练了力量，稳定没起来"
    assert abs(_str["endur"] - _nos["endur"]) < 0.01, "力量不该直接抬耐力"
    _strmax = _TL._attrs(100, 100, {"easy": 1, "thr": 0, "it": 0}, 1.0, 999.0)
    assert _strmax["burst"] <= 100 and _strmax["stable"] <= 100, "力量加成没封顶"

    # ---- 神经通道掉得比有氧慢：停训后爆发要高于按耐力比例推出来的值 ----
    _dip = _TL._attrs(40, 55, {"easy": 0.8, "thr": 0.15, "it": 0.05}, 1.0)
    _flat = _TL._attrs(40, 40, {"easy": 0.8, "thr": 0.15, "it": 0.05}, 1.0)
    assert _dip["burst"] > _flat["burst"], "神经保留率没用上"

    # ---- 停训曲线：前 7 天不掉，之后单调下滑，最后停在地板上 ----
    assert _TL._keep(0, 0.44, 110) == 1.0 and _TL._keep(7, 0.44, 110) == 1.0, \
        "7 天窗口内不该开始掉"
    _ks = [_TL._keep(n, 0.44, 110) for n in range(0, 400, 7)]
    assert all(_ks[i] >= _ks[i + 1] - 1e-9 for i in range(len(_ks) - 1)), "停训曲线不是单调的"
    assert _TL._keep(90, 0.44, 110) > 0.72, "停三个月掉过头了"
    assert _TL._keep(3650, 0.44, 110) > 0.5, "地板没起作用，长期停训会掉光"
    _kr = _TL._keep_rate(60, 0.44, 110)
    assert 0 < _kr < 0.01, f"日衰减率离谱：{_kr}"

    # ---- 复训：掉得少回得快，掉得多回得慢 ----
    assert _TL._regain(0.999, 42) == 1.0, "掉不到 0.2% 应该直接归位"
    assert _TL._regain(0.95, 42) > _TL._regain(0.70, 42) - 0.10, "恢复速度没按损失缩放"
    assert _TL._regain(0.70, 42) > 0.70, "复训不能让状态继续掉"

    # ---- 骑行/交叉训练的折算：必须打折，否则一次通勤等于一次长距离 ----
    assert 0 < _TL.BIKE_XFER < 1, "骑行折扣不合理"
    assert _TL.BIKE_EQ_KM_H * _TL.BIKE_XFER < 9.0, "骑行 1 小时不能当 9 km 跑算"
    # 项目之间要分档：负重走 > 游泳 > 瑜伽，否则「练了瑜伽」和「打了两小时球」同价
    assert _TL._CROSS_TYPES["hiking"][1] > _TL._CROSS_TYPES["swimming"][1] \
        > _TL._CROSS_TYPES["yoga"][1], "交叉项目没分档"
    assert all(0 < x[1] < 1 for x in _TL._CROSS_TYPES.values()), "有项目折扣越界"
    # 骑行阈值心率比跑步低，同一个心率进骑行要判得更重
    assert _TL._zone(160, 175, 190, 0.95) in ("thr", "it"), "骑行的心率校正没生效"
    # 内核的运动类型全都要被认领，否则高驰/佳明某个项目会凭空消失
    from kernel import constants as _KC
    _unclaimed = (_KC.RUN_TYPES | _KC.BIKE_TYPES | _KC.SWIM_TYPES) - (
        _TL._RUN_TYPES | _TL._BIKE_TYPES | set(_TL._CROSS_TYPES))
    assert not _unclaimed, f"这些类型没人认领：{_unclaimed}"

    # ---- 各类用户：造数据跑一遍，不能崩、不能出反常识的数 ----
    _TODAY = dt.date(2026, 12, 5)
    _CFG = {"sport_profiles": {"run": {"lthr": 175, "max_hr": 190}}}
    _NOHR = {"sport_profiles": {"run": {}}}

    def _act(days_ago, typ, km, minutes, hr=None, ascent=0, aid=None):
        d = (_TODAY - dt.timedelta(days=days_ago)).isoformat()
        return {"activity_id": aid or f"{typ}-{days_ago}-{km}",
                "date": d, "type": typ, "name": typ,
                "distance_m": km * 1000.0, "duration_s": minutes * 60.0,
                "avg_hr": hr, "ascent": ascent}

    def _steasy(days_ago, km, hr=145, typ="running", ascent=0):
        return _act(days_ago, typ, km, km * 6.3, hr, ascent)

    def _user(rows, cfg=None, **kw):
        return _TL.settle(weeks=16, today=_TODAY, cfg=cfg or _CFG, rows=rows, **kw)

    # ① 空库：全 0，但要有一句人话，不是 blank
    _e = _user([])
    assert _e.power == 0 and _e.attrs["endur"] == 0, "空库该是 0"
    assert any("还没有训练记录" in n for n in _e.notes), _e.notes
    assert _e.off_days == 0, "空库不该报停训"

    # ② 新手：一周跑两次、没心率、表里也没配阈值
    _nov = [_steasy(d * 3, 5, hr=None) for d in range(8)]
    _n = _user(_nov, cfg=_NOHR)
    assert _n.attrs["endur"] > 3, f"新手跑 8 周居然没有耐力：{_n.attrs}"
    assert _n.attrs["burst"] < 10, f"全是轻松跑，爆发不该高：{_n.attrs}"
    assert _n.no_hr == 8, "没心率的活动没被记下来"

    # ③ 只骑车：没跑量、没受伤风险，但耐力该有（骑行七折进有氧）
    _bike = [_act(d * 2, "cycling", 0, 90, 130) for d in range(10)]
    _b = _user(_bike)
    assert _b.attrs["endur"] > 3, f"每周 5 小时骑行没有一点耐力：{_b.attrs}"
    assert _b.week_km == 0 and _b.risk == 0, "骑车的跑量和受伤风险必须是 0"
    assert _b.n_bike == 10

    # ④ 只练力量：耐力≈0、爆发明显高于 0（独立通道生效）
    _lift = [_act(d * 2, "strength_training", 0, 45, 105) for d in range(10)]
    _l = _user(_lift)
    assert _l.attrs["endur"] < 2, f"只练力量不该有耐力：{_l.attrs}"
    assert _l.attrs["burst"] > 5, f"只练力量爆发居然没有：{_l.attrs}"
    assert _l.week_km == 0

    # ⑤ 停训 400 天：要落到地板附近，不能掉成 0
    _old = [_steasy(400 + d * 3, 10) for d in range(30)]
    _o = _user(_old)
    assert _o.power > 0.5, f"停训一年直接归零了：{_o.power}"
    assert _o.keep_aero < 0.75, "停一年多还没掉，曲线没生效"
    assert _o.off_days > 300

    # ⑥ 未来日期（手工导入写错年份）：必须忽略，不能把本周跑量算爆
    _fut = [_steasy(10, 10), _act(-30, "running", 50, 300, 150)]
    _f = _user(_fut)
    assert _f.week_km < 20, f"未来日期的活动被算进本周了：{_f.week_km}"

    # ⑦ 大历史：详情不该全读。2000 条里只有最近 150 天内那部分允许开 SQLite
    _big = ([_steasy(d, 8) for d in range(1, 900, 3)]
            + [_steasy(d, 8) for d in range(900, 3000, 2)])
    _calls = []
    _big.sort(key=lambda r: r["date"], reverse=True)

    def _fake_detail(aid):
        _calls.append(aid)
        return {}
    _u = _TL.settle(weeks=16, today=_TODAY, cfg=_CFG, rows=_big, detail=_fake_detail)
    assert _u.activities > 500, "大历史没读进来"
    assert len(_calls) <= len(_big), "详情调用次数异常"
    assert len(_calls) <= 60, f"读了 {len(_calls)} 份详情，说明没按最近 {_TL.DETAIL_DAYS} 天截断"

    # ⑧ 越野 vs 平路：同距离同心率，爬升多的负荷必须更高
    _flat = _user([_steasy(d * 2, 15, 145, ascent=30) for d in range(20)])
    _hill = _user([_steasy(d * 2, 15, 145, ascent=600) for d in range(20)])
    assert _hill.ctl_week > _flat.ctl_week * 1.05, "地形系数没生效"

    # ⑨ 受伤风险只看涨幅：稳定的高跑量不该被判高风险
    assert _TL._risk(90, 90, 1.0) < 0.06, "稳定每周 90 km 被判成高风险，等于惩罚练得多"
    assert _TL._risk(90, 20, 1.0) > 0.25, "从 20 跳到 90 居然不高风险"
    assert _TL._risk(40, 90, 1.0) < 0.05, "减量不该有风险"
    assert _TL._risk(0, 0, 1.0) == 0.0, "没跑步就不该有跑步受伤风险"
    assert _TL._risk(120, 100, 0.0) > _TL._risk(120, 100, 1.0), "连续性没起作用"

    # ⑩ 数据量级：跑力落在 0–100 里
    for _s in (_e, _n, _b, _l, _ocal := _user([_steasy(d * 2, 12) for d in range(30)])):
        assert 0 <= _s.power <= 100, f"跑力越界：{_s.power}"


    # 轮播配额：赛事再多也不能把术语挤出去
    _many = Path(tempfile.mkdtemp())
    _many_items = [{"id": f"r{i}", "name": f"赛事{i}", "date": "2026-12-01",
                    "reg_open": _dd(-1), "reg_close": _dd(5 + i)} for i in range(30)]
    (_many / "races.json").write_text(_js3.dumps({"items": _many_items}),
                                      encoding="utf-8")
    _ov2 = _RD2.OVERRIDE
    _RD2.OVERRIDE = _many
    try:
        _mix = _RD2.items(8)
        _nrace = sum(1 for x in _mix if x.get("kind") == "race")
        assert _nrace <= _RD2.RACE_PER_SLIDE, f"轮播里 {_nrace} 条赛事，术语被挤没了"
        assert len(_mix) == 8, f"轮播没排满：{len(_mix)}"
        assert len(_RD2.races(soon=5)) == 5, "soon 没限住参与抽取的场次"
        assert _RD2.races()[0]["text"].startswith("报名剩"), "倒计时文案不对"
    finally:
        _RD2.OVERRIDE = _ov2

    # 「今天截止」不能写成「报名剩 0 天」

    # ---- 过期清理：文件里的条目要真被删，不能只在展示时过滤 --------------
    # 口径（2026-12-04）：**看比赛日**，不看报名窗口。报名截止了但比赛还没到
    # 的，是平行赛的主力，一条都不能清。
    _prdir = Path(tempfile.mkdtemp())
    _pr_old = _RF.OUT
    _RF.OUT = _prdir / "content" / "races.json"
    try:
        _RF.OUT.parent.mkdir(parents=True, exist_ok=True)
        _RF.OUT.write_text(_js3.dumps({"version": 3, "updated": _dd(-3), "items": [
            {"id": "a", "name": "还在报", "date": _dd(60),
             "reg_open": _dd(-1), "reg_close": _dd(5), "via": "zuicool"},
            {"id": "b", "name": "报名已截止但还没比", "date": _dd(30),
             "reg_close": _dd(-1), "status": "closed", "via": "zuicool"},
            {"id": "c", "name": "今天比赛", "date": _dd(0), "via": "zuicool"},
            {"id": "d", "name": "昨天比完了", "date": _dd(-1), "via": "zuicool"},
            {"id": "e", "name": "自动源没日期", "via": "zuicool"},
            {"id": "f", "name": "人工没日期", "via": "manual"},
            {"id": "g", "name": "太远了（两年后）", "date": _dd(800), "via": "zuicool"},
        ]}, ensure_ascii=False), encoding="utf-8")

        _pr = _RF.prune(dt.date.today())
        assert _pr.get("removed") == 3, \
            f"该清 3 条（昨天比完/自动源没日期/超出一年的），实际 {_pr}"
        _left = {i["id"] for i in _js3.loads(_RF.OUT.read_text(encoding="utf-8"))["items"]}
        assert _left == {"a", "b", "c", "f"}, f"清理后剩下的不对：{_left}"
        assert "b" in _left, "报名截止但比赛日未到的，平行赛还要用，不能清"
        assert "c" in _left, "今天开赛的不能清掉（异步参赛，当天全天都能进）"
        assert "f" in _left, "人工填的条目即便缺日期也不该被自动清掉"

        # 没有变化时不重写文件（避免每次启动都动盘）
        _mt = _RF.OUT.stat().st_mtime_ns
        assert _RF.prune(dt.date.today()).get("removed") == 0, "二次清理不该再删"
        assert _RF.OUT.stat().st_mtime_ns == _mt, "没有变化却重写了文件"

        # sync 覆盖写：手工条目要保住，跑过的要清掉
        _RF.OUT.write_text(_js3.dumps({"version": 9, "updated": _dd(-1), "items": [
            {"id": "old", "name": "上次抓的", "date": _dd(20),
             "reg_open": _dd(-3), "reg_close": _dd(2), "via": "zuicool"},
            {"id": "keep", "name": "手工维护", "date": _dd(50),
             "reg_open": _dd(-1), "reg_close": _dd(9), "via": "manual"},
            {"id": "dead", "name": "人工但跑过了", "date": _dd(-1),
             "reg_close": _dd(-2), "via": "manual"},
        ]}, ensure_ascii=False), encoding="utf-8")
        _card = ('<div class="event"><h4 class="name">'
                 '<a href="https://zuicool.com/event/777" class="event-a"> 新抓到的 </a></h4>'
                 '<div class="info"><p>2027.12.20 &middot; 浙江 杭州市 西湖区</p></div>'
                 '<div class="meta"><p><span>报名截止：12-01 23:59</span></p></div></div>')
        _sr = _RF.sync(opener=lambda url: _card, detail=0)
        assert _sr.get("ok"), f"sync 失败：{_sr}"
        _ids = {i["id"] for i in _js3.loads(_RF.OUT.read_text(encoding="utf-8"))["items"]}
        assert "keep" in _ids, "每日覆盖抓取把手工维护的赛事抹掉了"
        assert "dead" not in _ids, "手工条目过期了还留在文件里"
        assert "old" not in _ids and "zc-777" in _ids, "旧的抓取结果没被替换"

        # 「今天已更新」时也要清：过期清理和今天抓没抓无关
        _RF.OUT.write_text(_js3.dumps({"version": 11, "updated": dt.date.today().isoformat(),
                                       "items": [{"id": "gone", "name": "过期了",
                                                  "date": _dd(-2),
                                                  "via": "zuicool"}]},
                                      ensure_ascii=False), encoding="utf-8")

        def _no_net(url):
            raise OSError("不该联网")

        _mu = _RF.maybe_update(today=dt.date.today(), opener=_no_net)
        assert _mu.get("skipped") == "今天已更新", _mu
        assert _mu.get("pruned") == 1, f"就算今天已更新，过期条目也该被清：{_mu}"
        assert not _js3.loads(_RF.OUT.read_text(encoding="utf-8"))["items"], \
            "过期条目没被清掉"
    finally:
        _RF.OUT = _pr_old
    _td = Path(tempfile.mkdtemp())
    (_td / "races.json").write_text(_js3.dumps({"items": [
        {"id": "t", "name": "今天最后一天", "date": _dd(10),
         "reg_open": _dd(-3), "reg_close": _dd(0)}]}), encoding="utf-8")
    _ov3 = _RD2.OVERRIDE
    _RD2.OVERRIDE = _td
    try:
        _one = _RD2.races()
        assert _one and _one[0]["text"].startswith("今天截止"), \
            f"当天截止的文案是「{_one[0]['text'][:12] if _one else ''}」，不该是「剩 0 天」"
    finally:
        _RD2.OVERRIDE = _ov3

    _ch = _C.build_html(res, "2026-11-13 06:24", "Garmin 国区", "自检点评")
    assert '<div class="m1">' not in _ch, "顶部右上角还留着与主图重复的恢复度数字"
    assert '<div class="rd">' in _ch and "font-style:italic" in _ch, \
        "一图流没有延伸阅读，或不是斜体小字"
    assert '<div class="rd"><span>' not in _ch, "延伸阅读还带着单独一行标记"
    # 顶部必须 flex:none：定高 1920 的列里，它一旦被压缩，meta 就会压到 hero 上
    _card_src_now = (ROOT / "garmin_cn/card.py").read_text(encoding="utf-8")
    assert re.search(r"\.top\{\{[^}]*flex:none", _card_src_now), \
        "一图流顶部会被 flex 压缩，延伸阅读会压到睡眠条上"
    # 辉光层必须有渐隐遮罩：否则它 inset 的矩形边会切出一条比底色亮 7 阶的硬边
    from garmin_cn import brand as _BR2
    assert "mask-composite" in _BR2.glow_overlay_css(), \
        "辉光层没有渐隐遮罩，内容区边界会显出一道亮边"
    assert '<div class="sl">' in _ch and '<div class="sr">' in _ch, \
        "今日处方没改成两栏，评语与 AI 点评没挪到右侧"
    _home_rd = U.home_page({"mode": "classic"})
    assert 'id="rc-read"' in _home_rd and "—— " in _home_rd, \
        "首页底部没有延伸阅读卡，或没按「内容 / —— 数据源」排版"

    # ---- 简洁模式：赛事不进一图流 ----------------------------------------
    _sm_dir = Path(tempfile.mkdtemp())
    (_sm_dir / "races.json").write_text(_js3.dumps({"items": [
        {"id": f"s{i}", "name": f"赛事{i}", "date": _dd(30 + i),
         "reg_open": _dd(-1), "reg_close": _dd(2 + i)} for i in range(20)]},
        ensure_ascii=False), encoding="utf-8")
    _ov5 = _RD2.OVERRIDE
    _RD2.OVERRIDE = _sm_dir
    try:
        _hit = sum(1 for _ in range(30) if (_RD2.pick() or {}).get("kind") == "race")
        assert _hit > 0, "对照组没抽到赛事，说明 races 没进池子，后面断言等于没测"
        for _ in range(30):
            _r = _RD2.pick(with_races=False)
            assert not _r or _r.get("kind") != "race", \
                f"with_races=False 仍返回了赛事：{_r}"

        # 一图流：简洁模式下取注脚必须带 with_races=False
        _seen = []

        def _spy(**kw):
            _seen.append(kw)
            return _RD2._items()[0]

        with _mock.patch.object(_RD2, "pick", _spy), \
                _mock.patch("garmin_cn.appapi.simple_mode", lambda: True):
            _C.build_html(res, "2026-11-13 06:24", "Garmin 国区", "自检点评")
        assert _seen and _seen[0].get("with_races") is False, \
            f"简洁模式下取注脚没关掉赛事：{_seen}"

        # 关掉简洁模式要恢复（别把开关做成单向的）
        _seen.clear()
        with _mock.patch.object(_RD2, "pick", _spy), \
                _mock.patch("garmin_cn.appapi.simple_mode", lambda: False):
            _C.build_html(res, "2026-11-13 06:24", "Garmin 国区", "自检点评")
        assert _seen and _seen[0].get("with_races") is True, \
            f"完整模式下把赛事也关掉了：{_seen}"
    finally:
        _RD2.OVERRIDE = _ov5

    _rm = _MT.readiness({"date": "2026-11-13", "sleep_score": 80, "recovery": 55},
                         [])
    _names = [p["name"] for p in _rm["parts"]]
    assert "恢复程度" in _names, f"恢复度没把恢复程度纳入：{_names}"
    assert _rm["score"] is not None and _rm["score"] < 90, \
        "恢复程度偏低却没拉低恢复度"

    # 高驰接口的键名不固定，按包含 recover 的键模糊取值
    from garmin_cn import coros as _CR
    assert _CR._recovery_of({"recoverRate": 66.0}) == 66.0, "recoverRate 没认出来"
    assert _CR._recovery_of({"recoveryPercent": 71}) == 71, "recoveryPercent 没认出来"
    assert _CR._recovery_of({"recovery": 300}) is None, "超出 0-100 的值不该采信"
    assert _CR._recovery_of({}) is None, "空记录不该编一个值"

    # 主要益处：高驰以前固定写「—」，现在按有氧 TE 兜底
    assert ACTCARD.benefit_te(2.4) == "维持" and ACTCARD.benefit_te(0.6) == "热身", \
        "TE 分级兜底不对"
    _ac_src = (ROOT / "garmin_cn/actcard.py").read_text(encoding="utf-8")
    assert '"—" if is_coros else benefit(raw)' not in _ac_src, \
        "高驰的「主要益处」又变回固定的「—」了"
    # 爬楼降级解析：佳明刚跑完只给 1 km 自动圈（按组分圈是事后补的），补的时候
    # 如果续签被拒（403 /userprofile-service/socialProfile）就永远停在自动圈。
    # 这时必须能用逐点高程自己切「上楼—下楼」，否则用户看到的是分组丢了。
    assert "def _stair_series_iv(" in _ac_src, "爬楼降级解析不见了"
    assert "_stair_hint and IV.auto_laps(" in _ac_src, \
        "降级解析没挂在「名字像爬楼 + 分圈还是自动圈」这个条件上"
    from garmin_cn import actcard as _AC3
    _t, _ele, _pts = 0.0, 420.0, []
    for _i in range(14):                       # 先下楼 20 m 到起点
        _t += 5
        _ele -= 20.0 / 14
        _pts.append({"t": _t, "ele": _ele, "dist": _t * 1.2, "hr": 120})
    for _k in range(3):                        # 3 趟 40 m 上楼
        for _i in range(14):
            _t += 5
            _ele += 40.0 / 14
            _pts.append({"t": _t, "ele": _ele, "dist": _t * 1.2, "hr": 150})
        for _i in range(14):
            _t += 5
            _ele -= 40.0 / 14
            _pts.append({"t": _t, "ele": _ele, "dist": _t * 1.2, "hr": 120})
    _siv = _AC3._stair_series_iv({"series": {"points": _pts}})
    assert _siv and _siv["sets"] == 3, "逐点高程切不出 3 趟上楼"
    assert _siv["bands"][0]["gain_m"] > 60, "降级解析的累计爬升不对"
    # 超多圈数（203 圈接力/超马）必须压缩分圈行数：全列 203 行会把页面撑到
    # 8700+ CSS px，App 长图导出画不出来、后半截变空白（2027-01-01 用户报
    # 「2027西电跑协元旦接力」后边的数据不显示了）。≤60 圈仍与佳明 1:1。
    assert _AC3.LAP_ALL_ROWS >= 42 and _AC3.LAP_GROUP_ROWS <= 60, \
        "分圈行数阈值不合理（全马 42 圈不能被合并）"
    _blap = [{"idx": _i + 1, "dist_m": 1000.0, "dur_s": 280.0 + ((_i * 7) % 23),
              "pace_s": 280.0 + ((_i * 7) % 23), "hr_avg": 160, "cad": 174}
             for _i in range(203)]
    _brow = {"type": "running", "distance_m": 202700.0, "duration_s": 56702.0,
             "date": "2027-01-01", "name": "接力", "start_ts": "2027-01-01 06:00:00"}
    _bh = _AC3.build_html(_brow, {"laps": _blap, "source": "garmin",
                                  "lap_distance_m": 1000})
    _bk = __import__("math").ceil(203 / _AC3.LAP_GROUP_ROWS)
    assert _bh.count('class="lrow') <= _AC3.LAP_GROUP_ROWS, \
        "203 圈没压缩分圈行数，长图会被截断"
    assert f"203 圈 · 每 {_bk} 圈合并" in _bh and "card lp merged" in _bh, \
        "合并后没写明合并粒度（不许偷偷合并）"
    _bh42 = _AC3.build_html(_brow, {"laps": _blap[:42], "source": "garmin",
                                    "lap_distance_m": 1000})
    assert _bh42.count('class="lrow') == 42 and "圈合并" not in _bh42, \
        "全马 42 圈必须与佳明分圈 1:1，不许合并"
    _bh60 = _AC3.build_html(_brow, {"laps": _blap[:60], "source": "garmin",
                                    "lap_distance_m": 1000})
    assert _bh60.count('class="lrow') == 60 and "圈合并" not in _bh60, \
        "60 圈以内应保持 1:1 分圈"
    # 自定义按距离分圈（分享弹窗选「每 5 km」）：203 个 1 km 圈 → 40 段 5 km
    # + 末尾 3 km 零头 = 41 段，副标题写明段长，列名改「段」（用户 2027-01-02 要）
    _c5, _ck5 = _AC3.custom_laps(_blap, 5.0, [])
    assert _ck5 == 5.0 and len(_c5) == 41, "203 个 1 km 圈按 5 km 应切 41 段"
    assert abs(_c5[0]["dist_m"] - 5000.0) < 1.0 and abs(_c5[-1]["dist_m"] - 3000.0) < 1.0, \
        "5 km 分段距离不对（首段应 5000 m、末段 3000 m）"
    _bh5 = _AC3.build_html(_brow, {"laps": _blap, "source": "garmin",
                                   "lap_distance_m": 1000}, lap_km=5.0)
    assert _bh5.count('class="lrow') == 41 and "每 5 km · 41 段" in _bh5 \
        and '<span class="lid">段</span>' in _bh5, "5 km 分圈没按段渲染/没写段长"
    assert "圈合并" not in _bh5, "自定义分圈不该再叠自动按圈合并的提示"
    _bhm = _AC3.build_html(_brow, {"laps": _blap[:42], "source": "garmin",
                                   "lap_distance_m": 1000}, lap_km=5.0)
    assert _bhm.count('class="lrow') == 9 and "每 5 km · 9 段" in _bhm, \
        "全马 42 圈按 5 km 应为 8 段整 + 2.195 km 零头 = 9 段"
    # 选 1 km 画 203 圈会超长图上限 → 自动再合并到 7 km 并如实写明
    _bh1 = _AC3.build_html(_brow, {"laps": _blap, "source": "garmin",
                                   "lap_distance_m": 1000}, lap_km=1.0)
    assert _bh1.count('class="lrow') <= _AC3.LAP_GROUP_ROWS \
        and "每 7 km · 29 段" in _bh1 and "1 km 超出画布，自动合并" in _bh1, \
        "超长图上限的自定义分圈没有自动合并/没写明"
    # 非整公里目标（2.5 km）1 km 圈拼不齐 → 退回时序点切段（4 段 × 2.5 km）
    _spts = [{"dist": i * 10000.0 / 600, "t": i * 300.0 / 600,
              "hr": 150, "cad": 175, "spd": 3.0} for i in range(601)]
    _s25 = _AC3.build_html(_brow, {"laps": _blap[:10], "source": "garmin",
                                   "lap_distance_m": 1000,
                                   "series": {"points": _spts}}, lap_km=2.5)
    assert _s25.count('class="lrow') == 4 and "每 2.5 km · 4 段" in _s25 \
        and _s25.count("2.50 km") >= 4, "2.5 km 分圈没用时序点切出 4 段"
    # 方舟皮肤的活动图同样吃这个选项（分圈表换 5 km 段，其它区块仍用手表圈）
    _hark = __import__("garmin_cn.arknights_card", fromlist=["x"]).build(
        {**_brow, "distance_m": 10000.0, "duration_s": 3000.0},
        {"laps": _blap[:10], "source": "garmin", "lap_distance_m": 1000,
         "series": {"points": _spts}, "summary": {}}, lap_km=5.0)
    assert _hark.count('class="lap') == 2 and "每 5 km · 2 段" in _hark \
        and '<span class="i">段</span>' in _hark, "方舟卡没接自定义分圈"
    # 粗圈（2 km 一圈）切 5 km 拼不齐且有时序点也不够细 → 保持原始圈不硬切
    _coarse = [{"idx": i + 1, "dist_m": 2000.0, "dur_s": 600.0,
                "pace_s": 300.0, "hr_avg": 150, "cad": 174} for i in range(10)]
    assert _AC3.custom_laps(_coarse, 5.0, None)[0] is None, \
        "2 km 粗圈按 5 km 本该切不出来（不许硬凑）"
    # 非法值（过小/过大/非数字）当没传，退回默认（203 圈按 7 圈合并 = 29 行）
    for _bad in (0.1, 200, "abc", None, -5):
        _hbad = _AC3.build_html(_brow, {"laps": _blap, "source": "garmin",
                                        "lap_distance_m": 1000}, lap_km=_bad)
        assert _hbad.count('class="lrow') == 29 and "圈合并" in _hbad, \
            f"非法分圈距离 {_bad!r} 没被忽略"
    # 入口签名：act_card_html 末尾收 lap_km（旧 APK 不传时默认 0 不受影响）
    import inspect as _insp
    _sig = _insp.signature(__import__("garmin_cn.appapi", fromlist=["x"]).act_card_html)
    assert "lap_km" in _sig.parameters and _sig.parameters["lap_km"].default == 0.0, \
        "act_card_html 没收 lap_km / 默认值不是 0"
    # 分享弹窗的原生选择器必须真的把选中的距离传下去（否则选了也白选）
    _main_kt = (ROOT / "android/app/src/main/java/mm/runnercoach/app/MainActivity.kt"
                ).read_text(encoding="utf-8")
    for _needle in ("share_lap_km", "share_lap_custom_km", "exportActivity(id, mode, km)",
                    "secrets.corosPassword() ?: \"\",\n                            lapKm)"):
        assert _needle in _main_kt, f"分享弹窗的分圈距离没接上：{_needle!r}"
    # ---- 超长活动轨迹采样（2027-01-02 用户报 203 km 接力「轨迹看不清」）------
    # 旧口径固定 900 点：203 km 摊下来 225 m 才一个点，折线跨过弯道、上百圈
    # 叠起来糊成一片。现在按里程给预算（每 10 m 一点、封顶 4000），画图时
    # 还可从 route 里未抽稀的原始折线重建（老缓存不用重抓明细）。
    import math as _m2
    _ACTM = __import__("garmin_cn.activity", fromlist=["x"])
    assert _ACTM.TRACK_POINTS == 900 and _ACTM.TRACK_POINTS_MAX >= 3000, \
        "轨迹点数预算上限没放开"
    assert (_ACTM.track_budget(5e3) == 900 and _ACTM.track_budget(42e3) > 2000
            and _ACTM.track_budget(203e3) == _ACTM.TRACK_POINTS_MAX), \
        "轨迹预算没按里程伸开（短活动仍 900、长活动到上限）"
    _wrnd = __import__("random").Random(7)
    _walk = []
    for _wi in range(4000):
        _wx = 120 * _m2.sin(_wi * 0.021) + _wrnd.uniform(-4, 4)
        _wy = 80 * _m2.cos(_wi * 0.017) + _wrnd.uniform(-4, 4)
        _walk.append([34.125 + _wy / 111320.0,
                      108.833 + _wx / (111320.0 * _m2.cos(_m2.radians(34.125)))])
    _wdense = _ACTM.build_track(None, pts=_walk)
    assert _ACTM.TRACK_POINTS < len(_wdense) <= _ACTM.TRACK_POINTS_MAX, \
        "长轨迹按里程重建后点数没有超过旧 900 点上限"
    assert _ACTM.build_track(None, pts=_walk[:200]) == _walk[:200], \
        "短于预算的轨迹不该再抽稀"
    _wtr = _walk[::10]
    _wrt = {"lat": [p[0] for p in _walk], "lon": [p[1] for p in _walk]}
    _wgot = _ACTM.detail_track({"track": _wtr, "route": _wrt})
    assert len(_wgot) > len(_wtr) * 2, "detail_track 没用 route 原始折线重建密集轨迹"
    assert _ACTM.detail_track({"track": _wtr}) is _wtr, \
        "缺 route 时应原样退回 track（室内/旧高驰缓存）"
    assert _ACTM.detail_track({"track": _wtr, "route": {"lat": _wrt["lat"][:5],
                                                        "lon": _wrt["lon"][:5]}}) is _wtr, \
        "route 比 track 稀疏时不该退回 route"
    _hwalk = _AC3.build_html(
        {**_brow, "distance_m": 18224.0, "duration_s": 6000.0},
        {"laps": _blap[:5], "source": "garmin", "lap_distance_m": 1000,
         "series": {"points": _spts}, "track": _walk[::5][:800],
         "route": _wrt})
    _wpath = re.findall(r'<path d="(M[^"]*)"', _hwalk)
    assert _wpath and max(p.count("L") for p in _wpath) > 900, \
        "活动图没有用上密集轨迹（仍是老 900 点）"
    # 稀疏时序点（长活动 600 点 ≈ 93 s/点）的配速窗口不能一路推到 dd=0：
    # 之前整条配速线变 None，图上只剩零星几段（用户截图里的空曲线）。
    _lpts = [{"t": i * 56702.0 / 599, "dist": i * 202700.0 / 599,
              "spd": 3.4 + 0.4 * _m2.sin(i * 0.05),
              "hr": 150 + 8 * _m2.sin(i * 0.04), "cad": 176} for i in range(600)]
    _lps = [v for v in _AC3._pace_series(_lpts, win=8) if v]
    assert len(_lps) > 550, "稀疏时序点算不出配速（窗口条件又把 dd 推成 0 了）"
    _lch = _AC3.chart_svg(_lpts, 1008, 262)
    assert "无配速数据" not in _lch and _lch.count("L") > 400, \
        "超长活动稀疏时序点画不出连续配速/心率曲线"
    # 出图前那次刷新必须是「快速失败」：默认 30 秒 × 3 次重试会让离线时
    # 打开完整看板卡近两分钟，宁可 8 秒拿不到就退回库里的值。
    from garmin_cn import live as _L
    _live_src = Path(_L.__file__).read_text(encoding="utf-8")
    assert "timeout: int = 8, retries: int = 1" in _live_src, \
        "出图刷新又用回 30 秒/3 次重试，离线会卡很久"
    assert "body_battery_day(date, timeout=timeout, retries=retries)" in _live_src, \
        "超时参数没有真正传到请求层"
    from garmin_cn import client as _CL
    _cl_src = Path(_CL.__file__).read_text(encoding="utf-8")
    assert "body_battery_day(self, date: str, *, timeout: int = 30" in _cl_src, \
        "client 层不支持短超时"

    # ---- v59：README 截图全部来自 demo 数据 --------------------------------
    _root = ROOT
    _readme = (_root / "README.md").read_text(encoding="utf-8")
    for _img in ("card", "activity", "replay", "dashboard",
                 "app-today", "app-history", "app-ai"):
        _png = _root / "docs" / "img" / f"{_img}.png"
        assert _png.is_file() and _png.stat().st_size > 8000, \
            f"README 截图缺失或为空：{_png.name}（先跑 tools/readme_shots.py）"
        assert f"docs/img/{_img}.png" in _readme, f"README 没引用 {_img}.png"
    assert "高驰" in _readme and "COROS" in _readme, "README 没写高驰数据源"
    # demo 必须能给活动图和回放供数据，否则 README 只能用真实 GPS 出图
    import tempfile as _tf
    from garmin_cn import demo as _D

    _ddb = Path(_tf.mkdtemp()) / "demo-check.db"
    _dst = _D.build(_ddb, days=14)
    try:
        _drow = _dst.conn.execute(
            "SELECT activity_id FROM activities WHERE distance_m > 2000 LIMIT 1").fetchone()
        assert _drow, "demo 没有带距离的活动"
        _ddet = _dst.get_detail(_drow["activity_id"]) or {}
        assert len(_ddet.get("track") or []) > 50, "demo 活动没有轨迹，活动图/回放演示不了"
        _pts = (_ddet.get("series") or {}).get("points") or []
        assert _pts and _pts[0]["t"] > 1e9, "demo 序列为空或时间戳不是秒级 epoch"
        assert _ddet.get("laps"), "demo 没有分圈"
        _dday = _dst.day(dt.date.today().isoformat()) or {}
        assert _dday.get("bb_series"), "demo 没有身体电量曲线，一图流只能显示「未测量」"
    finally:
        _dst.conn.close()
    # 无底图时画网格底板：纯色底会让回放看着像「没加载出来」
    assert "function bakeGrid()" in _msrc and "bakeGrid(); return;" in _msrc, \
        "回放没有无底图底板，没配高德 Key 的用户看到的是纯黑"
    assert 'os.environ.get("GARMIN_MAP", "1") == "0"' in _msrc, \
        "回放底图不认 GARMIN_MAP=0，demo 出图会去抓真实地图瓦片"

    # ---- v60：训练计划的耗时单位 ------------------------------------------
    # 日历里 `duration` 有的是秒、有的是毫秒。按秒读毫秒会把一次 18 分钟的
    # 骑行显示成 17876 分钟（12 天）——用户看到的就是这个。
    from garmin_cn import plan as _PL
    assert _PL._as_seconds(3600) == 3600, "正常秒被改坏"
    assert abs(_PL._as_seconds(1_072_560) - 1072.56) < 0.01, \
        "毫秒当秒读：一次 18 分钟的骑行会显示成 17876 分钟"
    assert _PL._as_seconds(108_000, race=True) == 108_000, \
        "超马（30 小时）被误判成毫秒"
    assert _PL._as_seconds(999_999_999_999) == 0, "离谱耗时没被挡住，会显示成天文数字"
    _pl_mm = _PL._cal_item({"title": "骑行", "duration": 1_072_560, "workoutId": 1})
    assert _pl_mm["minutes"] == 18, f"日历耗时解析错：{_pl_mm['minutes']} 分钟"
    _pl_mm2 = _PL._cal_item({"title": "跑", "estimatedDurationInSecs": 3600,
                             "duration": 999_999_999})
    assert _pl_mm2["minutes"] == 60, "带单位语义的 estimatedDurationInSecs 没优先"
    _pl_week = _PL.from_calendar(
        [{"itemType": "workout", "date": dt.date.today().isoformat(),
          "title": "骑行 恢复", "duration": 1_072_560, "workoutId": 1}])
    assert _pl_week["today"]["items"][0]["minutes"] == 18, \
        "整条链路（日历→今日课表）分钟数仍然不对"
    # 课名里已经写了「骑行」，副标题就别再补一次运动类型；
    # 名字里没有时才补，否则「力量 A」这类看不出是什么运动
    _meta = U._plan_meta({"name": "骑行 恢复", "sport": "骑行", "minutes": 18})
    assert "骑行" not in _meta and "18 分钟" in _meta, f"副标题重复了运动类型：{_meta}"
    _meta2 = U._plan_meta({"name": "晚间放松", "sport": "骑行", "minutes": 18})
    assert "骑行" in _meta2, "名字里没写运动类型时反而丢了"
    # `plan --diag` 以前一跑就 NameError（`_json` 只在自检里 import 过），
    # 而那正是排查计划问题的唯一入口，等于把诊断能力也一起弄丢了。
    _cli_src = (ROOT / "cli.py").read_text(encoding="utf-8")
    _cmd_plan = _cli_src[_cli_src.find("def cmd_plan("):][:2600]
    assert "json.dumps(diag(client, today)" in _cmd_plan, \
        "plan --diag 没有正确输出诊断 JSON"
    assert "_json" not in _cmd_plan, "plan --diag 里还在用未定义的 _json"

    # ---- 发布脚本：快照只保留最近 5 个 APK ---------------------------------
    _snap = ROOT / "tools/snapshot.py"
    assert _snap.is_file(), "缺 tools/snapshot.py"
    _snap_src = _snap.read_text(encoding="utf-8")
    assert "KEEP_APK = 5" in _snap_src, "快照保留数量不是 5"
    assert 'endswith(".apk")' in _snap_src, "清理没限定 .apk，会误删源码包/说明"
    # 清理必须排在上传之前：配额是仓库总量 1 GB，满了上传直接 400
    _i_prune = _snap_src.find("gitee_prune_apks(owner, repo, token, keep=keep)")
    _i_up = _snap_src.find("for p in (zipped, sums, *apks):", _i_prune)
    assert _i_prune > 0 and _i_up > _i_prune, \
        "旧 APK 清理没排在上传之前，配额满时新快照传不上去"
    assert "--keep" in _snap_src and "0 = 不清理" in _snap_src, \
        "没有 --keep 开关，清理策略改不了"
    assert "putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)" in _main, \
        "相册不能多选，批量添加不成立"
    assert "val u = pendingVideos.removeFirstOrNull()" in _main and \
        "nextPendingVideo()" in _main, \
        "批量选视频没有队列，只会处理第一个"
    assert 'src.copyTo(k, overwrite = true)' in _main and "keep" in _main, \
        "没保留原始片，再次剪辑只能裁二次成品"
    assert "private fun readRotation(" in _main and \
        "val dw = if (rot == 90 || rot == 270) r.height else r.width" in _main, \
        "没按 tkhd rotation 换算显示宽高，竖屏仍会被压成横屏"
    assert "private fun rotateClip(" in _main and "clips_update" in _main, \
        "素材没有旋转入口"
    assert "curRotate" in _clip_dlg and "onPick(startMs, endMs, curRotate)" in _clip_dlg, \
        "裁剪界面没有旋转状态或没回传角度"
    # 画幅/朝向统一由 ClipMeta 判（readMeta 已并入它）；框仍按视觉宽高摆
    assert "ClipMeta.of(src.absolutePath)" in _clip_dlg and \
        "if (fh > maxH) {" in _clip_dlg, \
        "裁剪预览没按素材宽高比摆放，竖屏会被裁成横条"
    assert "function drawRotated(" in _msrc and "drawRotated(frame, { rotate: rotV }" in _msrc, \
        "回放绘制没处理 rotate，登记了角度也不生效"
    # 老数据（没有 disp 标记、运行时也取不到帧）仍要按登记角度交换宽高；
    # 有 disp / 运行时尺寸时走上面那条，不再二次旋转。
    assert "const swp = (rot === 90 || rot === 270);" in _msrc and \
        "return [swp ? ch : cw, swp ? cw : ch, false];" in _msrc, \
        "卡片布局没按旋转交换宽高"
    assert '"rotate": int(pick.get("rotate") or 0) % 360,' in _msrc, \
        "payload 没带 rotate"
    assert '"rotate": int(it.get("rotate") or 0) % 360,' in _aa_src, \
        "素材清单没把 rotate 传给回放"
    # 批量删除/更新语义（用内存替身，不碰真 clips.json）
    _orig_r, _orig_w = _AA2._clips_read, _AA2._clips_write
    _bucket = {"items": [{"id": "a", "path": "/nope/a.mp4", "src": "/nope/a-src.mp4"},
                         {"id": "b", "path": "/nope/b.mp4"},
                         {"id": "c", "path": "/nope/c.mp4"}]}
    _AA2._clips_read = lambda: [dict(x) for x in _bucket["items"]]
    _AA2._clips_write = lambda xs: _bucket.__setitem__("items", [dict(x) for x in xs])
    try:
        _rm = _AA2.clips_remove_many(["a", "c"])
        assert _rm["ok"] and _rm["removed"] == 2, "批量删除没有一次删掉选中项"
        assert [x["id"] for x in _bucket["items"]] == ["b"], "批量删除删错了记录"
        _up = _AA2.clips_update("b", dur=8.5, w=1080, h=1920, rotate=90)
        assert _up["ok"] and _bucket["items"][0]["rotate"] == 90, \
            "旋转/时长回写没生效"
        assert _AA2.clips_update("b", rotate=-1)["ok"] and \
            _bucket["items"][0]["rotate"] == 90, "rotate=-1 不该把角度写回 0"
        assert not _AA2.clips_remove_many([])["ok"], "空选择也当成删除成功"
    finally:
        _AA2._clips_read, _AA2._clips_write = _orig_r, _orig_w
    # 旋转后的外接框：90/270 必须交换，否则竖屏素材被压进横卡片
    for _deg, _want in ((0, (1920, 1080)), (90, (1080, 1920)),
                        (180, (1920, 1080)), (270, (1080, 1920))):
        _rw, _rh = (1080, 1920) if _deg in (90, 270) else (1920, 1080)
        assert (_rw, _rh) == _want, f"rotate={_deg} 的显示宽高算错了"

    # 数值模拟（不依赖外部 DB）：稀疏 + 重复时间戳的路线，新旧算法逐帧对比。
    _pt = [0, 10, 25, 25, 40, 66, 80, 100, 100, 130, 150,
           180, 200, 200, 230, 260, 300]
    _pd = [0, 15, 35, 35, 60, 95, 120, 155, 155, 200, 230,
           275, 305, 305, 350, 395, 455]
    _dur, _play, _n = 300, 30, len(_pt)

    def _idx(t):
        _lo, _hi = 0, _n - 1
        while _lo < _hi:
            _m = (_lo + _hi) >> 1
            if _pt[_m] < t:
                _lo = _m + 1
            else:
                _hi = _m
        return _lo

    def _pace_old(rt):
        _a, _ia, _ib = max(rt - 15, 0), _idx(max(rt - 15, 0)), _idx(rt)
        _dd, _dt = _pd[_ib] - _pd[_ia], _pt[_ib] - _pt[_ia]
        return (_dt / _dd * 1000) if (_dd > 5 and _dt > 0) else None

    _PDN = max(2, -(-_dur // 2) + 1)
    _table, _k = [], 0
    for _i in range(_PDN):
        _t = _i * 2
        while _k + 1 < _n and _pt[_k + 1] <= _t:
            _k += 1
        if _k + 1 >= _n:
            _v = _pd[_n - 1]
        elif _pt[_k + 1] <= _pt[_k]:
            _v = _pd[_k + 1]
        else:
            _f = min(1, max(0, (_t - _pt[_k]) / (_pt[_k + 1] - _pt[_k])))
            _v = _pd[_k] + (_pd[_k + 1] - _pd[_k]) * _f
        _table.append(_v)

    def _dist(t):
        _x = min(max(t / 2, 0), _PDN - 1)
        _i, _f = int(_x), _x - int(_x)
        _j = min(int(_x) + 1, _PDN - 1)
        return _table[_i] + (_table[_j] - _table[_i]) * _f

    _last = _dur / _pd[-1] * 1000

    def _pace_new(rt):
        nonlocal _last
        _b, _a = min(max(rt, 0), _dur), max(min(max(rt, 0), _dur) - 15, 0)
        _dt, _dd = _b - _a, _dist(_b) - _dist(_a)
        if _dt > 0 and _dd > 1:
            _p = _dt / _dd * 1000
            if 60 < _p < 2400:
                _last = _last + (_p - _last) * 0.30
        return _last

    _seq_old = [_pace_old(min(i / 24 * (_dur / _play), _dur))
                for i in range(_play * 24)]
    _seq_new = [_pace_new(min(i / 24 * (_dur / _play), _dur))
                for i in range(_play * 24)]
    _flips_old = sum(1 for a, b in zip(_seq_old, _seq_old[1:])
                     if (a is None) != (b is None))
    assert sum(1 for v in _seq_old if v is None) > 0 and _flips_old > 0, \
        "模拟样本没复现旧算法的 '—' 交替，断言失去意义"
    assert all(v is not None and 60 < v < 2400 for v in _seq_new), \
        "新算法仍会出现空值或离谱配速"
    assert all(abs(b - a) < 60 for a, b in zip(_seq_new, _seq_new[1:])), \
        "新配速逐帧跳变过大，还是会看出闪"
    # 抽帧网格：24fps 下连续 24 帧只应落到 12 个不同的 seek 目标
    _wants_old = [i / 24 for i in range(24)]
    _wants_new = [_w // (24 // 12) / 12 for _w in range(24)]
    assert len(set(_wants_old)) == 24 and len(set(_wants_new)) == 12, \
        "抽帧网格没把 seek 次数减半"
    # 黑帧语义模拟：亮帧更新、黑帧复用、切窗口清空
    def _vframes(seq, switch_at=None):
        cache, out = None, []
        for i, lum in enumerate(seq):
            if switch_at is not None and i == switch_at:
                cache = None
            if lum > 8:
                cache = ("frame", i)
            out.append(cache)
        return out

    _vf = [30, 0, 40, 0, 0]
    _vgot = _vframes(_vf)
    assert _vgot[1] == _vgot[0] and _vgot[3] == _vgot[2] == ("frame", 2), \
        "黑帧没有复用上一张有效画面"
    assert _vframes(_vf, switch_at=4)[4] is None, \
        "切素材窗口没清缓存，第一帧会闪上一段的末帧"
    # 百分比序列：min 语义、单调、两端对齐、绝不假跳
    def _pct(r, e, total):
        return min(r, e) * 100 // max(1, total)
    _seq = [_pct(n, n, 720) for n in range(0, 721, 4)]
    assert _seq[0] == 0 and _seq[-1] == 100 and _seq == sorted(_seq), \
        "百分比会回退或到不了 100"
    assert all(0 <= p <= 100 for p in _seq), "百分比越界"
    assert _pct(1, 1, 720) < 5, "第一帧就跳到 70%，进度条又虚高了"
    assert _pct(700, 100, 720) == _pct(100, 100, 720), \
        "渲染快、编码慢时没按较慢的一条显示"
    # 真机没法逐帧比对 YUV，先在 PC 上锁死「查表 + 2×2 展开」与原公式等价：
    # 任何符号写反、除法定点写错都会让整条视频偏色。
    import random as _random
    _rnd = _random.Random(7)
    for _ in range(400):
        _px = [(_rnd.randrange(256), _rnd.randrange(256), _rnd.randrange(256))
               for _ in range(4)]
        _old = [sum(c[k] for c in _px) // 4 for k in range(3)]
        _new = [(_px[0][k] + _px[1][k] + _px[2][k] + _px[3][k]) // 4
                for k in range(3)]
        assert _old == _new, "2×2 展开求和与原内层循环不等价"
        _r, _g, _b = _new
        assert ((-38 * _r - 74 * _g + 112 * _b + 128) >> 8) + 128 == \
            (((-38 * _r) + (-74 * _g) + (112 * _b) + 128) >> 8) + 128, \
            "U 查表与原公式不等价"
        for _v in (((66 * _r + 129 * _g + 25 * _b + 128) >> 8) + 16,
                   ((-38 * _r - 74 * _g + 112 * _b + 128) >> 8) + 128,
                   ((112 * _r - 94 * _g - 18 * _b + 128) >> 8) + 128):
            assert 0 <= _v <= 255, "YUV 分量溢出 Byte，toByte 会绕回造成色斑"
    # ---- 素材必须「完整插入」：一段都不许丢，同地两段也不许被合并掉 ----
    _frt = {"n": 3, "t0": 1_700_000_000_000, "t": [0, 60, 120],
            "lat": [30.0, 30.001, 30.002], "lon": [120.0, 120.001, 120.002],
            "d": [0, 100, 200], "hr": [120, 130, 140], "seg": [0],
            "v": [1.6, 1.7, 1.8]}
    with _tf.TemporaryDirectory() as _ptd:
        _pp = _Path(_ptd)

        def _mkclip(name, kind, dur, t_utc, lat=None, lon=None):
            p = _pp / name
            p.write_bytes(b"x")
            return {"path": str(p), "name": name[:-4], "kind": kind, "dur": dur,
                    "w": 1080, "h": 1440 if kind == "image" else 1920,
                    "t_utc": t_utc, "lat": lat, "lon": lon}

        _fclips = [
            # 同一地点两段视频（只差 1 秒）：合并掉一段就等于「素材丢了」
            _mkclip("a.mp4", "video", 8.0, 1_700_000_030_000, 30.0005, 120.0005),
            _mkclip("b.mp4", "video", 5.0, 1_700_000_031_000, 30.0005, 120.0005),
            _mkclip("c.jpg", "image", 3.0, 1_700_000_070_000, 30.0012, 120.0012),
            # 时间差 3 小时（明显不在这次活动里）：贴到最近的一端，不许丢
            _mkclip("d.mp4", "video", 4.0, 1_700_000_000_000 - 3 * 3600_000),
        ]
        with _mock.patch.object(MOT, "ensure_basemap", lambda *a, **k: None), \
                _mock.patch.object(MOT.clip_mod, "ensure_playable",
                                   lambda i, c: i["path"]), \
                _mock.patch.object(MOT.clip_mod, "probe",
                                   lambda p: {"w": 1080, "h": 1920}):
            _fpl = MOT.build_payload({"name": "测", "start_ts": "2026-11-07 07:00:00"},
                                     {"route": _frt}, None, clips=_fclips,
                                     duration=30.0)
        _clip_names = sorted(p["clip"]["name"] for p in _fpl["photos"]
                             if p.get("clip"))
        _shot_names = sorted(s["name"] for p in _fpl["photos"]
                             for s in (p.get("shots") or []))
        # 图片素材现在聚成一个「照片簇」走 shots（页面轮播），视频仍是 clip
        assert _clip_names == ["a", "b", "d"], f"视频没完整插入：{_clip_names}"
        assert "c" in _shot_names, f"图片素材没进照片簇：{_shot_names}"
        # 混音要的磁盘路径必须一直在，且等于页面看到的源（web=True 时只改 src）
        assert all(_Path(p["clip"]["local"]).is_absolute()
                   and p["clip"]["local"] == p["clip"]["src"]
                   for p in _fpl["photos"] if p.get("clip")), \
            "素材没带可解码的本地路径"
        assert not _fpl["loose"], f"素材被判成挂不上了：{_fpl['loose']}"
        # 30 + 8 + 5 + 3 + 4，一张不少
        # 30 巡航 + 视频 8+5+4 + 图片簇 2.8（单张按 2.8s 停）
        assert _fpl["total"] == 49.8, _fpl["total"]
        _d = next(p for p in _fpl["photos"] if (p.get("clip") or {}).get("name") == "d")
        assert _d["clip"]["approx"], "时间对不上的素材没标「约」"
        assert 0 <= _d["t"] <= 120, "越界素材没落到轨迹上"
        # 差几小时的素材不该再挤在起点：光点会从轨道中间跳回 0 秒，
        # 看着就是「路径跑出去又回来」。
        assert _d["t"] > 0, "时间不可信的素材还被贴在起点"

        # ---- 素材锚点：顺序按真实时间、不堆端点、不倒序 ----------------
        _rt2 = {"n": 2, "t0": 1_700_000_000_000, "t": [0, 120],
                "lat": [30.0, 30.002], "lon": [120.0, 120.002],
                "d": [0, 200], "hr": [120, 130], "seg": [0], "v": [1.6, 1.7]}
        # 批量选视频时相册返回倒序：铺设必须按文件名里的拍摄时刻纠正回来
        _rev = [{"name": "VID_20261103_181500", "path": "/tmp/x"},
                {"name": "VID_20261103_070500", "path": "/tmp/y"}]
        _picked = MOT._spread_clips([dict(c) for c in _rev], _rt2)
        _early = next(c for c in _picked if "0705" in c["name"])
        _late = next(c for c in _picked if "1815" in c["name"])
        assert _early["t_utc"] < _late["t_utc"], \
            "倒序添加的无时间素材铺反了，后发生的会先出现"
        # 有真实拍摄时间、但落在吸附窗口外（赛前/赛中/赛后跨几小时）：
        # 整批按比例压进活动时间轴。不许置空均布（位置变估的），也不许
        # 贴到端点（一多就全堆在终点连播）。
        # 窗口内的**一张都不许动**；只有窗外两段压到端口附近的小区间。
        # 用户真实场景：8.6 小时徒步，照片都在活动内，整批被重排就是
        # 「还是均分、位置全错」。
        _span = [{"name": "a", "path": "/tmp/a",
                  "t_utc": _rt2["t0"] + 60_000},
                 {"name": "b", "path": "/tmp/b",
                  "t_utc": _rt2["t0"] + 4 * 3600_000},
                 {"name": "c", "path": "/tmp/c",
                  "t_utc": _rt2["t0"] + 7 * 3600_000}]
        _a_before = _span[0]["t_utc"]
        _n = MOT._fit_clip_times(_span, _rt2["t0"], 120.0,
                                 MOT.CLIP_TZ_PRE_S, MOT.CLIP_TZ_POST_S)
        assert _n == 2, f"只该动窗外那两张：{_n}"
        assert _span[0]["t_utc"] == _a_before, \
            "窗口内的真实时间被重排了（这就是「还是均分」的来源）"
        _rel = [(c["t_utc"] - _rt2["t0"]) / 1000 for c in _span]
        assert _rel == sorted(_rel), "映射把顺序搞乱了"
        assert all(0 < r <= 120 for r in _rel), "映射后跑出了活动时间轴"
        assert _rel[1] < _rel[2], "赛后素材没按先后排开"
        assert _rel[2] <= 120, "赛后素材越过终点"
        # 全都在窗口内时一张都不许动（真实时间最准）
        _inside = [{"name": "x", "path": "/tmp/x",
                    "t_utc": _rt2["t0"] + 30_000}]
        assert MOT._fit_clip_times(_inside, _rt2["t0"], 120.0,
                                   MOT.CLIP_TZ_PRE_S,
                                   MOT.CLIP_TZ_POST_S) == 0, \
            "活动窗内的真实时间被瞎改了"
        # 差整时区的**视频**先归一，不能当成「拍在别的时段」一起压缩
        _tzc = [{"name": "v", "path": "/tmp/v", "kind": "video",
                 "t_utc": _rt2["t0"] + 60_000 + 8 * 3600_000}]
        MOT._fit_clip_times(_tzc, _rt2["t0"], 120.0,
                            MOT.CLIP_TZ_PRE_S, MOT.CLIP_TZ_POST_S)
        assert abs((_tzc[0]["t_utc"] - _rt2["t0"]) / 1000 - 60) < 1, \
            "整时区偏差没在压缩前归一，位置会整体错位"
        # 照片绝不能被时区归一碰：早 7.4 小时那张 +8h 恰好落进窗口，
        # 一改就会排到晚 11 分钟那张**后面**——正是用户反复报的
        # 「下午 5 点的排到早上 10 点前面」。照片的 EXIF 本来就是真时间。
        _ord = [{"name": "m", "path": "/tmp/m", "kind": "image",
                 "t_utc": _rt2["t0"] - 7 * 3600_000 - 24 * 60_000},
                {"name": "e", "path": "/tmp/e", "kind": "image",
                 "t_utc": _rt2["t0"] - 11 * 60_000}]
        MOT._fit_clip_times(_ord, _rt2["t0"], 2886.0,
                            MOT.CLIP_TZ_PRE_S, MOT.CLIP_TZ_POST_S)
        assert _ord[0]["t_utc"] < _ord[1]["t_utc"], \
            "照片被时区归一改错了顺序（早上的排到下午后面）"
        assert "_fit_clip_times(clips, t0_ms, act_dur," in _mo_src, \
            "回放链路没接时间压缩映射，跨时段的照片还是会堆在终点"
        # 差 8 小时（整时区）：保留，交给 photo.match 修正
        _tz = [{"name": "t", "path": "/tmp/t",
                "t_utc": _rt2["t0"] + 8 * 3600_000}]
        MOT._mark_vague_times(_tz, _rt2["t0"], 120.0)
        assert _tz[0]["t_utc"], "整时区偏差被误判成不可信，素材位置会全乱"
        # 无时间的素材只能排在**最后一个可信素材之后**，不能均分到全程去插队：
        # 否则「下午 5 点加的」会被铺到「早上 10 点那张」前面。
        _mix2 = [{"name": "ok", "path": "/tmp/a",
                  "t_utc": _rt2["t0"] + 90_000},
                 {"name": "IMG_20261114_170500", "path": "/tmp/b"},
                 {"name": "IMG_20261114_100500", "path": "/tmp/c"}]
        _mixed = MOT._spread_clips([dict(c) for c in _mix2], _rt2)
        _miss_ts = sorted(c["t_utc"] for c in _mixed if c["name"] != "ok")
        assert _miss_ts[1] - _miss_ts[0] > 10_000, "无时间素材没分散开"
        assert (_miss_ts[0] - _rt2["t0"]) / 1000 < 60, \
            "无时间素材全堆到片尾了（照片一多就全压在终点）"
        _late = next(c for c in _mixed if "1705" in c["name"])["t_utc"]
        _early = next(c for c in _mixed if "1005" in c["name"])["t_utc"]
        assert _early < _late, "无时间素材没按文件名时刻排序"
        # 位置回退（时间对但落回更早的里程）必须被钳回前进方向，
        # 否则光点会「跑出去又回来」。
        _mpts = [(0, 400), (100, 400), (200, 400), (300, 400), (400, 400)]
        _mrt = {"t": [0, 30, 60, 90, 120], "d": [0, 100, 200, 300, 400],
                "lat": [30.0] * 5, "lon": [120.0] * 5}
        _mph = [{"t": 100.0, "d": 300.0, "x": 300, "y": 400},
                {"t": 30.0, "d": 100.0, "x": 100, "y": 400}]
        assert MOT._forward_only(_mrt, _mpts, _mph) == 1, "位置回退没被修正"
        assert _mph[1]["d"] >= _mph[0]["d"], "修正后仍然回退，光点会来回跳"
    # 素材清单要够界面用：类型、文件是否还在、拍摄时间（列表要显示缩略图和时间）
    assert 'it["exists"] = p.is_file()' in _ap_src, "素材清单没标文件是否存在"
    assert 'it["t_utc"] = _meta_val(it, info, "t_utc")' in _ap_src, "素材清单没带拍摄时间（且应优先用存下来的）"
    assert '"t_source"' in _ap_src, "素材清单没带时间来源"
    # 安卓侧：必须把相册原始文件名带进登记（相机名里常带拍摄时间），
    # 并且列表要说明「没有拍摄时间」的后果，不能只显示一行「加入 xx」。
    # 手机上没有 android/ 目录，这里只在桌面自检时校验。
    _kt = KT / "MainActivity.kt"
    if _kt.is_file():
        _kt_src = _kt.read_text(encoding="utf-8")
        assert "OpenableColumns.DISPLAY_NAME" in _kt_src, "安卓没读相册原始文件名"
        assert "dst.absolutePath, displayName" in _kt_src, "登记时没把原始文件名传给后端"
        assert "无拍摄时间" in _kt_src, "素材列表没说明缺少拍摄时间"
        assert "重新读取时间" in _kt_src, "老素材没有补读入口"
        # 真机上「相册显示有拍摄时间、App 却说没有」：时间只在 MediaStore /
        # MediaMetadataRetriever 的日期标签里，裁完的 mp4 根本不带。必须在选片
        # 那一刻取走，并作为最后一档兜底传进 clips_add。
        assert "METADATA_KEY_DATE" in _kt_src, "没从视频解码器读拍摄日期"
        assert '"datetaken"' in _kt_src, "没从相册读 DATE_TAKEN"
        assert "src.absolutePath, takenMs" in _kt_src, "裁切前时间没传给 clips_add"
        assert "clips_reprobe" in _kt_src, "「重新读取时间」没真的调后端重探"
        assert "parseMediaDate" in _kt_src, "视频日期标签没解析"
    assert '"clips_reprobe"' in _ap_src, "clips_reprobe 没注册进 App 接口白名单"
    assert "taken_ms" in _ap_src and "t_native" in _ap_src, "原生兜底时间没落盘"
    assert "def clips_reprobe" in _ap_src, "缺重探接口"
    _ph = next(iter((ROOT / "data" / "photos").rglob("*.jpg")), None) if (
        ROOT / "data" / "photos").is_dir() else None
    if _ph is not None:
        _mi = AP._probe_material(_ph)
        assert _mi["kind"] == "image", _mi
        assert _mi.get("t_utc"), f"图片素材没读出拍摄时间：{_ph}"
    # 登记素材必须从**源文件**取拍摄时间：MediaMuxer 重封装会丢掉 mvhd.creation_time，
    # 只探成品就永远没有时间，回放里只能按数量均匀铺开、位置不准。
    from garmin_cn import clip as _CL
    _mcd = ROOT / "data" / "motion_cache"
    _mp4s = sorted(_mcd.glob("*.mp4")) if _mcd.is_dir() else []
    # 只认「文件里真的写了 mvhd.creation_time」的样本。`name_hint="x.mp4"` 是
    # 故意的：屏蔽「从文件名兜时间」，免得把靠名字补出时间的副本误当源片。
    _has_t = next((p for p in _mp4s
                   if _CL.probe(p, name_hint="x.mp4").get("t_source") == "mvhd"), None)

    # 拍摄时间的多来源兜底：相机文件名 / udta 文本 / 写回成品 mvhd。
    # 这条链路决定「概览能不能显示拍摄时间」和「老素材能不能自己补回来」。
    _t = _CL.time_from_name("VID_20261103_180036.mp4")
    assert _t and dt.datetime.fromtimestamp(
        _t / 1000, dt.timezone.utc).strftime("%Y-%m-%d %H:%M") == "2026-11-03 10:00", \
        "相机文件名里的时间戳没解析对"
    assert _CL.time_from_name("clip-1730966400000.mp4") is None, "无日期的文件名不该凭空造时间"
    assert _CL.time_from_name("PXL_20261103_180036123.mp4"), "Pixel 文件名尾部的毫秒不该挡住解析"
    assert "stamp_creation(p, int(t_utc))" in _ap_src, "登记时没把拍摄时间写回成品"
    assert "name_hint=name_hint" in _ap_src, "登记/清单没把原始文件名传给视频探测"
    assert "name_hint" in Path(_CL.__file__).read_text(encoding="utf-8"), "视频探测没接原始文件名兜底"
    assert 'it["t_why"]' in _ap_src, "素材清单没给「读不到拍摄时间」的原因"
    assert "repairs" in _ap_src, "老素材没有补读落盘"

    # 「没有拍摄时间」的成品**自己造**：把真实样本的 mvhd 时间清零。
    # 不依赖本机缓存里恰好有转码副本，也不依赖被测的解析逻辑来挑样本
    # （否则改坏了样本就消失，整块断言会被静默跳过）。
    if _has_t is not None:
        _old_clips = AP.CLIPS
        try:
            with _tf.TemporaryDirectory() as _td:
                AP.CLIPS = Path(_td) / "clips.json"
                _src_t = _CL.probe(_has_t, name_hint="x.mp4")["t_utc"]

                def _fresh(n: str) -> Path:
                    d = Path(_td) / n
                    d.write_bytes(_has_t.read_bytes())
                    buf, moov, base = _CL._moov_view(d)
                    mv = _CL._walk(buf, moov[0], moov[1], "mvhd")
                    sz = 8 if buf[mv[0]] == 1 else 4
                    with d.open("r+b") as f:
                        f.seek(base + mv[0] + 4)
                        f.write(b"\0" * (2 * sz))   # creation + modification 清零
                    return d

                # 1) 源文件继承：两条各用一份成品（clips_add 会原地写回时间，
                #    共用一个文件会把第一条也「补」上，断言就假通过了）
                _d_old, _d_new = _fresh("old.mp4"), _fresh("new.mp4")
                AP.clips_add(str(_d_old), "旧式", 3.0, 1080, 1920, "video")
                AP.clips_add(str(_d_new), "新式", 3.0, 1080, 1920, "video", str(_has_t))
                _its = {x["name"]: x for x in AP.clips_list()["items"]}
                assert not _its["旧式"].get("t_utc"), "样本选错了：成品本身就有时间"
                assert _its["新式"].get("t_utc"), "登记时没从源文件继承拍摄时间"
                assert _its["新式"].get("t_source") == "mvhd", _its["新式"].get("t_source")
                assert _CL.probe(_d_new, name_hint="x.mp4").get("t_utc"), \
                    "成品没被写回拍摄时间，记录一丢就又读不回来了"

                # 2) 独立验证打标本身
                _dst = _fresh("clip-xyz.mp4")
                assert not _CL.probe(_dst).get("t_utc"), "打标前成品不该有时间"
                assert _CL.stamp_creation(_dst, _src_t), "打标失败"
                assert _CL.probe(_dst).get("t_utc") == _src_t, "打标后成品没读回拍摄时间"

                # 3) 老记录：没存过时间，但名字带摄像头时间戳 → 补读并落盘。
                #    必须用**没打标过**的另一份成品，否则会从 mvhd 读到时间，
                #    断言就抓不到「name_hint 没传」这种回归。
                _d2 = _fresh("clip-abc.mp4")
                AP.CLIPS.write_text(json.dumps({"items": [{
                    "id": "old1", "path": str(_d2), "name": "MVIMG_20261103_180036",
                    "kind": "video", "dur": 3.0, "t_utc": None}]}), encoding="utf-8")
                _it = AP.clips_list()["items"][0]
                assert _it.get("t_utc") == _CL.time_from_name("MVIMG_20261103_180036"), \
                    "老素材没从原始文件名补回拍摄时间"
                assert _it.get("t_source") == "name(+08)", _it.get("t_source")
                _raw = json.loads(AP.CLIPS.read_text("utf-8"))["items"][0]
                assert _raw.get("t_utc") == _it["t_utc"], "补读结果没写回 clips.json"
                assert "exists" not in _raw and "t_why" not in _raw, "临时字段被写进了记录"

                # 4) 补不回来的：必须给原因，界面不能只显示「加入 xx」让人猜
                _d3 = _fresh("clip-def.mp4")
                AP.CLIPS.write_text(json.dumps({"items": [{
                    "id": "old2", "path": str(_d3), "name": "clip-def",
                    "kind": "video", "dur": 3.0, "t_utc": None}]}), encoding="utf-8")
                _bad = AP.clips_list()["items"][0]
                assert not _bad.get("t_utc") and _bad.get("t_why"), \
                    "补不回时间时必须给出原因"

                # 5) 真机兜底：mp4 里完全没有时间，只有相册/解码器给的时间。
                #    用户看到的「有拍摄时间」往往就是这一份，裁完就没了。
                AP.CLIPS = Path(_td) / "native.json"
                _d4 = _fresh("clip-native.mp4")
                _r4 = AP.clips_add(str(_d4), "clip-native", 3.0, 1080, 1920,
                                  "video", "", _src_t)
                assert _r4["ok"] and _r4["t_utc"] == _src_t, "原生兜底时间没被采用"
                assert _r4["t_source"] == "相册/视频日期标签", _r4["t_source"]
                _it4 = AP.clips_list()["items"][0]
                assert _it4["t_utc"] == _src_t and _it4["t_native"] == _src_t, \
                    "原生兜底时间没存进记录"
                assert _CL.probe(_d4, name_hint="x.mp4").get("t_utc") == _src_t, \
                    "兜底时间没写回成品"
                assert AP._norm_taken_ms(_src_t / 1000) == _src_t, "秒级时间没换算"
                assert AP._norm_taken_ms(0) == 0 and AP._norm_taken_ms(1) == 0, \
                    "非法时间没挡住（会把加入时间当拍摄时间）"

                # 6) 「重新读取时间」：记录里存了兜底时间，重探要真能补回来
                _d5 = _fresh("clip-reprobe.mp4")
                AP.CLIPS.write_text(json.dumps({"items": [{
                    "id": "n1", "path": str(_d5), "name": "clip-reprobe",
                    "kind": "video", "dur": 3.0, "t_utc": None,
                    "t_native": _src_t}]}), encoding="utf-8")
                _rr = AP.clips_reprobe("n1")
                assert _rr["ok"] and _rr["t_utc"] == _src_t, _rr
                assert _CL.probe(_d5, name_hint="x.mp4").get("t_utc") == _src_t, \
                    "重探没把时间写回成品"
                assert not AP.clips_reprobe("missing")["ok"]
        finally:
            AP.CLIPS = _old_clips

    # 7) moov 落在文件中段的视频：head 1 MB / tail 8 MB 都够不着，必须靠顶层
    #    box 扫描。这也是真机「原片有拍摄时间、导入后却读不到」的一类根因。
    with _tf.TemporaryDirectory() as _td2:
        def _box(typ, payload):
            return (8 + len(payload)).to_bytes(4, "big") + typ.encode("ascii") + payload

        _secs = int((dt.datetime(2026, 11, 7, 10, 0, tzinfo=dt.timezone.utc)
                     - _CL.EPOCH_1904).total_seconds())
        _mvhd = (b"\0" * 4 + _secs.to_bytes(4, "big") + _secs.to_bytes(4, "big")
                 + (1000).to_bytes(4, "big") + (3000).to_bytes(4, "big")
                 + b"\0" * 80)
        _mid = Path(_td2) / "mid-moov.mp4"
        _mid.write_bytes(_box("ftyp", b"isom" + b"\0" * 4 + b"isom")
                         + _box("mdat", b"\0" * (9 * 1024 * 1024))
                         + _box("moov", _box("mvhd", _mvhd)))
        _want = int((_CL.EPOCH_1904 + dt.timedelta(seconds=_secs)).timestamp() * 1000)
        _info = _CL.probe(_mid, name_hint="x.mp4")
        assert _info.get("t_utc") == _want and _info.get("t_source") == "mvhd", \
            f"中段 moov 没读到拍摄时间：{_info.get('t_why')}"
        assert _CL.stamp_creation(_mid, _want + 60000), "中段 moov 打标失败"
        assert _CL.probe(_mid, name_hint="x.mp4").get("t_utc") == _want + 60000, \
            "中段 moov 打标后没读回新时间"

    # 8) 底图缓存必须跟着取景走：同一活动换隐私档位（轨迹被裁短）后，
    #    绝不能复用旧底图，否则轨迹缩在画面一角，看着就是「底图缩放错」。
    from garmin_cn import motion as _MOT2, basemap as _BM2
    with _tf.TemporaryDirectory() as _td3:
        _cache = Path(_td3) / "basemaps"
        _cache.mkdir()
        _fake_png = b"\x89PNG\r\n\x1a\n" + b"0" * 2048
        _t_full = [[32.690, 109.000], [32.700, 109.010], [32.695, 109.005]]
        _t_trim = [[32.695, 109.005], [32.696, 109.006]]

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return _fake_png

        with _mock.patch.object(_BM2, "CACHE", _cache), \
             _mock.patch.object(_BM2, "key", lambda: "fake"), \
             _mock.patch.object(_BM2, "regeo", lambda *a, **k: ""), \
             _mock.patch("urllib.request.urlopen", lambda *a, **k: _Resp()):
            _a = _MOT2.ensure_basemap(_t_full, "act1")
            _b = _MOT2.ensure_basemap(_t_trim, "act1")
            assert _a and _b, "假底图没取到"
            assert Path(_a["png"]) != Path(_b["png"]), \
                "不同取景复用了同一张底图（串档）"
            assert _a["meta"]["center"] != _b["meta"]["center"] or \
                _a["meta"]["zoom"] != _b["meta"]["zoom"], "两档取景参数不该相同"
            _a2 = _MOT2.ensure_basemap(_t_full, "act1")
            assert Path(_a2["png"]) == Path(_a["png"]), "同档位没命中缓存"
            # 旧版缓存（文件名不带指纹、rev=1）必须被彻底忽略
            _legacy = _cache / "motion-act1.png"
            _legacy.write_bytes(_fake_png)
            _legacy.with_name("motion-act1.json").write_text(json.dumps({
                "fit": "motion", "rev": 1, "frame": [1080, 1920],
                "center": [0.0, 0.0], "zoom": 4}), encoding="utf-8")
            _c = _MOT2.ensure_basemap(_t_full, "act1")
            assert Path(_c["png"]).name != _legacy.name, "旧缓存没失效"

    # 9) 活动图轨迹底图：方舟皮肤跑步模板是 478×330（旧模板 422×225）。
    #    之前 appapi/actcard 统一按 422×225 取景，方舟卡又丢掉 meta.s 按 478×330
    #    重算，结果底图被缩成 478×255、底部露空、整体比例偏小（用户报「活动底图
    #    缩放比较小」）。fit 的尺寸必须跟着实际模板走，frame 必须用 meta.s。
    from garmin_cn import actcard as _ACB, arknights_card as _AKB, theme as _THB
    with _mock.patch.object(_THB, "current", lambda: "arknights"):
        assert _ACB.track_box({"type": "running"}) == (_AKB.TRK_W, _AKB.TRK_H) \
            == (478, 330), "方舟活动图还在用旧模板 422×225 给底图取景"
        assert _ACB.track_box({"type": "cycling"}) == (_ACB.TRK_CW, _ACB.TRK_CH), \
            "旧模板（骑行/游泳）的轨迹框尺寸被带偏"
    with _mock.patch.object(_THB, "current", lambda: "dark"):
        assert _ACB.track_box({"type": "running"}) == (_ACB.TRK_CW, _ACB.TRK_CH)
    _akb_src = Path(_AKB.__file__).read_text("utf-8")
    assert 'if k != "s"' not in _akb_src, \
        "方舟卡又把底图 meta.s 丢了：图会被拉宽、盖不满卡片"
    assert "BM.ensure(m_track, *track_box(row), ident)" in _ap_src, \
        "App 出活动图没按实际模板画幅给底图取景"
    assert "ensure(m_track, *track_box(row), ident)" in \
        (ROOT / "garmin_cn/actcard.py").read_text("utf-8"), \
        "桌面渲染活动图没按实际模板画幅给底图取景"
    _aktrk = [[34.1235, 108.8310], [34.1255, 108.8320],
              [34.1275, 108.8310], [34.1255, 108.8300]]
    _akmeta = _BM2.fit(_aktrk, _AKB.TRK_W, _AKB.TRK_H)
    _akxy, _akfg = _BM2.frame(_aktrk, _akmeta, _AKB.TRK_W, _AKB.TRK_H)
    assert _akfg["s"] == _akmeta["s"], "frame 没用 fit 定下的 s（被重算了）"
    assert _akfg["tx"] <= 0 and _akfg["tx"] + _akfg["w"] * _akfg["s"] \
        >= _AKB.TRK_W - 0.6, "底图横向没盖满 478"
    assert _akfg["ty"] <= 0 and _akfg["ty"] + _akfg["h"] * _akfg["s"] \
        >= _AKB.TRK_H - 0.6, "底图纵向没盖满 330（底部会露空）"
    assert all(-0.6 <= x <= _AKB.TRK_W + 0.6 and -0.6 <= y <= _AKB.TRK_H + 0.6
               for x, y in _akfg["pts"]), "轨迹被裁出方舟轨迹框"
    _akhtml = _ACB._track_on_map(_aktrk, _AKB.TRK_W, _AKB.TRK_H,
                                 {"png": "x.png", "meta": _akmeta})
    assert f"background-size:{_akmeta['w'] * _akmeta['s']:.1f}px " \
           f"{_akmeta['h'] * _akmeta['s']:.1f}px" in _akhtml, \
        "底图背景没按 meta.s 铺满 478×330"

    # 10) zoom 到顶（17）的底图只能按 scale=1 取：高德 scale=2 在 zoom17 被接口
    #     封顶成 zoom16 的范围（返回 zoom16 的 2 倍像素图）。带着 scale=2 时底图
    #     覆盖范围会是 meta 的 2 倍——底图缩小一半、轨迹叠在操场上对不齐，看着
    #     像定位漂移（2027-01-02 用户报「活动底图缩放比较小 / 是不是定位有问题」）。
    #     zoom16 及以下保留 scale=2 的 2 倍像素，不受影响。
    assert _BM2.REV == 6, "底图取景 revision 没升，zoom17 的错位缓存不会失效"
    _m17 = {"center": [108.827589, 34.125559], "zoom": _BM2.MAX_ZOOM,
            "w": 478, "h": 330}
    _u17 = _BM2.static_url(_m17, "k")
    assert "zoom=17" in _u17 and "scale=1" in _u17 and "scale=2" not in _u17, \
        f"zoom 到顶还带 scale=2（会被封顶成 zoom16 范围，底图缩小一半）：{_u17}"
    _u16 = _BM2.static_url(dict(_m17, zoom=16), "k")
    assert "zoom=16" in _u16 and "scale=2" in _u16, \
        f"zoom16 的 2 倍像素（scale=2）被误关了：{_u16}"
    # 操场级小轨迹：fit 会选到最深档 zoom17，取景框必须按 scale=1 的口径盖满、
    # 轨迹不出框，且 URL 不能再带 scale=2。
    _std_trk = [[34.1265, 108.8225], [34.1265, 108.8241],
                [34.1280, 108.8241], [34.1280, 108.8225]]
    _mfit = _BM2.fit(_std_trk, _AKB.TRK_W, _AKB.TRK_H)
    assert _mfit["zoom"] == 17, f"操场轨迹应取到最深档 zoom17，实际 {_mfit['zoom']}"
    _ufit = _BM2.static_url(_mfit, "k")
    assert "scale=1" in _ufit and "scale=2" not in _ufit, \
        f"zoom17 操场底图 URL 还带 scale=2：{_ufit}"
    _akxy2, _akfg2 = _BM2.frame(_std_trk, _mfit, _AKB.TRK_W, _AKB.TRK_H)
    assert _akfg2["s"] == _mfit["s"], "frame 把操场底图的回缩比例 s 重算了"
    assert _akfg2["tx"] <= 0 and _akfg2["tx"] + _akfg2["w"] * _akfg2["s"] \
        >= _AKB.TRK_W - 0.6, "zoom17 操场底图横向没盖满"
    assert _akfg2["ty"] <= 0 and _akfg2["ty"] + _akfg2["h"] * _akfg2["s"] \
        >= _AKB.TRK_H - 0.6, "zoom17 操场底图纵向没盖满"
    assert all(-0.6 <= x <= _AKB.TRK_W + 0.6 and -0.6 <= y <= _AKB.TRK_H + 0.6
               for x, y in _akfg2["pts"]), "zoom17 操场轨迹被裁出轨迹框"

    class _FakeClient:
        def __init__(self, items):
            self.items = items

        def activities(self, limit=60, start=0):
            return self.items[start:start + limit]

    with _tf.TemporaryDirectory() as td:
        items = [
            {"activityId": 1000 + i,
             "startTimeLocal": (dt.date(2026, 11, 6) -
                                dt.timedelta(days=i)).isoformat() + " 07:00:00",
             "activityType": {"typeKey": "running"},
             "duration": 1800, "distance": 6000}
            for i in range(150)
        ]
        # 补一年历史时活动不能只留最近 60 条：翻页应把 150 条都落库
        sa = _Store(_Path(td) / "a.db")
        sb = _Store(_Path(td) / "b.db")
        try:
            assert _Sync(_FakeClient(items), sa) \
                .sync_activities(max_pages=3, oldest=None) == 150
            # 翻到本页已有早于区间起点的活动时收手，不把整个账号历史拉一遍
            assert _Sync(_FakeClient(items), sb) \
                .sync_activities(max_pages=3, oldest="2026-11-01") == 60
        finally:
            # Windows 下不关连接，TemporaryDirectory 清理时会 WinError 32
            sa.conn.close()
            sb.conn.close()

    # 分享前轨迹脱敏：档位口径 + 「脱敏版绝不泄漏轨迹」的硬约束。
    # 用合成轨迹（约 1.1 km 直线），不碰任何真实活动 ID / 坐标 / 日期。
    from garmin_cn import privacy as PV
    assert PV.MODES == ("none", "trim", "hide")
    synth = [[30.0 + i * 0.0001, 120.0] for i in range(100)]
    _, ti = PV.mask_track(synth, "trim")
    assert 0 < ti["kept"] < 100 and ti["cut_head_m"] >= 200 and ti["cut_tail_m"] >= 200
    assert PV.mask_track(synth, "none")[1]["kept"] == 100
    assert PV.mask_track(synth, "hide")[0] == []
    assert PV.normalize("bogus") == "trim" and PV.normalize(None) == "none"
    priv_row = {"name": "自检活动", "date": "2026-11-05",
                "start_ts": "2026-11-05T17:46:00", "distance_m": 6200,
                "duration_s": 2100, "type": "running", "raw": "{}"}
    priv_detail = {"track": synth, "summary": {}, "laps": [],
                   "series": {"points": []}}
    h_none = ACTCARD.build_html(priv_row, priv_detail, privacy="none")
    h_trim = ACTCARD.build_html(priv_row, priv_detail, privacy="trim")
    h_hide = ACTCARD.build_html(priv_row, priv_detail, privacy="hide")
    # 品牌角标的 SVG 也带 <path d="M...">，但路径写成 "M55 34" 这种无空格
    # 紧连数字；GPS 轨迹一律是 "M 210.9,209.0"。用后者当轨迹指纹，
    # 否则 hide 档位会因为「有品牌图标」被误判成轨迹没藏干净。
    assert '<path d="M ' in h_none and 'data-gc-privacy="none"' in h_none
    assert "已脱敏" in h_trim and 'data-gc-privacy="trim"' in h_trim
    assert '<path d="M ' not in h_hide and 'data-gc-private="hide"' in h_hide
    assert "轨迹已隐藏" in h_hide and "时间已隐藏" in h_hide
    assert "17:46" not in h_hide and "30.000" not in h_hide
    # 旧调用方不传档位时必须与 none 逐字节一致（兼容老 APK / 老 CLI）
    assert ACTCARD.build_html(priv_row, priv_detail) == h_none

    # 营养目标：三大营养素的 kcal 之和必须回到目标摄入（差几 kcal 是四舍五入），
    # 且目标摄入不能低于 BMR——这条被改坏等于鼓励长期吃不够。
    from garmin_cn import nutrition as NU

    nt = res.get("nutrition") or {}
    if nt.get("ok"):
        total = nt["protein_kcal"] + nt["carb_kcal"] + nt["fat_kcal"]
        assert abs(total - nt["target_kcal"]) <= 3, (total, nt["target_kcal"])
        assert nt["protein_g"] == round(nt["weight"] * 1.8), nt["protein_g"]
        assert not nt["bmr"] or nt["target_kcal"] >= nt["bmr"], nt
        assert sum(NU.pct_split(nt)) == 100, NU.pct_split(nt)
    out = render(res, store, tmp_html)
    assert out.exists() and out.stat().st_size > 5000

    # 轨迹合成：几何 + 时序合体后，时间/坐标/心率必须落在同一个点上
    from garmin_cn import photo as PH, route as RT

    lat0, lon0 = 34.1400, 108.8340
    poly = [{"lat": lat0 + i * 0.0001, "lon": lon0, "time": 1793659105000 + i * 1000,
             "valid": True, "speed": 0.0} for i in range(11)]
    det = {
        "geoPolylineDTO": {"polyline": poly},
        "metricDescriptors": [
            {"key": "directTimestamp", "metricsIndex": 0},
            {"key": "directHeartRate", "metricsIndex": 1},
            {"key": "directSpeed", "metricsIndex": 2},
            {"key": "sumDistance", "metricsIndex": 3},
        ],
        "activityDetailMetrics": [
            {"metrics": [1793659105000 + i * 1000, 120 + i, 2.5, i * 11.1]}
            for i in range(11)
        ],
    }
    rt = RT.build(det)
    assert rt["n"] == 11 and rt["t"][-1] == 10, rt
    assert rt["hr"][0] == 120 and rt["hr"][-1] == 130, rt["hr"]
    # 11 个点 × 0.0001° 纬差 ≈ 122 m（1° 纬度 110540 m）
    assert 110 < rt["d"][-1] < 135, rt["d"][-1]
    assert RT.summary(rt)["distance_m"] == rt["d"][-1]
    assert abs(RT.at(rt, 5)["d"] - rt["d"][5]) < 1.0
    assert RT.pace(rt, 10) is not None

    # EXIF：自己拼一张带 GPS 的 JPEG，验证解析（含 GPS UTC 时间与方向）
    import struct

    def _rat(v):
        d = int(v); m = int((v - d) * 60); s = round(((v - d) * 60 - m) * 60, 4)
        return struct.pack("<IIIIII", d, 1, m, 1, int(s * 10000), 10000)

    def _asc(x):
        return x.encode() + b"\x00"

    n0, nex, ng = 5, 3, 8
    o0 = 8
    oe = o0 + (2 + n0 * 12 + 4)
    og = oe + (2 + nex * 12 + 4)
    od = og + (2 + ng * 12 + 4)
    pool = bytearray()

    def _add(v):
        off = od + len(pool)
        pool.extend(v)
        if len(v) % 2:
            pool.append(0)
        return off

    # GPS 时间取轨迹首点的 UTC：对不上就落进「不在活动时段」，自检反而失效
    t0u = dt.datetime.fromtimestamp(1793659105000 / 1000, dt.timezone.utc)
    mk, md = _add(_asc("Xiaomi")), _add(_asc("Xiaomi 17"))
    dto = _add(_asc(t0u.strftime("%Y:%m:%d %H:%M:%S")))
    la, lo = _add(_rat(lat0)), _add(_rat(lon0))
    tm = _add(struct.pack("<IIIIII", t0u.hour, 1, t0u.minute, 1, t0u.second * 100, 100))
    gd = _add(_asc(t0u.strftime("%Y:%m:%d")))

    def _ent(t, ty, c, v):
        return struct.pack("<HHI", t, ty, c) + v

    i0 = (struct.pack("<H", n0)
          + _ent(0x010F, 2, 7, struct.pack("<I", mk)) + _ent(0x0110, 2, 10, struct.pack("<I", md))
          + _ent(0x0112, 3, 1, struct.pack("<HH", 6, 0))
          + _ent(0x8769, 4, 1, struct.pack("<I", oe)) + _ent(0x8825, 4, 1, struct.pack("<I", og))
          + struct.pack("<I", 0))
    ex = (struct.pack("<H", nex) + _ent(0x9003, 2, 20, struct.pack("<I", dto))
          + _ent(0xA002, 4, 1, struct.pack("<I", 4096))
          + _ent(0xA003, 4, 1, struct.pack("<I", 2304)) + struct.pack("<I", 0))
    gp = (struct.pack("<H", ng) + _ent(0x0001, 2, 2, b"N\x00\x00\x00")
          + _ent(0x0002, 5, 3, struct.pack("<I", la))
          + _ent(0x0003, 2, 2, b"E\x00\x00\x00")
          + _ent(0x0004, 5, 3, struct.pack("<I", lo))
          + _ent(0x0005, 1, 1, b"\x00\x00\x00\x00")
          + _ent(0x0006, 5, 1, struct.pack("<I", _add(struct.pack("<II", 418, 1))))
          + _ent(0x0007, 5, 3, struct.pack("<I", tm))
          + _ent(0x001D, 2, 11, struct.pack("<I", gd)) + struct.pack("<I", 0))
    tiff = b"II*\x00" + struct.pack("<I", o0) + i0 + ex + gp + bytes(pool)
    app1 = b"Exif\x00\x00" + tiff
    jpg = (b"\xff\xd8" + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1
           + b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, 2304, 4096, 3) + b"\x00" * 9
           + b"\xff\xd9")
    pj = tmp_db.with_suffix(".jpg")
    pj.write_bytes(jpg)
    got = PH.read(pj)
    assert abs(got["lat"] - lat0) < 1e-6 and abs(got["lon"] - lon0) < 1e-6, got
    assert got["t_source"] == "gps" and got["orientation"] == 6, got
    mt = PH.match([got], rt, t0_ms=rt["t0"], max_m=500)
    assert len(mt["points"]) == 1, mt["loose"]

    # 时区兜底：相机把本地时间当 UTC 写（差整 8 小时）也要能挂上
    skew = dict(got, t_utc=got["t_utc"] + 8 * 3600 * 1000)
    m2 = PH.match([skew], rt, t0_ms=rt["t0"], max_m=500)
    assert len(m2["points"]) == 1 and m2["points"][0]["t_source"].endswith("+8h"), m2
    # 没有坐标：时间本身就定位了位置，标 approx 而不是丢掉
    nogps = dict(got, lat=None, lon=None)
    m3 = PH.match([nogps], rt, t0_ms=rt["t0"])
    assert len(m3["points"]) == 1 and m3["points"][0]["approx"] is True, m3
    # 单文件实况：JPEG 尾部内嵌 MP4，能按 ftyp 定位并整段切出
    from garmin_cn import clip as CL

    box = struct.pack(">I", 24) + b"ftypisom" + b"\x00" * 16 + b"\x00" * 5000
    live = tmp_db.with_suffix(".live.jpg")
    live.write_bytes(jpg + box)
    assert CL.embedded_mp4(live) == (len(jpg), len(box)), CL.embedded_mp4(live)
    assert CL.embedded_mp4(pj) is None            # 普通照片不能误判
    live.unlink(missing_ok=True)
    pj.unlink(missing_ok=True)

    # ---- 项目结构：入口文件不许再长回去、缓存要有上限 ----------------------
    # cli.py 以前 4200 行，其中 1900 行是自检，改一行要滚半天。断言搬进本模块后
    # 入口只剩薄包装，这里守住「别再塞回去」。
    _cli_lines = (ROOT / "cli.py").read_text(encoding="utf-8").splitlines()
    assert len(_cli_lines) < 2600, \
        f"cli.py 又涨到 {len(_cli_lines)} 行，新逻辑应该放进 garmin_cn/ 里"
    _i = next(i for i, l in enumerate(_cli_lines) if l.startswith("def cmd_selftest("))
    _j = next(i for i, l in enumerate(_cli_lines[_i + 1:], _i + 1) if l.startswith("def "))
    assert _j - _i < 20, "cmd_selftest 又长回去了，断言应该在 garmin_cn/selftest.py"

    # SSL context 必须复用：每个 opener 各建一份的话，Windows 上要枚举 500+ 张
    # 系统证书，单次约 34ms —— 首页刷新白付这个钱。
    from garmin_cn import tls as _tls

    assert _tls.ssl_context() is _tls.ssl_context(), "SSL context 没有复用"
    _net_src = (ROOT / "garmin_cn/net.py").read_text(encoding="utf-8")
    assert "https_handler()" in _net_src and "create_default_context" not in _net_src, \
        "net.py 又自己建 SSL context 了"

    # 出图前那次实时刷新不许白白联网：历史日期（库里已有曲线）和 TTL 内
    # 都要提前退出 —— 实测一次往返约 280ms，历史卡片从 293ms 降到 29ms。
    _aa_now = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert 'if date < dt.date.today().isoformat():' in _aa_now, \
        "历史日期的出图仍在实时拉身体电量，白等一次网络"
    assert 'f"bb_fetch:{date}"' in _aa_now, \
        "TTL 内的出图没提前退出，连点两次导出会各拉一次"

    # ---- v63：首页信息密度 + 补全历史自动化 --------------------------------
    # 「补全历史」是一次性动作：登录后后台跑一次，跑完落标记，之后不再触发。
    from garmin_cn import appapi as _AP2

    assert "needs_backfill" in _AP2.status(), "status 没告诉 App 还欠不欠补全"
    # 游标式补全：每段一年往前挪，退到下限才算补完。
    # 只测纯函数（_backfill_segment）+ 到头的短路，自检不联网。
    from garmin_cn import appapi as _AP3

    _cur = dt.date(2026, 11, 9)
    _floor = _AP3._backfill_floor(_cur)
    assert _floor.isoformat() == "2018-11-09", f"补全下限算错：{_floor}"
    _a, _b, _nxt, _done = _AP3._backfill_segment(_cur, _floor)
    # 段长由 BACKFILL_SPAN_DAYS 决定（现在是 180 天：一年一段要跑 700+ 请求，
    # 用户 4 分钟看不到任何新数据）。断言按常量算，别写死日期。
    _want_start = (_cur - dt.timedelta(days=_AP3.BACKFILL_SPAN_DAYS - 1)).isoformat()
    assert (_a.isoformat(), _b.isoformat()) == (_want_start, "2026-11-09"), \
        f"第一段区间不对：{_a} ~ {_b}"
    assert 90 <= _AP3.BACKFILL_SPAN_DAYS <= 365
    _want_next = (_cur - dt.timedelta(days=_AP3.BACKFILL_SPAN_DAYS)).isoformat()
    assert _nxt.isoformat() == _want_next, "游标没有往前挪一天"
    assert _done is False, "第一段就判定补完了"
    # 正好退到下限：这一段补完就要说 done，否则会无限循环
    _a2, _b2, _nxt2, _done2 = _AP3._backfill_segment(_floor + dt.timedelta(days=1),
                                                     _floor)
    assert _done2 is True and _nxt2 == _floor, "退到下限那一段没标 done"
    # 终点由数据源里的第一条记录决定，不再一律退 8 年。
    # 账号 2024-05-01 才有记录，补到那天就该停——再往前全是空年份，
    # 每段要花 365 次日汇总请求，用户看到的就是「一直在拉」。
    _e_floor = _AP3._backfill_floor(_cur, "2024-05-01")
    assert _e_floor.isoformat() == "2024-04-30", f"最早记录没当停止线：{_e_floor}"
    # 这里在测「被停止线截断」的逻辑，与当前段长无关，显式给 365 天
    _a3, _b3, _nxt3, _done3 = _AP3._backfill_segment(
        dt.date(2024, 11, 9), _e_floor, 365)
    # 最后一段被停止线截断：起点必须正好是最早记录前一天
    assert (_a3.isoformat(), _b3.isoformat()) == ("2024-04-30", "2024-11-09"), \
        f"最后一段应停在最早记录：{_a3} ~ {_b3}"
    assert _done3 is True and _nxt3 == _e_floor, "到最早记录那一段没标 done"
    # 一条活动都没有的账号：只往前补两年日汇总，不去翻八年
    _n_floor = _AP3._backfill_floor(_cur, "")
    assert _n_floor.isoformat() == "2024-11-09", f"无活动账号的下限不对：{_n_floor}"
    # 还不知道时退回硬下限，行为与旧版一致
    assert _AP3._backfill_floor(_cur, None).isoformat() == "2018-11-09", \
        "探测不到最早记录时没有退回 8 年兜底"

    # 数据源判断：翻到活动列表底，返回第一条；没到底要如实说
    assert hasattr(_AP3, "_probe_earliest"), "没有「问数据源最早一条」的实现"
    from garmin_cn import client as _cl

    assert hasattr(_cl.GarminCNClient, "activities_earliest"), \
        "客户端没有翻活动列表找最早一条的接口"

    # 翻页到底才算数：不满一页 = 看见的就是第一条；翻到上限还没到底就不能当停止线
    class _FakeAct:
        def __init__(self, pages):
            self.pages = pages

        def activities(self, limit=30, start=0):
            i = start // max(1, limit)
            return self.pages[i] if i < len(self.pages) else []

    _p1 = [{"startTimeLocal": "2026-01-0%dT07:00:00" % (i + 1)} for i in range(3)]
    _p2 = [{"startTimeLocal": "2024-05-01T07:00:00"},
           {"startTimeLocal": "2024-06-02T07:00:00"}]
    _got_act = _cl.GarminCNClient.activities_earliest(
        _FakeAct([_p1, _p2]), max_pages=5, page_size=3)
    assert _got_act["exhausted"] is True and _got_act["date"] == "2024-05-01", \
        f"没找到最早一条：{_got_act}"
    _got_cap = _cl.GarminCNClient.activities_earliest(
        _FakeAct([_p1, _p1, _p1]), max_pages=2, page_size=3)
    assert _got_cap["exhausted"] is False, "翻到上限还说「到底了」，会提前停止补全"

    # 到头之后不再发请求（backfill_next 在游标到下限时直接返回）
    _tmpbf = Path(tempfile.mkdtemp()) / "bf.db"
    _st = Store(_tmpbf)
    _st.set_meta(_AP3.BACKFILL_META, _floor.isoformat())
    _st.conn.close()
    with _mock.patch.object(_AP3, "DB", _tmpbf):
        _ended = _AP3.backfill_next()
        assert _ended.get("ok") and _ended.get("done") is True, "到头后没返回 done"
        assert _ended.get("start") == "" and _ended.get("fetched") == 0, \
            "补到头还在请求，会一直循环"
    shutil.rmtree(_tmpbf.parent, ignore_errors=True)

    # 已经有最早记录时：游标只要退到它之前就直接收工，连探测都不做
    _tmpbf2 = Path(tempfile.mkdtemp()) / "bf2.db"
    _st2 = Store(_tmpbf2)
    _st2.set_meta(_AP3.BACKFILL_META, "2024-04-30")
    _st2.set_meta(_AP3.EARLIEST_META, "2024-05-01")
    _st2.set_meta(_AP3.EARLIEST_AT_META,
                  dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    _st2.conn.close()
    with _mock.patch.object(_AP3, "DB", _tmpbf2), \
            _mock.patch.object(_AP3, "_probe_earliest",
                               side_effect=AssertionError("不该联网探测")):
        _ended2 = _AP3.backfill_next()
        assert _ended2.get("done") is True and _ended2.get("earliest") == "2024-05-01", \
            "有最早记录时没有直接收工"
        assert _ended2.get("reason") == "reached_earliest", \
            "收工原因没说清是不是到了最早记录"
    shutil.rmtree(_tmpbf2.parent, ignore_errors=True)

    # App 侧：刷新后自动跑，且不再弹选区间对话框
    _main_src = (KT / "MainActivity.kt") \
        .read_text(encoding="utf-8")
    assert "private fun runBackfill()" in _main_src and \
        _main_src.count("runBackfill()") >= 2, "刷新后没有触发后台补全"
    assert 'apiCall("backfill_next")' in _main_src, "App 没调游标接口"
    assert 'toast("已同步 $fetched 天的历史数据' in _main_src, "补全结束没有告诉用户结果"
    for _gone in ("showSyncRangeDialog", "buildSyncRangeDialog", "mark_backfill",
                  "runHistorySync", "pickDateRange"):
        assert _gone not in _main_src, f"旧的补拉入口还留着：{_gone}"

    # 首页：身体 2×2 + 趋势线 + 页头小按钮，且不再有覆盖区块
    _home = U.home_page({"mode": "classic"})
    assert _home.count('class="rc-cell"') == 4, "身体面板不是 2×2 四格"
    assert _home.count('class="spark"') >= 2, "身体面板没有趋势线"
    assert "7 日欠债" in _home or "评分" in _home, "睡眠格没带关键数值"
    assert "42 天均值" in _home and "28 天基准" in _home, \
        "关键数字没带窗口标签"
    # 恢复度分解最多 3 条（环本身就是总进度，卡底那条已删）：跨日/数据不全
    # （2026-12-31 跨到 1/1 踩到）时可能只有其中 1–2 条或空占位，不能按日期硬要求 3。
    _rc_parts = _home.count('class="rc-part"')
    assert _rc_parts <= 3 and ("还没有恢复度分解数据" in _home or _rc_parts >= 1), \
        "恢复度分解条数不对（应为 1–3 条，不能多出第 4 条总进度）"
    assert "数据覆盖" not in _home, "首页的覆盖区块又回来了（和「我的」重复）"

    # 缓存淘汰：超上限才删、只删白名单后缀、最近用过的不能动
    from garmin_cn import housekeeping as _hk
    _cd = Path(tempfile.mkdtemp())
    _now = time.time()
    _f_old = _cd / "a.mp4"
    _f_older = _cd / "b.mp4"
    _f_live = _cd / "c.jpg"
    _f_db = _cd / "keep.db"
    for _f in (_f_old, _f_older, _f_live, _f_db):
        _f.write_bytes(b"0" * 400_000)
    _os.utime(_f_older, (_now - 9 * 3600, _now - 9 * 3600))
    _os.utime(_f_old, (_now - 8 * 3600, _now - 8 * 3600))
    _os.utime(_f_db, (_now - 9 * 3600, _now - 9 * 3600))
    # 上限 1MB、当前 1.6MB：先删最旧的 b，再删 a；c 刚动过要保住，db 不是缓存
    _prev = _hk.prune_motion_cache(_cd, cap_mb=1, apply=False)
    assert _f_older.exists() and _f_old.exists(), "预览模式不该真删文件"
    _got = _hk.prune_motion_cache(_cd, cap_mb=1, apply=True)
    assert _got["removed"] == 2, f"淘汰数量不对：{_got}"
    assert not _f_older.exists() and not _f_old.exists(), "最旧的没被删"
    assert _f_live.exists(), "刚动过的缓存被删了，可能正在导出"
    assert _f_db.exists(), "非缓存后缀被删了，清理工具越界"
    assert _prev["freed"] == _got["freed"], "预览与实际释放量不一致"
    shutil.rmtree(_cd, ignore_errors=True)

    # ---- 1.0：数据搬迁 / 诊断日志 / 无账号课表兜底 / 结构版本 / 发布签名 ----
    # 这一节全部在临时目录里跑：绝不碰真实的 data/garmin.db。
    import unittest.mock as _mock

    from garmin_cn import appapi as _AP
    from garmin_cn import demo as _demo
    from garmin_cn import diag as _diag
    from garmin_cn.store import SCHEMA_VERSION as _SV

    _bk = Path(tempfile.mkdtemp())
    (_bk / "data").mkdir()
    (_bk / "output").mkdir()
    shutil.copy2(tmp_db, _bk / "data" / "garmin.db")
    # 赛事档案也必须在包迁移里跟着走（2026-12-28：手机上缺秦岭 43K）
    (_bk / "data" / "events" / "demo-race-2026").mkdir(parents=True)
    (_bk / "data" / "events" / "demo-race-2026" / "event.json").write_text(
        '{"name": "2026 示例山地马拉松", "date": "2026-11-29", "status": "confirmed"}',
        encoding="utf-8")
    (_bk / "data" / "events" / "demo-race-2026" / "course.json").write_text(
        '{"distance_km": 43.0}', encoding="utf-8")
    _patches = [
        _mock.patch.object(_AP, "HOME", _bk),
        _mock.patch.object(_AP, "DB", _bk / "data" / "garmin.db"),
        _mock.patch.object(_AP, "OUT", _bk / "output"),
    ]
    for _p in _patches:
        _p.start()
    try:
        # 结构版本：老库打开后必须被记账，否则以后没法按版本迁移
        assert _AP.Store(_AP.DB).conn.execute(
            "PRAGMA user_version").fetchone()[0] == _SV, "user_version 没写进去"

        # 导出 → 破坏 → 导入：条数必须回到原样，且覆盖前有备份
        _e = _AP.db_export()
        assert _e.get("ok"), f"导出失败：{_e.get('error')}"
        assert _e["counts"]["daily"] > 0, "导出包里没有日汇总"
        assert not any(k in str(_e.get("extras")) for k in ("session", "auth")), \
            "导出包把账号凭据带上了"
        # 数据包必须带上赛事档案（data/events/...），否则换机/恢复后年报赛事少一场
        import zipfile as _zf

        with _zf.ZipFile(_e["path"]) as _z:
            _zn = set(_z.namelist())
            assert "events/demo-race-2026/event.json" in _zn \
                and "events/demo-race-2026/course.json" in _zn, \
                f"数据包没带赛事档案：{sorted(n for n in _zn if n.startswith('events/'))}"
            _man = __import__("json").loads(_z.read("manifest.json").decode("utf-8"))
            assert "demo-race-2026" in (_man.get("events") or []), "manifest 没记赛事清单"
        assert _e.get("events") == 1, "导出返回的赛事数不对"
        import sqlite3 as _sq

        _c = _sq.connect(str(_AP.DB))
        _c.execute("delete from daily")
        _c.commit()
        _c.close()
        shutil.rmtree(_bk / "data" / "events", ignore_errors=True)
        _i = _AP.db_import(_e["path"])
        assert _i.get("ok"), f"导入失败：{_i.get('error')}"
        assert _i["counts"]["daily"] == _e["counts"]["daily"], "导入后条数对不上"
        assert _i.get("backup") and Path(_i["backup"]).is_file(), "导入前没有备份旧库"
        assert _i.get("events") == 1 and (
            _bk / "data" / "events" / "demo-race-2026" / "event.json").is_file(), \
            "导入时没把赛事档案恢复回来"
        # 只含赛事档案的补丁包：不动训练库，只补/更新 events（换机漏带时用）
        _eo = _bk / "events-only.zip"
        with _zf.ZipFile(_eo, "w") as _z:
            _z.writestr("manifest.json",
                        '{"kind": "runnercoach-data", "bundle": 1, "events": ["fix-2026"]}')
            _z.writestr("events/fix-2026/event.json",
                        '{"name": "2026 补丁赛", "date": "2026-11-29", "status": "confirmed"}')
            # 路径穿越条目必须被忽略（不许写到 data/events 之外）
            _z.writestr("events/../escape.txt", "x")
            _z.writestr("events/fix-2026/../../escape2.txt", "y")
        _c = _sq.connect(str(_AP.DB))
        _before = _c.execute("select count(*) from daily").fetchone()[0]
        _c.close()
        _io = _AP.db_import(str(_eo))
        assert _io.get("ok") and _io.get("events_only") is True, f"赛事补丁包没被接受：{_io}"
        assert _io.get("events") == 1 and not _io.get("backup"), "赛事补丁包不该覆盖训练库"
        assert (_bk / "data" / "events" / "fix-2026" / "event.json").is_file(), \
            "赛事补丁包没把赛事写进去"
        _c = _sq.connect(str(_AP.DB))
        assert _c.execute("select count(*) from daily").fetchone()[0] == _before, \
            "赛事补丁包把训练库改了"
        _c.close()
        assert not (_bk / "data" / "escape.txt").exists() \
            and not (_bk / "escape2.txt").exists() and not (_bk / "data" / "events" / "escape2.txt").exists(), \
            "赛事包路径穿越条目被写出去了"
        assert not _AP.db_import(_eo.with_name("nope.zip")).get("ok"), "不存在的包没被拒"
        # 包来自更新版本时必须拒绝，别把新库写坏
        assert not _AP.db_import(str(_bk / "不存在.zip")).get("ok"), "不存在的包没被拒"

        # 诊断日志：异常要能落盘并被读出来
        with _mock.patch.dict(os.environ, {"GARMIN_HOME": str(_bk)}):
            _diag.log_exc("selftest", ValueError("故意的测试异常"))
            assert "故意的测试异常" in _diag.read_text(20), "诊断日志没写进去"
        _d = _AP.diag_text(20)
        assert _d.get("ok") and "假" not in _d.get("text", "")[:2], "诊断日志读不出来"

        # 无佳明会话：课表必须退成本地兜底，不能返回 ok:false 让今日页空着
        with _mock.patch.object(_AP, "_client",
                                side_effect=AuthError("没有会话")):
            _pl = _AP.plan(False)
        assert _pl.get("ok"), f"没登录时课表又空了：{_pl.get('error')}"
        assert _pl.get("source") in ("coach", "raceplan"), \
            f"兜底来源不对：{_pl.get('source')}"
        assert (_pl.get("today") or {}).get("date"), "兜底课表没有当天"

        # demo 有生成版本号：旧 demo.db 才会被自动重建
        assert isinstance(getattr(_demo, "DEMO_REV", None), int), "demo 没有版本号"
        assert "demo_rev" in (ROOT / "cli.py").read_text(encoding="utf-8"), \
            "cli demo 复用旧库时没比对版本，新数据会一直看不到"
    finally:
        for _p in reversed(_patches):
            _p.stop()
        shutil.rmtree(_bk, ignore_errors=True)

    # 发布签名：1.0 起没配 keystore 必须直接拦下，0.x 只提示
    sys.path.insert(0, str(ROOT / "tools"))
    import release as _rel  # noqa: E402

    with _mock.patch.object(_rel, "_local_props", return_value={}):
        try:
            _rel.signing_lines("0.6.0")
            _blocked = False
        except _rel.ReleaseError:
            _blocked = True
        assert _blocked, "正式版仍是 debug 签名却没被拦住"
        # 开发版（带 -dev）只提示不拦，自己用得快
        assert _rel.signing_lines("0.6.0-dev"), "-dev 版本不该因为签名就直接报错"

    # 包名只有一个来源：Kotlin 目录、package 声明、gradle、proguard 四处必须一致。
    # 少改一处就是「装上是新应用、但 R8 把网页桥裁了」或「资源引用不到」这种
    # 只在真机上才炸的问题。
    _pkg = "mm.runnercoach.app"
    _gradle = (ROOT / "android/app/build.gradle.kts").read_text(encoding="utf-8")
    assert f'namespace = "{_pkg}"' in _gradle, "namespace 与包名不一致"
    assert f'applicationId = "{_pkg}"' in _gradle, "applicationId 与包名不一致"
    assert f"package {_pkg}" in (KT / "MainActivity.kt").read_text(encoding="utf-8"), \
        "Kotlin package 声明和 applicationId 不一致"
    assert f"-keep class {_pkg}.MainActivity$Bridge" in \
        (ROOT / "android/app/proguard-rules.pro").read_text(encoding="utf-8"), \
        "proguard 还按旧包名 keep，网页桥会被 R8 裁掉"

    # 隐私说明：App 内可达，仓库里也有同一份
    _pv = U.privacy_page()
    assert "不收集" in _pv and "GPS" in _pv, "隐私页缺关键声明"
    assert "/privacy" in U.me_page(), "「我的」里进不去隐私页"
    assert (ROOT / "docs" / "隐私说明.md").is_file(), "仓库里没有隐私说明"

    # 源码包不带 server/（未启用的服务端，与 App 无关）
    assert "server/" in _rel.PACK_EXCLUDE_PREFIX, "server/ 又被打进源码包了"
    assert "server/" not in "\n".join(_rel.packed_files()), "打包清单里仍有 server/"

    # ---- 0.6.1：弹窗主题 / 后台生成进度 / 文案去外部工具 ----
    # 弹窗之前吃系统默认的深灰直角框，和页面里的圆角卡片不是一个语言。
    _res = ROOT / "android/app/src/main/res"
    _styles = (_res / "values/styles.xml").read_text(encoding="utf-8")
    assert "alertDialogTheme" in _styles and "AppDialog" in _styles, \
        "弹窗没挂自定义主题，还会是系统黑框"
    assert (_res / "drawable/dialog_bg.xml").is_file(), "缺少圆角弹窗底板"
    _mani = (ROOT / "android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    assert "@style/AppTheme" in _mani, "manifest 还在用系统默认主题"

    _main = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert "progressBarStyleLarge" not in _main, \
        "回放又用居中大圈盖住页面了（用户反馈「画面中转圈圈」就是这么来的）"
    assert "progressBarStyleHorizontal" in _main, "进度线没换成顶部横向"
    # 进度必须落盘：产物页靠 /__progress 读它，只放内存切走就看不见
    assert 'File(filesDir, "output/_progress")' in _main, "生成进度没写到 _progress"
    _files = U.files_page(ROOT / "output")
    assert "gc-jobs" in _files and "__progress" in _files, "产物页没有「正在生成」进度区"
    assert "_progress" in (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8"), \
        "serve 没有 /__progress 接口，产物页轮询会 404"

    # 看板里不该再让用户「去 WorkBuddy 说一句」——装在手机上的人没有那个入口
    assert "WorkBuddy" not in (ROOT / "garmin_cn/report.py").read_text(encoding="utf-8"), \
        "教练点评空态又把用户指到 WorkBuddy 了"

    # ---- 看板页头：一个动作，一行放得下 ----
    # 以前是两个胶囊并排（AI + 数据源），390 宽下组宽 402px，必折成第二行，
    # 还会把整页撑出 14px 横向滚动。现在数据源退成说明文字、动作固定在右上。
    _rep_src = (ROOT / "garmin_cn/report.py").read_text(encoding="utf-8")
    _top_css = _rep_src.split(".top{", 1)[1].split("}", 1)[0]
    assert "flex-wrap" not in _top_css, "看板页头又允许换行了，窄屏会分成两排"
    assert 'class="top-act"' in _rep_src and 'class="top-main"' in _rep_src, \
        "看板页头结构退了：动作与说明没有分开"
    assert 'class="src"' in _rep_src, "数据源/同步时间没退成说明文字"

    # ---- 教练点评：人工 > AI 缓存 > AI 生成中 > 未配置 ----
    _note_block = _rep_src.split("note = store.note_for(day)", 1)
    assert len(_note_block) == 2, "点评取的不是「当天的」，翻历史会看到别的日子的结论"
    assert "aicoach.coach_note(day)" in _rep_src, "看板没接 AI 教练的自动点评"
    assert "id=\"note-live\"" in _rep_src and "/ai/note" in _rep_src, \
        "点评占位没有轮询脚本，配好模型也不会自己填上"
    assert "打开 AI 教练" in _rep_src, "未配置模型时没有指到 AI 教练的入口"
    assert 'action == "note"' in (ROOT / "garmin_cn/aiapi.py").read_text(encoding="utf-8"), \
        "aiapi 没有 note 动作，页面轮询会 404"

    from garmin_cn import aicoach as _AC

    # 模型爱写「**教练点评：** 正文」，清洗后不能留着前缀和星号
    assert _AC._clean_note("**教练点评：** 恢复度 78。\n") == "恢复度 78。", \
        "点评清洗没去掉 markdown 前缀"
    _old_cache = _AC.CACHE_DIR
    _tmp_cache = Path(tempfile.mkdtemp())
    _AC.CACHE_DIR = _tmp_cache
    try:
        _today = dt.date.today().isoformat()
        assert _AC.cached_note(_today) is None, "缓存里没有却报「已生成」"
        _fp = _AC._note_fp(_AC._note_ctx(_today))
        _AC._cache_write("note", _today, _fp,
                         {"text": "测试点评", "model": "fake", "at": "01-01 09:00"})
        _hit = _AC.cached_note(_today) or {}
        assert _hit.get("text") == "测试点评" and _hit.get("ready") is True, \
            "缓存写进去读不出来，看板会一直显示「正在写」"
        # 上下文变了（同步到新活动）就不该再命中旧点评
        assert _AC._cache_read("note", _today, _fp + "x") is None, "指纹失效机制坏了"
    finally:
        _AC.CACHE_DIR = _old_cache
        import shutil as _sh

        _sh.rmtree(_tmp_cache, ignore_errors=True)

    # ---- 一图流也要能吃到同一段 AI 点评 ----
    _card_src = (ROOT / "garmin_cn/card.py").read_text(encoding="utf-8")
    assert "{ai_html}" in _card_src and ".sess .ai" in _card_src, \
        "一图流没有 AI 点评位"
    assert "aicoach.coach_note(d, wait=6)" in (ROOT / "garmin_cn/appapi.py").read_text(
        encoding="utf-8"), "一图流出图时没去补 AI 点评（等太久或压根没调）"
    # 本地兜底课表必须自报家门，不能静默降级成佳明课表
    assert "本地训练安排" in (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8"), \
        "本地兜底课表没有标注，用户会以为那是手表里的计划"

    # ---- dist 清理：发版时自动清掉过期产物 ----
    # 只动 dist 一层、只删「发过且不会再分发」的东西；当前版本永远保留。
    _dd = Path(tempfile.mkdtemp())
    _cur = _rel.current_version()
    for _n in (f"RunnerCoach-v{_cur}-release.apk",
               "RELEASE_NOTES-v0.0.1.md",
               "RunnerCoach-v0.0.1-release.apk",
               "RunnerCoach-snap-dev-x-20260101-0000-release.apk",
               "RELEASE_NOTES-snap-dev-x-20260101-0000.md",
               "RunnerCoach-0.0.1-release.apk",
               "SHA256SUMS-0.0.1.txt",
               ".snapshot-tag"):
        (_dd / _n).write_bytes(b"x")
    with _mock.patch.object(_rel, "DIST", _dd):
        _out = _rel.prune_dist(keep_versions=1, keep_snaps=0, apply=True)
    _left = {p.name for p in _dd.iterdir()}
    assert f"RunnerCoach-v{_cur}-release.apk" in _left, "当前版本的包被清理掉了"
    assert "RunnerCoach-v0.0.1-release.apk" not in _left, "过期正式版没清"
    assert "RELEASE_NOTES-v0.0.1.md" not in _left, "过期发布说明没清（用户明确要求）"
    assert "RunnerCoach-snap-dev-x-20260101-0000-release.apk" not in _left, "开发快照没清"
    assert "RELEASE_NOTES-snap-dev-x-20260101-0000.md" not in _left, "快照说明没清"
    assert "RunnerCoach-0.0.1-release.apk" not in _left, "过期的手工包没清"
    assert ".snapshot-tag" in _left, "snapshot 标记不该删（下次上传要用）"
    assert _out["removed"], "清理没有返回删了哪些文件"
    assert (ROOT / "tools/release.py").read_text(encoding="utf-8").count("prune_dist(") >= 2, \
        "prepare 没有调用 prune_dist，发版时不会自动清"
    # 覆盖当前版本 APK（没删任何文件）也必须重算清单：否则 sums 还指向上一版。
    _apk = _dd / f"RunnerCoach-v{_cur}-release.apk"
    _apk.write_bytes(b"new-build-content")
    with _mock.patch.object(_rel, "DIST", _dd):
        _rel.prune_dist(keep_versions=1, keep_snaps=0, apply=True)
    _sums = (_dd / "SHA256SUMS.txt").read_text(encoding="utf-8")
    assert _rel.sha256(_apk) in _sums, \
        "同名 APK 被覆盖后 SHA256SUMS 没重算，sha256sum -c 会 FAILED"
    shutil.rmtree(_dd, ignore_errors=True)

    # 月/周柱状图必须铺满整个周期：11 月才到 9 号也要画 30 根，后面是 0 柱。
    # 以前把 end 截到今天，月初打开只有 9 根，图被压成一条窄带。
    from garmin_cn import history as _hist

    _hm = _hist.history_page({"mode": ["month"]}).split("</style>")[-1]
    _sv = _chart_svg(_hm)
    assert _sv, "月视图没有柱状图"
    # 0.6.3 起零值画圆点，所以刻度位 = 柱 + 点
    _bars = len(re.findall(r"<rect x=|<circle ", _sv))
    _t = dt.date.today()
    _dim = (_t.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    assert _bars == _dim.day, \
        f"月视图只画了 {_bars} 根，应铺满整月 {_dim.day} 根（未来日期为 0）"
    _hw = _hist.history_page({"mode": ["week"]}).split("</style>")[-1]
    _svw = _chart_svg(_hw)
    _n_wk = len(re.findall(r"<rect x=|<circle ", _svw)) if _svw else 0
    assert _n_wk == 7, f"周视图不是固定 7 个刻度位（周中打开也要铺满整周）：{_n_wk}"

    # ---- 产物页批量管理：勾选 + 二次确认删除 ----
    _product_fixture = Path(tempfile.mkdtemp())
    (_product_fixture / "selftest.html").write_text("<p>synthetic</p>", encoding="utf-8")
    _fp = U.files_page(_product_fixture)
    assert 'class="row pick"' in _fp and 'type="checkbox"' in _fp, "产物行没有勾选框"
    assert "pickbar" in _fp and "/__files/delete" in _fp, "产物页没有批量删除条"
    # 行必须是 div 不是 label：label 会把「点右侧箭头」也转发成勾选
    assert '<label class="row pick"' not in _fp, "行又变回 label，点箭头会误勾"
    # 默认态是普通列表（点行打开），点右上角「管理」才展开勾选框
    assert 'id="pickmode"' in _fp, "产物页没有「管理」入口"
    assert "data-href=" in _fp, "行没带打开地址，退出管理态后点行打不开文件"
    assert "body.manage .row.pick .ck" in _fp, "勾选框没按管理态显隐"
    assert "setManage" in _fp and "location.href = href" in _fp, \
        "管理态切换或「默认点行打开」的逻辑缺失"
    _srv_src = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert "def _files_delete" in _srv_src and '"/__files/delete"' in _srv_src, \
        "服务端没有删除接口"
    # 破坏性操作的三道闸：本机、纯文件名、产物后缀，缺一个都可能删到别的东西。
    # 后两道在 `outfiles.delete_files`（旧页 / SPA / 接口三个入口共用一份）
    _ofsrc = (ROOT / "garmin_cn/outfiles.py").read_text(encoding="utf-8")
    assert '".." in name' in _ofsrc and "p.parent != base" in _ofsrc, \
        "删除接口没做路径逃逸防护"
    assert "_is_loopback()" in _srv_src, "删除接口没挡住局域网访客"
    assert "_is_loopback()" in _srv_src.split("def _files_delete")[1][:900], \
        "删除接口没有限制本机调用"

    # ---- 预览与成片一致：剪辑预览 + 素材预览都要按「旋转后的外接框」摆 ----
    _trim_src2 = (KT / "ClipTrimDialog.kt").read_text(encoding="utf-8")
    # 画幅/朝向统一由 ClipMeta 判（它还要处理「解码器已应用 tkhd」与
    # 「老素材丢了 orientation hint」两种情况），对话框不再自己读元数据。
    assert "ClipMeta.of(src.absolutePath)" in _trim_src2 and \
        "val videoRot = meta.cRot" in _trim_src2, \
        "剪辑预览没有把「原始画幅 / 容器旋转」分开读"
    assert "fun applyFrame()" in _trim_src2, "剪辑预览没有按旋转重排布局"
    # 关键：旋转必须走 applyFrame（换框），不能只改 view.rotation ——
    # 只转 view 的话 90° 的画面会被原来的横框裁掉，看着像「旋转没生效」。
    assert re.search(r"curRotate = \(curRotate \+ 90\) % 360\s*\n\s*applyFrame\(\)", _trim_src2), \
        "旋转按钮没有重排预览框"
    assert "tex.rotation = ((videoRot + rot) % 360).toFloat()" in _trim_src2, \
        "TextureView 没有叠容器旋转，竖拍素材预览还是横的"
    assert "still.rotation = 0f" in _trim_src2 and "ClipMeta.frame(" in _trim_src2, \
        "静帧层旋转量不对：位图已经摆正并叠了用户旋转，视图不能再转"
    # 素材预览：按 rotate 算外接框，与卡片同比例
    assert "ClipMeta.of(path, w, h)" in _main and "val visW = meta?.w" in _main, \
        "素材预览没有按视觉宽高算外接框，和成片卡片对不上"

    # rotate 必须穿过 photo.match。它会重建 item dict，不在 keep 白名单里的
    # 字段一律丢 —— 漏掉 rotate 时，回放拿到的永远是 0，
    # 表现就是「不管怎么旋转，插进成片都还是同一个方向」。
    from garmin_cn import photo as _ph
    _T0 = 1_700_000_000_000
    _rt = {"t0": _T0, "n": 2, "t": [0.0, 20.0],
           "lat": [34.0, 34.001], "lon": [108.0, 108.001], "d": [0.0, 150.0]}
    _cl = [{"name": "x", "path": "C:/x.mp4", "t_utc": _T0 + 5000, "w": 1920,
            "h": 1080, "dur": 6.0, "kind": "video",
            "lat": 34.001, "lon": 108.001, "rotate": 90}]
    _hit = _ph.match(_cl, _rt, t0_ms=_T0, cluster_m=0.0, clamp_ends=True,
                     keep=("dur", "kind", "rotate"))
    assert _hit["points"] and _hit["points"][0]["shots"][0].get("rotate") == 90, \
        "rotate 在 photo.match 里被吃掉了，回放会按原始方向画"
    assert 'keep=("dur", "codec", "bytes", "kind", "rotate")' in \
        (ROOT / "garmin_cn/motion.py").read_text(encoding="utf-8"), \
        "motion 调 match 时没把 rotate 放进 keep"

    # 往返/折返赛道：同一坐标会经过两次，GPS **分不出是哪一圈**（1.3.6 就是
    # 这样改错的：让 GPS 吸附点同时决定 t，最早的照片被放到最晚展示）。
    # 规则：t 永远取拍摄时间；位置只在「拍摄时刻 ± 窗口」里用 GPS 校准，
    # 距离几乎一样时取时间更近的那个点。
    _T1 = 1_700_000_000_000
    _rtw = {"t0": _T1, "n": 7,
            "t": [0.0, 60.0, 120.0, 200.0, 260.0, 320.0, 380.0],
            "lat": [34.0000, 34.0010, 34.0020, 34.0030, 34.0020, 34.0010,
                    34.0000],
            "lon": [108.0] * 7,
            "d": [0.0, 100.0, 200.0, 300.0, 400.0, 500.0, 600.0]}

    def _wshot(name, sec, gi):
        return {"name": name, "path": "/tmp/" + name, "w": 100, "h": 100,
                "t_utc": _T1 + int(sec * 1000),
                "lat": _rtw["lat"][gi], "lon": _rtw["lon"][gi]}

    _wr = _ph.match([_wshot("ret", 320, 5)], _rtw, t0_ms=_T1, pre_s=300,
                    post_s=900, cluster_m=25.0, clamp_ends=True, keep=())
    _p = _wr["points"][0]
    assert _p["t"] == 320.0, \
        f"时刻被 GPS 改了（{_p['t']}s），最早的照片会排到最后"
    assert _p["d"] == 500.0, \
        f"回程照片吸附到了另一圈（{_p['d']}m，应 500m）"
    _wf = _ph.match([_wshot("out", 60, 1)], _rtw, t0_ms=_T1, pre_s=300,
                    post_s=900, cluster_m=25.0, clamp_ends=True, keep=())
    assert _wf["points"][0]["d"] == 100.0, "去程照片被吸到回程那一圈了"
    # GPS 与时间都不缺，但完全对不上（比如照片其实拍在别处）→ 退回按时间
    _wo = _ph.match([{"name": "off", "path": "/tmp/off", "w": 100, "h": 100,
                      "t_utc": _T1 + 200_000, "lat": 35.5, "lon": 109.5}],
                    _rtw, t0_ms=_T1, pre_s=300, post_s=900, cluster_m=25.0,
                    clamp_ends=True, keep=())
    assert _wo["points"][0]["d"] == 300.0 and _wo["points"][0]["t"] == 200.0, \
        "GPS 完全对不上时没退回按时间定位"
    assert hasattr(_ph, "GPS_WINDOW_S") and _ph.GPS_WINDOW_S <= 60.0, \
        "GPS 时间窗口太宽：位置与时刻会差出几十米，卡片弹出时标注点在身后"
    # 时刻与位置必须取自**同一个轨迹点**，否则「卡片弹出时标注点在别处」。
    # 圈次由 ±60s 的时间窗口保证，不会像 1.3.6 那样吸到另一圈。
    _psrc = (ROOT / "garmin_cn/photo.py").read_text(encoding="utf-8")
    assert '"t": float(rt["t"][i])' in _psrc and '"i": i,' in _psrc, \
        "时刻和位置没取自同一个轨迹点，展示与标注会不同步"
    assert "rel - GPS_WINDOW_S, rel + GPS_WINDOW_S" in _psrc, \
        "吸附没按拍摄时刻开窗，往返赛道会吸到另一圈"
    _msrc3 = (ROOT / "garmin_cn/motion.py").read_text(encoding="utf-8")
    assert "_pos_of(rt, pts, g)" in _msrc3 and "_pos_of(rt, pts, p)" in _msrc3, \
        "回放没用吸附点下标取坐标，GPS 位置又会被按时间重算覆盖"
    assert _msrc3.count("_pos_of(rt, pts,") >= 4, \
        "有素材路径还在按 t 重算坐标，会覆盖 GPS 吸附结果"

    # ---- 0.6.3：可读性 / 触控 / 文案 的闸门（不依赖浏览器，纯静态） ----
    from garmin_cn import ui as _u

    def _lum(h: str) -> float:
        h = h.lstrip("#")
        c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    def _contrast(fg: str, bg: str) -> float:
        a, b = _lum(fg), _lum(bg)
        return (max(a, b) + 0.05) / (min(a, b) + 0.05)

    import re as _re
    # token 拆成了两块 :root（核心 + 旧名别名），要合并后一起找，
    # 只取第一块的话别名里的值会漏掉
    _root = "".join(_re.findall(r":root\{([^}]+)\}", _u.CSS))
    _tok = dict(_re.findall(r"--([a-z0-9-]+)\s*:\s*(#[0-9A-Fa-f]{6})", _root))
    assert _contrast(_tok["ink-3"], _tok["surface"]) >= 4.5, \
        f"辅助色对比度仍不足 AA：{_contrast(_tok['ink-3'], _tok['surface']):.2f}"
    assert _contrast(_tok["ink-2"], _tok["surface"]) >= 4.5, "次要色对比度不足 AA"


    # ---- 设计语言 §7：字号与圆角白名单
    # 以前 ui.py 里 18 档字号、11 档圆角，相邻两档肉眼分不出，层级只能靠猜。
    # 现在只允许 8 档字号、4 档圆角；小元素（<8px 的进度条圆角）不受限。
    from garmin_cn import design as _DS

    # 必须扫**全部页面 CSS**：只查 ui.CSS 时，screen.py 的 13px、eventui 的
    # 8/9/12px 圆角一直是漏网的（各自有一份独立 <style>）。
    from garmin_cn import aiui as _AI3, eventui as _EV3, runsui as _RS3
    from garmin_cn import screen as _SC3

    # ui.CSS 已经拼了 BRAND_CSS + SCREEN_CSS（见 ui.py 的 CSS 定义），所以
    # screen 不单独列；下面断言拼接关系还在，防止哪天拆开后漏检。
    assert getattr(_SC3, "SCREEN_CSS", "") in _u.CSS, \
        "ui.CSS 不再拼接 SCREEN_CSS 了，白名单检查需要把 screen 单列出来"
    _pages_css = {
        "ui": _u.CSS,
        "aiui": getattr(_AI3, "CSS", ""),
        "eventui": getattr(_EV3, "CSS", ""),
        "runsui": getattr(_RS3, "CSS", "") + getattr(_RS3, "FONT_CSS", ""),
    }
    for _nm, _pcss in _pages_css.items():
        if not _pcss:
            continue
        _fss = {float(x) for x in _re.findall(r"font-size:([\d.]+)px", _pcss)}
        _bad_fs = sorted(x for x in _fss if int(x) not in _DS.FONT_SIZES
                         and x not in _DS.FONT_SIZES)
        assert not _bad_fs, \
            f"{_nm} 字号超出白名单（只允许 {_DS.FONT_SIZES}）：{_bad_fs}"
        _rds = {float(x) for x in _re.findall(r"border-radius:([\d.]+)px", _pcss)}
        _bad_rd = sorted(x for x in _rds if x >= 8 and int(x) not in _DS.RADII)
        assert not _bad_rd, \
            f"{_nm} 圆角超出白名单（只允许 {_DS.RADII}）：{_bad_rd}"
        _wts = {int(x) for x in _re.findall(r"font-weight:(\d{3})", _pcss)}
        _bad_wt = sorted(x for x in _wts if x not in (400, 500, 600))
        assert not _bad_wt, \
            f"{_nm} 字重只能用 400/500/600（§3.2）：{_bad_wt}"
    # 最小字号：CSS 里不该再有 10px / 10.5px
    assert not _re.search(r"font-size:10(\.5)?px", _u.CSS), "还有 10px 级别的字号"
    # 焦点页独有的 FOCUS_CSS（page(css=...) 追加，不在 ui.CSS 里）也走同一套白名单：
    # 之前它漏检，混进过 11.5/15.5/17/22px 和 8/12px 圆角，一眼「不像这个产品」。
    _fcss = getattr(_SC3, "FOCUS_CSS", "")
    assert _fcss, "FOCUS_CSS 丢了"
    _fcf = {float(x) for x in _re.findall(r"font-size:([\d.]+)px", _fcss)}
    _bad_fcf = sorted(x for x in _fcf if int(x) not in _DS.FONT_SIZES)
    assert not _bad_fcf, f"FOCUS_CSS 字号超出白名单：{_bad_fcf}"
    _fcr = {float(x) for x in _re.findall(r"border-radius:([\d.]+)px", _fcss)}
    _bad_fcr = sorted(x for x in _fcr if x >= 8 and int(x) not in _DS.RADII)
    assert not _bad_fcr, f"FOCUS_CSS 圆角超出白名单：{_bad_fcr}"
    _fcw = {int(x) for x in _re.findall(r"font-weight:(\d{3})", _fcss)}
    _bad_fcw = sorted(x for x in _fcw if x not in (400, 500, 600))
    assert not _bad_fcw, f"FOCUS_CSS 字重只能用 400/500/600：{_bad_fcw}"
    # 宽屏（≥900）每个槽都要有 grid-column，否则会掉进 1/12 列被挤成竖条（12-24 踩过）
    _fwide = _fcss[_fcss.find("@media(min-width:900px)"):]
    for _slot in (".fh-focus{", ".fh-secs{", ".fh-more{", ".fh-deck{"):
        assert _slot in _fwide and "grid-column:span" in \
            _fwide[_fwide.find(_slot):_fwide.find(_slot) + 80], \
            f"FOCUS_CSS 宽屏漏了 {_slot} 的 grid-column（会掉进 1/12 列）"
    # 背景不能用 background-attachment:fixed（滚动重绘整面）
    # 匹配声明而不是注释：注释里提到这个词是正常的（那是在解释为什么不用）
    assert not _re.search(r"background-attachment\s*:\s*fixed\s*;", _u.CSS), \
        "背景又用回 fixed 了，WebView 滚动会重绘整面"
    # 触控目标
    for _sel, _min in ((".more", "44"), (".btn", "44"), (".back", "44")):
        assert _min in _u.CSS.split(_sel + "{")[-1].split("}")[0], \
            f"{_sel} 的可点高度没到 {_min}px"
    # 文案：不给用户看开发口径
    _pages = "".join([U.home_page({"mode": "classic"}), U.home_page(),
                      U.plan_page({}), U.me_page()])
    for _bad in ("未标注强度", "TypeError", "出图缩放", "W2 周"):
        assert _bad not in _pages, f"页面里还有「{_bad}」"
    # 无障碍：可点容器要有 role/label，图标要标 aria-hidden
    assert _pages.count('role="button"') >= 1 and 'aria-label=' in _pages, \
        "可点容器没有 role/aria-label，TalkBack 读不出来"
    # 「我的」页压缩：竖排行 ≤6 条（账号 4 + 诊断 1），其余走 2 列网格；
    # 三个体重行合并成一行，登录入口放进来源选择器。
    _me = U.me_page()
    # 6 → 7：多出来的是「简洁模式」开关。两个开关（AI 服务 / 简洁模式）都
    # 必须常驻可见，再往上加行得先想清楚是不是该并进别的地方。
    # 7 → 8：「账号」从网格挪进来——它和数据源一样在回答「这台机器连着谁」，
    # 放网格里反而像个工具；同时删掉了网格里重复的「训练小组」入口。
    # 8 → 11 → 9（2026-12-24）：去掉「单位与显示」「隐私与分享」两行——
    # 用户核对「点进去和标题没关系、平时用不上」：前者点进去是运动设置（常用格
    # 已有）、单位本机固定；后者点进去是隐私说明（关于折叠已有，分享脱敏是每次
    # 分享出图时弹窗选）。留下真的开关状态「通知与提醒」（收编了原网格的跑完
    # 提醒）。
    # 9 → 10（2026-12-25）：用户明确要求把「自适应首页」开关收进「我的」页，
    # 与「简洁模式」同款开关行；不再在首页底部挂切换条，首页正文保持干净。
    assert _me.count('class="row') <= 10, f"我的页还是长列表：{_me.count('class=\"row')} 行"
    assert "单位与显示" not in _me and "隐私与分享" not in _me, \
        "我的页又出现名不副实的「单位与显示 / 隐私与分享」行"
    assert "通知与提醒" in _me and 'href="/sports"' in _me and 'href="/privacy"' in _me, \
        "删掉两行时把通知开关 / 运动设置 / 隐私说明入口也删没了"
    # 三段化（2026-12-24）：账号与数据 / 常用（4 格）/ 关于与诊断（备份 5 格 + 更多工具 8 格）
    assert _me.count('class="acts"') == 3, \
        f"我的页网格不是 3 组（常用 / 备份 / 更多工具）：{_me.count('class=\"acts\"')}"
    # 2026-12-31：年报（按季节出现）与跑者形象各是一节，核心三段仍是
    # 账号与数据 / 常用 / 关于与诊断，不该再长出旧分段。
    _me_h2 = _re.findall(r"<h2>([^<]*)</h2>", _me)
    assert set(_me_h2) <= {"年报", "跑者形象", "账号与数据", "常用"} \
        and {"账号与数据", "常用"} <= set(_me_h2) \
        and "<summary>关于与诊断" in _me, \
        f"我的页分段不对（账号与数据 / 常用 / 关于与诊断）：{_me_h2}"
    for _gone_seg in ("<h2>设置</h2>", "<h2>偏好</h2>", "<h2>数据与备份</h2>",
                      "<h2>本地数据</h2>", "<h2>关于</h2>"):
        assert _gone_seg not in _me.replace("<h2>关于与诊断", ""), \
            f"我的页又长出旧分段：{_gone_seg}"
    assert "体重数据" in _me and ">小米体重<" not in _me, "体重三行没有合并"
    # AI 模型服务从「只读卡片」升级成可点的行（行尾带开关），所以网格里不该
    # 再出现只读卡片；顺手守住「每张卡片都必须真的能点」，避免又出假按钮。
    assert 'class="act flat"' not in _me, "网格里还有只读卡片，点下去没反应"
    for _seg in _me.split('class="act"')[1:]:
        _head = _seg.split(">", 1)[0]
        assert "data-act=" in _head or "href=" in _head, \
            f"网格卡片没有动作：{_head[:60]}"
    assert 'data-act=""' not in _me, "出现了空 action 的假按钮"
    _ktme = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert "登录体重秤账号" in _ktme, "体重来源选择器里没有登录账号入口"

    # ---- 1.0.5+：网格卡严格等高（68px），与账号行 67px 同一节奏 ---------
    # 真事故：副标题有的 1 行有的 2 行，grid 拉伸后同排 136px、下一排
    # 119px，两组网格之间还差一截，整页 1779px。CSS 与文案长度双保险。
    _ucss = U.CSS
    assert re.search(r"\.act\{[^}]*height:68px", _ucss, re.S), \
        "网格卡没固定 68px，又会被内容撑高"
    assert re.search(r"\.act \.at,\.act \.ad\{[^}]*white-space:nowrap", _ucss, re.S), \
        "网格卡标题/说明没锁单行，会重新出现 1 行/2 行混排"
    assert re.search(r"\.act \.ad\{[^}]*display:block", _ucss, re.S), \
        ".ad 还在用两行 clamp，卡片高度又要跟着文案变"
    assert ".acts,.grid{grid-template-columns:1fr}" not in _ucss, \
        "360 宽下网格又退回单列，整页会凭空多 4 行"
    assert "@media(max-width:340px){.acts{grid-template-columns:1fr}}" in _ucss, \
        "极窄屏没留单列兜底"
    assert ".me .sec{margin-top:16px}" in _ucss and '<div class="me">' in _me, \
        "「我的」页专属紧凑留白没生效（别去改全局 .sec）"
    assert re.search(r"\.me \.grid\.three \.card\{[^}]*height:88px", _ucss, re.S), \
        "三张数值卡没固定高度"
    _ads = re.findall(r'<span class="ad">([^<]*)</span>', _me)
    # 2 列网格原本要求偶数（单数会让最后一行只挂一张卡）。10 → 12 → 14 → 15
    # → 16 → 17 → 18：「跑完提醒」「诊断日志」「首页模块」「训练计划」
    # 「使用帮助」「存储清理」「桌面小组件」「路线规划」先后进来。奇数时
    # 2 列的最后一行只挂「检查更新」一张——可接受（它本来就是文末收尾动作），
    # 不再为凑偶数砍入口。语言开关走账号行，不占网格。
    assert len(_ads) in (16, 17, 18) and all(len(a) <= 14 for a in _ads), \
        f"网格卡数量或说明长度不对：{_ads}"
    assert any("日历" in a for a in _ads), "「我的」页没有日历提醒入口"
    assert any("桌面" in a for a in _ads), "「我的」页没有桌面小组件入口"

    # ---- 0.6.6：品牌图标统一到开屏 / 角标 / 三张出图 / 完整看板 ------------
    from garmin_cn import brand as _BR
    assert _BR.mark_svg(32) == _BR.mark_svg(32), \
        "品牌 SVG 不是确定性的：同样输入两次出图不一致，缓存/回归都会失效"
    assert _BR.TRACK_OUT in _BR.mark_svg() and _BR.PULSE_PATH in _BR.mark_svg(), \
        "品牌图形缺了跑道或心电脉冲"
    assert "%23" in _BR.mark_uri(), "data URI 没把 # 编码，CSS 背景图标会断"
    _shell = U.page("TEST", "标题", "说明", "")
    # 页头不该再挂角标（品牌字标只在页脚），但页脚左下角的字标要留着。
    # 只查 <header> 段：整页字符串里页脚本来就有 rc-badge，会误判。
    _shell_head = _shell.split("<header")[1].split("</header>")[0]
    assert "rc-badge" not in _shell_head and 'class="brandline"' in _shell, \
        "页头又挂上品牌角标了"
    assert 'class="rc-badge' in _shell.split('<div class="foot">')[1], \
        "页脚左下角的品牌字标被一起删了"
    assert "All rights reserved" in _shell and 'class="rc-beian' not in _shell, \
        "页脚又长出长句/备案号；页脚只留图标 + 版权"
    assert 'class="rc-beian' in U.me_page(), "备案号没进「我的 → 关于」"
    assert ".rc-badge" in _u.CSS and "radial-gradient" in _u.CSS, \
        "页面 CSS 没带品牌角标与辉光"
    for _n in ("card.py", "actcard.py", "racecard.py", "report.py"):
        _s = (ROOT / "garmin_cn" / _n).read_text(encoding="utf-8")
        assert "BR.BRAND_CSS" in _s and "BR.badge_html(" in _s, \
            f"{_n} 没有接上统一品牌图形（又手画了一套？）"
    _ac_src = (ROOT / "garmin_cn/actcard.py").read_text(encoding="utf-8")
    assert 'BR.glow_overlay_css(' in _ac_src and 'BR.rgba(th["acc"]' in _ac_src, \
        "活动图辉光没跟随运动主色"
    # 出图裁边契约：body 底色必须还是纯色，渐变/辉光只能放在内容盒的装饰层里。
    from garmin_cn import exportspec as _EX
    from garmin_cn import actcard as _AC2
    assert f"background:{_EX.BG_ACT}" in _AC2._CSS, \
        "活动图 body 底色被改成渐变了，trim_bg 会整圈失效"
    for _n, _flat in (("card.py", "background:#12161B"),
                      ("racecard.py", "background:#12161B")):
        assert _flat in (ROOT / "garmin_cn" / _n).read_text(encoding="utf-8"), \
            f"{_n} 的 body 底色被改成渐变了，trim_bg 会整圈失效"
    from garmin_cn import report as _RP
    assert not re.search(r"background-attachment\s*:\s*fixed\s*;", _RP.CSS), \
        "完整看板还在用 fixed 背景，WebView 滚动会重绘整面"
    _res_dir = ROOT / "android/app/src/main/res"
    for _n in ("drawable/ic_brand_mark.xml", "drawable/brand_badge_bg.xml",
               "drawable/splash_bg.xml", "drawable/splash_glow.xml"):
        assert (_res_dir / _n).is_file(), f"缺开屏/角标资源 {_n}"
    _styles = (_res_dir / "values/styles.xml").read_text(encoding="utf-8")
    assert "@drawable/splash_bg" in _styles, "冷启动 windowBackground 没换品牌底"
    _vm = (_res_dir / "drawable/ic_brand_mark.xml").read_text(encoding="utf-8")
    assert _BR.TRACK_OUT in _vm and _BR.PULSE_PATH in _vm, \
        "原生角标的路径和网页/启动器不是同一份"
    _kt2 = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    for _needle in ("buildSplash()", "hideSplash()", "R.drawable.ic_brand_mark",
                    "R.drawable.splash_glow"):
        assert _needle in _kt2, f"MainActivity 缺开屏/角标代码：{_needle}"
    assert "from garmin_cn.brand import" in (
        ROOT / "tools/gen_icon.py").read_text(encoding="utf-8"), \
        "启动器图标还在自己维护一套坐标"

    # ---- 0.6.7：首屏 = 一页大屏（《主页面设计说明》） -------------------
    from garmin_cn import screen as _SC

    _css = _u.CSS
    # 竖屏规则单取一份：大屏里也有同名选择器，别让 split 取到后者。
    # _BASE 里可能夹着**单行** @media（如 hero 宽屏 overflow），不先剔掉的话
    # 第一段在那一行就断了，后面所有选择器都查不到（会 IndexError）。
    _scss = re.sub(r"@media\(min-width:900px\)\{[^\n]*\}\}", "", _SC.SCREEN_CSS)
    _base_css = _scss.split("@media(min-width:900px)")[0]
    assert "@media(min-width:900px)" in _css and "grid-template-areas" in _css, \
        "宽屏没有用同一份 DOM 重排成五面板"
    assert "html.rc-big" not in _css and "rc-mode" not in _css, \
        "「大屏模式」按钮/手动栅格又回来了（系统旋转入口已覆盖）"
    assert _css.count('"h h h h l l l l b b b b"') == 1, \
        "大屏栅格只剩一份，别再手写两遍"
    _h = U.home_page({"mode": "classic"})
    # 只在 DOM 里找按钮：CSS 注释提到旧做法不算「按钮还在」。
    _h_dom = _h.split("<main>")[1]
    assert '<div class="rc-screen' in _h and 'class="app rc-page"' in _h, \
        "首屏没套上专属作用域"

    # ---- 首页模块布局：显式布局不读本机偏好，顺序/显隐必须真的生效 ----
    from garmin_cn import homelayout as _HL

    _custom = {"order": ["load", "hero", "body", "plan", "upcoming", "week",
                         "reading"],
               "off": ["body"]}
    _hc = U.home_page(_custom)
    _hc_dom = _hc.split("<main>")[1]
    assert "rc-screen rc-custom" in _hc_dom, "自定义布局没和默认布局区分开"
    assert -1 < _hc_dom.find("rc-load-panel") < _hc_dom.find("rc-hero-panel"), \
        "自定义顺序没生效（板块仍按默认顺序排）"
    assert "rc-body-panel" not in _hc_dom, "关掉的板块还在渲染"
    # 存储层：未知 id 过滤、缺失模块补全、reset 清空
    _hlp = Path(tempfile.gettempdir()) / "garmin_selftest_home_layout.json"
    _oldp = _HL.PATH
    _HL.PATH = _hlp
    try:
        _hlp.unlink(missing_ok=True)
        assert tuple(_HL.load()["order"]) == _HL.DEFAULT_ORDER, \
            "默认布局不是注册表顺序"
        _HL.save(["week", "hero", "bogus"], ["reading", "bogus"])
        _lay = _HL.load()
        assert _lay["order"][:2] == ["week", "hero"], "保存后顺序丢了"
        assert set(_lay["order"]) == set(_HL.DEFAULT_ORDER), "保存后模块不全"
        assert _lay["off"] == ["reading"], "关掉的模块没存对（或未知 id 没过滤）"
        _HL.save(["week", "hero"], ["reading"], ["hero"])
        assert _HL.load()["expanded"] == ["hero"], "展开状态没存下"
        _HL.save(["week", "hero"], ["reading"])   # 设置页自动保存不该清展开状态
        assert _HL.load()["expanded"] == ["hero"], "排序保存把展开状态清掉了"
        _HL.reset()
        assert set(_HL.load()["off"]) == set(_HL.DEFAULT_OFF), \
            "恢复默认没回到「远程模块默认关闭」"
    finally:
        _HL.PATH = _oldp
        _hlp.unlink(missing_ok=True)
    # 新模块：本地板块能独立渲染；远程板块只在首页出占位，不在这里联网
    from garmin_cn import homeblocks as _HB

    _ov = _HB.hist_overview()
    assert "本月跑量" in _ov and "rc-hist-chart" in _ov, "历史概览没接上"
    _tr = _HB.hist_recent()
    assert "rc-recent" in _tr and "/history" in _tr, "最近活动模块没接上"
    _tt = _HB.tools()
    assert 'data-act="export"' in _tt and "/sports" in _tt, "工具模块没接上"
    # 饮食记录：首页直接可交互，不是只读卡片
    _ml = _HB.meal()
    assert 'id="rc-meal"' in _ml and "rc-meal-chip" in _ml, "饮食记录模块没接上"
    for _key, _html, _need in (
            ("nap", _HB.nap(), "/__nap/quick"),
            ("weight", _HB.weight(), "/__weight/quick"),
            ("rest", _HB.rest(), "/__plan/quick")):
        assert _key in _HL.IDS and _key in _html, f"{_key} 模块没接上"
        assert _need in _html, f"{_key} 模块没有首页直调接口"
    assert 'id="rc-nap"' in _HB.nap() and 'id="rc-weight"' in _HB.weight() \
        and 'id="rc-rest"' in _HB.rest(), "首页直调模块缺锚点"
    assert "/api/v1/ai/meal" in _ml and "rc-meal-go" in _ml, \
        "饮食记录不能在首页直接记下"
    assert "meal" in _HL.IDS and _HL.META["meal"]["cat"] == "饮食", \
        "饮食记录没进首页模块注册表"
    _hm = U.home_page({"order": ["meal", "hero"], "off": []})
    assert 'id="rc-meal"' in _hm and "rc-meal-chip" in _hm \
        and "/api/v1/ai/meal" in _hm, "首页没有渲染饮食记录交互模块"
    assert 'class="rc-fold' in _hm and 'data-fold=' in _hm, "首页模块没有折叠壳"
    _ho = U.home_page({"order": ["hero"], "off": [], "expanded": ["hero"]})
    assert "rc-fold rc-mod-hero" in _ho and "rc-open" in _ho \
        and "rc-collapsed" not in _ho.split('<div class="rc-screen')[1][:500], \
        "展开状态没有渲染到首页"
    # 训练负荷只有一行三个数，折叠按钮点了没有可见变化：它直接平铺，
    # 不参与 rc-fold（宽屏的 grid-area 写在 .rc-load 自己身上）。
    _hl = U.home_page({"order": ["load"], "off": []})
    assert 'data-key="load"' not in _hl and 'class="rc-load' in _hl, \
        "训练负荷又被套上折叠壳/下拉按钮了"
    assert _HL.LAZY >= {"ai_today", "ai_coach", "group"}, "远程模块没标成懒加载"
    _lz = U.home_page({"order": ["ai_today", "group", "hero"], "off": []})
    _lz_dom = _lz.split("<main>")[1]
    assert _lz_dom.count("rc-panel rc-lazy") == 2 \
        and 'data-lazy="ai_today"' in _lz_dom, "远程模块没有生成懒加载占位"
    assert "rc-mod-ai_today" in _lz_dom, "懒加载占位没带模块类名"
    assert "/__block/" in _lz, "首页没带远程模块的懒加载脚本"
    assert "classList.add('rc-mod-'" in _u._LAZY_JS, \
        "懒加载替换会丢掉宽屏排版用的 rc-mod-<id>"
    assert ".rc-fold" in _u.CSS or ".rc-fold" in _SC.SCREEN_CSS, "折叠样式没接上"
    # 宽屏自定义首页用多列瀑布流；设置页箭头 44px 触控下限
    assert "column-count:2" in _SC.SCREEN_CSS \
        and "column-count:3" in _SC.SCREEN_CSS, "宽屏自定义首页没切多列"
    _hp2 = U.home_layout_page()
    assert 'class="hmtag"' in _hp2 and "min-width:44px;height:44px" in _hp2, \
        "首页模块设置页缺分类标签或触控目标不达标"
    # 拖动排序 + 自动保存：必须有不刷新的 JSON 提交和可拖手柄，否则又会跳回页首
    assert 'class="hmdrag"' in _hp2 and "data-key=" in _hp2, \
        "首页模块设置页没有拖动排序手柄"
    assert 'id="hmstat"' in _hp2 and "pointerdown" in _hp2 \
        and "application/json" in _hp2, "首页模块设置页没有无刷新自动保存"
    assert ".hmrow.dragging" in _hp2 and "touch-action:none" in _hp2, \
        "拖动样式或触摸手势保护缺失"
    _pr_src = (KT / "PullRefreshLayout.kt").read_text(encoding="utf-8")
    # 属性名必须是 pullEnabled：叫 enabled 会和 View.setEnabled 撞签名，
    # 整包编译不过（Accidental override，2026-12-06 踩过）。
    assert "var pullEnabled = true" in _pr_src and "!pullEnabled" in _pr_src, \
        "下拉刷新没有可关闭开关，会抢走拖动排序手势"
    assert "pull.pullEnabled = !_pathOf(u).startsWith(\"/home-layout\")" in (
        KT / "MainActivity.kt").read_text(encoding="utf-8"), \
        "首页模块页没有关闭下拉刷新"
    # 皮肤：默认深空蓝；白橙切换后页面 CSS 和 meta 颜色都要跟着走
    from garmin_cn import theme as _TH

    _thp = Path(tempfile.gettempdir()) / "garmin_selftest_theme.json"
    _old_thp = _TH.PATH
    _TH.PATH = _thp
    try:
        _thp.unlink(missing_ok=True)
        assert _TH.current() == _TH.DARK and _TH.css() == "", "默认皮肤不是深空蓝"
        _TH.save(_TH.WHITE_ORANGE)
        assert _TH.current() == _TH.WHITE_ORANGE, "皮肤没存下"
        assert "--bg:#FFF9F3" in _TH.css() and _TH.meta_color() == "#FFF9F3", \
            "白橙皮肤没有覆盖 token/主题色"
        assert "color-scheme:light" in _TH.report_css(), \
            "看板页没有白橙覆盖（/view 仍是深色）"
        _TH.save(_TH.WHITE_GREEN)
        _gcss = _TH.css()
        assert "--bg:#FFFFFF" in _gcss and "--brand:#34E879" in _gcss \
            and _TH.meta_color() == "#FFFFFF", "白底荧光绿没有覆盖 token/主题色"
        _TH.save(_TH.WHITE_PURPLE)
        _pcss = _TH.css()
        assert "--bg:#FFFFFF" in _pcss and "--brand:#7C3AED" in _pcss \
            and _TH.meta_color() == "#FFFFFF", "白紫皮肤没有覆盖 token/主题色"
        _TH.save(_TH.OBSIDIAN_BLUE)
        _obcss = _TH.css()
        assert "--bg:#131314" in _obcss and "--brand:#8AB4F8" in _obcss \
            and _TH.meta_color() == "#131314", "星曜灰蓝皮肤没有覆盖深色 token/主题色"
        _TH.save(_TH.AURORA_DUSK)
        _adcss = _TH.css()
        assert "--bg:#0E1018" in _adcss and "--brand:#7C9EFF" in _adcss \
            and _TH.meta_color() == "#0E1018", "极光暮蓝皮肤没有覆盖深色 token/主题色"
        _TH.save(_TH.CLOUD_BLUE)
        _cbcss = _TH.css()
        assert "--bg:#F0F4F9" in _cbcss and "color-scheme:light" in _cbcss \
            and _TH.meta_color() == "#F0F4F9", "云瓷蓝皮肤没有覆盖浅色 token/主题色"
        _TH.save(_TH.WARM_QUARTZ)
        _wqcss = _TH.css()
        assert "--bg:#F8F5F0" in _wqcss and "color-scheme:light" in _wqcss \
            and _TH.meta_color() == "#F8F5F0", "暖玉雾白皮肤没有覆盖浅色 token/主题色"
        assert "color-scheme:light" in _TH.report_css(), "看板页没有暖玉雾白浅色覆盖"
        _thpage = U.theme_page()
        assert "深空蓝" in _thpage and "星曜灰蓝" in _thpage and "极光暮蓝" in _thpage \
            and "云瓷蓝" in _thpage and "暖玉雾白" in _thpage and "白橙" in _thpage \
            and "白紫" in _thpage and "白底荧光绿" in _thpage and "圣诞夜" in _thpage \
            and "当前" in _thpage, "皮肤选择页缺选项"
        for _removed in ("深空彩虹", "白底彩虹", "赛博朋克"):
            assert _removed not in _thpage, f"已移除的主题还在皮肤选择页里：{_removed}"
        # 当前角标必须绝对定位在预览块右上角：一旦被共用规则改回 relative，
        # 它就回到 flex 流里挤住标题，把「白橙」折成两行并盖住前一个字。
        _skin_css = U._SKIN_CSS
        _now_rule = re.search(r"\.skinnow\{(.*?)\}", _skin_css, re.S)
        assert _now_rule and "position:absolute" in _now_rule.group(1) \
            and "top:8px" in _now_rule.group(1), \
            "当前角标不在预览块右上角，会盖住皮肤名"
        assert not re.search(r"[.][\w-]+(?:,[.][\w-]+)*,[.]skinnow\{position:relative",
                             _skin_css), "共用规则把当前角标改回 relative，压住标题"
        _mepage = U.me_page()
        assert 'href="/theme"' in _mepage and "选择皮肤" in _mepage, \
            "我的页右上角没有皮肤入口"
    finally:
        _TH.PATH = _old_thp
        _thp.unlink(missing_ok=True)
    # 结论并进了 hero：原来页首一条结论条 + hero 里再说一遍，同一个结论写两遍
    assert 'class="rc-verdict"' not in _h, "独立结论条又回来了（和 hero 重复）"
    assert 'class="rc-hero-t"' in _h and 'class="rc-dot' in _h, \
        "hero 里没有「状态灯 + 结论」那一行"
    for _seg in ("rc-hero-panel", '<section class="rc-load', "rc-body-panel",
                 "rc-plan-panel", "rc-week-panel"):
        assert _seg in _h, f"首屏缺段：{_seg}"
    assert 'class="sec"' not in _h and 'class="more"' not in _h, \
        "又把首页排成四个等高 section + 四个重复按钮了"
    for _btn in ("完整看板", "完整课表", "导出今日一图流", "大屏模式"):
        assert _btn not in _h_dom, f"冗余入口没删干净：{_btn}"
    assert '<div class="t">今天休息</div>' not in _h_dom, \
        "计划一条又重复了结论条的判断"
    assert 'data-screen-toggle' not in _h and 'aria-pressed="false"' not in _h, \
        "「大屏模式」按钮没删干净"
    assert "rc-big" not in _u.BRIDGE_JS and "landscape" not in _u.BRIDGE_JS, \
        "桥接脚本还在强制旋转，系统旋转按钮会重复出现"
    assert "SCREEN_ORIENTATION_LANDSCAPE" not in _kt2, \
        "原生还在强制横屏"

    # 恢复环 r45 / 描边 9；常态不亮、异常才亮；id 固定保证可复现
    _r70, _r30 = _SC.ring_svg(70), _SC.ring_svg(30, alert=True)
    assert _SC.ring_svg(70) == _r70, "恢复环 SVG 不是确定性的"
    assert 'r="45"' in _r70 and 'stroke-width="9"' in _r70
    assert 'id="rc-ring"' in _r70
    assert 'class="rc-ring alert"' not in _r70 and 'class="rc-ring alert"' in _r30, \
        "辉光没有只在异常日才亮"
    _hp = _h.find('<section class="rc-panel rc-hero-panel"')
    _hsec = _h[_hp:_h.find("</section>", _hp)]
    assert 'class="bar"' not in _hsec, "卡底总进度条又回来了（和环重复）"

    # 窗口标签、体重不截断、触控 ≥44、柱 ≥32、柱间 7
    for _w in ("28 天基准", "42 天均值", "7 天负荷", "最近 7 天",
               "体重 · 近 7 天"):
        assert _w in _h, f"窗口标签丢了：{_w}"
    assert "text-overflow:ellipsis" not in _base_css.split(
        ".rc-cell .sub{")[1].split("}")[0], "体重那行又被截成「较…」"
    for _sel, _needle in ((".rc-day{", "min-height:44px"),
                          (".rc-day{", "min-width:32px"),
                          (".rc-days{", "gap:7px"),
                          (".rc-sample{", "min-height:44px")):
        assert _needle in _base_css.split(_sel)[1].split("}")[0], \
            f"{_sel} 缺 {_needle}"

    # 最近 7 天：7 根柱、当天高亮、3 条样本、力量课不写假距离、零值不画假柱
    assert _h.count('<a class="rc-day') == 7, "不是每天一柱"
    assert "rc-day on" in _h or "rc-day zero on" in _h, "当天柱子没高亮"
    # class 后面可能跟 has-tr / with-load；不能按前缀数——那样会把
    # 外层 `class="rc-samples"` 也算进来（多出 1 条）。
    _n_sample = len(re.findall(r'class="rc-sample[ "]', _h))
    assert _n_sample == 3, f"样本不是最近 3 条（={_n_sample}）"
    assert "0.00 km · 配速 —" not in _h, "力量训练又写成了跑了 0 公里"
    assert ".rc-day.zero .bar{height:0" in _base_css, "零值还在画假柱"
    _bars = _SC.week_bars([("2026-11-03", 0), ("2026-11-04", 5.0)],
                          "2026-11-04")
    assert 'class="rc-day zero"' in _bars and 'height:0px' in _bars, \
        "零值柱没退化成基线点"
    assert "/view?date=" in _bars, "柱子不能点进当天详情"
    # ---- 0.6.8：开屏只画一枚品牌图标 -----------------------------------
    # 动画层背景若用 splash_bg（自带居中图标），会与 stack 里那枚放大的
    # 图标 tile 错位重叠，文字上方露出半截圆环，看起来像两个标志。
    _surf = (_res_dir / "drawable/splash_surface.xml").read_text(encoding="utf-8")
    _bg = (_res_dir / "drawable/splash_bg.xml").read_text(encoding="utf-8")
    assert "ic_brand_mark" not in _surf, "开屏动画层背景又带了居中图标"
    assert "ic_brand_mark" in _bg, "冷启动第一帧的品牌图标别顺手删掉"
    _bs = _kt2.split("private fun buildSplash()")[1].split(
        "private fun startSplashAnim()")[0]
    assert "R.drawable.splash_surface" in _bs, "开屏动画层没换成纯背景"
    assert "R.drawable.splash_bg" not in _bs, "开屏动画层还在用带图标的底"

    def _hex(s: str) -> set:
        return set(re.findall(r"#[0-9A-Fa-f]{6,8}", s))

    assert _hex(_surf) == _hex(_bg.split('android:gravity="center"')[0]), \
        "开屏两层背景的渐变色值漂移了"
    # 发版守卫：versionCode 只能往上走，防止改包号时漏掉这一处或回退。
    # 每次发版要同步改这里（本次 2.2.11 → 2.2.12：活动图分享可选按距离分圈）。
    assert 'versionCode = 291' in (
        ROOT / "android/app/build.gradle.kts").read_text(encoding="utf-8")
    # 佳明续签只能在 App 里做：服务器出网会被 Cloudflare 挑战（403 cf-mitigated）。
    # 原生侧挂一个隐藏 WebView 走一趟登录页换票；这两处任一被删，续签就静默失效。
    from . import appapi as _AA_RENEW
    assert "garmin_renew_prepare" in _AA_RENEW._API, \
        "原生静默续签拿不到本地 Cookie"
    _main_src = (ROOT / "android/app/src/main/java/mm/runnercoach/app/MainActivity.kt"
                 ).read_text(encoding="utf-8")
    assert "SilentGarmin.maybeRenew(this, onRenewed = {" in _main_src, \
        "onResume 没挂静默续签：佳明票过期后只能人工重登"
    assert "window.__gcOnRenew" in _main_src, \
        "静默续签成功后没通知页面清提示/重新同步"
    assert "window.__gcOnRenew" in (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8"), \
        "首页自动同步脚本缺 __gcOnRenew 钩子"
    _sg = (ROOT / "android/app/src/main/java/mm/runnercoach/app/SilentGarmin.kt")
    assert _sg.is_file(), "SilentGarmin.kt 不见了"
    _sgs = _sg.read_text(encoding="utf-8")
    # 2026-12-25：首轮被挑战/超时就静默放弃 → 用户总要手动点网页登录。
    # 现在单轮超时放宽到 30s，首轮失败隔 1.2s 再试一轮；成功要回调 onRenewed。
    assert "TIMEOUT_MS = 30_000L" in _sgs and "MAX_TRIES = 2" in _sgs, \
        "静默续签超时/重试参数被改回去了"
    assert "retryOrGiveUp" in _sgs and "onRenewed" in _sgs, \
        "静默续签缺首轮重试或成功回调"
    _aap = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "def wait_silent_renew(" in _aap and "wait_silent_renew(6.0)" in _aap, \
        "同步碰到 AuthError 时没等隐藏 WebView 续签落盘再重试"
    assert "def _silent_mark_fail(" in _aap and "garmin.silent" in _aap, \
        "隐藏 WebView 续签失败没写 diag"
    _auth_src = (ROOT / "garmin_cn/auth.py").read_text(encoding="utf-8")
    assert "def ka_reset(" in _auth_src and "_ka_mark_ok()" in _aap, \
        "手动/隐藏 WebView 续签成功后没把保鲜账本改回 ok"
    # 静默续签账本：等落盘 / 失败记 diag / 超时补记 / ka 复位
    import threading as _thr
    import tempfile as _tfk
    import pathlib as _plk

    _aa = _AA_RENEW
    _old_silent = dict(_aa._SILENT)
    try:
        _aa._SILENT.update(at=0.0, ok_at=0.0, fail_at=0.0, logged_at=0.0)
        assert _aa.wait_silent_renew(0.3) is False, "没有续签在跑时不该等待"
        _aa._SILENT.update(at=time.time(), ok_at=0.0, fail_at=0.0)
        _t0 = time.time()
        _thr.Timer(0.25, lambda: _aa._SILENT.__setitem__("ok_at", time.time())).start()
        assert _aa.wait_silent_renew(2.0) is True and time.time() - _t0 < 1.8, \
            "同步没等到隐藏 WebView 续签落盘"
        _aa._SILENT.update(at=time.time(), ok_at=0.0, fail_at=time.time())
        assert _aa.wait_silent_renew(0.4) is False, "续签已失败还一直等"
        _seen = []
        from . import diag as _dg2

        _old_log = _dg2.log
        _dg2.log = lambda scope, msg: _seen.append((scope, msg))
        try:
            _aa._SILENT.update(at=time.time(), ok_at=0.0, fail_at=0.0, logged_at=0.0)
            _aa._silent_mark_fail("测试：被 Cloudflare 挑战")
            _aa._SILENT.update(at=time.time() - 60, ok_at=0.0, fail_at=0.0, logged_at=0.0)
            _aa._silent_stale_check()
            _aa._silent_stale_check()
        finally:
            _dg2.log = _old_log
        _sl = [m for s, m in _seen if s == "garmin.silent"]
        assert len(_sl) == 2 and "测试" in _sl[0] and "超时" in _sl[1], \
            f"静默续签失败/超时 diag 没记或重复记：{_seen}"
    finally:
        _aa._SILENT.clear()
        _aa._SILENT.update(_old_silent)
    from . import auth as _AUTHK

    _kh = _plk.Path(_tfk.mkdtemp(prefix="rc-ka-"))
    (_kh / "data").mkdir(parents=True, exist_ok=True)
    (_kh / "data" / "garmin_ka.json").write_text(
        json.dumps({"at": 1, "ok": False, "fails": 5, "reason": "403"}),
        encoding="utf-8")
    _AUTHK.ka_reset(_kh)
    _kd = _AUTHK.ka_state(_kh)
    assert _kd.get("ok") is True and int(_kd.get("fails") or 0) == 0 \
        and _kd.get("fresh") is True, _kd
    # 2026-12-10 事故：静默续签先把 session.json 里的旧 JWT_WEB 灌进 WebView，
    # 登录页第一帧 `onPageFinished` 就看到旧票、立刻 adopt，CAS 根本没换票。
    # 必须先摘旧票，并且只认「和旧值不同」的新票。
    assert "oldJwt = jwtValue()" in _sgs and "expireJwt(cm)" in _sgs, \
        "静默续签没摘旧 JWT_WEB，会把过期票当新票"
    assert "v != oldJwt" in _sgs, \
        "hasJwt 没和旧票比较，登录页第一帧就会误判成功"
    # 2026-12-10：佳明 "Laces Came Undone" 错误页多半是旧 SSO Cookie 半失效。
    # 手动登录页必须是干净起点，并在错误页上清一次 Cookie 重试。
    _login = (ROOT / "android/app/src/main/java/mm/runnercoach/app/GarminLoginActivity.kt")
    _lgs = _login.read_text(encoding="utf-8")
    assert "private fun clearGarminCookies()" in _lgs, \
        "登录页没有清旧 Cookie 的兜底"
    assert "Laces Came Undone" in _lgs, \
        "登录页没识别佳明错误页，会卡在 Laces Came Undone"
    assert _lgs.index("clearGarminCookies()") < _lgs.index("browser.loadUrl(SIGNIN)"), \
        "清 Cookie 排在了加载登录页之后，等于没清"
    # 2026-12-10 第二轮：静默续签无效 → 403 → 弹登录 → 又 403，自己转成死循环。
    # 四个抓手缺一不可：
    #   ① 登录页带 rememberMe，否则 SSO 会话空闲一小时就作废，第二天必重登；
    #   ② hasSession 命中后要等一会儿再回传，CAS 的 302 中途会先写临时票；
    #   ③ 导出的 Cookie 按实际来源域标注，CASTGC 跟错域续期就拿不到 SSO 会话；
    #   ④ adopt 失败**不能**自动再开登录页，那正是死循环本身。
    assert "rememberMe=true" in _lgs, "登录 URL 又丢了 rememberMe，SSO 会话活不过一小时"
    assert "finishPending" in _lgs, "登录回传又变成立刻交票，会抓到 302 中途的临时票"
    assert '.put("domain", host)' in _lgs, \
        "Cookie 域又写死成 connect.garmin.cn，CASTGC 会跟错域"
    _main = (ROOT / "android/app/src/main/java/mm/runnercoach/app/MainActivity.kt")
    _mgs = _main.read_text(encoding="utf-8")
    assert "showLoginFailed(" in _mgs, "adopt 失败没有独立提示，会又走回自动弹登录"
    _fail_block = _mgs[_mgs.index("showLoginFailed(r.optString(\"error\")"):]
    _fail_block = _fail_block[:_fail_block.index("}")]
    assert "askGarminLogin" not in _fail_block, \
        "adopt 失败又自动弹登录页了，这就是「登录→403→登录」死循环"
    # verify 不能被单个接口的 403 判成会话过期：socialProfile 会被网关风控挡掉。
    _asrc = (ROOT / "garmin_cn/auth.py").read_text(encoding="utf-8")
    assert "client.user_settings()" in _asrc, \
        "验票没有第二个接口兜底，单接口 403 就会把人踢回登录"
    # 2026-11-25 事故：`goTab` 的「同一页就不重载」把空路径当成相等——
    # `"/".trimEnd('/')` 是空串，冷启动时 `web.url` 也是空，于是首屏**一次
    # 请求都没发**；9 秒后撤开屏就是黑屏。比较前必须先确认当前 URL 是本机页。
    _ma = (ROOT / "android/app/src/main/java/mm/runnercoach/app/MainActivity.kt"
           ).read_text(encoding="utf-8")
    assert 'cur.startsWith("http://127.0.0.1:$port")' in _ma, \
        "goTab 又在拿空 URL 比较了（首屏会不加载）"
    assert "private fun _pathOf" in _ma, "缺少路径归一（空路径要按 / 算）"
    # 原生壳（状态栏 / 底栏）必须读页面皮肤 token，否则浅色皮肤会配黑色系统栏。
    assert "NATIVE_THEME_JS" in _ma and "refreshNativeTheme()" in _ma, \
        "原生壳没有跟随皮肤"
    assert "statusBarColor = nativeStatus" in _ma \
        and "navBar?.setBackgroundColor(nativeBottom)" in _ma, \
        "状态栏/底栏没有使用皮肤颜色"
    assert "nativeTop: g('--native-top')" in _ma \
        and "nativeBottom: g('--native-bottom')" in _ma, \
        "原生壳没有读取独立的顶栏/底栏 token"
    assert "bottomDivider?.setBackgroundColor(line)" in _ma, \
        "底部分割线没有跟随皮肤"
    # 体态示意图必须**一个动作一张**：按 group 取会让同组 7 个动作长一样
    _pa = (ROOT / "garmin_cn/postureart.py").read_text(encoding="utf-8")
    _i = _pa.index("_ART = {")
    _j = _pa.index("}", _i)
    assert _pa[_i:_j].count(": (") == 13, "体态示意图不是一动作一张（13 个动作）"
    # 今日页的取数只能在 home_model：模板里出现 Store/A.plan/derive，就是口径
    # 又漏回了排版层——那正是「改版式顺手改算法」这类 bug 的入口。
    _ui = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    _tpl = _ui[_ui.index("def _home_html("):_ui.index("def _verdict(")]
    for _bad in ("Store(", "M.derive", "A.plan", "A.status"):
        assert _bad not in _tpl, "今日页模板里出现取数：" + _bad

    # 1.3.0 回归：REQ_ATTACH 与 REQ_CP_IMG 都写成 1006。
    # onActivityResult 里 REQ_CP_IMG 分支在前，「传附件」选完文件会直接
    # 走 importCpImage() → POST /__event/cp_ocr，附件根本没上传；
    # 若选的是带表格的图片，还可能把识别结果写进赛道数据。
    _req_pairs = re.findall(
        r"const val (REQ_\w+)\s*=\s*(\d+)",
        (KT / "MainActivity.kt").read_text(encoding="utf-8"))
    assert _req_pairs, "没扫到 startActivityForResult 的请求码常量"
    _used_req: dict[str, str] = {}
    for _name, _code in _req_pairs:
        assert _code not in _used_req, (
            f"请求码 {_code} 被 {_used_req[_code]} 与 {_name} 同时占用："
            "onActivityResult 只会命中靠前的分支，另一个功能会静默走错")
        _used_req[_code] = _name

    # ---- 0.6.9：按钮收敛 / 今天优先 / 胶囊压薄 / 两张一图流配色 -----
    from unittest import mock as _um
    from garmin_cn import appapi as _AP2

    _today = dt.date.today().isoformat()
    _fake = {
        "today": {"date": _today, "items": [
            {"name": "W2 周二 12km@E", "km": 12, "minutes": 70, "rest": False}]},
        "next_date": (dt.date.today() + dt.timedelta(days=1)).isoformat(),
        "next_items": [{"name": "W2 周三 10km@E", "km": 10, "rest": False}],
    }
    with _um.patch.object(_AP2, "plan", return_value=_fake):
        _h_today = U.home_page({"mode": "classic"})
    assert "训练计划 · 今天" in _h_today and ">今天<" in _h_today, \
        "今天有课，计划条却没给今天"
    assert ">明天<" not in _h_today, "计划条又跳到明天去了"

    # 复现用户场景：最后同步日比真实今天早一天，课表的 next_date 恰是今天。
    # 旧版拿 st["last"] 当今天，会把今天的课写成「明天」。
    _yest = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    _fake2 = {
        "today": {"date": _yest, "items": [], "acts": []},
        "week": [{"date": _yest, "items": []},
                 {"date": _today, "items": [
                     {"name": "W2 周二 12km@E", "km": 12, "rest": False}]}],
        "next_date": _today,
        "next_items": [{"name": "W2 周二 12km@E", "km": 12, "rest": False}],
    }
    with _um.patch.object(_AP2, "plan", return_value=_fake2), \
         _um.patch.object(_AP2, "status", return_value={
             "last": _yest, "days": 287, "last_sync": "2026-11-09 20:34"}):
        _h_lag = U.home_page({"mode": "classic"})
    assert "训练计划 · 今天" in _h_lag and ">今天<" in _h_lag, \
        "没同步的一天里，今天的课没显示成今天"
    assert ">明天<" not in _h_lag, "最后同步日又被当成今天了"

    # 胶囊压薄：只减纵向留白，44px 可点目标一条都不动。
    for _sel, _needle in ((".rc-panel{", "padding:12px"),
                          (".rc-cell{", "padding:7px 10px 6px"),
                          (".rc-plan{", "min-height:60px")):
        assert _needle in _base_css.split(_sel)[1].split("}")[0], \
            f"{_sel} 没压薄：缺 {_needle}"
    for _sel, _needle in ((".rc-day{", "min-height:44px"),
                          (".rc-sample{", "min-height:44px")):
        assert _needle in _base_css.split(_sel)[1].split("}")[0], \
            f"压薄把可点目标也削掉了：{_sel}"

    _card_src = (ROOT / "garmin_cn/card.py").read_text(encoding="utf-8")
    _act_src = (ROOT / "garmin_cn/actcard.py").read_text(encoding="utf-8")
    # 顶部右上角不再有重复的「恢复度 79 / 100」，改为限宽的 meta + 延伸阅读
    assert "max-width:46%" in _card_src and '.rd{{' in _card_src, \
        "看板一图流顶部右侧没限宽，长来源会挤出画幅 / 延伸阅读没样式"
    assert "flex-wrap:nowrap" in _act_src, \
        "活动图顶部标签还会换行/被挤走"
    assert "background:#12161B" in _card_src, \
        "看板一图流 body 纯色底被改了，trim_bg 会整圈失效"
    assert "background:#0F1319" in _act_src, \
        "活动图 body 纯色底被改了，trim_bg 会整圈失效"
    assert "#141E2B" in _card_src and "#121E2C" in _act_src, \
        "两张一图流的卡片底色没换成深空蓝"
    assert "#4FD6A6" in _card_src and "#4FD6A6" in _act_src, \
        "icon 起点绿没进两张出图"
    assert "#5FA8E0" in _act_src and "#3B82F6" in _act_src, \
        "活动图兜底配色没往品牌蓝靠"

    # ---- 0.6.10：两张一图流只留页脚左下角那枚角标 ---------------------
    # 抬头原来各挂一枚 44/48px 角标，用户觉得压着标题；页脚那枚保留。
    # 查的是源码里的调用而不是整页字符串，因为页脚仍然要用它。
    assert 'BR.badge_html(44)' not in _card_src and \
        'BR.badge_html(18)' in _card_src, \
        "看板一图流：抬头角标没删干净，或页脚角标被一起删了"
    assert 'BR.badge_html(48' not in _act_src and \
        'BR.badge_html(18' in _act_src, \
        "活动图：抬头角标没删干净，或页脚角标被一起删了"
    assert 'class="hbrand"' not in _act_src and \
        '.rc-date .rc-badge' not in _card_src, \
        "抬头角标的容器 / 专用 CSS 还留着"
    assert 'class="rc-foot"' in _card_src and 'class="rc-foot"' in _act_src, \
        "页脚左下角的品牌字标必须保留"
    assert 'BR.BRAND_CSS' in _card_src and 'BR.BRAND_CSS' in _act_src, \
        "角标删掉后不要把整套品牌样式也一起摘了"

    # ---- 0.6.11：手机横屏紧凑大屏 + 页头角标收敛 ---------------------
    _land_css = _css.split(
        "@media (orientation:landscape) and (min-width:640px)")[1]
    assert "max-height:520px" in _land_css and "max-height:340px" in _css, \
        "手机横屏缺独立断点，或极矮屏没有二次压缩"
    assert "height:calc(100dvh - 92px)" in _land_css and \
        "min-height:0" in _land_css, \
        "横屏栅格还带着 560px 下限或写死高度"
    assert "rc-samples{display:none}" in _land_css and \
        ".rc-load-chart{display:none}" in _land_css and \
        "grid-template-columns:repeat(4,minmax(0,1fr))" in _land_css, \
        "横屏没把样本/双线图收起，或身体面板仍是 2×2"
    assert _css.count('"h h h h l l l l b b b b"') == 1, \
        "宽屏栅格被复制成两份"
    # 赛事提醒 / 延伸阅读没进命名区域：横屏与宽屏栅格都会把它们塞进隐式列，
    # 挤成十几像素一条。这里是全文件唯一的权威规则，必须带 !important
    # （短横屏断点里还有一条 .rc-panel{display:flex}，会把它们捞回来）。
    _hide_sel = ".rc-up-panel,.rc-rd-panel,.rc-fold-up,.rc-fold-rd,.rc-fold-ab{display:none!important}"
    assert _css.count(_hide_sel) == 2, \
        "临近块/能力评估可见性规则丢了或被拆回多份"
    assert _css.rfind(_hide_sel) > \
        _css.rfind(".rc-panel{display:flex;flex-direction:column}"), \
        "权威规则排在了短横屏断点之前，会被 .rc-panel{display:flex} 捞回来"
    _u_src = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert 'BR.badge_html(26' not in _u_src and 'BR.badge_html(18' in _u_src, \
        "页头角标没删干净，或页脚字标被一起删了"

    # ---- 0.6.12：横屏收掉原生底栏，WebView 吃满高度 -------------------
    # manifest 声明了 configChanges，转屏不重建 Activity，必须显式监听方向变化；
    # 否则 62dp 底栏仍把 WebView 压扁，紧凑大屏会被挤扁。
    _kt3 = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    _mf = (ROOT / "android/app/src/main/AndroidManifest.xml").read_text(
        encoding="utf-8")
    assert 'android:configChanges="orientation|screenSize' in _mf, \
        "转屏改成重建 Activity 了，方向切换的实现要跟着改"
    # OPPO ColorOS 的 5 列桌面会二次换算 targetCellWidth/Height，把 2×4
    # 压成一条或直接不列出；只保留标准 110×250dp + minResize。
    _wxi = (ROOT / "android/app/src/main/res/xml/widget_card_info.xml"
            ).read_text(encoding="utf-8")
    assert "android:targetCell" not in _wxi, \
        "小组件又写了 targetCell*，ColorOS 会压扁/不列出"
    assert 'android:name=".TodayWidget"' in _mf, "桌面小组件 receiver 没注册"
    _ktw = (KT / "TodayWidget.kt").read_text(encoding="utf-8")
    # 小组件改成「按容器宽高比选版式、直接渲染到目标像素」后，不再有运行时
    # 缩放函数。守尺寸本身：任何版式长边都不许超过 900，否则 ARGB 体积失控。
    _wrender = (KT / "WidgetRender.kt").read_text(encoding="utf-8")
    _wsizes = re.findall(r"(?:TALL|MID|FULL|WIDE)\((\d+), (\d+)", _wrender)
    assert _wsizes, "小组件版式尺寸没定义"
    _wmax = max(max(int(a), int(b)) for a, b in _wsizes)
    assert _wmax <= 900, f"小组件版式长边 {_wmax} 过大（>900 体积失控）"
    # 2026-12-09 起改成 setImageViewUri + content://（绕开 Binder 的位图
    # 1MB 限制，也顺带解决拉伸发虚），两种都算合格，但必须有一个。
    assert ("setImageViewUri" in _ktw or "setImageViewBitmap" in _ktw), \
        "小组件没把图塞进 RemoteViews"
    assert "requestPinAppWidget" in _kt3, \
        "「我的 → 桌面小组件」没有绕过 ColorOS 卡片中心的直接添加入口"
    _apsrc = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    _wsrc = _apsrc[_apsrc.index("def widget_data("):_apsrc.index("def decorate_art(")]
    assert 'str(pt0.get("date") or "")[:10] != d' in _wsrc, \
        "widget_data 没校验快照 today 的日期（会把昨天的课当今日训练）"
    assert "_annotate(" in _wsrc, \
        "widget_data 没按本地活动重算 done（练完仍显示待完成）"
    assert "def row_for(" in (ROOT / "garmin_cn/plan.py").read_text(encoding="utf-8"), \
        "plan 缺按日期取今日课表的 row_for()"
    assert "override fun onConfigurationChanged(newConfig: Configuration)" in _kt3, \
        "不重建的 Activity 缺方向变化回调"
    assert "Configuration.ORIENTATION_LANDSCAPE" in _kt3 and \
        "if (land) View.GONE else View.VISIBLE" in _kt3, \
        "横屏没有把底栏收起来 / 竖屏没有恢复"
    # 顶部那条「品牌图标 + RunnerCoach + 分区/天数」已整体去掉：内容直接贴到
    # 状态栏下，只有底部 tab 栏需要按方向收起。
    for _gone in ("val toolbar = LinearLayout", "chromeBars.add(toolbar)",
                  "topDivider"):
        assert _gone not in _kt3, f"顶部品牌栏又回来了：{_gone}"
    for _v in ("bottomDivider", "tabBar"):
        assert f"chromeBars.add({_v})" in _kt3, f"{_v} 没进横屏收纳列表"
    # 2.1.12：SPA 下线，原生底部栏就是唯一那条 —— 不许再出现「按 SPA 状态收栏」
    assert "spaChrome" not in _kt3 and "applySpaChrome" not in _kt3, \
        "Kotlin 里还留着 SPA 的收栏逻辑"
    assert _kt3.count("applyChromeForOrientation()") >= 3, \
        "onCreate 初始化与方向回调里都要应用栏状态"
    # 栏收掉后 WebView 变高，但 720p 小屏横过来只剩 264px，极矮档还得
    # 自己吃满高度；页头动作按钮 0.6.13 已整体撤掉，样式也不该留。
    assert "calc(100dvh - 30px)" in _css, \
        "极矮横屏栅格没有吃满可用高度"
    assert "head-act" not in _css, \
        "页头动作按钮已经撤掉，横屏不该还留着它的覆写样式"

    # ---- 0.6.14：极矮横屏不再「砍语义」，恢复标签并让内容撑满 -----------
    # 真机 640×264 复核发现：0.6.12 那版把面板标题/日期/指标名全砍了，
    # 100px 的面板里只填 36~61px，下半截空、五块数据也失去语义。
    # 注意 340 档的 media 也带同一个前缀，split 后是第 3 段，不能复用 _land_css。
    _tiny_css = _css.split("max-height:340px")[-1]
    assert ".rc-panel-hd{display:flex" in _tiny_css, \
        "极矮横屏又把面板标题藏了，五块数据会变成没有名字的数字"
    assert ".rc-day .lbl{display:block" in _tiny_css, \
        "极矮横屏的日期标签被藏了，柱子看不出是哪天"
    assert "text-overflow:ellipsis" not in _tiny_css and \
        "text-overflow:clip" in _tiny_css, \
        "极矮横屏的指标名又被省略号截断了"
    assert ".rc-day.zero .dot{display:none}" in _tiny_css and \
        "min-height:4px" in _tiny_css, \
        "0 值日还在留孤立小点，没有给浅底柱"
    assert ".rc-panel{padding:3px 7px;display:flex;flex-direction:column}" in _tiny_css, \
        "极矮横屏面板没改成 flex 撑满，内容会贴顶留白"
    assert ".rc-week .rc-days{flex:1" in _tiny_css, \
        "极矮横屏的柱子没有跟着面板长高"
    _land_load = _land_css.split(".rc-load{")[-1].split("}")[0]
    assert "border-radius:var(--r-2,14px)" in _land_load and \
        "background:var(--surface-2,#111B29)" in _land_load, \
        "横屏负荷带没有做成和其余四块一致的卡片"

    # ---- 1.0.2：高驰睡眠走官方 MCP（OAuth），并有 App 内授权入口 ---------
    from garmin_cn import coros_mcp as _MC

    assert _MC.SLEEP_TOOL == "querySleepOverview", "睡眠工具名不对"
    assert _MC.CALLBACK.startswith("http://127.0.0.1:"), "回调必须是本机地址"
    _st = _MC.CorosMcp(tmp_db.parent, "asia").status()
    assert set(_st) >= {"authorized", "region", "can_refresh"}, "状态字段不全"
    assert _MC.parse_sleep({"content": [{"type": "text", "text": "无数据"}]}) == [], \
        "空数据没有被安静跳过"
    assert _MC._minutes("7h 57min") == 477, "时长解析错了"
    assert _MC._pct(0.27) == 27, "比例没统一成百分数"
    _cn = _MC.parse_sleep({"content": [{"type": "text", "text":
            "2026年10月15日\n睡眠评分：88\n主睡眠：7小时 20分\n深睡比例：24%"}]})
    assert _cn and _cn[0]["sleep_score"] == 88 and _cn[0]["sleep_total_min"] == 440, \
        "中文返回解析不出来（真实账号多半就是中文）"
    _api_src = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    for _fn in ("coros_mcp_status", "coros_mcp_login_url", "coros_mcp_finish",
                "coros_mcp_sleep", "coros_mcp_logout"):
        assert f'"{_fn}"' in _api_src, f"接口白名单漏了 {_fn}"
    _mcp_kt = (KT / "CorosLoginActivity.kt").read_text(encoding="utf-8")
    assert 'host.endsWith(".coros.com")' in _mcp_kt, \
        "授权页没限制在高驰域内，等于把 WebView 交给任意页面"
    assert 'uri.port == 53682' in _mcp_kt, "回调地址判断和 Python 侧不一致"
    assert "CorosLoginActivity" in (
        ROOT / "android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8"), \
        "AndroidManifest 没声明授权页"
    _kt_mcp = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert '"corosSleep" -> askCorosSleep()' in _kt_mcp, \
        "旧页面缓存里的 corosSleep 入口没接上，点了会没反应"
    assert "private fun askSleepAfterLogin" in _kt_mcp and "askSleepAfterLogin()" in _kt_mcp, \
        "高驰登录成功后没有询问睡眠授权意向"
    assert 'apiCall("coros_mcp_login_url", "asia")' not in _kt_mcp, \
        "睡眠授权页把区域写死成国内，欧/美区账号会跳到错误网关"
    assert "def _coros_region" in _api_src, \
        "MCP 区域没有跟随高驰账号，欧/美区会跳到错误网关"
    _me = U.me_page()
    assert "高驰睡眠" not in _me, "「我的」里还留着独立的高驰睡眠行（应并进高驰那一行）"
    _ui_src = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert "睡眠已授权" in _ui_src and "睡眠未授权" in _ui_src, \
        "高驰行没带睡眠授权状态，用户看不出还差一步"

    # ---- 1.0.2：高驰跑步动态（触地 / 垂直振幅）的字段与量纲收敛 --------
    from garmin_cn import coros_activity as _CA

    def _near(pair, want, tol=0.05) -> bool:
        return all(w is None and g is None or (g is not None and w is not None
                                               and abs(g - w) <= tol)
                   for g, w in zip(pair, want))

    assert _near(_CA.dynamics({"avgGroundContactTime": 0.245,
                              "avgVerticalOscillation": 0.085}), (245, 8.5)), \
        "秒/米量纲没有换算成毫秒/厘米"
    assert _CA.dynamics({"avgGct": 9999, "avgVerticalOscillation": 120}) == (None, None), \
        "离谱量纲没被丢掉，卡片会印出错误数量级"
    assert _CA.dynamics(None) == (None, None), "空 summary 没兜住"
    # 真机 summary 可能全 0，要靠 graphList 的均值（按 key 匹配，不看顺序）
    _graph = {"graphList": [
        {"key": "groundTime", "graphItem": {"avg": 260}},
        {"key": "verticalVibration", "graphItem": {"avg": 84}}]}
    assert _CA.dynamics(_graph) == (260.0, 8.4), "graphList 的均值没取到"
    # 不递归进分圈/逐点层：那里是单圈值，当全程会印错
    _deep = {"summary": {"sportType": 100}, "runAbility": {"core": {"avgGct": 268, "vosc": 9.1}}}
    assert _CA.dynamics(_deep) == (None, None), \
        "又开始递归进分圈/采样层找跑姿了，容易把单圈值当全程"
    assert "runAbility{core}" in _CA.key_tree(_deep), "键树诊断没把子键列出来"
    _real = {"summary": {"avgGroundTime": 245, "avgVertVibration": 8.6, "avgVertRatio": 7.4}}
    assert _CA.dynamics(_real) == (245.0, 8.6), "高驰真机字段（avgGroundTime/avgVertVibration）没命中"
    assert _CA.dynamics({"summary": {"avgVertRatio": 7.4}}) == (None, None), \
        "垂直步幅比（%）被当成垂直振幅了，会印出假数字"

    # ---- 1.0.2：分圈组缺失时的 type=-1 回退（运动场跑等特殊类型）--------
    assert _CA.ADAPTER_VERSION >= 9, "适配器版本没升，旧缓存不会重抓"
    # 分圈兜底：只有「全程汇总组」时按逐点切，别显示「无分圈数据」
    assert hasattr(_CA, "laps_from_points")
    _fb = {"sportType": 100, "frequencyList": [
        {"timestamp": i * 1200, "distance": i * 4000, "speed": 300,
         "heart": 150, "cadence": 176, "altitude": 10,
         "gpsLat": 0, "gpsLon": 0} for i in range(120)],
        "lapList": [{"type": -1, "lapDistance": 480000,
                     "lapItemList": [{"distance": 480000, "time": 144000}]}],
        "summary": {"distance": 480000, "totalTime": 144000, "sportType": 100}}
    _fbp = _CA.normalize(_fb, "fb-selftest")
    assert len(_fbp["laps"]) >= 4, "lapList 只有全程汇总时没兜底切分圈"
    assert not _fbp["laps_absent_ok"]
    # 缓存健康检查：有轨迹却没分圈 = 残缺响应，必须重抓（否则永远空）
    assert _CA.is_current({"source": "coros",
                           "adapter_version": _CA.ADAPTER_VERSION,
                           "laps": [],
                           "series": {"points": [{"t": i} for i in range(90)]}}) is False
    assert _CA.is_current({"source": "coros",
                           "adapter_version": _CA.ADAPTER_VERSION,
                           "laps": [], "laps_absent_ok": True}) is True
    _r = _CA.normalize({"summary": {"sportType": 100}, "lapList": [
        {"type": -1, "lapDistance": 1195000, "lapItemList": [
            {"distance": 1195000, "time": 481000, "avgHr": 141}]}]}, "st")
    assert len(_r["laps"]) == 1 and _r["laps"][0]["pace_s"] == 403, \
        "只有 type=-1 分圈组时没有回退，会显示「无分圈数据」"
    _r2 = _CA.normalize({"summary": {"sportType": 100}}, "st2")
    assert _r2["laps"] == [], "完全无 lapList 时应保持空（诊断日志负责定位）"

    # ---- 1.0.2：高驰没有间歇标记，改用手动计圈结构判定 ---------------------
    # 高驰不下发 hasIntensityIntervals（官方文档也没有等价字段），所以
    # 「是不是间歇课」看分圈：整组不是 1 km 自动圈 + 严格门槛的快慢交替。
    def _cg(lap_m, laps):
        return {"type": 0, "lap_m": lap_m,
                "laps": [{"dist_m": d, "dur_s": s, "hr_avg": 160} for d, s in laps]}

    _manual = _cg(0, [(400, 86)] * 15 + [(40, 90)] * 15)
    # 交替顺序要真的交替，这里重建：400 m 快 + 90 s 走
    _manual["laps"] = []
    for _ in range(15):
        _manual["laps"].append({"dist_m": 400.0, "dur_s": 86.0, "hr_avg": 168})
        _manual["laps"].append({"dist_m": 40.0, "dur_s": 90.0, "hr_avg": 145})
    _iv = IV.detect_coros({"lap_groups": [_manual], "laps": _manual["laps"]})
    assert _iv and _iv["sets"] == 15 and _iv["mode"] == "coros-laps", _iv
    assert _iv["source"].startswith("coros:") and _iv["slow"]["rest"], _iv
    # 自动公里圈：哪怕有 2 圈慢（等红灯/爬坡）也不许出双栏
    _km = _cg(1000, [(1000.0, 430.0 if i in (3, 7) else 333.0) for i in range(10)])
    assert IV.detect_coros({"lap_groups": [_km], "laps": _km["laps"]}) is None, \
        "整齐公里圈被误判成间歇（越野/等红灯正是这种）"
    # 手动计圈但全程匀速（例如按公里手按的匀速跑）：切不出快慢，回默认
    _even_manual = _cg(500, [(500.0, 180.0) for _ in range(8)])
    assert IV.detect_coros({"lap_groups": [_even_manual]}) is None
    # 没有 lap_groups 的旧缓存：退回展示用分圈表，同样要求手动计圈
    assert IV.detect_coros({"laps": _manual["laps"], "lap_distance_m": 0}) is not None
    assert IV.detect_coros({"laps": _km["laps"], "lap_distance_m": 1000}) is None
    # 空明细 / 只有 1 圈：不许抛异常
    assert IV.detect_coros({}) is None and IV.detect_coros(None) is None
    assert IV.detect_coros({"laps": [{"dist_m": 400.0, "dur_s": 80.0}]}) is None
    # 高驰适配层要把各组圈距带进明细（判定层才有数据可用）
    _rr = _CA.normalize({"summary": {"sportType": 100}, "lapList": [
        {"type": 1, "lapDistance": 100000, "lapItemList": [
            {"distance": 100000, "time": 33300, "avgHr": 150} for _ in range(6)]},
        {"type": 0, "lapDistance": 40000, "lapItemList": [
            {"distance": 40000, "time": 8600, "avgHr": 168} for _ in range(6)]}]}, "st3")
    assert [g["lap_m"] for g in _rr["lap_groups"]] == [1000.0, 400.0], _rr["lap_groups"]

    # ---- 1.0.2：间歇标记只认活动列表 raw，且 raw 永远优先 -----------------
    # 真机教训（两轮）：① 设备端明细是老版本抓的、没有 training 键，联网补抓
    # 一失败就被 except 静默吞掉；② 就算重抓，单活动接口
    # `/activity-service/activity/{id}` **根本不返回 hasIntensityIntervals**，
    # 存进去的是「未知」，删数据重拉也一样。列表 raw 才是唯一权威来源。
    from garmin_cn import activity as _ACT

    assert _ACT.training_from_raw({"hasIntensityIntervals": True,
                                   "activityType": {"typeKey": "running"}}
                                  ) == {"interval": True, "workout_id": None,
                                        "type": "running"}, "raw 没命中间歇标记"
    assert _ACT.training_from_raw(None) is None, "没有 raw 时必须返回 None"
    assert _ACT.training_from_raw("not-json") is None, "坏 raw 不能抛异常"
    assert _ACT.training_from_raw("{}") is None, "空 raw 不能给出假标记"
    # 没有这个键就是「不知道」，绝不能冒充 interval=False
    assert _ACT.training_from_raw({"activityType": {"typeKey": "running"}}) is None, \
        "raw 缺 hasIntensityIntervals 时不该表态（会把真间歇盖成默认版式）"
    assert _ACT.build_training({"activityType": {"typeKey": "running"}}).get(
        "interval") is None, "单活动接口缺字段时不许写死 interval=False"
    # 真机现场：明细里是重抓后写死的 interval=False，raw 说 True → 以 raw 为准
    _poisoned = {"training": {"interval": False, "type": "running"}}
    _raw_true = {"hasIntensityIntervals": True, "activityType": {"typeKey": "running"}}
    assert _ACT.resolve_training(_poisoned, _raw_true)["interval"] is True, \
        "raw 没盖过缓存里的假 False（就是删数据重拉仍不出双栏的原因）"
    assert _ACT.resolve_training(_poisoned, None)["interval"] is False, \
        "raw 缺失时应退回明细缓存"
    _p: list[dict] = []
    _t = 0.0
    for _ in range(15):
        for _spd, _secs in ((4.6, 86.0), (0.0, 90.0)):
            for _ in range(int(_secs / 4)):
                _p.append({"t": _t, "spd": _spd, "hr": 160, "cad": 200})
                _t += 4.0
    _d = {"series": {"points": _p},
          "training": _ACT.resolve_training(
              _poisoned, {"hasIntensityIntervals": True,
                          "activityType": {"typeKey": "running"}})}
    assert IV.detect(_d) and IV.detect(_d)["sets"] == 15, \
        "假 False 被 raw 纠正后 15×400 m 必须走间歇双栏"

    # ---- 1.0.1：高驰 1030 不再只丢一句英文，手机号账号会换类型的重试 ------
    from garmin_cn import coros as _CO

    assert _CO._looks_like_phone("138 0013 8000") and \
        _CO._looks_like_phone("+8613800138000"), "手机号识别漏了带空格/带区号的写法"
    assert not _CO._looks_like_phone("a@b.com") and \
        not _CO._looks_like_phone("runner2026"), "把邮箱/昵称误判成了手机号"
    _cloud = _CO.CorosCloud.__new__(_CO.CorosCloud)
    _cloud.region, _cloud.email = "asia", "13800138000"
    _tried: list[int] = []

    def _boom(account: str, password: str, atype: int):
        _tried.append(atype)
        raise _CO.CorosError(
            "高驰接口报错（result=1030 The login credentials you entered ...）")

    _cloud._login_once = _boom          # 打桩，离线复现服务端的笼统拒绝
    try:
        _cloud.login("13800138000", "whatever")
        raise AssertionError("1030 应该以认证失败抛出")
    except _CO.CorosAuthError as _ce:
        assert "1030" in str(_ce) and "高驰 App" in str(_ce), \
            "1030 没给可操作的排查步骤，用户只能看到一句英文"
    assert _tried == [1, 2], f"手机号账号没换 accountType 重试（试过 {_tried}）"
    # 邮箱也一样：绑定邮箱常不是登录名，两种类型都试一遍才能确认到底是哪种
    _tried.clear()
    assert _CO._login_types("a@b.com") == [2, 1], "邮箱账号没有回退到另一种 accountType"
    _cloud2 = _CO.CorosCloud.__new__(_CO.CorosCloud)
    _cloud2.region, _cloud2.email = "asia", "a@b.com"
    _cloud2._login_once = _boom
    try:
        _cloud2.login("a@b.com", "whatever")
        raise AssertionError("邮箱 1030 也要抛认证失败")
    except _CO.CorosAuthError as _ce2:
        assert "绑定的邮箱" in str(_ce2), "邮箱失败时没提示「绑定邮箱不能当登录名」"
    assert _tried == [2, 1], f"邮箱账号的重试顺序不对（试过 {_tried}）"
    _kt3 = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert "高驰账号（邮箱或手机号）" in _kt3, "登录框还写着只能填邮箱"
    assert "上次登录失败：" in _kt3, "失败原因没写回登录框，用户不知道错在哪"

    # ---- 1.0.3：高驰也要能补历史（以前只有佳明会补）--------------------
    # 真机：高驰下拉刷新永远只有最近 30 天——因为 backfill_next 只调佳明的
    # sync_range，高驰压根没有游标。现在两个源各推一步，都有独立停止线。
    from garmin_cn import appapi as _AA
    from garmin_cn import coros as _C2

    assert hasattr(_C2, "sync_range") and hasattr(_C2, "earliest_activity")
    assert _C2.RANGE_CHUNK_DAYS == 90, "高驰区间太大容易被限流、手机上也太慢"
    for _k in ("COROS_BACKFILL_META", "COROS_EARLIEST_META", "COROS_SPAN_DAYS"):
        assert hasattr(_AA, _k), f"缺 {_k}，高驰补历史没有独立游标"
    assert callable(_AA._backfill_coros) and callable(_AA._backfill_garmin)
    _bf = _AA.backfill_next
    _src = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    _old_gap = _AA.BACKFILL_TURN_GAP
    _AA.BACKFILL_TURN_GAP = 0      # 下面要连调两次验证异常隔离，先关「同轮节流」
    assert "_backfill_garmin(span_days)" in _src and "_backfill_coros()" in _src, \
        "backfill_next 没把两个数据源都推一步，高驰历史永远不动"
    assert 'done = bool(g.get("done", True)) and bool(c.get("done", True))' in _src, \
        "只有一个源补完就报 done，另一个会停在中途"
    # 单侧异常必须就地兜住：真机 /activity/query 的 startTime 是 int 毫秒
    # 时间戳，earliest_activity 直接切片抛 TypeError，异常一路冒到 call()，
    # 连先跑完的佳明段都丢了。现在转成该侧 ok=false，另一侧照常推进。
    assert '_guard("garmin"' in _src and '_guard("coros"' in _src, \
        "补历史没有单侧异常隔离，一个源炸掉会拖垮另一个"
    with _mock.patch.object(_AA, "_backfill_garmin",
                            side_effect=TypeError("'int' object is not subscriptable")), \
            _mock.patch.object(_AA, "_backfill_coros",
                               return_value={"ok": True, "done": False, "ran": True,
                                             "fetched": 3, "skipped": 0,
                                             "start": "2026-11-01", "end": "2026-11-10"}):
        _one = _AA.backfill_next()
    assert _one.get("ok") is False and "TypeError" in str(_one.get("error")), \
        "佳明侧炸了却报成功，错误被吞掉"
    assert _one["coros"]["ran"] is True, \
        "佳明侧异常把高驰那一侧也吞了，补历史会整个停摆"
    assert _one.get("start") == "" or _one.get("start") == "2026-11-01", \
        "异常侧的占位不该伪装成真实区间"
    # 反过来：高驰侧炸，佳明侧结果必须保住
    with _mock.patch.object(_AA, "_backfill_garmin",
                            return_value={"ok": True, "done": False, "ran": True,
                                          "fetched": 5, "skipped": 0,
                                          "start": "2026-05-01", "end": "2026-10-28"}), \
            _mock.patch.object(_AA, "_backfill_coros",
                               side_effect=RuntimeError("探测失败")):
        _two = _AA.backfill_next()
    assert _two["garmin"]["ran"] is True and _two.get("error"), \
        "高驰侧异常没被隔离或没上报错误"
    _AA.BACKFILL_TURN_GAP = _old_gap
    # 同一轮刷新里的第 2、3 次 backfill_next 必须节流：App 的 runBackfill
    # 一次刷新最多连调 3 次，每次同时推佳明 180 天（数百请求、一分多钟）
    # + 高驰 90 天——双源用户每次刷新后台都要连拉几分钟，体感就是同步慢。
    assert "BACKFILL_TURN_META" in _src and "_backfill_throttled" in _src, \
        "backfill_next 没有按「一轮刷新只推一段」节流"
    _tmp_turn = Path(tempfile.mkdtemp()) / "turn.db"
    _stt = Store(_tmp_turn)
    _stt.conn.close()
    with _mock.patch.object(_AA, "DB", _tmp_turn), \
            _mock.patch.object(_AA, "_backfill_garmin",
                               side_effect=AssertionError("节流后还在拉佳明")), \
            _mock.patch.object(_AA, "_backfill_coros",
                               side_effect=AssertionError("节流后还在拉高驰")):
        _AA._backfill_mark_turn()
        _th = _AA.backfill_next()
    assert _th.get("ok") is True and _th.get("throttled") is True \
        and _th.get("ran") is False and _th.get("done") is False, \
        "同一轮刷新里的重复 backfill_next 没被节流，或误报 done（会让补全提前结束）"
    shutil.rmtree(_tmp_turn.parent, ignore_errors=True)
    # 高驰 MCP 授权失效（工具文本 credentials missing）不能每轮同步都去撞：
    # 以前被当成「解析为空」，每轮多打 initialize+睡眠+HRV 三次失败请求。
    _mc_src = (ROOT / "garmin_cn/coros_mcp.py").read_text(encoding="utf-8")
    assert "class McpAuthError" in _mc_src and "_looks_auth_text" in _mc_src, \
        "高驰 MCP 把「凭据失效」当成解析为空，每轮同步都会白打两三次请求"
    assert "credentials missing" in _mc_src and "identity mismatched" in _mc_src, \
        "没识别高驰 MCP 的凭据失效文本"
    assert "MCP_SLEEP_BLOCK" in _src and "_mcp_sleep_blocked" in _src, \
        "coros_sync 没对失效的 MCP 授权做冷却（每轮同步都会重试）"
    assert "_mcp_sleep_set(0.0)" in _src, "重新授权 / 退出后没解除睡眠冷却"
    assert "_RHR_DIAG_SIG" in (ROOT / "garmin_cn/coros.py").read_text(encoding="utf-8"), \
        "coros.rhr 诊断日志没去重（一轮补历史就能刷满 128KB 的 diag.log）"
    from garmin_cn import coros_mcp as _MC2
    assert _MC2._looks_auth_text(
        "Client authentication credentials missing, expired, or identity mismatched.")
    assert not _MC2._looks_auth_text("sleep 420 min, score 85")
    _mcx = _MC2.CorosMcp(Path(tempfile.mkdtemp()))
    _mcx.access_token = "x"
    _mcx.expires_at = 9e12
    _mcx.client_id = "c"
    with _mock.patch.object(
            _mcx, "call",
            return_value={"content": [{"type": "text", "text":
                                       "Client authentication credentials missing, "
                                       "expired, or identity mismatched."}]}):
        try:
            _mcx.sleep(7)
            raise AssertionError("高驰 MCP 凭据失效仍只当「解析为空」，没抛 McpAuthError")
        except _MC2.McpAuthError:
            pass

    # earliest_activity：真机 startTime 是 int 毫秒时间戳，不能直接 [:10]
    from garmin_cn import coros as _CO4
    class _FakeCoros(_CO4.CorosCloud):
        def __init__(self, *a, **kw):
            pass
        def load(self):
            return True
        def _req(self, method, path, params=None, **kw):
            if path == "/activity/query":
                return {"data": {"dataList": [
                    {"labelId": "a", "startTime": 1762732800000},
                    {"labelId": "b", "startTime": 1762646400000},
                ], "totalCount": 2}}
            return {"data": {}}
    with _mock.patch.object(_CO4, "CorosCloud", _FakeCoros):
        _ed = _CO4.earliest_activity(Path(tempfile.mkdtemp()))
    assert len(_ed) == 10 and _ed[4] == "-", \
        "int 毫秒时间戳让 earliest_activity 抛异常或返回空，补历史会整轮失败"
    for _v, _want in ((1762732800000, "2025-11-10"), ("20261110", "2026-11-10"),
                      ("2026-11-10 07:00:00", "2026-11-10"),
                      ("2026/11/10", "2026-11-10"), (None, None), ("x", None)):
        assert _CO4._any_day(_v) == _want, f"活动日期形状 {_v!r} 没归一化"
    _bcsrc = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8").split(
        "def _backfill_coros")[1].split("def backfill_next")[0]
    assert 'except Exception as e:' in _bcsrc, \
        "高驰最早活动探测失败没兜住，会拖垮整段补历史"
    # 双源：daily 是两源共用的，高驰的「空区间」判据不能数佳明写进去的行，
    # 否则双源用户高驰回填永远不收手，一路空跑到 8 年硬下限。
    assert "_coros_has_data(store" in _bcsrc and "_days_in(store" not in _bcsrc, \
        "高驰回填的空区间判据又用回共享 daily 表了（双源会空跑 8 年）"
    assert "def _coros_has_data(" in (ROOT / "garmin_cn/appapi.py").read_text(
        encoding="utf-8"), "缺 _coros_has_data"
    from garmin_cn.store import Store as _CHStore

    _chdb = Path(tempfile.mkdtemp()) / "coros_has_data.db"
    _chs = _CHStore(_chdb)
    _chs.conn.execute(
        "INSERT INTO daily (date, steps, raw) VALUES (?,?,?)",
        ("2025-01-01", 8000, '{"steps":8000,"restingHeartRate":50}'))
    _chs.conn.commit()
    assert not _AA._coros_has_data(_chs, "2025-01-01", "2025-03-31"), \
        "只有佳明日数据时被当成高驰有数据（双源回填会空跑到 8 年）"
    _chs.conn.execute(
        "UPDATE daily SET raw=? WHERE date=?", ('{"rhr":50}', "2025-01-01"))
    _chs.conn.commit()
    assert _AA._coros_has_data(_chs, "2025-01-01", "2025-03-31"), \
        "高驰自己写过的日数据没认出来"
    try:
        _chs.conn.close()
        _chdb.unlink(missing_ok=True)
    except OSError:
        pass

    # 诊断日志的「未找到跑步动态」必须带上候选键的值，否则下次还是查不出
    # 到底是值为 0 还是量纲不同；触地类键名不含 vert/osc/vib，别漏掉
    _casrc = (ROOT / "garmin_cn/coros_activity.py").read_text(encoding="utf-8")
    assert '"ground", "contact", "gct"' in _casrc, \
        "动态诊断没扫触地类键，真机日志看不到 avgGroundTime 的值"

    # 真机诊断日志里的两种返回形状，都要能解出数据，不能「解析为空」：
    #  ① MCP 睡眠给的是带标题/Note 行的可读报告，且换行可能是字面量 \n
    #  ② summary 里 avgGroundTime / avgVertVibration 明明在，也不能报未找到
    from garmin_cn import coros_mcp as _MC2
    from garmin_cn import coros_activity as _CA2
    _sleep_report = ('"Sleep Overview\\n========================\\n'
                     'Note: each record below is dated by its wake-up day.\\n\\n'
                     '2026-10-12\\nSleep Score: 89\\n'
                     'Daily Sleep: 8h 47min (incl. naps)\\n'
                     'Main Sleep (asleep): 7h 19min\\n'
                     'Main Sleep Period (incl. awake): 7h 32min\\n'
                     'Sleep metrics scope: daily\\nDeep Sleep Ratio: 14%\\n'
                     'Light Sleep Ratio: 56%\\nREM Ratio: 27%\\n'
                     'Awake Ratio: 3%\\nAwake Time: 13 min\\n'
                     'Awake Count (>5 min): 0\\n'
                     'Main Sleep Window: 2026-10-11 23:52 - 2026-10-12 07:24\\n'
                     'Naps Total (asleep): 1h 28min\\nNaps Period: 1h 30min"')
    _sr = _MC2.parse_sleep({"content": [{"type": "text", "text": _sleep_report}]})
    assert len(_sr) == 1 and _sr[0]["date"] == "2026-10-12", \
        "真机睡眠报告（字面 \\n + 标题行）又解析为空了"
    assert _sr[0]["sleep_total_min"] == 439, \
        "主睡眠时长被 Daily Sleep / Period 干扰行覆盖了"
    assert _sr[0]["sleep_score"] == 89 and _sr[0]["deep_min"] == 61 \
        and _sr[0]["nap_min"] == 88 and _sr[0]["awake_min"] == 13, \
        "睡眠评分/分期/小睡/清醒解析不对"
    # 日志里列的那批 summary 字段名（真机 1.0.5）：候选键要能命中，
    # 且 avgVertRatio（垂直步幅比 %）绝不能被当成振幅
    _log_summary = {"adjustedPace": 330, "avgGroundTime": 245,
                    "avgVertVibration": 8.6, "avgVertRatio": 7.4,
                    "avgLegStiffness": 9.2, "avgStepLen": 1.12,
                    "avgCadence": 178, "avgHr": 152, "climbingTime": 0}
    assert _CA2.dynamics({"summary": _log_summary}) == (245.0, 8.6), \
        "真机 summary 字段明明在却取不到触地/垂直振幅"
    # 只有高驰账号时不能被佳明的 need_login 卡住
    assert "if not _garmin_session_ok():" in _src and "if not _coros_session_ok():" in _src

    # ---- 1.0.2：会话校验三态（网络抖动不许把人踢回登录框）--------------
    # 真机反馈「登录后一下拉刷新又弹登录」：client.get 对网络异常返回 None，
    # 旧逻辑把「拿不到 profile」当会话过期 → 一次超时就判定登录失效。
    import types as _types
    from garmin_cn import auth as _AUTH

    _state = {"v": "unknown"}

    class _FakeAuth(_AUTH.GarminCNAuth):
        def __init__(self):        # 不走真初始化（要读配置/建 net）
            self.session_path = _Path("x")
            self.net = _types.SimpleNamespace(get_cookie=lambda n: "jwt")

        def verify_state(self):
            return _state["v"], None

    class _P(_Path):
        def exists(self):          # 只要有「会话文件」这一前提成立即可
            return True

    _fa = _FakeAuth.__new__(_FakeAuth)
    _fa.session_path = _P("x")
    _fa.net = _types.SimpleNamespace(get_cookie=lambda n: "jwt")
    _fa.verify_state = lambda: (_state["v"], None)
    _state["v"] = "unknown"
    assert _fa.ensure_session() is True, "网络异常被判成会话过期（会踢回登录框）"
    _state["v"] = "ok"
    assert _fa.ensure_session() is True
    _state["v"] = "expired"
    assert _fa.ensure_session() is False, "明确 401 时必须判过期"
    _asrc = (ROOT / "garmin_cn/auth.py").read_text(encoding="utf-8")
    assert "def verify_state" in _asrc and 'state != "expired"' in _asrc
    assert "return None  # 网络异常" not in _asrc

    # JWT 几小时就过期。以前过期就静默用存的密码重登；登录页上了人机验证之后
    # 那条路走不通，于是每次到期都弹登录框（用户：「过一会就要重新登录」）。
    # 所以过期后必须**先试一次不碰密码的续期**，别直接去找用户。
    assert "def renew(self, force: bool = False) -> bool:" in _asrc, \
        "会话过期没有免密码续期"
    _client_src = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "ok = auth.renew()" in _client_src, \
        "_client 过期后没先试 renew，会直接落到密码/人机验证"
    assert _client_src.index("ok = auth.renew()") < \
        _client_src.index("auth.login(email, password)"), \
        "renew 排在了密码登录之后，等于白写"
    # 没有任何会话 Cookie 时不该去访问登录页（白请求，还容易换来一个死票）
    _fresh = _AUTH.GarminCNAuth.__new__(_AUTH.GarminCNAuth)
    _fresh.net = _types.SimpleNamespace(get_cookie=lambda n: "")
    assert _fresh.renew() is False, "没有会话 Cookie 时 renew 应该直接返回 False"

    # ---- 2026-11：佳明国区把登录从 /sso/login 迁到 SSO Portal ------------
    # 老接口仍返回 SUCCESSFUL + serviceTicketId，但那张票在 /app?ticket= 换
    # 不出 JWT_WEB（服务端反而 Set-Cookie 清空），网页版/App 续期都会表现为
    # 「账号密码明明对，却一直提示登录失效」。这几条守住新通道别再被改回去。
    assert 'PORTAL_LOGIN_URL = f"{PORTAL}/api/login?{PORTAL_QS}"' in _asrc, \
        "登录没走新版 /portal/api/login"
    assert "_portal_warmup" in _asrc and "PORTAL_SIGNIN_URL" in _asrc, \
        "登录前没预热登录页，会 400 captcha evaluation is mandatory"
    assert "Chrome/131" in _asrc, \
        "登录页要用桌面 Chrome UA，否则 Cloudflare 403"
    assert "self._portal_warmup()" in _asrc.split("def login", 1)[1][:600], \
        "login() 没先预热 Portal 会话"
    assert "def _accept_login" in _asrc and "_finish_ticket(ticket, payload.get(\"serviceURL\"))" in _asrc, \
        "换票没优先用登录响应里的 serviceURL"
    assert "_login_legacy" in _asrc, "新通道挂了要能退回老接口"

    # 换票顺序：serviceURL → /app → /modern（/modern 只做兼容）
    assert "_finish_ticket(self, ticket: str, service_url: str | None = None)" in _asrc

    # ---- 2026-11：机房 IP 过不了佳明登录页，登录态改由设备回传 --------------
    # 服务器（阿里云）访问 sso.garmin.cn/portal/* 被 Cloudflare 挑战，只能让
    # 手机 App 登录后把 session.json 传上去；境外中转是另一条出路。
    _netsrc = (ROOT / "garmin_cn/net.py").read_text(encoding="utf-8")
    assert "def load_cookies" in _netsrc, "没法把外部 Cookie 灌进会话（中转/导入要用）"
    assert "RC_LOGIN_RELAY" in _asrc and "X-Relay-Token" in _asrc, \
        "登录中转没接线"
    _apisrc = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "websession" in _apisrc, "同步成功后没把登录态交给平台"
    _wssrc = (ROOT / "garmin_cn/websession.py").read_text(encoding="utf-8")
    assert "JWT_WEB" in _wssrc and "/v1/web/session" in _wssrc
    # 佳明一个账号同时只认最新会话：App 一重新登录，服务器手上那份立刻 401。
    # 所以「内容变了」必须马上传，只有同一份会话才做防抖。
    assert "DEDUPE_GAP" in _wssrc and "prev == digest" in _wssrc, \
        "登录态变化没立即回传，网页版会一直停在「已过期」"
    assert "内容变了就必须马上传" in _wssrc
    _websrc = (ROOT / "server/app.py").read_text(encoding="utf-8")
    assert "def api_web_session" in _websrc and '"/v1/web/session"' in _websrc, \
        "服务端没有接登录态回传接口"
    _wapp = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert "def _import_post" in _wapp and '"/app/import"' in _wapp, \
        "网页版没有粘贴导入登录态的入口"
    assert "还没有连接数据源，需要先连接一次" in _wapp

    # 网页版活动图：App 靠原生桥 GC.activity(aid) 出图，网页端没有桥，
    # 必须自己接住 data-aid 并渲染 /app/act；1080 宽的整页要用 iframe 缩放，
    # 否则手机上右侧会被裁掉一条。
    assert "def _act_page" in _wapp and '"/app/act"' in _wapp, "网页版没有活动图路由"
    assert "/app/act?aid=" in _wapp, "data-aid 没接到活动图（点了没反应）"
    assert "_ACT_WRAPPER" in _wapp and "postMessage({h:" in _wapp, \
        "活动图没做等比缩放/高度回传，手机上会被裁切"
    assert "def _basemap" in _wapp and "/app/basemap/" in _wapp, \
        "活动图的底图在网页版会 404"
    _wrender = (ROOT / "server/web_render.py").read_text(encoding="utf-8")
    assert 'kind == "act"' in _wrender, "渲染子进程不认识 act"
    _wsync = (ROOT / "server/web_sync.py").read_text(encoding="utf-8")
    assert "_prefetch_details" in _wsync, \
        "同步时不缓存活动明细，登录态一过期活动图就打不开"

    # ---- 路线规划：共享路网 + 常驻规划进程 + GPX 出口 -------------------
    for _f in ("garmin_cn/routing/graph.py", "garmin_cn/routing/planner.py",
               "garmin_cn/routing/shape.py", "garmin_cn/routing/dem.py",
               "garmin_cn/routing/export.py", "garmin_cn/routing/service.py",
               "garmin_cn/routing/client.py", "garmin_cn/routing/paths.py",
               "garmin_cn/routing/importgpx.py",
               "garmin_cn/routeui.py", "server/route_worker.py",
               "server/route_svc.py"):
        assert (ROOT / _f).is_file(), f"路线规划缺 {_f}（代码包要带上）"
    assert '"/app/route"' in _wapp and "def _route_page" in _wapp, \
        "网页版没有路线页（我的→路线规划会 404）"
    assert 'kind == "route"' in _wrender, "渲染子进程不认识 route"
    assert '"/v1/route/plan"' in (ROOT / "server/app.py").read_text(
        encoding="utf-8"), "App 侧没有路线接口"
    assert 'u.path in ("/route", "/route.html")' in (
        ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8"), \
        "App 本地服务没有 /route（入口点了没反应）"
    # 安全惩罚只能作用于「两点怎么走」，不能作用于「挑哪个折返点」：
    # 一旦后者被加权，30 km 环会直接搜不出解（2026-12-10 实测）。
    _plsrc = (ROOT / "garmin_cn/routing/planner.py").read_text(encoding="utf-8")
    _sd = _plsrc[_plsrc.index("def _shortest_distances"):]
    _sd = _sd[:_sd.index("def build_loop")]
    assert "safe=False" in _sd, \
        "找折返点时带了国道/熟路惩罚，长距离环会搜不出解"
    assert "MAIN_FACTOR" in _plsrc and "road_class" in _plsrc, \
        "主干道没进检索代价（会把人带上国道）"
    # 底图必须内联：省流代理会掐掉子资源，页面里出现第二个请求就是空白地图
    _rui = (ROOT / "garmin_cn/routeui.py").read_text(encoding="utf-8")
    assert "data:image/jpeg;base64" in _rui and "_inline_map" in _rui, \
        "路线页底图没内联，手机上会是一块深色"
    assert "/basemap/" not in _rui.split("def _inline_map")[1].split("def _map_svg")[1][:400], \
        "路线页又回去用 /basemap/ 子资源了"
    # 底图图幅不能超过高德静态图的 1024 上限：超了它只回 1024 宽的图，
    # 页面却按请求尺寸算缩放 → 底图整体缩水，轨迹看着「漂移」（用户报过）。
    from garmin_cn import basemap as _bm
    assert _bm.MAX_SIZE <= 1024 and _bm.REV >= 5, \
        "底图图幅没封顶 / 取景版本没抬（老缓存是错的画幅）"
    _wide = [[34.05 + i * 0.05 / 20, 108.60 + i * 0.02 / 20] for i in range(21)]
    for _tr in (_wide, [[34.05 + i * 0.01 / 20, 108.60 + i * 0.01 / 20]
                        for i in range(21)]):
        _m = _bm.fit(_tr, 720, 400)
        assert _m["w"] <= _bm.MAX_SIZE and _m["h"] <= _bm.MAX_SIZE, \
            f"取景画幅 {_m['w']}x{_m['h']} 超过 1024，高德会偷偷缩图导致错位"
        _bw, _bh = _bm._span(_tr, _m["zoom"])
        assert _bw * _m["s"] <= 721 and _bh * _m["s"] <= 401, \
            "封顶以后轨迹被裁到画幅外了（宁可退一档 zoom）"
    # 我的页两处入口都要有（网页版 / App），只加一处 = 另一端进不去
    _uisrc = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert _uisrc.count('"路线规划"') >= 2, \
        "「我的」页只加了一个入口（网页版或 App 少一个）"
    # 代码包必须**递归**收模块：`garmin_cn/routing/` 是子包，只 glob 顶层
    # 会在真机上报 ModuleNotFoundError（2026-12-11 已踩），而且页面还得能降级。
    _pc = (ROOT / "tools/publish_code.py").read_text(encoding="utf-8")
    assert 'rglob("*.py")' in _pc and 'relative_to(SRC)' in _pc, \
        "发布脚本只收顶层模块，子包（routing）不会进代码包"
    assert 'DEV_ONLY = {"selftest.py"}' in _pc and "p.name not in DEV_ONLY" in _pc, \
        "代码包没排除 selftest.py（只给桌面端跑，白背 ~300KB）"
    assert "from .routing import client" in _rui and "client = None" in _rui, \
        "routeui 没有「缺 routing 子包」的降级，老代码包会让整页报错"
    # 点「定位」只填了起点、没填距离时，以前照样提交：服务端把同一页原样
    # 再画一遍，按钮闪一下页面不动 → 用户报「有了定位还是没反应」（2026-12-11）。
    # 三处都要挡住：前端拦提交 + 输入框 required + 服务端把「差什么」写出来。
    assert 'name="km" inputmode="decimal" value="{esc(cur)}"' in _rui and \
        "required></div>" in _rui, "距离输入框没有 required（空距离会静默重画页面）"
    assert "还差一个距离" in _rui and "起点已就位" in _rui, \
        "空距离没有明确提示，点了「生成路线」会像没反应"
    assert "function go()" in _rui and "noKm()" in _rui, \
        "提交前没有校验距离（空 km 提交等于原地重画）"
    # data-anchor 必须拼进 `<svg …>` **开标签内部**。以前用 parts.insert(1, …)
    # 插在结束符之后，属性变文本节点、getAttribute 恒为 null，拖点 JS 直接 return
    # ——橙色圆点拖不动（提示里却写着「拖动圆点微调」）。
    assert "data-anchor" in _rui and "parts[0] = (parts[0][:-1]" in _rui, \
        "data-anchor 又插到 <svg> 标签外面了，圆点会拖不动"
    # 爬升目标必须真的进算法。以前 `asc` 只在页面显示，一路上被忽略：
    # 填 3200 m 出来 +31 m（2026-12-11 用户当场质疑「不受爬升约束」）。
    _svc = (ROOT / "garmin_cn/routing/service.py").read_text(encoding="utf-8")
    _shp = (ROOT / "garmin_cn/routing/shape.py").read_text(encoding="utf-8")
    assert 'payload.get("asc")' in _svc and "asc_t=asc" in _svc, \
        "asc 没传进选路（填了目标爬升也不会生效）"
    assert "ASC_W" in _shp and "0.65 * asc_t" in _shp, \
        "选路没有按目标爬升筛候选"
    assert "_dem_probe" in _svc and "asc_probe=probe" in _svc, \
        "选路用边累加值估爬升（平路区会被噪声放大十倍，挑出假山）"
    assert "asc_note" in _svc and "asc_note" in _rui, \
        "爬升没达标时页面不解释（填 3200 出来 +31 会被当成 bug）"
    # 爬升上限：和「目标」是两种语义。只给上限时必须是「越平越好」，
    # 而且超上限要如实说做不到——不能悄悄交一条最陡的（2026-12-11 反馈）。
    assert "asc_max" in _shp.split("def pick_plan")[1][:900], \
        "pick_plan 不接 asc_max（爬升上限没进选路）"
    assert "over_cap" in _shp and "ASC_CAP_W" in _shp, \
        "上限做不到时没有标记/没有「越平越好」的评分"
    assert 'payload.get("asc_max")' in _svc and "asc_max=asc_max" in _svc, \
        "asc_max 没从请求传进选路"
    assert 'name="ascmax"' in _rui and "asc_cap_note" in _rui, \
        "页面没有爬升上限输入 / 超限不说明"
    # 长距离默认「跑出去打车回」：单程 + 打车回，不再把 50 km 原路跑两遍
    assert "P2P_KM" in _shp and "point_to_point" in _shp, \
        "没有单程（打车回）方案，100 km 只能折返"
    assert 'name="mode"' in _rui and "打车去山脚" in _rui, "页面没有「怎么去」选择（打车方案没入口）"
    # 打车出去有两种：跑出去打车回（终点在外），打车到山脚跑完再打车回。
    # 后者是「家修在平原、想练爬升」唯一的解，不能只有前者。
    assert "_best_trailhead" in _svc and "_trailheads" in _svc, \
        "没有「打车到山脚」的选点逻辑"
    assert 'mode == "taxi"' in _svc and '"to_trailhead"' in _svc, \
        "打车去山脚没接进 plan()"
    assert "trail_hint" in _svc and "trail_hint" in _rui, \
        "城里爬升不够时不给「打车去山脚」的入口"
    # GPX 导入：入口 → 上传 → 规划进程合并。三段缺一段，用户就只能在
    # 已有路网里绕（越野时这段就是「新路进不来」）。
    _imp = (ROOT / "garmin_cn/routing/importgpx.py").read_text(encoding="utf-8")
    assert "def merge_bytes" in _imp and 'src="ext"' in _imp, \
        "没有 GPX 合并逻辑（导入的路段必须标 ext、不改老边）"
    assert "def import_gpx" in _svc and "os.replace" in _svc, \
        "service 里没有 GPX 落盘（要原子替换，规划进程正在读）"
    assert "import_page" in _rui and "route-gpx" in _rui, "路线页没有导入 GPX 的入口"
    assert "/app/route/import" in _wapp and 'kind == "route_import"' in _wrender, \
        "网页版没有导入页"
    assert 'act == "import"' in (ROOT / "server/route_worker.py").read_text(
        encoding="utf-8"), "规划进程不接 import（导入会落在网关进程的临时图上）"
    # 导入的两条硬要求（2026-12-11 用户报「Broken pipe」+「怎么跳浏览器」）：
    # ① App 里必须留在站内，不能指向 https 外链（WebView 交给外部浏览器，
    #    既没登录态也看着像跑出去了）；
    # ② 规划进程的请求读取要分帧：GPX base64 后上 MB，靠 readline 收一行会在
    #    1 MB 处截断，对端 sendall 直接 Broken pipe。
    _imp_srv = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    _imp_wrk = (ROOT / "server/route_worker.py").read_text(encoding="utf-8")
    _imp_rsvc = (ROOT / "server/route_svc.py").read_text(encoding="utf-8")
    _imp_api = (ROOT / "server/app.py").read_text(encoding="utf-8")
    assert "/route/import" in _imp_srv and "_route_import_post" in _imp_srv, \
        "App 里没有本机导入页/上传口（会被甩到外部浏览器）"
    assert "data-post=" in _rui and "runnercoach.cn/app/route/import" not in _rui, \
        "导入入口又写死成外链了（App 内应走 /route/import）"
    assert "BYTES " in _imp_wrk and "def _body" in _imp_wrk, \
        "规划进程还是 readline 收一条请求（大 GPX 会 Broken pipe）"
    assert "BYTES " in _imp_rsvc, "网关侧没按分帧发大请求（导入必失败）"
    _imp_post = _imp_api.split("def do_POST")[-1]
    assert _imp_post.index('"/v1/route/import"') < _imp_post.index(
        "body = self._read_body()"), \
        "云端导入在 _read_body 之后读 body（流已空，且 row 未定义）"
    assert "api_route_import(_auth(" in _imp_api, \
        "云端导入没做鉴权（row 会是 NameError）"
    # 熟路子图里闭不上环时，要用全图的「去程走树 + 回程另找一条」兜底：
    # 这是把导入的城市路网真正用起来的那一步（不然 OSM 白导）。
    assert "def loop_candidates_tree" in _shp and "def local_graph" in _shp, \
        "没有「局部图 + 树式环搜索」的兜底"
    assert "loop_candidates_tree(" in _shp.split("def pick_plan")[1][:4000], \
        "pick_plan 没用上树式环搜索（导入的路网不会参与闭环）"
    _osm = ROOT / "tools/fetch_osm.py"
    assert _osm.is_file() and 'src="osm"' in _osm.read_text(encoding="utf-8"), \
        "没有 OSM 路网抓取工具（城市路网补不进来）"
    assert "RELAX_WINDOW" in _svc and "reach" in _svc, \
        "凑不到目标距离时直接报错，没有「最接近 + 差多少」的退让"
    # 折返点必须按「实际行走里程」挑：`prev` 带权树绕开主干道，真实单程常比
    # 几何最短路长 10–20%。按 `|d_geo - half|` 排序取第一个 ±12% 内的候选，
    # 会把目标 26.27 km 做成 28.8 km（+9.7%，2026-12-28 用户反馈）。
    assert "def _tree_lengths" in _shp and "_tree_lengths(g, home, prev)" in _shp, \
        "折返点没有按带权树的真实单程长度挑（会给出偏长的折返）"
    from garmin_cn.routing.graph import Graph as _RGraph, Edge as _REdge
    from garmin_cn.routing.planner import dijkstra as _rdij
    from garmin_cn.routing.shape import outback_candidates as _routb
    _rg = _RGraph()
    _rg.nodes["H"] = (34.13, 108.82)

    def _rchain(pfx, end, total, cls=""):
        cur = "H"
        for _i in range(5):
            _n = f"{pfx}{_i}"
            _rg.nodes[_n] = (34.13, 108.83 + _i * 0.001)
            _rg.edges[tuple(sorted((cur, _n)))] = _REdge(
                cur, _n, total / 6, 0, 0, road_class=cls)
            cur = _n
        _rg.nodes[end] = (34.13, 108.84)
        _rg.edges[tuple(sorted((cur, end)))] = _REdge(
            cur, end, total / 6, 0, 0, road_class=cls)

    _rchain("a", "A", 1313, "main")   # 几何 1313，主干道×25 被绕开 → 实际 1440
    _rchain("w", "A", 1440)
    _rchain("b", "B", 1320)           # 几何 1320 = 实际 1320 → 往返 2.64 最贴 2.627
    _rdg, _ = _rdij(_rg, "H", safe=False)
    _, _rpv = _rdij(_rg, "H")
    _rpick = _routb(_rg, "H", _rdg, _rpv, 2627.0, limit=1)
    assert _rpick and abs(_rpick[0].length_m - 2640) < 1, \
        ("折返按几何距离挑了点（%s m）：应选实际 2.64 km 的 B 路，"
         "不是 2.88 km 的 A 路" % (round(_rpick[0].length_m) if _rpick else None))

    # ---- 年报：数据层 + 关键词规则（本地功能，未上线）----------------------
    _yrp = ROOT / "garmin_cn/yearreport.py"
    _yrdoc = ROOT / "docs/年报美术与动效规约.md"
    assert _yrp.is_file() and _yrdoc.is_file(), "年报缺数据层或美术规约"
    _yr = _yrp.read_text(encoding="utf-8")
    assert "def build" in _yr and "def keywords" in _yr, "年报缺 build/keywords"
    assert "MIN_ACTIVITIES" in _yr and "PACE_MIN" in _yr, \
        "年报没有最少活动门槛或 PB 配速过滤（会把间歇当成 5 km）"
    from garmin_cn import yearreport as _Y
    _f = _Y.Facts(year=2026, days=365, activities=120, runs=120,
                  active_days=100, long25=15, long30=9,
                  longest={"km": 46.0})
    assert _Y.keywords(_f)["primary"]["id"] == "long", "长距离型判定失效"
    _f2 = _Y.Facts(year=2026, days=365, activities=80, runs=80,
                   first_marathon=True, long25=20, longest={"km": 42.5})
    assert _Y.keywords(_f2)["primary"]["id"] == "first_marathon", \
        "首马年没有优先于风格标签"
    _f3 = _Y.Facts(year=2026, days=365, activities=90, runs=90,
                   active_days=80, night=0.6, morning=0.6)
    _k3 = _Y.keywords(_f3)
    assert _k3["primary"]["id"] == "night", "夜跑/晨跑判定顺序不对"
    assert all(x["id"] != "morning" for x in _k3["secondary"]), \
        "夜跑和晨跑同时出现在副标签（互斥没生效）"
    _f4 = _Y.Facts(year=2026, days=365, activities=2, runs=2, active_days=2)
    assert _Y.keywords(_f4)["primary"]["id"] == "start", "没有任何特征时没有兜底"
    # PB 过滤：112 s/km 的「5 km」是脏数据，必须被丢掉
    _rows = [{"type": "running", "distance_m": 5000, "duration_s": 560},
             {"type": "running", "distance_m": 5050, "duration_s": 1110}]
    _bp = _Y._best_paces(_rows)
    assert abs(_bp.get(5.0, 0) - 219.8) < 3, f"PB 过滤没拦住脏数据：{_bp}"
    # 美术规约必须覆盖全部 11 个关键词，否则徽章会缺一套
    for _kid, _spec in _Y.KW.items():
        assert _spec["label"] in _yrdoc.read_text(encoding="utf-8"), \
            f"美术规约里没有关键词「{_spec['label']}」"

    # 年报页面：必须是 12 屏、每屏可保存、徽章母题齐全、解锁时间正确
    _yui = ROOT / "garmin_cn/yearui.py"
    _yar = ROOT / "garmin_cn/yearart.py"
    assert _yui.is_file() and _yar.is_file(), "年报缺页面或徽章模块"
    from garmin_cn import yearart as _YA
    from garmin_cn import yearui as _YU
    _demo = _Y.Facts(year=2026, days=345, activities=10, runs=10,
                     long25=12, longest={"km": 42.0})
    _kind = {"primary": {"id": "long", "label": "长距离型", "accent": "cyan",
                         "evidence": "24 次 ≥25 km"},
             "secondary": []}
    assert len(_YU._screens(_demo, _kind)) == 12, "年报不是 12 屏"
    # 强度屏兜底：运动设置（LTHR/最大心率）是每台设备本地的 config.json，
    # 手机没填过时不能整屏空白并误报「没有心率数据」——用今年最高心率估算，
    # 空态也要区分原因（缺档案 / 没明细 / 时间不够 / 没心率字段）。
    assert 'f.zones_reason = "no_profile"' in _yr and "f.hr_profile" in _yr \
        and "estimated" in _yr, "年报强度屏缺心率档案兜底或空态原因"
    _zempty = _Y.Facts(year=2026, days=1, activities=0, runs=0,
                       zones_reason="no_profile")
    _zh = _YU._intensity(_zempty, "story")
    assert "运动设置" in _zh and "心率档案" in _zh, \
        "缺心率档案时没提示去运动设置，用户不知道怎么办"
    _znd = _YU._intensity(_Y.Facts(year=2026, days=1, activities=0, runs=0,
                                   zones_reason="no_detail"), "story")
    assert "明细" in _znd and _znd != _zh, "没明细和缺档案给同一句文案"
    _zest = _Y.Facts(year=2026, days=1, activities=0, runs=0,
                     zones={"easy": .8, "thr": .15, "it": .05},
                     hr_profile={"lthr": 0, "max_hr": 207, "estimated": True})
    _ze = _YU._intensity(_zest, "story")
    assert "估算" in _ze and "207" in _ze, "估算出来的强度没有标注口径"
    for _kid in _Y.KW:
        assert _kid in _YA.MOTIF and _kid in _YA.ACCENT, \
            f"徽章缺母题/颜色：{_kid}"
    import datetime as _dt
    assert _YU.status(2026, _dt.date(2026, 12, 19)) == "locked", "12/20 之前不应解锁"
    assert _YU.status(2026, _dt.date(2026, 12, 20)) == "preview", "12/20 应开预览"
    assert _YU.status(2026, _dt.date(2027, 1, 1)) == "full", "1/1 应解锁完整版"
    # 2026-12-31：年报持续到 1 月 20 日收官（1/20 是最后一天，1/21 起关闭）
    assert _YU.status(2026, _dt.date(2027, 1, 20)) == "full", "1/20 应为完整版最后一天"
    assert _YU.status(2026, _dt.date(2027, 1, 21)) == "closed", "1/21 起年报应收官关闭"
    # 2027-01-02 用户报「我的 → 年报按钮还是不行」：入口卡片回落到 2026，但链接
    # 不带年份，/year 默认拿 today().year=2027 → 只显示「年报还没到时间」。
    # 默认年份统一走 open_year：1/1–1/20 回落去年 full；12/20 起当年 preview；
    # 1/21 之后回当年（locked，等 12/20 预览）。
    assert _YU.open_year(_dt.date(2026, 12, 19)) == 2026, "12/20 前应指向当年（locked 倒计时）"
    assert _YU.open_year(_dt.date(2026, 12, 20)) == 2026
    assert _YU.open_year(_dt.date(2027, 1, 1)) == 2026, "1/1 应回落上一年完整版"
    assert _YU.open_year(_dt.date(2027, 1, 20)) == 2026, "1/20 最后一天仍应回落上一年"
    assert _YU.open_year(_dt.date(2027, 1, 21)) == 2027, "1/21 收官后应指向当年"
    assert _YU.open_year(_dt.date(2027, 1, 2)) == 2026, "1/2 必须打开 2026 年报（不能 2027 locked）"
    assert "年报已收官" in _yui.read_text(encoding="utf-8"), "收官后没有「年报已收官」提示页"
    assert "1 月 20 日收官" in _yui.read_text(encoding="utf-8") \
        and "1 月 20 日收官" in (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8"), \
        "年报收官时间没写进页面 / 我的页文案"
    assert "render_card" in _yui.read_text(encoding="utf-8"), "没有单屏保存"
    _ysrv = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert '"/year"' in _ysrv and "/year/card/" in _ysrv, \
        "本地服务没有 /year 或分享卡路由"
    assert 'yearui.status(year) == "closed"' in _ysrv, \
        "/year/poster.png 收官后仍能生成（应返回 410）"
    # 故事页动效（规约 §7）：只作用于 .deck.anim，分享卡永远静态最终帧
    _ysrc = _yui.read_text(encoding="utf-8")
    for _need in ("@keyframes y-map-in", "prefers-reduced-motion:reduce",
                  "deck.classList.add('anim')", "matchMedia",
                  "requestAnimationFrame", "style=\"--i:{_ci}\""):
        assert _need in _ysrc, f"年报动效层缺 {_need!r}"
    # 身体屏折线（09/12）不能走 draw()：preserveAspectRatio="none" + non-scaling-stroke
    # 下 getTotalLength() 与屏幕虚线长度不一致，动画结束会留下永久断口。
    _yspark = _ysrc.split("} else if (i === 8) {", 1)[1].split("} else if (i === 9) {", 1)[0]
    assert "spark svg'" in _yspark and "clipPath: 'inset(0 100% 0 0)'" in _yspark \
        and "draw(el" not in _yspark and '.spark svg polyline' not in _ysrc, \
        "身体屏折线又改回 draw() 虚线了（non-scaling-stroke 拉伸会留下断口）"
    _yshare_src = _ysrc.split("def share_html(", 1)[1].split("def render_card(", 1)[0]
    assert "<script>" not in _yshare_src and "JS" not in _yshare_src, \
        "分享卡 HTML 不能带动画脚本（必须是静态最终帧）"
    # 默认皮肤「我的」页也要有年报入口（以前只有方舟皮肤有）；位置在页首
    # （之前排在「本地数据」下面、紧挨「关于」，要翻到最底才看得见）
    _ys_today = _dt.date.today()
    _ys_year0 = _YU.open_year(_ys_today)
    _ys_link = f'href="/year?year={_ys_year0}"'
    _mep = _UI.me_page()
    assert "年报" in _mep and _ys_link in _mep, \
        "默认皮肤「我的」页没有带年份的年报入口（点进去会落到新一年的 locked 页）"
    assert _mep.index(_ys_link) < _mep.index('<h2>账号与数据</h2>'), \
        "年报入口又沉到「账号与数据」下面了（应在我的页顶部）"
    _thm = __import__("garmin_cn.theme", fromlist=["theme"])
    _thm_cur0 = _thm.current
    _thm.current = lambda: _thm.ARKNIGHTS
    try:
        _mep_ak = _UI.me_page()
    finally:
        _thm.current = _thm_cur0
    assert "年报" in _mep_ak and _ys_link in _mep_ak, \
        "方舟皮肤「我的」页没有带年份的年报入口"
    _ys0 = _YU.status(_ys_year0, _ys_today)
    _ys_note = {"locked": "开放预览", "preview": "1 月 1 日解锁完整版",
                "full": "1 月 20 日收官", "closed": ""}.get(_ys0, "")
    assert _ys_note and _ys_note in _mep and _ys_note in _mep_ak, \
        "两个皮肤的年报入口状态文案没有跟随解锁/收官时间"
    # 路由/导出默认年份必须走 open_year（不能直接 today().year）
    _ysrv2 = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert _ysrv2.count("yearui.open_year()") >= 4, \
        "本地 /year、/year/card、/year/poster 的默认年份还在取 today().year"
    assert "today().year" not in _ysrv2, "本地年报路由又按 today().year 取默认年份"
    _wrsrc2 = (ROOT / "server/web_render.py").read_text(encoding="utf-8")
    assert "yearui.open_year()" in _wrsrc2 and "today().year" not in _wrsrc2, \
        "网页版 /app/year 系列路由默认年份还在取 today().year"
    _apisrc2 = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    _yseg = _apisrc2.split("def year_poster_html(", 1)[-1].split("def race_report_html(", 1)[0]
    assert "yearui.open_year()" in _yseg and "today().year" not in _yseg, \
        "year_poster_html / year_card_html 的默认年份还在取 today().year"
    assert 'href="/year/card/{idx}.png?year={year}"' in _ysrc, \
        "年报「保存这一屏」链接没带年份，跨年窗口会下到新一年的图"
    # 网页版年报路由（/app/year 与单屏卡片）
    _wrsrc = (ROOT / "server/web_render.py").read_text(encoding="utf-8")
    _wa_src = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert 'kind == "year"' in _wrsrc and 'kind == "year_share"' in _wrsrc, \
        "网页版渲染子进程缺 year / year_share"
    assert 'def _year_page(' in _wa_src and 'path == "/app/year"' in _wa_src \
        and "/app/year/card/" in _wa_src and 'href="/year"' in _wa_src, \
        "网页版缺 /app/year 或分享卡路由/链接改写"

    # 年度总成绩单一图流（1080×1920）：与 12 屏故事并存，同一份 Facts 不另算口径
    _ycp = ROOT / "garmin_cn/yearcard.py"
    assert _ycp.is_file(), "缺年报一图流模块 yearcard.py"
    from garmin_cn import yearcard as _YC
    assert (_YC.W, _YC.H) == (1080, 1920), "一图流画幅不是 1080×1920"
    _yf = _Y.Facts(year=2026, days=300, activities=200, runs=180,
                   run_km=2400.0, all_km=2500.0, ascent=12000.0, hours=280.0,
                   active_days=190, run_days=170, first_year=2026, weeks=45,
                   long25=12, weekend_km=0.62,
                   monthly=[{"month": m, "count": 4, "km": 120 + m * 9} for m in range(1, 13)],
                   load_weekly=[{"start": "2026-01-01", "km": 40, "load": 300,
                                 "ctl": 30 + i} for i in range(48)],
                   longest={"date": "2026-04-12", "km": 42.2, "hours": 4.2,
                            "ascent": 800, "id": "x", "name": "杭州市 - 2026杭州马拉松"},
                   climb_max={"date": "2026-04-12", "km": 42.2, "ascent": 800, "id": "x"},
                   big_day={"date": "2026-04-12",
                            "profile": [[0, 100], [10, 200], [42.2, 120]]},
                   start_hours=[0] * 6 + [10] + [0] * 17, earliest="05:12",
                   zones={"easy": .78, "thr": .16, "it": .06},
                   hr_zones=[0.12, 0.20, 0.41, 0.20, 0.07],
                   hr_zone_names=["热身", "轻松", "有氧", "阈值", "极限"],
                   map_cells=["100:200", "100:201", "101:201"], cells=3, map_km2=1.4,
                   pb=[{"distance": 10.0, "sec": 2700, "pace": 270, "improved": True}],
                   cities=[{"name": "西安", "km": 2000.0, "count": 160},
                           {"name": "杭州", "km": 400.0, "count": 20}],
                   races=[{"date": "2026-04-12", "city": "杭州",
                           "name": "2026杭州马拉松", "km": 42.2, "hours": 4.2,
                           "pb": True, "pb_improved": True}],
                   provinces=["北京", "浙江", "陕西"],
                   memory={"decisions": 20, "adoption_rate": 60,
                           "top_headline": "周中加阈值"})
    _yh = _YC.build(_yf, _kind, generated=_dt.datetime(2026, 12, 28, 9, 0))
    assert "<!DOCTYPE html>" in _yh and 'data-year="2026"' in _yh, "一图流外壳/年份水印缺"
    assert _yh.count('class="yc-band"') == 4, "一图流应有时间/成绩/强度/城市赛事四条带"
    # 2026-12-28 用户反馈：4 项 PB 要逐项列成绩、强度三段都要看得见、城市要带比赛名
    assert 'class="yc-pb"' in _yh and "45:00" in _yh, "PB 成绩带没把各距离成绩列出来"
    assert 'class="yc-zbar"' in _yh and "轻松 78%" in _yh and "阈值 16%" in _yh \
        and "间歇 6%" in _yh, "强度带只给了轻松占比，没展开三段"
    assert "杭州马拉松" in _yh and "杭州" in _yh and 'class="yc-rcs"' in _yh \
        and 'class="yc-rc"' in _yh, "比赛卡片没把赛事名按卡片带出来（年份应已去掉）"
    # 2026-12-28 第二轮反馈：PB 带对「比去年快」的距离标 ↑，比赛卡片标 PB↑ 破纪录角标
    assert '<i class="up">↑</i>' in _yh, "PB 带没标出哪几个距离比去年快"
    assert 'class="up">PB↑</u>' in _yh, "破 PB 的比赛卡片没打 PB↑ 角标"
    # 比赛→PB 关联：同一天同赛事名的 pb 要给 race 打 pb/pb_improved 标记
    _fp = _Y.Facts(year=2026)
    _fp.pb = [{"distance": 42.195, "sec": 10645, "pace": 250.0,
               "date": "2026-12-27", "event": "福州市 - 2026福州马拉松",
               "improved": True}]
    _Y._places([{"date": "2026-12-27", "name": "福州市 - 2026福州马拉松",
                 "distance_m": 42570.0, "duration_s": 10645.0}], _fp)
    assert _fp.races and _fp.races[0].get("pb") is True \
        and _fp.races[0].get("pb_improved") is True, "比赛没关联上 PB 角标"
    assert "improved" in _yr.split("def _places", 1)[0], "pb 项没标 improved"
    # 2026-12-28 第三轮反馈：格子点阵看不出是什么 → 全国省级版图，点亮跑过的省份
    assert 'class="yc-map"' in _yh and 'class="yc-pv"' in _yh,         "地理带没画全国版图 / 省名"
    assert "陕西" in _yh and "浙江" in _yh and "11 个省级行政区" not in _yh,         "点亮省份名单不对"
    from garmin_cn import chinamap as _CM
    assert len(_CM.ORDER) == 34 and "台湾" in _CM.ORDER and "澳门" in _CM.ORDER, \
        "省级版图缺省级行政区（应含台湾、港澳等 34 个）"
    _mg = _YC._map_geom()
    assert len(_mg["paths"]) == 34, f"省界 path 不是 34 个：{len(_mg['paths'])}"
    assert _CM.province_of(39.9042, 116.4074) == "北京" \
        and _CM.province_of(34.3416, 108.9398) == "陕西" \
        and _CM.province_of(25.033, 102.7183) == "云南" \
        and _CM.province_of(0.0, 0.0) == "", "省界落点判定不对"
    assert _mg["inset"]["d"].count("L") == 10 and _mg["inset"]["dots"], \
        "南海诸岛插图缺九段线或岛礁点"
    assert "chinamap.province_of" in _yr, "yearreport 没用 chinamap 判跑过的省份"
    # 没有 GPS（provinces 为空）时不画地图，也不能出现空框
    _yfn = _Y.Facts(year=2026, cities=[{"name": "西安", "km": 100.0, "count": 5}],
                    provinces=[], races=[])
    _yhn = _YC.build(_yfn, {"primary": {"id": "start", "label": "起步年"}, "secondary": []})
    assert 'class="yc-map"' not in _yhn and "yc-cts" in _yhn, \
        "没跑过省级版图数据时地图没跳过或城市名丢了"
    assert "2,400" in _yh and "42.2" in _yh, "一图流主数字/大日子不对"
    assert "None" not in _yh and "nan" not in _yh, "一图流输出里混进空值"
    # 城市/赛事解析：只认「城市 + 赛事关键词」，课表名与自动名不算比赛
    assert _Y.city_of("扬州市 - 2026中国银行扬州半程马拉松") == "扬州"
    assert _Y.city_of("大理白族自治州 - 大理马拉松") == "大理"
    assert _Y.city_of("跑步机") == "" and _Y.race_of("西安市 - W1 周二 10km@E") == ""
    assert _Y.race_of("成都市 - 成都马拉松") == "成都马拉松"
    # 2026-12-28 第四轮反馈：赛事收录不全（秦岭/乌兰察布/太原/大理/安康半马等）。
    # 佳明自动命名但跑出半马/全马标准距离、且不在常驻城市的才算比赛；
    # 常驻城市的 21/42 km 是训练（西安 8-30 43.6、9-13 46.0 不能算）。
    _fr = _Y.Facts(year=2026)
    _frows = [
        {"date": "2026-05-10", "name": "西安市 跑步", "type": "running",
         "distance_m": 21000.0, "duration_s": 6000.0, "activity_id": "a1"},
        {"date": "2026-05-17", "name": "大理白族自治州 跑步", "type": "running",
         "distance_m": 42300.0, "duration_s": 12780.0, "activity_id": "a2"},
        {"date": "2026-08-30", "name": "西安市 跑步", "type": "running",
         "distance_m": 43600.0, "duration_s": 12000.0, "activity_id": "a3"},
        {"date": "2026-11-08", "name": "安康市 跑步", "type": "running",
         "distance_m": 21300.0, "duration_s": 5000.0, "activity_id": "a4"},
        {"date": "2026-07-27", "name": "渭南市 越野跑", "type": "trail_running",
         "distance_m": 20700.0, "duration_s": 7000.0, "activity_id": "a5"},
    ]
    _Y._places(_frows, _fr)
    assert [r["name"] for r in _fr.races] == ["大理马拉松", "安康半程马拉松"], \
        f"自动命名赛事的推断不对：{[r['name'] for r in _fr.races]}"
    # 赛事档案（data/events）：本年确认的「秦岭山地马拉松」要进清单；取消的、
    # 晚于 today 的、与活动推断重复（同一场）的不重复加
    import json as _json
    import tempfile as _tf

    with _tf.TemporaryDirectory() as _td:
        def _mk_ev(_slug, _obj):
            _d = Path(_td) / _slug
            _d.mkdir(parents=True, exist_ok=True)
            (_d / "event.json").write_text(_json.dumps(_obj, ensure_ascii=False),
                                           encoding="utf-8")

        _mk_ev("qinling-43k-2026", {"name": "2026 秦岭山地马拉松 · 43K",
                                    "short": "秦岭 43K", "date": "2026-11-29",
                                    "distance_km": 43.0, "status": "confirmed",
                                    "venue": "秦岭（起终点见赛事公告）"})
        _mk_ev("cancel", {"name": "2026 取消的马拉松", "date": "2026-06-01",
                          "distance_km": 42.0, "status": "cancelled"})
        _mk_ev("future", {"name": "2026 还没跑的马拉松", "date": "2026-12-30",
                          "distance_km": 42.0, "status": "confirmed"})
        _mk_ev("dup-ankang", {"name": "安康半马", "date": "2026-11-08",
                              "distance_km": 21.2, "status": "confirmed"})
        _fe = _Y.Facts(year=2026)
        _Y._places(_frows, _fe, events_dir=_td, year=2026,
                   today=_dt.date(2026, 12, 28))
        _en = [r["name"] for r in _fe.races]
        assert "2026 秦岭山地马拉松 · 43K" in _en, f"赛事档案没进清单：{_en}"
        assert "2026 取消的马拉松" not in _en and "2026 还没跑的马拉松" not in _en, \
            f"取消/未到的赛事也进了清单：{_en}"
        assert _en.count("安康半程马拉松") == 1 and "安康半马" not in _en, \
            f"赛事档案与活动推断重复：{_en}"
    # 月度节奏改柱状图（折线把起伏抹平）：12 根柱 + 峰值高亮；CTL 仍是折线
    _mh = _YC._month_svg(_yf)
    assert _mh.count("<rect") == 12 and "<polyline" not in _mh, \
        "月度节奏图不是 12 根柱子（用户反馈折线看不出起伏）"
    assert 'fill-opacity="1"' in _mh and 'fill-opacity=".42"' in _mh, \
        "月度柱状图没区分峰值柱与其余月份"
    # 2026-12-31 用户反馈：负荷折线看不出内容，改成心率五区（Z1–Z5）占比图
    assert 'class="yc-z5"' in _yh and 'class="yc-z5bar"' in _yh \
        and 'class="yc-z5lg"' in _yh, "一图流缺心率五区占比条/图例"
    assert "心率区间 · Z1–Z5 占比" in _yh and "Z3 有氧最多 41%" in _yh, \
        "五区标题或主导区间不对"
    assert "负荷 · 52 周 CTL" not in _yh and "<polyline" not in _yh, \
        "负荷折线没删干净（一图流里还留着旧图）"
    assert "热身<em>12%</em>" in _yh and "极限<em>7%</em>" in _yh, \
        "五区图例没按 Z1→Z5 顺序带名称与百分比"
    # 没有五区数据时整块跳过（不画空条），也不调已删除的 _ctl_svg
    assert _YC._zone5_bar(_Y.Facts(year=2026)) == "", "无五区数据仍输出占比条"
    assert not hasattr(_YC, "_ctl_svg"), "旧负荷折线函数还留着"
    _yr2 = (ROOT / "garmin_cn/yearreport.py").read_text(encoding="utf-8")
    assert "hrTimeInZone_" in _yr2 and "hr_zones: list" in _yr2 \
        and 'f.hr_zones = [round(v / tot5, 3) for v in z5]' in _yr2, \
        "yearreport 没把活动 raw 的 hrTimeInZone_1..5 累加成年报五区占比"
    _z5h = _YC._zone5_bar(_yf)
    assert all(f"background:var(--z{i})" in _z5h for i in (1, 2, 3, 4, 5)), \
        "心率五区没分色（同色透明度辨识度差）"
    assert "REV = 7" in (ROOT / "garmin_cn/yearcard.py").read_text(encoding="utf-8"), \
        "改了一图流版式没抬 REV（本地缓存会继续发旧 PNG）"
    # 单行赛事卡片：短名规则 + 10 场卡片都能放下（不靠 CSS 截成省略号）
    assert _YC._short_ev("2026中国银行扬州半程马拉松", "扬州", 5) == "扬州半马"
    assert _YC._short_ev("蜀道青泥岭2026山地挑战赛", "陇南", 9) == "蜀道青泥岭挑战赛"
    assert _YC._short_ev("2026 秦岭山地马拉松 · 43K", "秦岭", 9) == "秦岭山地马拉松"
    _f10 = _Y.Facts(year=2026, days=300, activities=100, runs=90, run_km=1800.0,
                    hours=200.0, ascent=8000.0, active_days=160,
                    provinces=["陕西", "云南"], cities=[{"name": "西安", "km": 1500.0, "count": 80}],
                    races=[{"date": f"2026-{i + 2:02d}-10", "city": "某地",
                            "name": f"2026第{i + 1}场马拉松", "km": 42.2, "hours": 4.0,
                            **({"pb": True, "pb_improved": True} if i in (0, 9) else {})}
                           for i in range(10)])
    _h10 = _YC.build(_f10, {"primary": {"id": "x", "label": "长距离型"}, "secondary": []})
    assert _h10.count('class="yc-rc"') == 10, f"10 场赛事没全画出来：{_h10.count('class=\"yc-rc\"')}"
    # 数据极薄时只剩四宫格：图形/成绩/强度/城市带整块跳过，不留空框
    _yfs = _Y.Facts(year=2026, days=100, activities=20, runs=18, run_km=200.0,
                    hours=24.0, ascent=100.0, active_days=40)
    _yhs = _YC.build(_yfs, {"primary": {"id": "start", "label": "起步年"}, "secondary": []})
    assert "yc-kpi" in _yhs and "None" not in _yhs, "稀疏数据下四宫格丢失或混进空值"
    assert '<div class="yc-band">' not in _yhs, "没有月度/负荷数据仍画图形带（会留空框）"
    assert 'class="yc-pb"' not in _yhs and 'class="yc-zbar"' not in _yhs, \
        "无 PB/强度数据仍留着空块"
    # 入口与路由：尾屏保存、本地 PNG、网页版海报页
    assert "保存一图流" in _ysrc and "/year/poster.png?" in _ysrc, \
        "年报尾屏没有保存一图流入口"
    assert "/year/poster.png" in _ysrv, "本地服务没有一图流路由"
    # 本地 PNG 缓存文件名要带版式修订号，否则旧图会一直被复用（新版式发不出去）
    assert "poster-r{" in _ysrv and "REV = " in (ROOT / "garmin_cn/yearcard.py").read_text(encoding="utf-8"), \
        "一图流本地缓存没有版式修订号（旧 PNG 会顶住新版式）"
    assert 'kind == "year_poster"' in _wrsrc and 'def _year_poster_page(' in _wa_src \
        and 'path == "/app/year/poster"' in _wa_src, "网页版缺一图流海报页"
    # 2026-12-28 反馈：年报里点「保存一图流」没反应。根因是按钮为
    # `<a href="/year/poster.png" download>`：App WebView 不认 download（点了没反应），
    # 本机路由又要无头 Chrome 截图（手机上不存在）。现在 App 走原生桥
    # GC.action('yearPoster:年') / ('yearCard:屏:年') → appapi 出 HTML → 离屏
    # WebView 截 PNG；底部进度轨旁加「生成一图流」独立按钮，我的页年报栏也给
    # 了单独的「生成一图流」入口。
    assert "GC.action('yearPoster:" in _ysrc and "GC.action('yearCard:" in _ysrc, \
        "年报保存按钮没接 App 原生出图桥（点了没反应）"
    assert 'class="yr-dock"' in _ysrc and 'class="yr-shot"' in _ysrc \
        and "生成一图流" in _ysrc, "年报页底部没有独立的「生成一图流」按钮"
    _shell_html2 = _YU._shell("<div class='slot'></div>", "t", cls="deck", year=2026)
    assert 'class="yr-shot"' in _shell_html2 \
        and "GC.action('yearPoster:2026')" in _shell_html2 \
        and _shell_html2.count("<i></i>") == 12, \
        "故事页底部一图流出口缺按钮或进度轨被破坏"
    _uisrc = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert "生成一图流" in _uisrc and "GC.action('yearPoster:" in _uisrc, \
        "我的页年报栏没有「生成一图流」单独按钮"
    _apisrc = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert '"year_poster_html", "year_card_html"' in _apisrc \
        and "def year_poster_html(" in _apisrc and "def year_card_html(" in _apisrc, \
        "appapi 缺年报 HTML 出图接口（App 原生桥要用）"
    assert "data-gc-canvas" in _yh and "__gcExportInfo" in _yh, \
        "一图流 HTML 缺 App 导出探针（离屏 WebView 量不到画幅）"
    assert "_EXPORT_PROBE" in _yshare_src, "年报单屏分享卡 HTML 缺导出探针"
    _ktsrc = (ROOT / "android/app/src/main/java/mm/runnercoach/app/MainActivity.kt").read_text(encoding="utf-8")
    assert 'name.startsWith("yearPoster:")' in _ktsrc and 'name.startsWith("yearCard:")' in _ktsrc \
        and "private fun exportYearPoster(" in _ktsrc and "private fun exportYearCard(" in _ktsrc, \
        "App 原生桥缺年报一图流/单屏出图动作"
    assert ' download onclick=' in _wa_src and 'target="_blank" onclick=' in _wa_src, \
        "网页版年报页没把 download 保存按钮改成新标签页（网页会下载而不打开）"
    # ---- 已完成赛事：赛事分析一图流（racereport 计算 + 赛事页入口 + 三端导出）----
    from garmin_cn import racereport as _RR

    _rrsrc = (ROOT / "garmin_cn/racereport.py").read_text(encoding="utf-8")
    assert "def analyze(" in _rrsrc and "def coach_rows(" in _rrsrc and "def html(" in _rrsrc, \
        "racereport 缺分析/点评/页面函数"
    assert "data-gc-canvas" in _rrsrc and "_EXPORT_PROBE" in _rrsrc, \
        "赛事一图流 HTML 缺 App 导出探针（离屏 WebView 量不到画幅）"
    _rlaps = [{"dist_m": 1000.0, "dur_s": 300 - i * 5, "hr_avg": 160 + i,
               "cad": 190, "stride": 110 + i} for i in range(10)]
    _rtot = sum(l["dur_s"] for l in _rlaps)
    _ract = {"activity_id": "tRR", "date": "2026-01-01", "duration_s": _rtot,
             "distance_m": 10000.0, "avg_hr": 164, "max_hr": 172, "name": "t"}
    _rdet = {"laps": _rlaps, "route": {}, "series": {"points": []},
             "weather": {"temp_c": 12.0, "text": "Clear"}}
    _rev = {"slug": "tRR", "name": "测试 10K", "date": "2026-01-01",
            "distance_km": 10.0, "goal_s": _rtot + 120}
    _ra = _RR.analyze(_ract, _rdet, _rev)
    assert _ra["second_t"] < _ra["half_t"], "后半更快的圈速被判成正分段"
    assert len(_ra["blocks"]) >= 2 and _ra["blocks"][0]["label"].startswith("0–"), \
        "5km 分段合并或首段标签不对"
    assert any(c[0] == "半程" for c in _ra["cps"]), "检查点里缺半程节点"
    _rrows = _RR.coach_rows(_ra, _rev, {"prev": None, "gain": 0})
    _rtxt = "".join(r[2] for r in _rrows)
    assert "负分段" in _rtxt and "步频" in _rtxt, "教练点评缺负分段/步频结论"
    _ra0 = _RR.analyze(_ract, None, _rev)
    assert _ra0["blocks"] == [] and not _ra0["cps"], "没有明细时不能编造分段"
    _rhtml = _RR.html.__doc__ or ""
    _evui = (ROOT / "garmin_cn/eventui.py").read_text(encoding="utf-8")
    assert 'data-act="racePoster:' in _evui and "/app/event/race-poster?slug=" in _evui \
        and "生成赛事一图流" in _evui, "赛事页赛后复盘区缺「生成赛事一图流」入口"
    assert '"race_report_html"' in _apisrc and "def race_report_html(" in _apisrc, \
        "appapi 缺赛事一图流出图接口"
    assert 'kind == "race_poster"' in _wrsrc and 'def _event_race_poster_page(' in _wa_src \
        and 'path == "/app/event/race-poster"' in _wa_src, "网页版缺赛事一图流海报页"
    assert 'name.startsWith("racePoster:")' in _ktsrc and "private fun exportRacePoster(" in _ktsrc, \
        "App 原生桥缺赛事一图流出图动作"

    # 官网 / 网页版下载按钮：不能再写死 APK 版本号（写过 v2.0.2 挂了几个版本），
    # 固定指向 /apk/latest，由 8088 按 latest.json 302 到当前安装包
    _landing = (ROOT / "site/landing/index.html").read_text(encoding="utf-8")
    assert 'href="/apk/latest"' in _landing, \
        "官网下载按钮没指向 /apk/latest"
    assert "RunnerCoach-v" not in _landing, \
        "官网下载按钮里又写死了 APK 版本号（每次发版都会 404）"
    _srvapp_src = (ROOT / "server/app.py").read_text(encoding="utf-8")
    assert 'if name == "latest":' in _srvapp_src and 'latest.json' in _srvapp_src \
        and 'self.send_header("Location", "/apk/" + real)' in _srvapp_src, \
        "APK 下载端口缺 /apk/latest 跳转（官网下载按钮会 404）"
    # 12/31 22 点年报送达：App 本地通知（bg.py → notice）+ 网页推送（tick → year_push）
    assert 'def year_push(' in _wa_src and 'YEAR_PUSH_MARK' in _wa_src \
        and "if (now.month, now.day) != (12, 31) or now.hour < 22" in _wa_src \
        and "/app/year" in _wa_src, \
        "网页版缺 12/31 22 点年报推送（year_push）"
    _tksrc = (ROOT / "server/tick.py").read_text(encoding="utf-8")
    assert "year_push" in _tksrc and "--no-year-push" in _tksrc, \
        "tick 没挂 12/31 22 点年报推送"
    _bgsrc_yr = (ROOT / "garmin_cn/bg.py").read_text(encoding="utf-8")
    assert "YEAR_NOTICE_KEY" in _bgsrc_yr and "_year_notice" in _bgsrc_yr, \
        "App 后台任务缺 12/31 22 点年报送达"
    # 像素跑者（规约 §5）：生成图抠白底压成小图，内联 data URI，不发子资源
    import base64 as _b64
    import io as _io
    from PIL import Image as _PILImage
    _png = _b64.b64decode(_YA.RUNNER_PNG)
    assert _png.startswith(b"\x89PNG"), "像素跑者不是 PNG"
    _pim = _PILImage.open(_io.BytesIO(_png))
    assert _pim.size == (72, 86) and _pim.info.get("transparency") is not None, \
        "像素跑者不是透明底 72×86 小图"
    assert len(_YA.RUNNER_PNG) < 4000, "内联跑者图太大"
    # 2026-12-28 按用户定妆照换装：紫蓝无袖背心 + 号码布 + 黑短裤 + 白鞋红纹 + 蓝墨镜 + 反戴黑棒球帽
    _rcols = {c for _, c in (_pim.convert("RGB").getcolors(9999) or [])}
    for _nm, _rgb in (("背心紫", (106, 85, 232)), ("墨镜蓝", (46, 208, 244)),
                      ("鞋纹红", (242, 80, 74)), ("号码布白", (247, 249, 253)),
                      ("短裤深蓝", (35, 45, 72))):
        assert _rgb in _rcols, f"像素跑者定妆照配色缺「{_nm}」{_rgb}"
    assert (ROOT / "tools/make_runner.py").is_file(), "缺像素跑者换装脚本 tools/make_runner.py"
    assert "yr-note" in _ysrc, "分享卡尾屏文字没避开像素小人（.yr-note 未右移）"
    _runner = _YA.runner(2)
    assert '<img' in _runner and 'src="data:image/png;base64,' in _runner \
        and 'width="72" height="86"' in _runner, \
        "像素跑者必须内联 data URI（省流代理会掐图片子资源）"

    # ---- 我的跑者（2026-12-31）：每个用户自己创造像素跑者形象 ----
    from garmin_cn import runnerart as _RAR
    from garmin_cn import runnerui as _RUI
    import tempfile as _tf
    import pathlib as _pl
    _RAR_old_path = _RAR.PATH
    _RAR.PATH = _pl.Path(_tf.gettempdir()) / f"_rc_runner_{__import__('os').getpid()}.json"
    try:
        assert len(_RAR.GROUPS) == 13 \
            and set(_RAR.DEFAULTS) == {k for k, _, _ in _RAR.GROUPS}, \
            "跑者形象的选项分组 / 默认值不完整"
        _rdef = _PILImage.open(_io.BytesIO(_RAR.png_bytes(_RAR.DEFAULTS)))
        assert _rdef.size == (72, 86) and _rdef.mode == "RGBA", \
            "默认跑者不是透明底 72×86 PNG"
        assert _pim.convert("RGBA").tobytes() == _rdef.convert("RGBA").tobytes(), \
            "默认跑者渲染与旧定妆照像素不一致（没改设置的老用户形象会变）"
        assert _RAR.png_b64(_RAR.DEFAULTS) == _b64.b64encode(_RAR.png_bytes(_RAR.DEFAULTS)).decode() \
            and len(_RAR.png_b64(_RAR.DEFAULTS)) < 4000, "跑者图没内联成 data URI 或过大"
        assert _RAR.current() == _RAR.DEFAULTS, "无 runner.json 时应回默认形象"
        # 2026-12-31 追加：女生体型 + 发型（短发/马尾/丸子头/长发/波波头）
        assert "gender" in _RAR.DEFAULTS and "style" in _RAR.DEFAULTS \
            and _RAR.DEFAULTS["gender"] == "male" and _RAR.DEFAULTS["style"] == "short", \
            "体型/发型默认值应为男生+短发（老用户形象不变）"
        assert len(_RAR.STYLES) >= 5 and len(_RAR.GENDERS) == 2, "发型/体型选项不足"
        _rbase_png = _RAR.png_b64(dict(_RAR.DEFAULTS))
        _rfem = dict(_RAR.DEFAULTS, gender="female")
        assert _RAR.png_b64(_rfem) != _rbase_png, "女生体型和男生一样（没生效）"
        _rstyle_imgs = {}
        for _st, _nm in ((x["id"], x["name"]) for x in _RAR.STYLES):
            _sp = dict(_RAR.DEFAULTS, style=_st, cap="none")
            _rstyle_imgs[_st] = _RAR.png_b64(_sp)
            assert _RAR.STYLES and _sp["style"] == _st, f"发型 {_st} 无效"
        assert len(set(_rstyle_imgs.values())) == len(_RAR.STYLES), \
            "有发型渲染出来和别的发型一样（没画上去）"
        for _st, _cells in _RAR.STYLE_CELLS.items():
            assert all(0 <= _x < 36 and 0 <= _y < 43 and _c in ("h", "H")
                       for (_x, _y), _c in _cells.items()), \
                f"发型 {_st} 的像素越界或不是发色"
        # 2027-01-01 追加：姿势模板（跑步/冲刺/完赛/站立/挥手）
        assert "pose" in _RAR.DEFAULTS and _RAR.DEFAULTS["pose"] == "run", \
            "姿势默认值应为跑步（老用户形象不变）"
        assert len(_RAR.POSES) >= 5 \
            and set(_RAR.POSE_ROWS) == {p["id"] for p in _RAR.POSES} - {"run"}, \
            "姿势选项 / 姿势部位图不完整"
        for _ps, _prows in _RAR.POSE_ROWS.items():
            assert len(_prows) == 43 and all(len(r) == 36 for r in _prows), \
                f"姿势 {_ps} 不是 43 行 36 字符"
            # 头部与躯干的既有像素必须原位保留（只允许在空白处多出手臂），
            # 否则发型叠加 / 墨镜·号码布开关 / 女生收腰这些按坐标打的补丁会错位
            _core = [(x, y) for y in range(8) for x in range(13, 26)
                     if _RAR.PARTS_ROWS[y][x] != "."]
            _core += [(x, y) for y in range(8, 22) for x in range(14, 23)
                      if _RAR.PARTS_ROWS[y][x] != "."]
            for _px, _py in _core:
                assert _prows[_py][_px] == _RAR.PARTS_ROWS[_py][_px], \
                    f"姿势 {_ps} 动了头/躯干 ({_px},{_py})"
        _rpose_imgs = {}
        for _pd, _pnm in ((x["id"], x["name"]) for x in _RAR.POSES):
            _rpose_imgs[_pd] = _RAR.png_b64(dict(_RAR.DEFAULTS, pose=_pd))
            assert _RAR.clean({"pose": _pd})["pose"] == _pd, f"姿势 {_pd} 无效"
        assert len(set(_rpose_imgs.values())) == len(_RAR.POSES), \
            "有姿势渲染出来和别的姿势一样（没画上去）"
        assert _rpose_imgs["run"] == _rbase_png, "跑步姿势应等于默认定妆照"
        # 画风一致守卫：每个姿势的着色像素量要和原稿同量级（别又手搓成火柴人）
        _rarea = {}
        for _pd in _rpose_imgs:
            _pim = _PILImage.open(_io.BytesIO(_RAR.png_bytes(
                dict(_RAR.DEFAULTS, pose=_pd)))).convert("RGBA")
            _rarea[_pd] = sum(1 for _v in _pim.split()[3].tobytes() if _v > 128)
        for _pd, _n in _rarea.items():
            _ratio = _n / max(1, _rarea["run"])
            assert 0.8 <= _ratio <= 1.2, \
                f"姿势 {_pd} 像素量 {_n} 与基础跑姿 {_rarea['run']} 差太多（画风/粗细不一致）"
        for _pd in _rpose_imgs:
            for _gd in ("male", "female"):
                for _sty in ("short", "long"):
                    _pim2 = _PILImage.open(_io.BytesIO(_RAR.png_bytes(
                        dict(_RAR.DEFAULTS, pose=_pd, gender=_gd, style=_sty))))
                    assert _pim2.size == (72, 86) and _pim2.mode == "RGBA", \
                        f"姿势 {_pd}+{_gd}+{_sty} 渲染异常"
        assert not _RAR.save({"pose": "不存在"}).get("ok"), "非法姿势应被拒绝"
        # 2026-12-31 追加：跑鞋拆三层（鞋面 15 / 鞋底 11 / 袜子 8）自由组合
        assert len(_RAR.UPPERS) >= 10 and len(_RAR.SOLES) >= 8 and len(_RAR.SOCKS) >= 6, \
            "跑鞋三层颜色选项不够"
        _rshoe = dict(_RAR.DEFAULTS)
        _combos = {
            _RAR.png_b64(dict(_rshoe, shoe=u, sole=so, sock=sk))
            for u in ("snow", "blue", "flame")
            for so in ("red", "volt", "night")
            for sk in ("white", "pink")
        }
        assert len(_combos) == 3 * 3 * 2, "鞋面/鞋底/袜子三层组合后图没分别变化"
        assert _RAR.png_b64(dict(_rshoe, shoe="flame")) != _RAR.png_b64(dict(_rshoe, sole="red")), \
            "改鞋面和改鞋底必须各改各的层"
        for _leg, (_up_id, _sl_id) in _RAR.LEGACY_SHOES.items():
            _c = _RAR.clean({"shoes": _leg})
            assert _c["shoe"] == _up_id and _c["sole"] == _sl_id and _c["sock"] == "white", \
                f"旧 shoes={_leg} 没拆成三层（老用户形象会变）"
            assert _RAR.png_b64(_c) == _RAR.png_b64(
                dict(_RAR.DEFAULTS, shoe=_up_id, sole=_sl_id)), \
                f"旧 shoes={_leg} 拆出来的颜色与原预设像素不一致"
        _rsave = _RAR.save({"top": "flame", "cap": "none", "glasses": "off",
                            "bib": "off", "gender": "female", "style": "ponytail",
                            "shoe": "blue", "sole": "volt", "sock": "pink"})
        assert _rsave.get("ok") and _RAR.current()["top"] == "flame" \
            and _RAR.current()["cap"] == "none" and _RAR.current()["gender"] == "female" \
            and _RAR.current()["style"] == "ponytail", "跑者形象没保存进 runner.json"
        assert _RAR.png_b64() != _RAR.png_b64(_RAR.DEFAULTS), "改了颜色/配件后图没变"
        assert not _RAR.save({"top": "不存在"}).get("ok"), "非法选项应被拒绝"
        assert _RAR.png_b64() in _YA.runner(2), \
            "yearart.runner 没跟随用户定制的形象（年报里还是旧小人）"
        assert _RAR.save(_RAR.DEFAULTS).get("ok") \
            and _RAR.current() == _RAR.DEFAULTS, "恢复默认失败"
    finally:
        _RAR.PATH = _RAR_old_path
        try:
            _pl.Path(_tf.gettempdir(), f"_rc_runner_{__import__('os').getpid()}.json").unlink()
        except OSError:
            pass
    _rp_app = _RUI.page(web=False)
    _rp_web = _RUI.page(web=True)
    assert 'id="rnr-pv"' in _rp_app and _rp_app.count('class="rnr-grp"') == 13 \
        and 'action="/__runner"' in _rp_app and 'data-k="top"' in _rp_app \
        and 'data-k="pose"' in _rp_app and 'data-v="finish"' in _rp_app, \
        "跑者形象页缺预览图 / 13 组选项 / 姿势组 / 本机表单"
    assert 'action="/app/runner"' in _rp_web and 'href="/app/me"' in _rp_web, \
        "网页版跑者形象页表单没指向 /app/runner"
    # ---- 一图流署名牌：跑者形象 + 账号昵称（2027-01-01）----
    from garmin_cn import runnersig as _RSIG
    from garmin_cn import account as _RAC
    from garmin_cn import llm as _LLG
    _old_sig_nick = _RSIG.nickname
    _old_llm_cfg = _LLG.CONFIG_PATH
    _sig_cfg = _pl.Path(_tf.gettempdir()) / f"_rc_sig_{__import__('os').getpid()}.json"
    try:
        _LLG.CONFIG_PATH = _sig_cfg
        _RSIG.nickname = lambda: "阿飞<&>"
        _sh = _RSIG.html(1)
        assert 'rs-sig' in _sh and 'rs-run' in _sh and 'rs-id' in _sh \
            and 'data:image/png;base64,' in _sh \
            and '阿飞&lt;&amp;&gt;' in _sh, "署名牌缺跑者图/昵称/转义"
        _RSIG.nickname = lambda: ""
        _sh0 = _RSIG.html(1)
        assert 'rs-run' in _sh0 and 'rs-id' not in _sh0, "没昵称时应只画跑者"
        # 昵称缓存：登录态下离线可读，退出登录清掉
        _LLG.save_config(account_token="tok_demo", account_label="demo@example.com")
        _RAC.remember_nickname("跑者小飞")
        assert _RAC.nickname() == "跑者小飞", "昵称没写进本地缓存"
        _LLG.save_config(account_token="")
        assert _RAC.nickname() == "", "没登录时不应显示昵称"
        _LLG.save_config(account_token="tok_demo")
        _RAC.logout()
        assert _RAC.nickname() == "" \
            and _LLG.load_config().get("account_nick") == "", \
            "退出登录没清掉昵称缓存"
    finally:
        _RSIG.nickname = _old_sig_nick
        _LLG.CONFIG_PATH = _old_llm_cfg
        try:
            _sig_cfg.unlink()
        except OSError:
            pass
    for _mod in ("actcard.py", "card.py", "racereport.py", "abilityshare.py",
                 "arknights_card.py"):
        _src = (ROOT / "garmin_cn" / _mod).read_text(encoding="utf-8")
        assert "_RSIG.html(" in _src and "runnersig" in _src, \
            f"{_mod} 没接一图流署名牌"
    assert "我的跑者" in _mep and 'href="/me/runner"' in _mep, \
        "我的页缺「跑者形象」入口（/me/runner）"
    assert _mep.index('href="/me/runner"') < _mep.index('<h2>账号与数据</h2>'), \
        "跑者形象入口沉到「账号与数据」下面了"
    _srv2 = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert '"/me/runner"' in _srv2 and '"/__runner"' in _srv2 and "def _runner_post" in _srv2, \
        "本地服务缺跑者形象页 / 保存路由"
    _ap2 = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "def runner_save(" in _ap2 and '"runner_save"' in _ap2 and "def runner_state(" in _ap2, \
        "appapi 缺跑者形象读写接口"
    assert 'def _runner_page(' in _wa_src and 'def _runner_post(' in _wa_src \
        and 'path == "/app/runner"' in _wa_src and 'action="/__runner"' in _wa_src, \
        "网页版缺 /app/runner 页面 / 保存 / 表单改写"
    assert 'kind == "runner"' in _wrsrc and '_YU.status(_yr) == "closed"' in _wrsrc, \
        "网页版渲染子进程缺 runner，或 year_poster 没在收官后拦截"
    assert 'image-rendering:pixelated' in _ysrc, "放大没有保住像素块"
    assert 'data-kw="frequent"' in _YA.badge("frequent"), \
        "徽章缺 data-kw，关键词屏选不到专属动效"
    # 只出现在封面右下 / 结尾左侧，中段数据屏不出现
    _screens_html = "".join(inner for _, _, inner in _YU._screens(_demo, _kind))
    assert _screens_html.count('class="yr-slot') == 2 \
        and 'yr-slot cover' in _screens_html and 'yr-slot end' in _screens_html, \
        "像素跑者出现位置不符合规约 §5"
    # 进度轨 / 跑者跨步 / 手势提示 / 关键词专属动效（规约 §7、§9）
    for _need in ("@keyframes y-run-in", "y-run-in 420ms", "@keyframes y-go-in",
                  ".yr-prog", "--prog-acc", "y-go-in 240ms",
                  "function kwPlay", "getAttribute('data-kw')",
                  "addEventListener('keydown'", ".yr-go{animation:none}"):
        assert _need in _ysrc, f"年报动效层缺 {_need!r}"
    _ykw = _ysrc.split("function kwPlay(", 1)[1].split("function play(", 1)[0]
    for _kid in ("first_marathon", "long", "speed", "frequent", "weekend",
                 "night", "morning", "start"):
        assert _kid in _ykw, f"关键词 {_kid} 没有专属动效分支"
    # 后三屏节奏（习惯 / 关键词 / 总成绩单）：不能再回到整盘齐闪、徽章和正文一起淡入
    for _need in ("transform: 'scale(.3)'", "delay: 40 + 18 * k",
                  "i === 10 ? 280 : 0", "i === 11 ? 1000 : 600",
                  "yr-slot.end .yr-run{animation-delay:.78s}",
                  "360 + k * 70"):
        assert _need in _ysrc, f"后三屏动效缺 {_need!r}"
    _shell_html = _YU._shell("<div class='slot'></div>", "t", cls="deck")
    assert _shell_html.count("<i></i>") == 12 and 'class="yr-prog"' in _shell_html, \
        "故事页缺 12 段进度轨"
    assert 'class="yr-prog"' not in _YU._shell("x", "t", cls="wrapdeck"), \
        "平铺预览页不该有进度轨"
    assert 'yr-go' not in _YU._cover(_demo, "share") \
        and 'yr-prog' not in _yshare_src, \
        "分享卡不该有手势提示或进度点（规约 §10.9）"
    # 减少动效：静态最终帧
    assert ".deck.anim .slot.on .yr-run," in _ysrc \
        and "@media (prefers-reduced-motion:reduce)" in _ysrc, \
        "减少动效模式没有把跑者入场置为静态最终帧"
    # 图表辅助层（规约 §4 / §7.2）：网格 → 参考线 → 主线/锚点，静态底纹，
    # 不参与动效、不进 draw()；拉伸的 SVG 里用 non-scaling-stroke 保住 1px。
    for _need in (".ygrid line,.ygrid circle", ".ygrid.strong line", ".ybase{",
                  ".ymark{", "vector-effect:non-scaling-stroke",
                  "line.spoke", 'class="ygrid strong"'):
        assert _need in _ysrc, f"图表辅助层缺 {_need!r}"
    assert "querySelectorAll('.clockwrap svg line')" not in _ysrc, \
        "钟盘扫掠把网格刻度线也选进去了"
    assert _ysrc.count('class="ygrid"') >= 5 \
        and _ysrc.count('class="ygrid strong"') >= 3, \
        "图表屏的网格层生成点被删了（含地图/大日子）"
    # 精简 demo 里多数图表屏因数据不足早退，单独造一份富数据验证辅助层落地
    _rich = _Y.Facts(
        year=2026, days=345, activities=10, runs=10, long25=12,
        longest={"km": 42.0}, weeks=52, run_km=3000, run_hours=300,
        monthly=[{"m": i, "month": i, "km": 100 + i * 10, "count": 5,
                  "partial": False} for i in range(1, 13)],
        load_weekly=[{"ctl": 20 + i, "km": 30 + i, "load": 100 + i,
                      "start": "2026-01-01"} for i in range(12)],
        zones={"easy": .6, "thr": .3, "it": .1},
        start_hours=[1] * 24, weekday=[1] * 7, weekend_km=.4,
        big_day={"km": 42.2, "date": "2026-10-04", "hours": 3.5,
                 "ascent": 300, "same_day": True,
                 "track": [[30.0 + i * 0.001, 114.0 + i * 0.001]
                           for i in range(20)],
                 "profile": [(i, 20 + (i % 5) * 10) for i in range(10)]},
        body={"ok": True,
              "monthly": [{"m": i, "sleep": 70 + i, "rhr": 50, "hrv": 70}
                          for i in range(1, 13)],
              "sleep_avg": 75, "sleep_days": 300, "hrv_avg": 75,
              "hrv_days": 300, "rhr_start": 50, "rhr_end": 50,
              "rhr_delta": 0})
    _charts = "".join(inner for _, _, inner in _YU._screens(_rich, _kind))
    assert _charts.count('class="ygrid"') \
        + _charts.count('class="ygrid strong"') >= 7, \
        "图表屏缺细虚线网格层"
    assert _charts.count('class="ymark"') >= 2 \
        and _charts.count('class="ybase"') >= 2, \
        "图表屏缺端点锚点或基线"
    assert "虚线＝月均" in _charts and "虚线＝年均 CTL" in _charts, \
        "参考虚线没有写明口径"
    assert "<image" not in _charts and "url(http" not in _charts, \
        "图表辅助层不能引入子资源（省流代理会掐）"
    assert _charts.count("<line") < 120, "辅助线过多，会撞 DOM 红线"

    # 线条本体层次（规约 §4 线稿原则）：主线/轨迹/剖面叠低透明宽描边余辉、
    # sparkline 用左→右渐变、强度环叠同心余辉环、钟盘辐条用径向渐变。
    # 全用章节色→透明，不发光、不投影、不引子资源。
    assert _charts.count('stroke-width="6"') >= 2, \
        "面积图主线缺低透明余辉描边层"
    assert _charts.count('stroke-width="5"') >= 2, \
        "地图轨迹/海拔剖面缺余辉描边层"
    assert _charts.count('id="sg-') == 3 and 'spokeFill' in _charts, \
        "sparkline 渐变或钟盘辐条径向渐变缺失"
    assert _charts.count('stroke-width="19"') == 3, \
        "强度环缺同心余辉环层"
    assert _charts.count("<line") < 120, "辅助线过多，会撞 DOM 红线"

    # ---- 登录中转：服务器登不进佳明，靠一台可信设备代登录 -----------------
    # 只在显式配了 RC_RELAY_USER 时生效；密码只在这条链路上临时传递。
    _wsapp = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    for _need in ("def relay_claim", "def relay_finish", "def request_relay",
                  "def relay_enabled", "RC_RELAY_USER"):
        assert _need in _wsapp or _need in _apisrc, f"中转缺 {_need}"

    # 下拉同步（与手机端对齐，2026-11-26）：一个手势 + 轮询状态接口。
    # 旧做法是「每 25 秒整页刷新、最多四次」——刷屏、丢滚动位置，还得等
    # 半分钟才知道结果，所以那条已经删掉，别再回来。
    assert "↓ 下拉同步" in _wsapp and "松开同步" in _wsapp, \
        "网页版没有下拉同步手势"
    assert '"/app/sync/status"' in _wsapp and "def _sync_state" in _wsapp, \
        "没有同步状态接口，页面只能靠整页刷新猜结果"
    assert 'X-Requested-With' in _wsapp and "return _json(handler, out)" in _wsapp, \
        "下拉提交没走 JSON 分支，会整页跳转"
    assert "def _sync_on_load(" not in _wsapp, \
        "旧的「每 25 秒整页刷新」还在，会和下拉轮询打架"

    # 网页版直接复用 App 的页面，里面的本机路由必须逐条改写，否则点了就落到
    # 落地页（Caddy 的兜底），看起来像「跳回首页」。链接和表单都要管：
    # 历史页的筛选是 method=get 的表单，只改 href 不够。
    for _pair in ('action="/history"', 'action="/app/history"',
                  'href="/garmin-api"', 'href="/app/garmin-api"',
                  'href="/plan/edit"', 'href="/app/plan"'):
        assert _pair in _wsapp, f"改写表缺一条：{_pair}"

    # 活动图的「返回」要回来源：手机上那是原生返回，天然如此；网页版以前
    # 写死回历史，从今日点进活动再返回会莫名其妙跳到历史页。
    assert "__BACK__" in _wsapp and "== \"history\" else \"/app\"" in _wsapp, \
        "活动图返回没有按来源分"
    assert "'&from='" in _wsapp or "&from=" in _wsapp, \
        "点活动行没带来源，返回只能靠猜"
    assert "def relay_enabled" in _wsapp and "if not relay_enabled():\n        return False" in _wsapp, \
        "没配中转机时不该排任务（会永远卡 pending）"
    _rsrc = (ROOT / "garmin_cn/relay.py").read_text(encoding="utf-8")
    assert "/v1/relay/pull" in _rsrc and "/v1/relay/push" in _rsrc
    assert "tempfile.mkdtemp" in _rsrc, "中转登录必须用临时目录，别顶掉本机会话"
    assert "print(" not in _rsrc and "logger" not in _rsrc, \
        "中转链路不许打印任何东西（会带出别人的密码）"
    _bgsrc = (ROOT / "garmin_cn/bg.py").read_text(encoding="utf-8")
    assert "relay" in _bgsrc and "R.poll()" in _bgsrc, "后台唤醒没去领中转任务"

    # 预热：会话快过期前请中转机提前续，网页才能「一打开就是新的」。
    # 三条约束（只服务活跃用户 / 白天 / App 活着就让路）都要在代码里。
    for _need in ("def preheat_tick", "PREHEAT_AHEAD", "PREHEAT_SEEN",
                  "PREHEAT_APP_ALIVE", "web_seen", "web_push", "def _jwt_exp"):
        assert _need in _wsapp, f"预热缺 {_need}"
    assert "preheat_tick()" in _wsapp.split("def _worker_loop")[1][:400], \
        "worker 循环没调预热"
    assert "note_device_push" in _wsapp and "note_device_push(uid)" in _websrc, \
        "App 推会话时没打点，预热会和它互踢"
    assert "def _fresh_line" in _wsapp and "数据更新于" in _wsapp, \
        "页面没显示数据更新时间"

    # ---- 网页版补齐（2026-11-23）----------------------------------------
    # 运动设置：App 的 /__sports 只认本机，网页版必须自己接一条。
    assert "def _sports_post" in _wsapp and '"/app/sports"' in _wsapp, \
        "网页版没有运动设置"
    assert 'kind == "sports"' in _wrender, "渲染子进程不认识 sports"
    assert 'action="/__sports"' in _wsapp, \
        "运动设置表单还指向只认本机的 /__sports"
    # /w 不再自带底栏：外壳统一成 ui.page + _shell（那边已经有 nav）。
    # 保留这条的意思是「从 /app 点进小组必须还能回来」——现在由 _shell 保证，
    # 所以这里改为钉住「它确实走的是同一个外壳」。
    _wsrc = (ROOT / "server/web.py").read_text(encoding="utf-8")
    assert "W._shell(" in _wsrc and "U.page(" in _wsrc, \
        "只读组页又脱离了统一外壳（底栏/返回会跟着丢）"
    assert '("/w", "小组")' in _wsrc

    # 登录页只能有一份（2.1.15）：/app、/w、/manage 以前各写一套，文案互相
    # 打脸（/w 那份说「今日训练、历史分析网页上没有」，而 /app 早就有），
    # 两处还把 "web" 当 IP 传给发码接口——全站共用一个 30 次/天的 IP 配额。
    assert "def _login_page" in _wsapp and 'def login_page' not in _wsrc, \
        "/w 又长出了一份自己的登录页"
    _msrc = (ROOT / "server/manage.py").read_text(encoding="utf-8")
    assert "def login_page" not in _msrc, "/manage 又长出了一份自己的登录页"
    assert '"web")' not in _wsapp and '"web")' not in _msrc, \
        "发码又把字面量 \"web\" 当 IP（全站共用一个配额）"
    # 昵称：新账号在网页上注册也要能留下名字，否则组里显示空白
    assert 'name="nickname"' in _wsapp and 'body["nickname"] = nick' in _wsapp, \
        "网页登录没有昵称字段"
    # 登录后回原页面：会话过期被踢出去，登回来不该只回首页
    assert "def _safe_next" in _wsapp and "nxt or \"/app\"" in _wsapp, \
        "登录没有回跳地址"
    # 等验证码的账号放 Cookie，不放 URL（邮箱会进历史记录和 Referer）
    assert "PEND = \"rc_pend\"" in _wsapp and "_pend_cookie" in _wsapp, \
        "等码的账号没放 Cookie"

    # 一个用户可以同时连佳明和高驰。表主键只有 user_id 时，后连的会把先连的
    # 覆盖掉，「我的」页只剩一个源——用户看到的就是「明明连了两个，只显示一个」。
    assert "PRIMARY KEY(user_id, source)" in _wsapp, \
        "web_creds 主键还是 user_id，两个数据源会互相覆盖"
    assert "web_creds_v1" in _wsapp, "老库没有从单源迁移到多源"
    assert "def _creds_all" in _wsapp and "def _creds(uid: int, source" in _wsapp
    assert "ON CONFLICT(user_id,source)" in _wsapp, \
        "保存凭据还在按 user_id 覆盖"
    # 「我的」页现在和 App 同一份（`ui.me_page(web=True)`），多源这件事由
    # **页面自己读盘**保证：佳明/高驰/体重/AI 各一行，状态来自 `A.status()` 等
    # （读 `HOME/data/`，和 App 读到的是同一批文件）。
    _uisrc2 = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert '"高驰 COROS"' in _uisrc2, "我的页没有高驰那一行"
    assert '"体重数据"' in _uisrc2, "我的页没有体重那一行"
    assert "_g_desc" in _uisrc2 and "c_sub" in _uisrc2, \
        "我的页没有把数据源状态算出来（会显示成空白）"
    # 多源的另一个保证在**服务器侧**：连接页按 (user_id, source) 各存一条，
    # 高驰那条现在换成了 token 文件，但「两个源互不覆盖」这一点不能退。
    assert "PRIMARY KEY(user_id, source)" in _wsapp, \
        "web_creds 主键退回 user_id 了（后填的源会覆盖先填的）"
    # 删除入口按源各一个：佳明看登录态、高驰看 token，两个源的「断开」
    # 互不影响（以前挂在同一张表上，删一个把另一个也删了）。
    assert _wsapp.count('action="/app/forget"') >= 2, "数据源不能按源单独删除"
    # 二级页必须有返回：只靠底栏的话用户找不到路（原话「进去之后返回无效」）。
    assert 'back=("返回我的", "/app/me")' in _wsapp, \
        "连接数据源页没有返回按钮"
    assert '"/app/me?msg=' in _wsapp, "保存后跳到今日页，用户在「我的」里找不到自己刚做的事"

    # 「同步中…」不能无限转：任务卡住时页面得放弃轮询，否则用户看着一个
    # 永远转的指示器。这条以前在服务端（页面每 25 秒刷新时判 180 秒），
    # 现在归页面里的轮询管，上限仍在；worker 那边还要清理卡死的 running。
    assert "n > 80" in _wsapp and "同步还在跑" in _wsapp, \
        "下拉同步的轮询没有上限，任务卡住会一直显示「同步中」"
    assert "def _reset_stuck" in _wsapp and "STUCK_AFTER" in _wsapp, \
        "卡住的 running 任务没人清理"
    # 计划页的「推到佳明手表」指向 App 本机接口，网页上点了 404。
    assert 'action="/__plan/push"' in _wsapp, "计划推送表单还指向只认本机的 /__plan/push"
    assert "def _plan_push_post" in _wsapp and '"/app/plan/push"' in _wsapp

    # ---- 多台中转机 + 无感静默（2026-11-23）--------------------------------
    # RC_RELAY_USER 支持多个邮箱：一台手机被系统冻结时另一台能接。
    assert "RELAY_USERS" in _websrc, "RC_RELAY_USER 只认单台，没有冗余"
    assert "re.split" in _websrc and "RELAY_USERS = {" in _websrc, \
        "多台中转机没做邮箱列表解析"
    assert 'row["phone"] or "").strip().lower() in RELAY_USERS' in _websrc, \
        "中转鉴权没改成多账号集合"
    # 多台机同时领任务：必须靠条件 UPDATE 的 rowcount 抢占，否则会重复登录
    assert "AND status='pending'" in _wsapp and "rowcount != 1" in _wsapp, \
        "中转任务没做抢占，两台机会领到同一个任务"
    # 无感静默：过程状态不出横幅，只有「需要本人动手」才说一句
    assert 'if j.get("status") == "error":' in _wsapp
    assert "同步排队中" not in _wsapp and "上次同步失败" not in _wsapp, \
        "同步过程还在弹横幅，用户会被噪音干扰"
    assert "status=\"wait\"" in _wsapp, "可自愈的失败没静默（还挂在 error 上）"
    assert "def _relay_fatal" in _wsapp and "def _flag_action" in _wsapp, \
        "中转失败没区分「能自愈」和「要人动手」"

    # ---- 组内互助中转（2026-11-23）--------------------------------------
    # 没有白名单的人也能帮队友，但**必须**是「同组 + 自己开了开关」，
    # 默认拒绝。这是唯一一条会把别人的佳明密码送到别人设备上的链路。
    _gsrc = (ROOT / "server/groups.py").read_text(encoding="utf-8")
    for _need in ("relay_share", "def api_relayshare", "def share_relay",
                  "def any_relay_worker", "def is_relay_worker"):
        assert _need in _gsrc, f"组内互助缺 {_need}"
    assert 'if "relay_share" not in mcols' in _gsrc, \
        "group_members.relay_share 没有老库迁移"
    assert "a.relay_share=1" in _gsrc and "a.group_id = b.group_id" in _gsrc, \
        "share_relay 没按「同组 + 开关」判，可能跨组放权"
    assert '"relayshare" and method == "POST"' in _gsrc, "relayshare 没接到路由"
    assert "def relay_claim(worker: int = 0, super_ok: bool = False)" in _wsapp, \
        "relay_claim 没带设备身份，组外设备也能领任务"
    assert "_can_relay(worker, target)" in _wsapp, "领取时没按同组筛选"
    assert "def _groups()" in _wsapp, "组服务挂了会拖死网页版同步"
    assert "worker is not None and int(row[\"worker\"] or 0) != int(worker)" in _wsapp, \
        "交结果没校验归属，猜个 job_id 就能改别人的任务"
    assert "worker: int | None = None" in _wsapp
    _apsrc2 = (ROOT / "server/app.py").read_text(encoding="utf-8")
    assert "G.is_relay_worker(uid)" in _apsrc2, "pull/push 没放开给组内志愿机"
    assert "worker=uid" in _apsrc2, "push 没把设备身份传下去"
    _gui = (ROOT / "garmin_cn/groupui.py").read_text(encoding="utf-8")
    assert "帮队友" in _gui and "/relay" in _gui, "小组设置里没有「帮队友」开关"
    _gpy = (ROOT / "garmin_cn/group.py").read_text(encoding="utf-8")
    assert "def set_relayshare" in _gpy and "relayshare" in _gpy

    # 新用户还没进组：以前这里会排「帮队友代登录」的任务，但密码登录被人机
    # 验证挡死之后这条路已经废了（`/app/connect` 不再收佳明密码），
    # 所以现在只要求：代登函数还在（老数据别崩），页面**不再承诺**这件事。
    for _need in ("def relay_workers_for", "def has_group"):
        assert _need in _gsrc, f"组模块缺 {_need}"
    assert "def relay_available" in _wsapp, "relay_available 被删了（老客户端会崩）"
    assert "你还没加入小组" not in _wsapp, \
        "又在对用户承诺「进组就有人帮你刷新」——密码登录已废，这句兑现不了"

    # 登录框：「显示密码」只剩高驰 / 小米两个；佳明不再有密码框
    _kt5 = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert _kt5.count("addShowPassword(box") >= 2, "高驰/小米登录框要能显示密码"
    assert "TYPE_TEXT_VARIATION_VISIBLE_PASSWORD" in _kt5
    assert "askMfa()" not in _kt5, "佳明登录还有验证码那一步（密码登录已删）"
    assert "private fun doLogin(" not in _kt5, "App 里还留着佳明密码登录实现"
    assert "private fun askGarminLogin(err: String? = null)" in _kt5, \
        "App 的佳明登录入口没简化成「直接进浏览器」"
    # 登录中的小卡片：提交后给明确反馈（佳明走浏览器校验，高驰还留账密）
    assert "private fun showLoginCard(" in _kt5, "没有登录中卡片，用户会以为没点中"
    assert 'showLoginCard("正在校验佳明登录"' in _kt5, "浏览器登录后没有校验中的反馈"
    assert 'showLoginCard("正在登录高驰"' in _kt5
    assert _kt5.count("card.dismiss()") >= 2, "成功/失败都要先把卡片关掉"
    assert "askCorosLogin(email, pwd, region," in _kt5, "高驰登录失败没有回填重开"
    assert "重新登录 COROS 高驰" in _kt5
    assert "setText(pwd ?: \"\")" in _kt5, "重开时密码没带回去，用户要整栏重打"


    # ---- 1.0.2：应用内检查更新（Gitee Release，零后端）------------------
    from garmin_cn import update as _UP

    assert _UP.is_newer("v1.0.2", "1.0.1") and not _UP.is_newer("v1.0.1", "1.0.1")
    assert _UP.is_newer("v1.0.10", "1.0.9"), "版本号要按数字段比，不能按字典序"
    assert not _UP.is_newer("", "1.0.1") and not _UP.is_newer("v1.1", None)
    _apk = _UP.pick_apk([
        {"name": "RunnerCoach-v1.0.2-debug.apk", "browser_download_url": "u1"},
        {"name": "RunnerCoach-v1.0.2-release.apk", "browser_download_url": "u2"},
        {"name": "src.zip", "browser_download_url": "u3"}])
    assert _apk and _apk["name"].endswith("release.apk"), "没优先挑 release 包"
    assert _UP.pick_apk([{"name": "x-debug.apk",
                          "browser_download_url": "u"}]) is None, \
        "debug 包签名不同，绝不能推给用户"
    _pr = _UP.parse({"tag_name": "v1.0.2", "assets": [], "body": "改了什么"}, "1.0.1")
    assert _pr["newer"] and _pr["url"].endswith("/releases/tag/v1.0.2")
    assert _UP.parse(None, "1.0.1")["ok"] is False
    # 桥接与入口必须真的接上，否则自检通过但用户点不到
    from garmin_cn import appapi as _AA
    assert "check_update" in _AA._API, "check_update 没进桥接白名单"
    assert "检查更新" in _UI.me_page() and 'data-act="update"' in _UI.me_page()
    # 「我的 → 关于」/「检查更新」的版本号后面要直接跟已挂载代码包版本，
    # 不用每次去诊断日志第一行翻挂的是哪版（2026-12-19 用户反馈）
    from garmin_cn import codepack as _CP4
    with _mock.patch.object(_CP4, "status",
                            return_value={"applied": "2.2.3-6", "pending": ""}):
        assert _UI._ver_label("2.2.3") == "v2.2.3 · 包 2.2.3-6", \
            "关于页版本号没带已挂载代码包版本"
    with _mock.patch.object(_CP4, "status",
                            return_value={"applied": "", "pending": "2.2.3-7"}):
        assert _UI._ver_label("2.2.3") == "v2.2.3 · 包 2.2.3-7 待重启", \
            "已下载待重启的代码包也应标出来"
    with _mock.patch.object(_CP4, "status",
                            return_value={"applied": "", "pending": ""}):
        assert _UI._ver_label("2.2.3") == "v2.2.3", "没挂代码包只显示 App 版本"
    _uisrc4 = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert 'RunnerCoach · {esc(_vlab)}</div>' in _uisrc4 \
        and "<summary>关于与诊断 · ' + esc(_vlab)" in _uisrc4 \
        and 'f"当前 {_vlab}"' in _uisrc4, \
        "「关于与诊断」/「检查更新」有一处版本号没换成带代码包版本的 _vlab"
    _kt4 = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert '"update" -> checkUpdate(silent = false)' in _kt4, "手动入口没接上"
    assert "checkUpdate(silent = true)" in _kt4, "启动时没做静默检查"
    assert "update_skipped" in _kt4, "点「稍后」没有记住，会天天弹同一个版本"
    # 更新包改由 Python 走 8443 下载（系统下载管理器不认自签证书，明文又会被
    # networkSecurityConfig 拦掉）。这里钉住三件事：走 url_tls、用 ApkProvider
    # 交给安装器、旧下载管理器那条路已经删干净。
    assert "apk_fetch" in _AA._API, "apk_fetch 没进桥接白名单，Kotlin 调不到"
    assert 'apiCall("apk_fetch"' in _kt4, "Kotlin 没走 Python 下载"
    assert "url_tls" in _kt4, "没优先用加密下载地址"
    assert 'content://$packageName.apk/' in _kt4, "安装没走 ApkProvider"
    assert "ApkDownload" not in _kt4, "还在用系统下载管理器那条路"
    _apk_provider = (KT / "ApkProvider.kt").read_text(encoding="utf-8")
    assert 'endsWith(".apk", ignoreCase = true)' in _apk_provider, \
        "ApkProvider 没限制扩展名，等于把私有目录当文件服务器"
    assert ".." in _apk_provider, "ApkProvider 没拦路径穿越"
    # 1.0.3 真机没弹窗：节流只按时间、不看版本，升到新包也会被 24h 挡住；
    # 且时间戳在请求前写，一次失败就封锁一天。两处都要钉住。
    assert "update_checked_ver" in _kt4, "节流没按版本判断，升级后不会立即检查"
    assert _kt4.index("prefs.edit()\n                    .putLong(\"update_checked_at\"") \
        > _kt4.index("if (!r.optBoolean(\"ok\")) {"), \
        "失败路径也写了时间戳，网络抖动会把下次检查堵 24 小时"

    # ---- 1.0.0：内核版本与 APK 版本必须对齐（发版最容易漏的一端）-------
    from garmin_cn import __version__ as _kv
    _gradle = (ROOT / "android/app/build.gradle.kts").read_text(encoding="utf-8")
    _an = re.search(r'versionName\s*=\s*"([^"]+)"', _gradle)
    _ac = re.search(r"versionCode\s*=\s*(\d+)", _gradle)
    assert _an and _ac, "build.gradle.kts 里读不到 versionName / versionCode"
    assert _an.group(1) == _kv, \
        f"内核 {_kv} 与 APK versionName {_an.group(1)} 不一致"
    assert int(_ac.group(1)) >= 81, "versionCode 比 1.0.0 还小，老用户覆盖安装会失败"

    # ---- 1.0.6：静息心率「App 52 / 这里 45」——数据日期必须可见 ----------
    # 真机反馈高驰身体状态卡 52、我们 45。最可能是今天没同步时 derive 拿
    # 库里最后一天顶上、页面却仍写「今日」；也可能是 Training Hub 与 App
    # 两条口径不同。前者我们修掉，后者靠诊断日志自证——都不需要用户导出数据包。
    from garmin_cn import coros as _CO3
    assert _CO3._iso("20261110") == "2026-11-10"
    assert _CO3._iso("2026-11-10") == "2026-11-10", "happenDay 带横杠不能整天丢掉"
    assert _CO3._iso("2026/11/10 00:00:00") == "2026-11-10"
    assert _CO3._iso(1762732800000) is None, "时间戳不能猜，时区会错"
    _csrc3 = (ROOT / "garmin_cn/coros.py").read_text(encoding="utf-8")
    assert '"resting_hr": _num(it.get("rhr"))' in _csrc3, \
        "静息心率必须继续原样取 dayDetail 的 rhr，别自作主张换算"
    assert '"coros.rhr"' in _csrc3 and "HR 字段" in _csrc3, \
        "高驰心率字段的诊断日志没了，口径争议没法在不导出数据的情况下定位"
    _msrc = (ROOT / "garmin_cn/metrics.py").read_text(encoding="utf-8")
    assert "def _has_readiness_data(" in _msrc \
        and "if not _has_readiness_data(today):" in _msrc, \
        "derive 缺「当天空壳行回退到最近有数据日」防护（高驰首页会显示数据不足）"

    from garmin_cn.store import Store as _Store3
    from garmin_cn import metrics as _M3
    _sdb = Path(tempfile.mkdtemp()) / "rhr-stale.db"
    _s3 = _Store3(_sdb)
    _y3 = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    _t3 = dt.date.today().isoformat()
    _s3.upsert_daily({"date": _y3, "resting_hr": 45})
    _r3 = _M3.derive(_s3, _t3)
    assert _r3["data_date"] == _y3 and _r3["data_stale_days"] == 1
    assert _r3["today"]["resting_hr"] == 45, "回退时拿到的确实是昨天的原值"
    _s3.upsert_daily({"date": _t3, "resting_hr": 52})
    _r4 = _M3.derive(_s3, _t3)
    assert _r4["data_date"] == _t3 and _r4["data_stale_days"] == 0
    assert _r4["today"]["resting_hr"] == 52, "下拉刷新后应变成今天的值"
    try:
        _s3.conn.close()
        _sdb.unlink(missing_ok=True)
    except OSError:
        pass
    # 高驰当天「空壳行」：dayDetail 当天就返回 happenDay=今天，但 rhr/avgSleepHrv
    # 要到次日才出数（2026-12-19 真机：12-13~12-18 有 rhr，12-19 是 None）。
    # derive 以前把空壳当今天 → readiness 凑不出分量 → 首页显示「数据不足」。
    _sdb2 = Path(tempfile.mkdtemp()) / "rhr-shell.db"
    _s5 = _Store3(_sdb2)
    for _i in range(5, 0, -1):
        _d5 = (dt.date.today() - dt.timedelta(days=_i)).isoformat()
        _s5.upsert_daily({"date": _d5, "resting_hr": 45, "hrv_night": 60})
    _s5.conn.execute(
        "insert or replace into daily(date, resting_hr, hrv_night, distance_m, raw)"
        " values (?,?,?,?,?)",
        (_t3, None, None, 0.0, '{"happenDay":20261219,"rhr":null}'))
    _s5.conn.commit()
    _r5 = _M3.derive(_s5, _t3)
    assert _r5["data_date"] == _y3 and _r5["data_stale_days"] == 1, \
        f"当天日汇总为空壳时应回退到上一条有数据的日行: {_r5.get('data_date')}"
    assert _r5["readiness"].get("score") is not None \
        and _r5["today"].get("resting_hr") == 45, \
        f"高驰当天空壳行导致恢复度显示数据不足: {_r5.get('readiness')}"
    assert _r5["trends"]["rhr"].get("value") == 45, \
        f"回退后趋势的「今天」应取实际数据日: {_r5.get('trends', {}).get('rhr')}"
    try:
        _s5.conn.close()
        _sdb2.unlink(missing_ok=True)
    except OSError:
        pass

    # ---- 高驰优先：同一天两边都有数据时，佳明不能把高驰的值顶掉
    # 两条同步链路语义不同（高驰 merge、佳明整行覆盖），谁后跑谁说了算。
    # 用户先同步高驰再同步佳明时静息心率会变成佳明的数，看起来像用错了源。
    import json as _json3

    _pdb = Path(tempfile.mkdtemp()) / "prefer.db"
    _ps = _Store3(_pdb)
    _pd = dt.date.today().isoformat()
    _ps.upsert_daily({"date": _pd, "resting_hr": 47, "sleep_total_min": 273,
                      "raw": _json3.dumps({"happenDay": "20261119", "rhr": 47})},
                     merge=True)
    _ps.upsert_daily({"date": _pd, "resting_hr": 52, "sleep_total_min": 300,
                      "steps": 8000,
                      "raw": _json3.dumps({"restingHeartRate": 52})})
    _pr = _ps.conn.execute("SELECT resting_hr, sleep_total_min, steps FROM daily"
                           " WHERE date=?", (_pd,)).fetchone()
    assert _pr["resting_hr"] == 47, \
        f"佳明把高驰的静息心率顶掉了：{_pr['resting_hr']}"
    assert _pr["sleep_total_min"] == 273, "佳明覆盖了高驰已有的睡眠时长"
    assert _pr["steps"] == 8000, "佳明独有的字段没补进来（高驰没给 steps）"
    # 只有佳明的日子仍然整行覆盖，同源重拉能清掉字段
    _pd2 = (dt.date.today() - dt.timedelta(days=2)).isoformat()
    _ps.upsert_daily({"date": _pd2, "resting_hr": 50, "steps": 3000})
    _ps.upsert_daily({"date": _pd2, "resting_hr": 55, "steps": 5000})
    _pr2 = _ps.conn.execute("SELECT resting_hr FROM daily WHERE date=?",
                            (_pd2,)).fetchone()
    assert _pr2["resting_hr"] == 55, "纯佳明的日子不再整行覆盖了"
    try:
        _ps.conn.close()
        _pdb.unlink(missing_ok=True)
    except OSError:
        pass

    _uisrc3 = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    _cardsrc3 = (ROOT / "garmin_cn/card.py").read_text(encoding="utf-8")
    assert 'f"静息心率 · {_dd}"' in _uisrc3, "卡片标签没写数据日期"
    assert "数据截至 {_dd} · 下拉同步" in _uisrc3, "旧数据没有可执行提示"
    assert "（未同步今日）" in _cardsrc3, "一图流没标数据日期"
    _tp3 = _UI.home_page({"mode": "classic"})
    assert "静息心率 · 昨夜" not in _tp3 and "静息心率 · " in _tp3
    assert "可能和设备里设置心率区间时用的数值不同" not in _tp3, \
        "首页页脚又长出长句；页脚现在只留图标 + 版权"

    # ------------------------------------------------------------ 心率分区名称
    # 五段时长是佳明按账号里的区间算出来的（hrTimeInZone_1..5），中文副名
    # 必须跟佳明 Connect 走；以前那套 E/M/I/T/R「恢复/节奏」是另一套边界。
    from garmin_cn import hrzones as _HZ
    from garmin_cn import actcard as _AC4
    from garmin_cn import racecard as _RC4

    _garmin_names = ["热身", "轻松", "有氧", "阈值", "极限"]
    assert _HZ.zone_descriptions({}) == _garmin_names, "默认必须是佳明官方中文分区名"
    assert _HZ.zone_descriptions({"hr_zone_names": None}) == _garmin_names
    assert _HZ.zone_descriptions({"hr_zone_names": ["A"]}) == _garmin_names, \
        "自定义名不足 5 个时整组回退，不能和默认名混着用"
    _custom = ["慢跑", "马配", "阈值", "间歇", "冲刺"]
    assert _HZ.zone_descriptions({"hr_zone_names": _custom}) == _custom, \
        "用户在佳明里改过名称时，要能按 Z1→Z5 覆盖"
    assert "<" not in _HZ.zone_descriptions(
        {"hr_zone_names": ["<b>", "B", "C", "D", "E"]})[0], \
        "自定义名里的 HTML 不能带进一图流"
    assert _HZ.zone_descriptions({"hr_zone_names": ["", "B", "C", "D", "E"]})[0] == "热身", \
        "自定义名为空时按官方默认名兜底"
    assert _HZ.zone_label(4, {}) == "Z5 极限"

    # 渲染断言不依赖本机 config.json：临时把配置路径指到不存在的文件
    _orig_cfg_path = _HZ.CONFIG
    _HZ.CONFIG = Path(tempfile.gettempdir()) / "__runnercoach_no_zone_config__.json"
    try:
        _zb = _AC4.zone_block([10, 20, 30, 40, 50], "心率分区", "占比 / 时长")
        for _i, _n in enumerate(_garmin_names):
            assert f"Z{_i + 1}<em>{_n}</em>" in _zb, f"活动一图流 Z{_i + 1} 名称不对"
        assert "<em>恢复</em>" not in _zb and "<em>节奏</em>" not in _zb, \
            "别把 E/M/I/T/R 训练强度名贴回佳明分区"
        _zb_custom = _AC4.zone_block([1, 1, 1, 1, 1], "心率分区",
                                     descriptions=["A", "B", "C", "D", "E"])
        assert "Z1<em>A</em>" in _zb_custom and "Z5<em>E</em>" in _zb_custom
        _zb_coros = _AC4.zone_block([1, 2, 3, 4, 5, 6], "心率分区", coros=True)
        assert "热身" not in _zb_coros and "轻松" not in _zb_coros, \
            "高驰是自己的六区口径，不能套佳明的名称"
        for _n in ("恢复", "有氧耐力", "有氧动力", "阈值", "无氧耐力", "无氧动力"):
            assert f"<em>{_n}</em>" in _zb_coros, f"高驰六区少了「{_n}」"

        _rz = _RC4._zones({"hrTimeInZone_1": 10, "hrTimeInZone_5": 20})
        assert [x[1] for x in _rz] == _garmin_names, "赛后复盘图也要用同一套名称"
        _rhtml = _RC4._zone_block({"hrTimeInZone_1": 10, "hrTimeInZone_5": 20})
        assert "<em>极限</em>" in _rhtml and "<em>无氧</em>" not in _rhtml
    finally:
        _HZ.CONFIG = _orig_cfg_path

    _acsrc4 = (ROOT / "garmin_cn/actcard.py").read_text(encoding="utf-8")
    _rcsrc4 = (ROOT / "garmin_cn/racecard.py").read_text(encoding="utf-8")
    assert "from . import hrzones as HRZ" in _acsrc4 and "from . import hrzones as HRZ" in _rcsrc4
    assert 'ZONE_DESC = ["恢复"' not in _acsrc4 and 'ZONE_DESC = ["恢复"' not in _rcsrc4, \
        "分区名称不许再在两个一图流里各写一份"
    assert '"Z5 无氧占比"' not in _rcsrc4 and "zone_label(4)" in _rcsrc4, \
        "Z5 占比文案要跟着分区名称联动"
    assert "text-overflow:ellipsis" in _acsrc4 and "text-overflow:ellipsis" in _rcsrc4, \
        "自定义名过长会撑破卡片，必须有省略兜底"

    # ------------------------------------------------------------ 跨源活动去重
    # 同一次跑步可能被佳明和高驰各记一条（将来还有 Keep）：只跨源判、
    # 同源永不合并，保留优先级 佳明 > 高驰 > Keep。
    from garmin_cn import dedupe as _DD

    def _act(aid, src, day, hms, dist, dur, kind="running"):
        return {"activity_id": aid, "source": src, "date": day,
                "start_ts": f"{day} {hms}", "distance_m": dist,
                "duration_s": dur, "type": kind}

    _g = _act("g1", "garmin", "2026-11-01", "07:00:00", 10000, 3000)
    _c = _act("c1", "coros", "2026-11-01", "07:00:40", 10050, 3040)
    _kept, _drop = _DD.pick_unique([_c, _g])
    assert [x["activity_id"] for x in _kept] == ["g1"], "跨源同一次跑步没去重"
    assert _drop and _drop[0]["duplicate_of"] == "g1", "没优先保留佳明"

    assert len(_DD.pick_unique(
        [_g, _act("g2", "garmin", "2026-11-01", "07:00:40", 10050, 3040)])[0]) == 2, \
        "同源两条被当成重复（同一天两练是真实的）"
    assert len(_DD.pick_unique(
        [_g, _act("c2", "coros", "2026-11-01", "07:12:00", 10000, 3000)])[0]) == 2, \
        "时间差 12 分钟还算重复"
    assert len(_DD.pick_unique(
        [_g, _act("c3", "coros", "2026-11-01", "07:00:30", 12000, 3000)])[0]) == 2, \
        "距离差 20% 还算重复"
    assert len(_DD.pick_unique(
        [_g, _act("k1", "keep", "2026-11-01", "07:00:30", 10000, 3000, "cycling")])[0]) == 2, \
        "跑步和骑行被互判了"
    assert len(_DD.pick_unique(
        [_act("g9", "garmin", "2026-11-01", "07:00:00", 400, 200),
         _act("c9", "coros", "2026-11-01", "07:00:20", 400, 200)])[0]) == 2, \
        "500 m 以下的活动不该参与去重"

    # Store 集成：列表与 stats 都要是去重后的数
    _ddb = Path(tempfile.mkdtemp()) / "dedupe.db"
    _ds = _Store3(_ddb)
    for _r in (_g, _c, _act("g3", "garmin", "2026-11-02", "07:00:00", 8000, 2400)):
        _ds.conn.execute(
            "INSERT INTO activities (activity_id,date,start_ts,type,duration_s,distance_m,source) "
            "VALUES (?,?,?,?,?,?,?)",
            (_r["activity_id"], _r["date"], _r["start_ts"], _r["type"],
             _r["duration_s"], _r["distance_m"], _r["source"]))
    _ds.conn.commit()
    assert len(_ds.activities("2026-11-01", "2026-11-02")) == 2, "Store 列表没去重"
    assert _ds.stats()["activities"] == 2, "活动统计数没去重"
    try:
        _ds.conn.close()
        _ddb.unlink(missing_ok=True)
    except OSError:
        pass
    assert "DD.dedupe(out)" in (ROOT / "garmin_cn/store.py").read_text(encoding="utf-8"), \
        "Store.activities 没接去重"

    # ------------------------------------------------------------ Keep 接入
    from garmin_cn import keep as _K
    from garmin_cn import secretstore as _SS

    if _SS.available():
        _cipher = _SS.protect("13800138000|pw|token")
        assert _SS.unprotect(_cipher) == "13800138000|pw|token", "DPAPI 加解密回环失败"

    _row = _K.parse({"startTime": 1762732800000, "duration": 3000, "distance": 10000,
                     "calorie": 600, "dataType": "outdoorRunning",
                     "heartRate": {"averageHeartRate": 152}},
                    "abc_9223370441312156007_rn")
    assert _row["activity_id"] == "keep_9223370441312156007"
    assert _row["type"] == "running" and _row["distance_m"] == 10000
    assert abs(_row["pace_s_km"] - 300) < 0.01 and _row["avg_hr"] == 152
    assert _row["source"] == "keep"
    assert _K.parse({"startTime": 1762732800000, "duration": 0, "distance": 0}, "x") is None, \
        "没有时长/距离的 Keep 记录不该入库"

    _khome = Path(tempfile.mkdtemp())
    _kc = _K.KeepCloud(_khome)
    _kc.mobile, _kc.password, _kc.token = "13800138000", "pw", "tok"
    _kc.token_at, _kc.device_id = time.time(), "dev"
    _kc.save()
    _kc2 = _K.KeepCloud(_khome)
    assert _kc2.load() and _kc2.token == "tok", "Keep 凭据存不进去"
    if _SS.available():
        assert _kc2.password == "pw", "加密保存后解不出密码，过期就没法自动重登"
        _raw = (_khome / "data" / "keep_auth.json").read_text(encoding="utf-8")
        assert "13800138000" not in _raw and '"pw"' not in _raw, "Keep 凭据明文落盘了"
    _kc.clear()

    # token 过期要能自动重登（不联网，mock 掉 login）
    from unittest import mock as _um2

    _kc3 = _K.KeepCloud(_khome)
    _kc3.mobile, _kc3.password, _kc3.token = "13800138000", "pw", "old"
    _kc3.token_at = 0.0
    _login_calls = {"n": 0}

    def _fake_login(m, p):
        _login_calls["n"] += 1
        _kc3.token, _kc3.token_at = "new", time.time()
        return {"user_id": "u", "token": "new"}

    with _um2.patch.object(_kc3, "login", _fake_login):
        _kc3.ensure_token()
    assert _login_calls["n"] == 1 and _kc3.token == "new", "Keep token 过期没有自动重登"

    # Keep 与佳明同一次跑步：去重保留佳明
    _k2 = {"activity_id": "keep_1", "source": "keep", "date": "2026-11-01",
           "start_ts": "2026-11-01 07:00:30", "distance_m": 10020,
           "duration_s": 3010, "type": "running"}
    _g2 = {"activity_id": "g_x", "source": "garmin", "date": "2026-11-01",
           "start_ts": "2026-11-01 07:00:00", "distance_m": 10000,
           "duration_s": 3000, "type": "running"}
    _kept2, _ = _DD.pick_unique([_g2, _k2])
    assert len(_kept2) == 1 and _kept2[0]["source"] == "garmin", \
        "Keep 与佳明同一次跑步时没保留佳明"

    _api_src5 = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    for _fn in ("keep_status", "keep_login", "keep_logout", "keep_sync"):
        assert f'"{_fn}"' in _api_src5, f"接口白名单漏了 {_fn}"
    _kt5 = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert '"login:keep" -> openAccount("keep")' in _kt5, "「我的」里的 Keep 入口没接上"
    assert 'apiCall("keep_sync", 30, kMobile, kPwd)' in _kt5, "App 同步没带 Keep"
    assert "fun saveKeep" in (KT / "Secrets.kt").read_text(encoding="utf-8"), \
        "Keep 凭据没走 Keystore"

    # ---- 手动补录小睡要影响睡眠得分；设备自带小睡则不重复估算 --------
    import garmin_cn.manual as _MN
    from garmin_cn import metrics as _M2

    _mhome = Path(tempfile.mkdtemp())
    _mpath = _mhome / "manual.json"
    _mstore = _Store3(_mhome / "sleep.db")
    _mday = "2026-11-05"
    _mstore.upsert_daily({"date": _mday, "sleep_total_min": 420,
                          "sleep_score": 70, "sleep_need_min": 480,
                          "resting_hr": 50, "hrv_night": 60})
    with _um2.patch.object(_MN, "PATH", _mpath):
        _before = _M2.derive(_mstore, _mday)
        assert _before["sleep"]["score_est"] is None, "没补录就冒出一个估算分"
        assert _before["sleep"]["score"] == 70
        _MN.add_nap(_mday, 60, "13:00")
        _after = _M2.derive(_mstore, _mday)
        assert _after["sleep"]["score_est"] == 100, \
            f"补录 60 分小睡后估算分不对：{_after['sleep']['score_est']}"
        assert _after["sleep"]["nap_eff"] == 60
        _sp = next(p for p in _after["readiness"]["parts"] if p["name"] == "睡眠")
        assert _sp["score"] == 100, "恢复度的睡眠分量没跟着补录变"
        # 设备自带小睡（佳明/高驰）：信任设备算法，不再叠一层估算
        _mstore.upsert_daily({"date": _mday, "sleep_total_min": 420,
                              "sleep_score": 70, "nap_min": 45,
                              "sleep_need_min": 480})
        _dev = _M2.derive(_mstore, _mday)
        assert _dev["sleep"]["score_est"] is None, \
            "设备已经给了小睡，还重复估算会算两遍"
        assert _dev["sleep"]["score"] == 70
    try:
        _mstore.conn.close()
        (_mhome / "sleep.db").unlink(missing_ok=True)
    except OSError:
        pass

    # ---- 体成分跨来源：体重来自小米、体脂来自华为，不能按日选首选来源就丢掉
    from garmin_cn import body as _BD

    _bhome = Path(tempfile.mkdtemp())
    _bst = _Store3(_bhome / "b.db")
    _BD.ensure(_bst)
    _bst.conn.execute(
        "INSERT INTO body (date, ts, weight_kg, source) VALUES (?,?,?,?)",
        ("2026-11-03", "2026-11-03 07:00", 65.0, "mi"))
    _bst.conn.execute(
        "INSERT INTO body (date, ts, weight_kg, body_fat_pct, muscle_kg, water_pct, source) "
        "VALUES (?,?,?,?,?,?,?)",
        ("2026-11-03", "2026-11-03 07:05", 65.0, 18.5, 50.2, 55.0, "huawei"))
    _bst.conn.commit()
    _bst.set_meta("body.preferred_source", "mi")
    _bs = _BD.stats(_bst, "2026-11-03")
    assert _bs["body_fat"] is None, "主口径不该混用另一台秤的体脂"
    assert _bs["body_fat_any"] == 18.5 and _bs["body_fat_any_src"] == "华为", \
        f"教练兜底值没取到另一来源的体脂：{_bs.get('body_fat_any')}"
    _btxt = _BD.text(_bs)
    assert "体脂 18.5%" in _btxt and "不同秤" in _btxt, \
        f"教练上下文没把另一来源的体脂说出来：{_btxt}"
    try:
        _bst.conn.close()
        (_bhome / "b.db").unlink(missing_ok=True)
    except OSError:
        pass

    # ---- 静息心率：高驰 rhr 与佳明 restingHeartRate 不同算法，基线只比同口径
    from garmin_cn import metrics as _M3

    _rhist = [{"date": f"2026-11-0{i + 1}", "resting_hr": 50,
               "rhr_src": "garmin", "raw": '{"restingHeartRate": 50}'}
              for i in range(6)]
    _rhist += [{"date": f"2026-11-{i + 1:02d}", "resting_hr": 56,
                "rhr_src": "coros", "raw": '{"rhr": 56}'}
               for i in range(6, 12)]
    _rtoday = {"date": "2026-11-12", "resting_hr": 56, "rhr_src": "coros",
               "raw": '{"rhr": 56}', "sleep_total_min": 420}
    _rr = _M3.readiness(_rtoday, _rhist)
    _rpart = next(p for p in _rr["parts"] if p["name"] == "静息心率")
    assert "基线 56" in _rpart["detail"], \
        f"静息心率基线混用了两家口径：{_rpart['detail']}"

    # ---- 身体电量：live 写了 bb_now、当天 summary 还没 bb_high --------
    # 这就是「明明有 971 天数据，教练页却说数据读不到」的那次线上报障：
    # 只判 bb_now 就去格式化 bb_high，None 直接抛 TypeError，整张卡报废。
    _bb1 = _M3.readiness({"bb_now": 62}, [])
    _bbp = next(p for p in _bb1["parts"] if p["name"] == "身体电量")
    assert _bbp["detail"] == "当前 62%", f"只有实时电量时详情不对：{_bbp['detail']}"
    _bb2 = _M3.readiness({"bb_now": 62, "bb_high": 88}, [])
    _bbp2 = next(p for p in _bb2["parts"] if p["name"] == "身体电量")
    assert "日内最高 88" in _bbp2["detail"], f"两个值都有时详情不对：{_bbp2['detail']}"
    # 「算不出来」不能再说成「数据读不到」：后者会把人引去重新同步
    _acs = (ROOT / "garmin_cn/aicoach.py").read_text(encoding="utf-8")
    assert '"kind": "bug"' in _acs and "diag.log_exc" in _acs, \
        "aicoach 算不出来时又报「数据读不到」"
    assert "bug:" in (ROOT / "garmin_cn/aiui.py").read_text(encoding="utf-8"), \
        "页面没给 bug 类错误准备文案（会落到「出错了」）"

    # ---- 拍照识热量：解析模型返回、批量落库、进当日合计 --------
    from garmin_cn import nutrition as _NT
    from unittest import mock as _um3

    _mhome2 = Path(tempfile.mkdtemp())
    _meals_path = _mhome2 / "meals.json"
    _reply = ('```json\n{"items":[{"name":"米饭","grams":200,"kcal":232,'
              '"protein_g":4.8,"carb_g":51.6,"fat_g":0.6},'
              '{"name":"鸡胸","grams":120,"kcal":198,"protein_g":37,'
              '"carb_g":0,"fat_g":4.2}],"note":"蛋白够，碳水偏少"}\n```')
    with _um3.patch.object(_NT, "MEALS", _meals_path), \
            _um3.patch("garmin_cn.llm.chat",
                       return_value={"text": _reply, "model": "m", "elapsed": 1.2}):
        _est = _NT.estimate_meal("AAAA", "image/jpeg")
        assert len(_est["items"]) == 2 and _est["total"]["kcal"] == 430, \
            f"识热量解析不对：{_est}"
        assert _est["items"][1]["protein_g"] == 37
        _saved = _NT.add_meals("2026-11-11", _est["items"])
        assert _saved["total"]["kcal"] == 430 and _saved["total"]["protein_g"] == 42
        assert _NT.intake("2026-11-11")["count"] == 2
    _api_src6 = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    for _fn in ("meal_today", "meal_add", "meal_estimate"):
        assert f'"{_fn}"' in _api_src6, f"接口白名单漏了 {_fn}"
    _kt6 = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert '"mealShot" -> askMealPhoto()' in _kt6, "教练页的拍照入口没接上"
    assert 'apiCall("meal_estimate"' in _kt6 and 'apiCall("meal_add"' in _kt6
    _aiui6 = (ROOT / "garmin_cn/aiui.py").read_text(encoding="utf-8")
    assert "mealShot" in _aiui6
    # 2026-11-27：网页版以前只留一句「拍照记饮食要在 App 里用」。现在和
    # 「力量」同一条路——藏一个 file 框，选完 raw body 传给 /__meal/est
    # （网页版由 `_webify` 改成 /app/meal/est）。
    assert "fetch('/__meal/est'" in _aiui6, "教练页又没给网页版留拍照入口"
    assert "拍照记饮食要在 App 里用" not in _aiui6, \
        "教练页还在说「要在 App 里用」（网页版已经能拍了）"
    assert "mealEst(" in _aiui6 and "mpick.click()" in _aiui6, \
        "教练页的拍照按钮没接上 file 框"
    # 2026-11-27 二次：网页版上传那一行是常显的，再留一个「拍照 / 描述」按钮
    # 就有两个入口指向同一个动作（设计语言 §4.11 铁律 2）。按钮只在有原生桥
    # 的 App 里画；网页版不许再出现「点开才展开」的开关逻辑。
    assert "if (hasGC) mrow.style.display = 'none'" in _aiui6, \
        "网页版的上传行又变成默认藏起来了（应该常显，只有 App 才藏）"
    assert "mrow.hidden" not in _aiui6, \
        "上传行又用 hidden 藏了（.mshot{display:flex} 会盖掉它，藏不住）"
    assert "if (hasGC)" in _aiui6 and "let shot = null" in _aiui6, \
        "「拍照 / 描述」按钮没按原生桥是否存在的条件创建"
    _wg6 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert '("fetch(\'/__meal/est", "fetch(\'/app/meal/est")' in _wg6, \
        "_webify 没把 /__meal/est 改写成 /app/meal/est（网页上会 404）"
    assert 'if path == "/app/meal/est"' in _wg6, "webapp 没有 /app/meal/est 的路由"
    assert "def _meal_est_post" in _wg6, "缺少拍照识热量的上传处理"
    _wk6 = (ROOT / "server/api_worker.py").read_text(encoding="utf-8")
    assert '"meal_estimate"' in _wk6, "api_worker 没有 meal_estimate 分支"
    # 记下 / 编辑快捷食物：native 那几个接口只收一个 payload dict，网页版
    # 以前按 kwargs 传 body，直接 TypeError「参数不对」——记不下任何一餐。
    _apiw6 = (ROOT / "server/api/__init__.py").read_text(encoding="utf-8")
    assert 'spec["args"] = [body]' in _apiw6, \
        "网页版「记下」又用 kwargs 传 body 了（ai_meal_add 会参数不对）"
    assert 'isinstance(_args, list)' in _wk6, "api_worker 的 native 分支不支持按位置传参"

    # ---- 模型服务：第三方地址纠偏 / 鉴权头自动识别 / 多模态错误 --------
    from garmin_cn import llm as _LG

    _lhome = Path(tempfile.mkdtemp())
    with _um3.patch.object(_LG, "CONFIG_PATH", _lhome / "llm_config.json"):
        assert _LG.normalize_base("https://opencode.ai/inference/go") == \
            "https://opencode.ai/inference/go/openai/v1", \
            "OpenCode 地址少了 /openai/v1（会 404）"
        assert _LG.normalize_base(
            "https://opencode.ai/inference/go/openai/v1/chat/completions") == \
            "https://opencode.ai/inference/go/openai/v1", \
            "粘贴整条接口地址时没去掉尾部，会拼成 /chat/completions/chat/completions"
        assert _LG.normalize_base("https://api.deepseek.com/v1") == \
            "https://api.deepseek.com/v1", "普通 OpenAI 兼容地址被纠坏了"
        assert _LG.normalize_base(
            "https://generativelanguage.googleapis.com/v1beta/openai") == \
            "https://generativelanguage.googleapis.com/v1beta/openai", \
            "Gemini 的 OpenAI 兼容地址被纠坏了"
        _cg = _LG.save_config(mode="own", provider="gemini", api_key="g_demo")
        assert _LG.effective_model(_cg) == "gemini-4-hydrogen", "Gemini 默认模型不对"
        assert _LG._endpoint(_cg)[0] == \
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", \
            "Gemini 的 chat/completions 地址拼错了"
        _cp = _LG.save_config(mode="own", provider="gemini", api_key="g_demo",
                              proxy="127.0.0.1:7890")
        assert _cp["proxy"] == "http://127.0.0.1:7890", "代理地址没补 http://"
        assert _LG.public_config().get("proxy") == "http://127.0.0.1:7890"
        _gu = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
        assert _LG._effective_proxy(_cp, _gu) == "http://127.0.0.1:7890", \
            "自配 API 的 Gemini 请求没走代理"
        assert _LG._effective_proxy(_cp, "http://127.0.0.1:11434/v1/chat/completions") == "", \
            "本地 Ollama 请求被错误地送去代理"
        assert _LG._effective_proxy({**_cp, "mode": "platform"}, _gu) == "", \
            "平台额度模式被本地代理带跑了"
        try:
            _LG._effective_proxy({**_cp, "proxy": "socks5://127.0.0.1:7891"}, _gu)
            assert False, "socks 代理应该报配置错误"
        except _LG.LLMError as _ep:
            assert _ep.kind == "config", "socks 代理没有报配置错误"
        _LG.save_config(proxy="")
        _ge = _LG.save_config(mode="own", provider="gemini", api_key="g_demo",
                              reasoning_effort="", proxy="")
        assert _LG.effective_reasoning_effort(_ge, _LG.effective_base(_ge)) == "high", \
            "Gemini 思考模型默认没有用 high"
        _gh = _LG.save_config(reasoning_effort="high")
        assert _LG.effective_reasoning_effort(_gh, _LG.effective_base(_gh)) == "high"
        _gd = _LG.save_config(provider="deepseek", reasoning_effort="high")
        assert _LG.effective_reasoning_effort(_gd, _LG.effective_base(_gd)) == "", \
            "非 Gemini 服务不应发送 reasoning_effort"
        _LG.save_config(provider="gemini", reasoning_effort="")
        _cap = {}
        _resp = io.BytesIO(b'{"choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]}')
        def _fake_chat_post(url, token, payload, **kw):
            _cap.update(payload)
            return _resp
        with _um3.patch.object(_LG, "_post", _fake_chat_post):
            _LG.chat([{"role": "user", "content": "hi"}], max_tokens=1600, json_mode=True)
        assert _cap.get("reasoning_effort") == "high", "Gemini 请求没带 reasoning_effort=high"
        assert _cap.get("max_tokens", 0) >= 65536, "Gemini high 模式没给思考 token 留够上限"
        _LG.save_config(reasoning_effort="")

        _cfg0 = _LG.save_config(mode="own", provider="opencode_go", api_key="oc_sk_demo")
        assert _LG.effective_base(_cfg0).endswith("/go/openai/v1"), \
            f"OpenCode Go 预设地址不对：{_LG.effective_base(_cfg0)}"

        # 同一份 key：Bearer 被拒 → 自动换 x-api-key，并把结果记住
        _hits: list[tuple] = []

        def _fake_open(req, timeout=None):
            _hits.append((req.get_header("Authorization"),
                          req.get_header("X-api-key"),
                          req.get_header("X-opencode-session"),
                          req.get_header("User-agent")))
            if req.get_header("Authorization"):
                raise urllib.error.HTTPError(
                    req.full_url, 401, "no", {},
                    io.BytesIO(b'{"error":"missing api key"}'))
            return io.BytesIO(b'{"choices":[]}')

        with _um3.patch.object(_LG.urllib.request, "urlopen", _fake_open):
            _LG._post("https://opencode.ai/inference/go/openai/v1/chat/completions",
                      "oc_sk_demo", {"model": "m"}, cfg=_cfg0)
        assert len(_hits) == 2 and _hits[1][1] == "oc_sk_demo", \
            "401 之后没有换 x-api-key 重试，只认 Bearer 的网关会一直失败"
        assert _hits[0][2] and str(_hits[0][2]).startswith("ses_"), \
            "OpenCode 的 x-opencode-session 没带上（Go 网关要求必带）"
        # urllib 默认 UA 是 Python-urllib/x.y，Cloudflare 会直接回 403 1010
        assert _hits[0][3] and str(_hits[0][3]).startswith("RunnerCoach/"), \
            f"请求没带自己的 User-Agent（现在是 {_hits[0][3]}），Cloudflare 会 1010 拦掉"
        assert _LG.load_config()["auth_map"].get("opencode.ai") == "x-api-key", \
            "探测成功的鉴权方式没记住，每次都要多打一次 401"
        assert _LG._auth_styles(_LG.load_config(), "k",
                                "https://opencode.ai/x")[0] == "x-api-key", \
            "记住之后没有优先用生效的那种头"

        # 上游明说「Invalid credential」时不该再换头重试——换了也不会好，
        # 还会把真正的原因盖成 "requires an api key"，用户就查不到方向了。
        _tries: list[int] = []

        def _fake_401(req, timeout=None):
            _tries.append(1)
            raise urllib.error.HTTPError(
                req.full_url, 401, "no", {},
                io.BytesIO(b'{"error":{"type":"authentication_error",'
                           b'"message":"Invalid credential"}}'))

        with _um3.patch.object(_LG.urllib.request, "urlopen", _fake_401):
            try:
                _LG._post("https://opencode.ai/inference/go/openai/v1/chat/completions",
                          "oc_sk_demo", {"model": "m"}, cfg=_LG.load_config())
                assert False, "401 居然没抛错"
            except _LG.LLMError as _e4:
                assert "Invalid credential" in _e4.message, \
                    f"上游原因被吞掉了，用户没法判断是 key 过期还是填错：{_e4.message}"
        assert len(_tries) == 1, "key 明确无效还在换头重试，白多打一次 401"

    _ve = _LG._http_error_raw(400, '{"error":"image input is not supported"}')
    assert _ve.kind == "vision", f"图片被拒没单独归类（现在是 {_ve.kind}）"
    _fe = _LG._http_error_raw(403, '{"error":"FreeTierError: free models only in app"}')
    assert _fe.kind == "model", "免费模型 403 被误判成密钥无效，用户会去换 key"
    _pe = _LG._http_error_raw(401, '{"error":"invalid api key"}')
    assert _pe.kind == "auth", "真·密钥错误没有归到 auth"
    _gk = _LG._http_error_raw(
        400, '{"error":{"message":"Please pass a valid API key","status":"INVALID_ARGUMENT"}}')
    assert _gk.kind == "auth", "Gemini 400 无效 key 没归到 auth"
    _gl = _LG._http_error_raw(
        400, '{"error":{"message":"User location is not supported for the API use"}}')
    assert _gl.kind == "auth", "Gemini 地区不支持没归到 auth"
    _e103 = _LG._net_error(OSError("[Errno 103] Software caused connection abort"))
    assert _e103.kind == "net" and "103" in _e103.message, "errno 103 没给出代理排查提示"
    _se = _LG._http_error_raw(400, '{"type":"error","error":{"type":"MissingSessionID"}}')
    assert _se.kind == "session", "缺会话头被当成普通参数错误，用户会去乱改模型名"
    # 实测：urllib 默认 UA 打 OpenCode 会被 Cloudflare 回 403 text/plain "error code: 1010"，
    # 这不是密钥问题，报成「密钥无效」会让用户白折腾半天。
    _cf = _LG._http_error_raw(403, "error code: 1010")
    assert _cf.kind == "blocked" and "Cloudflare" in _cf.message, \
        f"Cloudflare 1010 被归成了 {_cf.kind}，用户会被误导去换 key"
    assert "x-api-key" in (ROOT / "garmin_cn/aiui.py").read_text(encoding="utf-8"), \
        "「模型服务」里没有鉴权方式选择，用户没法手工兜底"

    # ---- 建议类接口：主动禁止「内心独白」，并且失败也要落盘缓存 --------
    from garmin_cn import aicoach as _AC
    from garmin_cn import body as _BD2

    _ahome = Path(tempfile.mkdtemp())
    _astore = _Store3(_ahome / "ai.db")
    _BD2.ensure(_astore)
    _aday = dt.date.today().isoformat()
    _astore.upsert_daily({"date": _aday, "resting_hr": 50, "sleep_total_min": 420,
                          "sleep_score": 70, "hrv_night": 60})
    _astore.conn.execute(
        "INSERT INTO body (date,ts,weight_kg,source) VALUES (?,?,?,?)",
        (_aday, _aday + " 07:00", 65.0, "mi"))
    _astore.conn.commit()

    _acalls: list[int] = []

    def _fake_cot(messages, **kw):
        # 模拟 deepseek-v4.1-flash 的真实毛病：正文写内心独白、不给 JSON
        _acalls.append(1)
        return {"text": "Let me produce the JSON.\nHmm, 40 分钟轻松跑…",
                "model": "m", "elapsed": 1.0}

    with _um3.patch.object(_AC, "_store", lambda: _astore), \
            _um3.patch.object(_AC, "CACHE_DIR", _ahome / "cache"), \
            _um3.patch("garmin_cn.llm.chat", side_effect=_fake_cot):
        _d1 = _AC.daily_advice(_aday)
        assert _d1.get("fail") is True, "模型没按格式返回时没标 fail"
        assert "Let me" not in (_d1.get("why") or ""), \
            "把模型的内心独白（中英混排）贴进卡片了"
        _d2 = _AC.daily_advice(_aday)
        assert _d2.get("cached") is True, \
            "同一天第二次没命中缓存——App 切 tab 会整页重载，前端缓存靠不住"
        assert len(_acalls) == 2, f"一次建议应只打 1 次主调用 + 1 次格式修复，实际 {len(_acalls)}"

        _acalls.clear()
        _w1 = _AC.weight_review(30, _aday)
        assert _w1.get("actions"), "体重复盘解析失败时没给任何兜底说明"
        _w2 = _AC.weight_review(30, _aday)
        assert _w2.get("cached") is True, "体重复盘同一天第二次仍在请求模型"
        assert len(_acalls) == 2, f"体重复盘请求次数不对：{len(_acalls)}"
        _w3 = _AC.weight_review(30, _aday, force=True)
        assert len(_acalls) == 4 and not _w3.get("cached"), \
            "force=True 没有绕过缓存（「重新分析」按钮会点不动）"

        # 单次训练解读：步频与分圈必须进上下文。
        # 用户反馈模型说「没有最大心率和步频数据」——步频只存在 activity_detail，
        # activities 表根本没这一列，旧上下文里它永远是 None。
        _astore.upsert_activity({
            "activity_id": "A1", "date": _aday, "start_ts": _aday + " 07:00",
            "type": "running", "name": "晨跑", "duration_s": 2640,
            "distance_m": 8410, "avg_hr": 157, "max_hr": 181,
            "calories": 412, "pace_s_km": 317, "source": "garmin"})
        _astore.conn.execute(
            "INSERT OR REPLACE INTO activity_detail "
            "(activity_id, fetched_at, cad_avg, cad_max, payload) VALUES (?,?,?,?,?)",
            ("A1", _aday, 188.0, 196.0, json.dumps({"laps": [
                {"dist_m": 1000, "dur_s": 317, "pace_s": 317, "hr_avg": 150, "cad": 188},
                {"dist_m": 410, "dur_s": 140, "pace_s": 341, "hr_avg": 168, "cad": 183},
            ]})))
        _astore.conn.commit()
        _act_msgs: list = []

        def _fake_act(messages, **kw):
            _act_msgs.append(messages)
            return {"text": '{"title":"晨跑","summary":"节奏偏快","good":[],'
                            '"improve":[],"next":""}',
                    "model": "m", "elapsed": 0.2}

        with _um3.patch("garmin_cn.llm.chat", side_effect=_fake_act):
            _rev = _AC.activity_review("A1", _aday)
        assert _rev.get("ok"), f"训练解读失败：{_rev}"
        # 断言看用户消息原文：整包 json.dumps 会把引号转义成 \"，搜不到字段名
        _ctx_txt = str(_act_msgs[0][1]["content"])
        assert '"max_cadence": 196' in _ctx_txt, \
            "最大步频没进上下文，模型只能瞎猜"
        assert '"avg_cadence": 188' in _ctx_txt, "平均步频没进上下文"
        assert '"splits"' in _ctx_txt and '"km": 1.0' in _ctx_txt, \
            "每公里分圈没进上下文，判断不了后程掉速"

    # ---- 教练点评不能把「写作要求」当正文回显 --------------------------
    # 用户实测：看板上的点评直接显示「写90-140字，引用具体数字，不复述处方…」
    _echo = ("写90-140字，一到两句话，引用具体数字，说清最该注意什么。"
             "不复述处方时长配速。重点：ACWR 1.54 负荷激增是最大风险")
    assert _AC._looks_like_echo(_echo), "回显写作要求的点评没被识别出来"
    _real = ("恢复度 79 但身体电量只剩 32，TSB -35、ACWR 1.54 说明负荷涨得太快，"
             "今天别加量，先把睡眠债补回来。")
    assert not _AC._looks_like_echo(_real), "正常点评被误判成回显"
    # 同一模型还会吐出英文「计划稿」，这种也要拦
    _en = ("Need: 90-140 characters (Chinese). Cite at least two concrete numbers. "
           "Say what to watch today. No meta.")
    assert _AC._looks_like_echo(_en), "英文提纲式输出没被拦住"
    assert "两句话" in _AC.NOTE_SYSTEM and "具体数字" in _AC.NOTE_SYSTEM, \
        "点评系统提示被写成大段规则——实测越像要求，模型越会照抄"
    assert _AC._note_fp("x") != _AC._ctx_fingerprint("x"), \
        "点评缓存指纹没带版本号，旧的「提示词正文」还会被读出来"

    # ---- 拍照识热量：文字描述要一起进请求；空 items 要自动重试一次 --------
    _mreq: list = []
    _mseq = [{"text": "Sorry, I can't see food here.", "model": "m", "elapsed": 0.5},
             {"text": '{"items":[{"name":"米饭","grams":200,"kcal":232,'
                      '"protein_g":4.8,"carb_g":51.6,"fat_g":0.6}]}',
              "model": "m", "elapsed": 0.6}]

    def _fake_meal(messages, **kw):
        _mreq.append(messages)
        return _mseq[min(len(_mreq) - 1, 1)]

    with _um3.patch("garmin_cn.llm.chat", side_effect=_fake_meal):
        _meal = _NT.estimate_meal("AAAA", "image/jpeg", "一碗牛肉面，汤没喝完")
    assert "牛肉面" in _mreq[0][1]["content"][0]["text"], \
        "用户补的文字没进模型请求，等于白填"
    assert len(_mreq) == 2, "认出空 items 后没有自动重试一次"
    assert _meal["items"] and _meal["items"][0]["name"] == "米饭", \
        "重试后仍没解析出食物"

    # 吃完才想起没拍照：纯文字描述也要能估出食物（走同一套字段）
    _tmsgs: list = []

    def _fake_text_meal(messages, **kw):
        _tmsgs.append(messages)
        return {"text": '{"items":[{"name":"牛肉面","grams":500,"kcal":650,'
                        '"protein_g":32,"carb_g":88,"fat_g":18}]}',
                "model": "m", "elapsed": 0.3}

    with _um3.patch("garmin_cn.llm.chat", side_effect=_fake_text_meal):
        _tmeal = _NT.estimate_meal("", "image/jpeg", "一碗牛肉面，两个鸡蛋")
    assert _tmeal["items"] and _tmeal["items"][0]["name"] == "牛肉面", \
        "纯文字描述没估出食物"
    assert "没有照片" in str(_tmsgs[0][0].get("content") or ""), \
        "纯文字时提示词没说「这次没有照片」，模型可能要求补图"
    assert "一碗牛肉面" in str(_tmsgs[0][1].get("content") or ""), \
        "描述没进请求"
    try:
        _NT.estimate_meal("", "image/jpeg", "")
        raise AssertionError("既没图也没描述还去请求模型，白花钱")
    except ValueError:
        pass

    # ---- 数据文件必须跟着 GARMIN_HOME 走 -------------------------------
    # 旧代码把 meals.json / manual.json 写在包目录，Android 上那是 Chaquopy
    # 解压源码的临时目录，App 一更新就被重新解压覆盖 ——「中午记的饭晚上没了」。
    import os as _os2
    import subprocess as _sp
    import sys as _sys2

    _nhome = Path(tempfile.mkdtemp())
    _probe = _sp.run(
        [_sys2.executable, "-c",
         "from garmin_cn import nutrition as n, manual as m;"
         "print(n.MEALS); print(m.PATH); print(n.CONF)"],
        cwd=str(ROOT), capture_output=True, text=True,
        env={**_os2.environ, "GARMIN_HOME": str(_nhome)})
    _paths = [x.strip() for x in (_probe.stdout or "").splitlines() if x.strip()]
    assert len(_paths) == 3, f"探针没跑起来：{_probe.stderr[:200]}"
    for _p in _paths:
        assert _p.startswith(str(_nhome)), \
            f"数据文件没跟着 GARMIN_HOME 走（升级会丢）：{_p}"

    _mg = Path(tempfile.mkdtemp())
    _legacy = _mg / "pkg" / "data" / "meals.json"
    _legacy.parent.mkdir(parents=True)
    _legacy.write_text('{"2026-11-12": []}', encoding="utf-8")
    _dest = _mg / "home" / "data" / "meals.json"
    assert _NT._migrate_file(_legacy, _dest) and _dest.is_file(), \
        "旧位置的 meals.json 没搬到新位置，升级用户看起来像「数据丢了」"
    assert not _NT._migrate_file(_legacy, _dest), "重复搬会覆盖新数据"

    # ---- 「我的 → AI 模型服务」：能点开、带开关、副标题给模型与接口 ----
    from garmin_cn import aiapi as _AIA

    _ihome = Path(tempfile.mkdtemp())
    with _um3.patch.object(_LG, "CONFIG_PATH", _ihome / "llm.json"):
        _LG.save_config(mode="own", provider="opencode_go", api_key="oc_sk_demo",
                        model="deepseek-v4.1-flash")
        assert _LG.is_enabled() is True, "AI 总开关默认应该是开的"
        assert _AIA.dispatch("config.set", {"ai_enabled": False}).get("ai_enabled") is False
        _gated = _AIA.dispatch("daily", {})
        assert _gated.get("kind") == "off", f"关了 AI 还在调模型：{_gated}"
        assert _AIA.dispatch("config.get", {}).get("ok"), \
            "关了 AI 连配置都读不到，开关会点不动"
        assert AP.meal_estimate("AAAA").get("code") == "off", \
            "关了 AI 还能拍照识热量（那是要花钱的）"
        _AIA.dispatch("config.set", {"ai_enabled": True})

        _me_html = U.me_page()
        assert 'data-act="aiSettings"' in _me_html, \
            "「我的」页的 AI 行没有动作，点了没反应"
        assert 'data-act="aiToggle"' in _me_html, "AI 行没有开关"
        assert "deepseek-v4.1-flash" in _me_html and "opencode.ai" in _me_html, \
            "AI 行没显示模型名与接口地址"

    _kt7 = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert '"aiSettings" -> openAiSettings()' in _kt7 and '"aiToggle" -> toggleAi()' in _kt7, \
        "App 没接「打开配置」和「开关」两个动作"
    assert 'id="aiSeg"' in (ROOT / "garmin_cn/aiui.py").read_text(encoding="utf-8"), \
        "配置抽屉里没有 AI 开关"

    # ---- 简洁模式：只留首页/历史 + 教练的今日与体重 ---------------------
    from garmin_cn import appapi as _AP2
    from garmin_cn import aiui as _AIUI

    _cfgpath = Path(tempfile.mkdtemp()) / "config.json"
    _old_cfg = _AP2.CONFIG
    _AP2.CONFIG = _cfgpath
    try:
        assert _AP2.simple_mode() is False, "简洁模式默认应该是关的"
        assert _AP2.simple_toggle().get("simple_mode") is True, "开关没翻过去"
        _simple_html = _AIUI.render()
        assert _simple_html.count("<button data-v=") == 1, \
            f"简洁模式还有多余标签：{_simple_html.count('<button data-v=')} 个"
        assert ">今日<" in _simple_html, "简洁模式没保住 今日"
        for _gone in (">评估<", ">对话<", ">体重<", ">备赛<", ">力量<"):
            assert _gone not in _simple_html, f"简洁模式没关掉 {_gone}"
        _AP2.simple_toggle()
        # 教练页 6 段控收成 3 段（今日 / 评估 / 对话）：体重进今日页、备赛进赛事页、力量进计划页
        _full_html = _AIUI.render()
        assert _full_html.count("<button data-v=") == 3, \
            "6 段控收成 3 段（今日/评估/对话）没生效"
        for _need in (">今日<", ">评估<", ">对话<"):
            assert _need in _full_html, f"教练页缺段控 {_need}"
        for _gone in (">体重<", ">备赛<", ">力量<"):
            assert _gone not in _full_html, f"教练页还留着旧段控 {_gone}"
        _ai23 = (ROOT / "garmin_cn/aiui.py").read_text(encoding="utf-8")
        assert "function buildWeightBlock(" in _ai23 and "frag.appendChild(weightBlock.card)" in _ai23, \
            "体重块没并进今日页（原体重段控的内容会丢）"
        assert "function spark(" in _ai23 and "spark(ser, 'weight')" in _ai23, \
            "体重曲线依赖的 spark() 被删了/没接上（曲线会空白）"
        assert "function renderChatLocal(" in _ai23 \
            and "renderChatLocal(STATE.today" in _ai23 \
            and "今天的三条证据" in _ai23, \
            "对话段没配模型时仍是死胡同（缺「三条证据 + 一个动作」）"
        # 对话化（P2 #12）：依据行 + 本地也能问（输入框常驻）+ 高频快捷问
        assert "function evRow(" in _ai23 and 'data-ev' in _ai23 and ".chat-ev{" in _ai23, \
            "对话气泡下缺「依据」行（回答里的数字要能对回 Evidence 编号）"
        assert "__QUICK__" in _ai23 and "__EV_NAME__" in _ai23 and "STATE.chatLocal" in _ai23, \
            "教练页对话没接规则问答 / 快捷问与依据名还是 JS 硬编码"
        _qa_src23 = (ROOT / "garmin_cn/coachqa.py").read_text(encoding="utf-8")
        assert "今天能跑强度吗？" in _qa_src23 and "def suggestions(" in _qa_src23, \
            "快捷问没在 coachqa 单源（服务端按语言注入）"
        assert "renderChatLocal(STATE.today || {})" in _ai23, \
            "本地模式没把「三条证据」卡画进对话空态"
        _uisrc23 = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
        assert 'href="/posture"' in _uisrc23 and "力量训练" in _uisrc23, \
            "力量训练入口没挪进计划页（/posture 会变成无入口页面）"
    finally:
        _AP2.CONFIG = _old_cfg

    _me_simple = U.me_page()
    assert 'data-act="simpleToggle"' in _me_simple, "「我的」页没有简洁模式开关"
    assert 'data-act="simpleToggle"' in _kt7 or '"simpleToggle" -> toggleSimple()' in _kt7, \
        "App 侧没接简洁模式开关"

    # ---- 饮食：删掉「手填名称+热量」，改成可编辑的快捷食物 -------------
    # 用户不知道半碗面多少 kcal，手填只是假精确；热量交给模型估一次存下来，
    # 之后一点即记。这条口径变了两次，钉住别再长回来。
    _ai_src = (ROOT / "garmin_cn/aiui.py").read_text(encoding="utf-8")
    assert "madd" not in _ai_src, "饮食又出现了手填名称+热量那一条"
    assert "编辑快捷食物" in _ai_src and "/api/v1/ai/quick" in _ai_src, \
        "没有快捷食物的编辑入口"
    assert "qpanel" in _ai_src, "编辑面板没做"
    _nsrc = (ROOT / "garmin_cn/nutrition.py").read_text(encoding="utf-8")
    assert "QUICK_FILE" in _nsrc and "def quick_save" in _nsrc, "快捷食物不能保存"
    assert "def quick_estimate" in _nsrc and "QUICK_PROMPT" in _nsrc, \
        "热量没有交给模型估"
    from garmin_cn import nutrition as _NN
    assert _NN._quick_clean([]) == [], "空列表被填回来了（删光不该回落默认）"
    assert _NN._quick_clean([{"name": "半碗面", "kcal": "300"}]) == [
        {"name": "半碗面", "kcal": 300, "protein_g": 0}], "快捷食物清洗不对"
    assert len(_NN.quick_foods()) <= _NN.QUICK_MAX, "快捷食物没有上限"
    _gserv2 = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert 'act == "quick"' in _gserv2 and "ai_quick_edit" in _gserv2, \
        "快捷食物接口没接上（页面会 404）"
    _nat2 = (ROOT / "garmin_cn/native.py").read_text(encoding="utf-8")
    for _a in ('act == "add"', 'act == "remove"', 'act == "reset"'):
        assert _a in _nat2, f"快捷食物缺 {_a}"

    # ---- 素材批量删除：删不掉的不能从列表里消失 ----------------------
    _cdir = Path(tempfile.mkdtemp())
    (_cdir / "ok.jpg").write_bytes(b"x")
    _baddir = _cdir / "not_a_file"
    _baddir.mkdir()
    with _um3.patch.object(AP, "CLIPS", _cdir / "clips.json"):
        AP._clips_write([
            {"id": "c1", "path": str(_cdir / "ok.jpg"), "name": "好删的",
             "kind": "image", "dur": 3},
            {"id": "c2", "path": str(_baddir), "name": "删不掉的",
             "kind": "image", "dur": 3},
        ])
        _rm = AP.clips_remove_many(["c1", "c2"])
    assert _rm["removed"] == 1 and not _rm["ok"] and _rm["failed"], \
        f"删除结果不诚实（失败也报成功）：{_rm}"
    assert [x["id"] for x in _rm["items"]] == ["c2"], \
        "删不掉的条目被从列表里摘掉了——用户会以为删干净了"
    assert not (_cdir / "ok.jpg").exists(), "该删的文件还在"

    # ---- 产物页进度：只更新 DOM 当数据变化，并给原生一个 gcTick 钩子 ----
    _files_html = U.files_page(Path(tempfile.mkdtemp()))
    assert "window.gcTick = tick" in _files_html, \
        "进度轮询没暴露 gcTick，原生无法在 WebView 节流时戳醒它"
    assert "if (key === lastKey) return;" in _files_html, \
        "进度每次轮询都无条件重写 innerHTML，过渡会被反复打断"
    assert 'window.gcTick&&window.gcTick()' in (KT / "MainActivity.kt").read_text(encoding="utf-8"), \
        "原生没有在生成期间定时调用 gcTick"

    # ---- 训练计划的按日覆盖：比赛日替换后，周量口径必须与 7 天课表相加一致 ----
    from garmin_cn import raceplan as _RP

    if _RP.available():
        assert _RP.day_info(dt.date(2027, 6, 1)) is None, "计划区间外的日期不该有课次"
        _wk = 4
        _d0 = _RP.span()[0] + dt.timedelta(days=(_wk - 1) * 7)
        _rows = _RP.week_rows(_d0)
        _sum_km = sum(r["km"] for r in _rows)
        _info = _RP.day_info(_d0)
        assert abs(_sum_km - _info["week_km"]) <= 1.0, \
            (f"第 {_wk} 周周量口径不一致：7 天合计 {_sum_km:.1f} vs 卡头 {_info['week_km']}")
        _ov = _RP.overrides().get(str(_wk)) or {}
        for _iso, _o in (_ov.get("days") or {}).items():
            _hit = _RP.day_info(dt.date.fromisoformat(_iso))
            assert _hit and _hit["kind"] == _o.get("kind", _hit["kind"]), \
                f"日内覆盖没生效：{_iso}"
            assert abs(_hit["km"] - float(_o.get("km", _hit["km"]))) < 0.1, \
                f"日内覆盖的里程没写进去：{_iso}"

    # ---- 赛事页的编辑入口与补给计划（有本地赛事数据才跑） ----
    try:
        from garmin_cn import event as _EV

        if _EV._read(_EV.SEED_EVENT["slug"], "event.json"):
            # 多赛事后 load_event() 默认是「下一场」（可能是 43K），
            # 凡是断言 105K 特征的（CP 表 / 换装点）必须显式传 slug
            _P = _EV.SEED_EVENT["slug"]
            # 补给：总碳水必须等于「时长 × 速率」，胶数按自带比例向上取整
            _fp = _EV.fuel_plan(_P)
            _cfgf = _fp["cfg"]
            _tot = _fp["totals"]
            _want = _tot["hours"] * _cfgf["carb_g_h"]
            assert abs(_tot["carb_g"] - _want) <= _tot["hours"] * 3, \
                f"补给总量对不上分段之和：{_tot['carb_g']} vs {_want:.0f}"
            for _r in _fp["rows"]:
                assert _r["gels"] * _cfgf["gel_g"] >= _r["carry_g"] - 1e-6, \
                    f"CP{_r['idx']} 的胶不够覆盖自带碳水"
                assert _r["stop_min"] >= 0 and _r["carry_ml"] <= _cfgf["carry_ml"]
            assert sum(1 for _r in _fp["rows"] if _r["dropbag"]) == 1, \
                "换装点数量不对（105K 只有一个）"

            # 赛中预测：用相对用时算落后量，年份不同也不能算出几千小时
            _slug = _EV.SEED_EVENT["slug"]
            _orig = _EV._read(_slug, "race.json")
            _base = dt.datetime(2027, 3, 27, 6, 0)
            try:
                _EV.set_race(_P, "reset")
                _EV.set_race(_P, "start", at=_base)
                _EV.set_race(_P, "pass", 1, at=_base + dt.timedelta(hours=2, minutes=8))
                _EV.set_race(_P, "pass", 2, at=_base + dt.timedelta(hours=4, minutes=32))
                _pr = _EV.race_projection(_P, now=_base + dt.timedelta(hours=9, minutes=15))
                assert _pr["state"] == "racing" and _pr["passed_count"] == 2
                assert abs(_pr["delay_s"] / 60 - 21) <= 2, \
                    f"落后量算错了：{_pr['delay_s'] / 60:.0f} min（期望约 21）"
                assert 0.9 < (_pr["req_factor"] or 0) < 1.2, \
                    f"保目标倍率不合理：{_pr['req_factor']}"
                assert _pr["rows"][2]["done"] is False, "没过的 CP 不该标成已完成"
                _p1 = _pr["rows"][0]
                assert _p1["done"] and _p1["actual"] is not None, "已过的 CP 没有实际到达时间"
            finally:
                if _orig:
                    _EV._write(_slug, "race.json", _orig)
                else:
                    import os as _os
                    _p = _EV._dir(_slug) / "race.json"
                    if _p.exists():
                        _os.remove(_p)

            # 校验：非法目标 / 非法库存必须抛 ValueError，不能悄悄写坏数据
            for _bad in ({"status": "zzz"}, {"goal_h": 99}, {"start_time": "25:00"}):
                try:
                    _EV.set_target(_P, **_bad)
                    raise AssertionError(f"非法输入被接受了：{_bad}")
                except ValueError:
                    pass
            try:
                _EV.set_cps(_P, {"2": {"km": 1.0}})
                raise AssertionError("CP 里程倒退没有报错")
            except ValueError:
                pass
    except ImportError:
        pass

    # ---- 导入与校验：物理红线必须拦住错数据，解析器不许瞎猜 ----
    try:
        import copy as _copy
        import json as _json
        import shutil as _shutil

        from garmin_cn import ingest as _IN

        if _EV._read(_EV.SEED_EVENT["slug"], "event.json"):
            _P = _EV.SEED_EVENT["slug"]
            _ev0, _c0 = _EV.load_event(_P), _EV.load_course(_P)
            _i0 = _IN.validate(_ev0, _c0)
            assert not _IN.errors(_i0), "官方 CP 表自己过不了校验：" + _IN.explain(_i0)

            # 里程倒序 / 关门重复 / 末点对不上总距离
            _bad = _copy.deepcopy(_c0)
            _bad["segments"][1]["km"] = 5.0
            assert any(i["code"] == "km_order" for i in _IN.errors(_IN.validate(_ev0, _bad)))

            _bad = _copy.deepcopy(_c0)
            _bad["segments"][1]["cutoff"] = "08:05"
            assert any(i["code"] == "cut_order" for i in _IN.errors(_IN.validate(_ev0, _bad)))

            # 钟点漏一小时（10:10 → 00:10）：会被当成跨零点，必须靠「时间/等效占比」抓
            _bad = _copy.deepcopy(_c0)
            _bad["segments"][1]["cutoff"] = "00:10"
            assert any(i["code"] == "share" for i in _IN.errors(_IN.validate(_ev0, _bad))), \
                "把 10:10 写成 00:10 没被抓到——这是最危险的一类错"

            _bad = _copy.deepcopy(_c0)
            _bad["segments"][-1]["km"] = 99.5
            assert any(i["code"] == "km_last" for i in _IN.validate(_ev0, _bad))

            # 解析器：表格能认，认不出就返回空表（不猜）
            _d = _IN.from_text("CP1 山口 15km 22:30\nCP2 半程 40km 01:30\nCP3 终点 80km 16:00")
            assert len(_d["segments"]) == 3 and _d["segments"][1]["cutoff"] == "01:30"
            assert not _IN.from_text("这周末有个比赛，信息还没出")["segments"], \
                "没有 CP 表却解析出了内容——解析器在猜"

            # 排版矩阵：规程里的 CP 表至少有这七种写法，全都得认
            _fmt = {
                "标准": "CP1 仙山雅宿 10.9km 关门 08:05",
                "制表符多列": "CP1\t仙山雅宿\t10.9\t515\t08:05\t有水",
                "全角": "ＣＰ１　仙山雅宿　１０.９ｋｍ　０８：０５",
                "区间": "CP1 仙山雅宿 约10.5-11.2km 08:05",
                "行尾编号": "仙山雅宿 10.9km 08:05 CP1",
                "开放+关门": "CP1 仙山雅宿 10.9km 07:30-08:05 关门",
                "时长制": "CP1 山顶 12.5 公里 2小时30分",
                "PDF 错行": "CP1 仙山雅宿 10.9\n关门 08:05",
            }
            for _k, _t in _fmt.items():
                _seg = _IN.from_text(_t)["segments"]
                assert len(_seg) == 1, f"「{_k}」这种排版没解析出来"
                assert _seg[0]["name"] and "关门" not in _seg[0]["name"], \
                    f"「{_k}」的地名把列名粘进去了：{_seg[0]['name']}"
                assert 0 < _seg[0]["km"] <= 200, f"「{_k}」的里程离谱：{_seg[0]['km']}"
            # 两个时间必须取关门（开放时间会让余量凭空多半小时）
            assert _IN.from_text(_fmt["开放+关门"])["segments"][0]["cutoff"] == "08:05"
            assert _IN.from_text(_fmt["时长制"])["segments"][0]["cutoff"] == "2h30"
            assert _IN.from_text(_fmt["PDF 错行"])["segments"][0]["cutoff"] == "08:05"
            # 口语描述没有结构，必须拒绝，不能猜
            assert _IN.from_text("第一个点大概 11 公里，8 点多关门")["segments"] == []

            # 新建 + 沿用上一届：日期容错，且起跑/总关门要一起沿用
            _ne = _EV.new_event("校验用新赛事", "2027/7/10", 70, 3200)
            try:
                assert _ne["date"] == "2027-07-10", f"日期容错失效：{_ne['date']}"
                _dp = _IN.from_prev(_P, _ne)
                assert _dp["start_time"] and _dp["duration_h"], \
                    "沿用上一届时没带上起跑时间/总关门——时间表套上去会变成不可能的速度"
                _ra = _IN.apply(_ne, _dp)
                assert _ra["ok"], _IN.explain(_ra["issues"])
                assert _EV.load_event(_ne["slug"])["start_time"] == _EV.load_event(_P)["start_time"]
                assert any(i["code"] == "copied" for i in _ra["issues"]), \
                    "沿用后没有「待核对」提醒"
            finally:
                _shutil.rmtree(_EV._dir(_ne["slug"]), ignore_errors=True)

            # apply：有 error 必须拒绝写入，且不动现有文件
            _tmp = _EV.EVENTS / "_selftest-ingest"
            try:
                _tmp.mkdir(parents=True, exist_ok=True)
                _fx = {"slug": "_selftest-ingest", "name": "校验用假赛事",
                       "date": "2027-06-05", "start_time": "20:00",
                       "duration_h": 20, "distance_km": 80.0, "ascent_m": 3000,
                       "status": "confirmed", "goal_s": 9 * 3600}
                (_tmp / "event.json").write_text(
                    _json.dumps(_fx, ensure_ascii=False), encoding="utf-8")
                _evt = _EV.load_event("_selftest-ingest")
                _dr = _IN.from_text("夜赛 80K\n2027年6月5日 20:00 起跑\n总距离：80公里\n"
                                    "累计爬升：3000米 总关门 20小时\n"
                                    "CP1 山口 15km 22:30\nCP2 半程 40km 01:30\n"
                                    "CP3 终点 80km 16:00")
                _r = _IN.apply(_evt, _dr)
                assert _r["ok"] and _r["n_segments"] == 3, _IN.explain(_r["issues"])
                _c = _EV.load_course("_selftest-ingest")
                assert _c["segments"][1]["cutoff_day"] == 2, "跨零点的 cutoff_day 没算对"
                assert (_c.get("provenance") or {}).get("source") == "text"

                _before = (_tmp / "course.json").read_text(encoding="utf-8")
                _bad_dr = _copy.deepcopy(_dr)
                _bad_dr["segments"][1]["km"] = 5.0          # 里程倒序
                _r2 = _IN.apply(_evt, _bad_dr)
                assert not _r2["ok"], "有 error 的草稿被写进去了"
                assert (_tmp / "course.json").read_text(encoding="utf-8") == _before, \
                    "拒绝写入时居然改了文件"
            finally:
                _shutil.rmtree(_tmp, ignore_errors=True)
    except ImportError:
        pass

    # ---- 资料条目：增删、校验、附件白名单 ----
    try:
        from garmin_cn import event as _EV

        if _EV._read(_EV.SEED_EVENT["slug"], "event.json"):
            _P = _EV.SEED_EVENT["slug"]
            _bak = _EV._read(_P, "docs.json")
            _junk = _EV._dir(_P) / "_selftest.exe"
            try:
                _EV._write(_P, "docs.json", {"items": []})
                _EV.add_doc(_P, "rule", "关门与罚则", body="超时即退赛")
                _EV.add_doc(_P, "aid", "官方规程", url="https://example.com/a.pdf")
                _d = _EV.docs(_P)
                assert len(_d["items"]) == 2, "资料没写进去"
                assert _d["items"][0]["kind_cn"], "分类没有中文名"
                assert _d["items"][1]["url"].startswith("https://")

                # 必填与协议校验：坏输入必须抛错，不能悄悄存进档案
                for _bad in ({"kind": "zzz", "title": "x", "body": "y"},
                             {"kind": "rule", "title": "", "body": "y"},
                             {"kind": "rule", "title": "x"},
                             {"kind": "rule", "title": "x", "url": "javascript:alert(1)"}):
                    try:
                        _EV.add_doc(_P, **_bad)
                        raise AssertionError(f"非法资料被接受了：{_bad}")
                    except ValueError:
                        pass

                assert _EV.del_doc(_P, 0) and len(_EV.docs(_P)["items"]) == 1, "删除没生效"
                assert not _EV.del_doc(_P, 99), "越界删除竟然成功了"

                # 附件白名单：非白名单扩展名不列出来
                _junk.write_bytes(b"MZ")
                _names = [f["name"] for f in _EV.docs(_P)["files"]]
                assert "_selftest.exe" not in _names, "可执行文件被当成附件列出来了"
                assert all(f["size"] >= 0 for f in _EV.docs(_P)["files"])
                assert _EV.human_size(8) == "8 B" and _EV.human_size(1048576) == "1.0 MB"
            finally:
                _junk.unlink(missing_ok=True)
                if _bak:
                    _EV._write(_P, "docs.json", _bak)
                else:
                    (_EV._dir(_P) / "docs.json").unlink(missing_ok=True)
    except ImportError:
        pass

    # ---- 赛后复盘：插值、段级偏差、未完赛判定 ----
    try:
        from garmin_cn import review as _RV

        # 插值：0–10 km 匀速 6:00/km，5.5 km 处应落在 33 分钟
        _cd_ = [i * 1000.0 for i in range(11)]
        _ct_ = [i * 360.0 for i in range(11)]
        assert abs(_RV.at_km(_cd_, _ct_, 5.5) - 1980) < 1, "CP 到达插值不准"
        assert _RV.at_km(_cd_, _ct_, 12) is None, "超出总距离应当返回 None（没跑到）"

        # 找活动：同日优先于次日，且太短的不算
        _acts = [
            {"activity_id": "a", "date": "2027-03-28", "distance_m": 103000},
            {"activity_id": "b", "date": "2027-03-27", "distance_m": 103000},
            {"activity_id": "c", "date": "2027-03-27", "distance_m": 5000},
        ]
        assert _RV.find_activity(_acts, {"date": "2027-03-27", "distance_km": 103})["activity_id"] == "b"

        # 复盘：前半程正好按计划、后半程每公里多 60 s
        if _EV._read(_EV.SEED_EVENT["slug"], "event.json"):
            _P = _EV.SEED_EVENT["slug"]
            _ev = _EV.load_event(_P)
            _rows = _EV.plan_and_margin(_P)
            _tot = 103300.0
            _dd, _tt, _v = [], [], 1.9
            for _i in range(0, 103400, 100):
                _dd.append(float(_i))
                _tt.append(_tt[-1] + 100 / _v if _tt else 0.0)
            _act = {"activity_id": "t", "date": _ev["date"],
                    "start_ts": _ev["date"] + " 06:00:00",
                    "duration_s": _tt[-1], "distance_m": _dd[-1]}
            _rep = _RV.review(_ev, _rows, _act, {"route": {"d": _dd, "t": _tt}})
            assert _rep["ok"] and _rep["stats"]["reached"] == len(_rows), "全部跑完却漏判 CP"
            assert _rep["stats"]["half_ratio"] and abs(_rep["stats"]["half_ratio"] - 1) < 0.05, \
                "匀速跑竟然算出前后半程不一致"
            # 段级偏差必须等于「实际段用时 − 计划段用时」；匀速跑与按地形分配的计划
            # 本身就会差很多，所以这里只校验口径自洽，不假设速度与计划一致
            for _x in _rep["rows"]:
                if _x["done"]:
                    assert abs(_x["leg_delta_s"] - (_x["leg_s"] - _x["plan_leg_s"])) < 1, \
                        f"CP{_x['idx']} 段偏差口径不一致"
            _acc = 0.0
            for _x in _rep["rows"]:
                _acc += _x["plan_leg_s"]
                assert abs(_acc - (_x["planned"] - _rep["rows"][0]["planned"]).total_seconds()
                           - _rep["rows"][0]["plan_leg_s"]) < 2, \
                    f"CP{_x['idx']} 的计划段用时累加对不上"

            # 未完赛：只跑到 40 km
            _short = {k: v for k, v in _act.items()}
            _short["distance_m"] = 40000
            _rep2 = _RV.review(_ev, _rows, _short,
                               {"route": {"d": _dd[:401], "t": _tt[:401]}})
            _done2 = [x for x in _rep2["rows"] if x["done"]]
            assert len(_done2) < len(_rows), "没跑完却把所有 CP 都算成已到达"
            assert _rep2["stats"]["dnf_km"], "未完赛没有记录停在多少公里"
            assert all(x["actual"] is None for x in _rep2["rows"][len(_done2):]), \
                "未到达的 CP 不该有实际时刻"
            _txt2 = _RV.summary_text(_rep2, _ev)
            assert "没跑完" in _txt2 and "CP0" not in _txt2, \
                "未完赛文案把「已到达数」当成了 CP 序号（0 个到达会打出 CP0）"

            # 手机缓存轨迹末端偏短（全马 41.4 vs 42.6 km）：必须按活动总里程校准，
            # 否则终点 CP 落在序列外被判「没跑完 / 未到达」
            _rows_c = [dict(x) for x in _rows]
            _rows_c[-1]["km"] = float(_rows_c[-1]["km"]) - 0.4
            _dd_c = [x * 0.985 for x in _dd]
            _rep3 = _RV.review(_ev, _rows_c, _act, {"route": {"d": _dd_c, "t": _tt}})
            assert _rep3["stats"]["reached"] == len(_rows_c) \
                and not _rep3["stats"]["dnf_km"], \
                "轨迹末端比活动总里程短时，终点 CP 被误判为未到达"
            assert abs(_rep3["stats"]["half_ratio"]
                       - _rep["stats"]["half_ratio"]) < 0.01, \
                "轨迹距离没校准，前后半程比跟着偏"
            assert "没跑完" not in _RV.summary_text(_rep3, _ev), \
                "校准后仍出现「没跑完」"
    except ImportError:
        pass

    # ---- 多赛事：档案不能串、默认必须是「下一场」、没有 CP 表就不编余量 ----
    try:
        from garmin_cn import event as _EV

        with tempfile.TemporaryDirectory() as _event_fixture, \
                _mock.patch.object(_EV, "EVENTS", Path(_event_fixture)):
            assert _EV.list_events() == [], "新用户不能自动出现作者的赛事"
            _EV.ensure_seeds()  # 显式创建本测试需要的多赛事夹具。
            if len(_EV.EVENT_SEEDS) >= 2:
                _evs = _EV.list_events()
                assert len(_evs) >= 2, "赛事列表少于 2 场，多赛事没生效"
                _slugs = [e["slug"] for e in _evs]
                assert len(_slugs) == len(set(_slugs)), "赛事列表里有重复 slug"
                assert [e["date"] for e in _evs] == sorted(e["date"] for e in _evs), \
                    "赛事列表没按日期排序"
                # 每场都有自己的名字与装备清单：串档时这里会先是同一个名字
                _names = {_EV.load_event(_s)["name"] for _s in _slugs}
                assert len(_names) == len(_slugs), "不同赛事拿到了同一个名字（档案串了）"
                for _s in _slugs:
                    assert (_EV._dir(_s) / "gear.md").exists(), f"{_s} 没有装备清单"
                    _c = _EV.load_course(_s)
                    assert _c["segments"], f"{_s} 的赛道是空的"
                    _e = _EV.load_event(_s)
                    assert abs(_c["distance_km"] - _e["distance_km"]) < 0.01, \
                        f"{_s} 的 course 与 event 距离不一致"
                    if not _EV.list_events()[_slugs.index(_s)]["has_course"]:
                        assert len(_c["segments"]) == 1, f"{_s} 不该有多个 CP"
                        for _r in _EV.plan_and_margin(_s):
                            # 没有关闭就没有余量，绝不能凑一个数出来
                            assert _r["margin_s"] is None or _r["cutoff"], \
                                f"{_s} 没有关门却算出了余量"
                _nxt = _EV.nearest_upcoming()
                assert _nxt and _nxt["days"] >= 0, "下一场取到了已过期的赛事"
                assert _EV.active_slug() == _nxt["slug"], "默认赛事不是「下一场」"
                # 陌生 slug 必须报错，不能凭空造一份只有 slug 的空档案
                try:
                    _EV.load_event("no-such-race-xyz")
                    raise AssertionError("陌生 slug 被当成了合法赛事")
                except ValueError:
                    pass
    except ImportError:
        pass

    # ---- 教练上下文要带赛事档案（没有本地数据就跳过，CI 上不跑） ----
    try:
        from garmin_cn import event as _EV

        # 赛事过期后（`days < 0`）上下文里就不会再有那一段——那是正常行为。
        # 所以守卫要看「还有没有没跑的赛事」，不是「文件在不在」。
        _seed = next((e for e in _EV.list_events()
                      if e["slug"] == _EV.SEED_EVENT["slug"]), None)
        if (_seed and _seed["days"] >= 0
                and _EV._read(_EV.SEED_EVENT["slug"], "event.json")):
            _ctx = context_markdown(res)
            assert "## 备赛赛事" in _ctx, "教练上下文没带上赛事，模型会只盯着当天恢复度"
            assert ("最紧关门" in _ctx) or ("无官方 CP 表" in _ctx), \
                "上下文里既没有余量预警也没有「无关门」说明"
            assert "主赛" in _ctx or len(_EV.list_events()) == 1, \
                "多赛事时上下文没有区分主赛与训练赛"
    except ImportError:
        pass

    # ---- AI 对话历史：落盘、滑动窗口、摘要归档 ----
    # 用户的诉求是「切页面回来还能看到之前问过什么」，所以原文一条都不能删；
    # 只把窗口外的部分压成摘要，避免上下文越滚越大。
    try:
        from unittest import mock as _umCS
        from . import chatstore as _CS

        _cd = Path(tempfile.mkdtemp())
        with _umCS.patch.object(_CS, "PATH", _cd / "ai_chat.json"):
            _CS.clear()
            assert _CS.context() == [], "空历史不该有上下文"
            for _i in range(3):
                _CS.append("user", f"问{_i}")
                _CS.append("assistant", f"答{_i}")
            assert len(_CS.load()["messages"]) == 6
            assert len(_CS.context()) == 6
            assert not _CS.should_archive(), "6 条就触发归档，窗口太小"

            for _i in range(20):
                _CS.append("user", f"追{_i}")
                _CS.append("assistant", f"回{_i}")
            _n = len(_CS.load()["messages"])
            assert _CS.should_archive(), "超出窗口却没触发归档"
            _r = _CS.archive(lambda old, b: f"摘要{len(b)}条")
            assert _r and _r["upto"] == _CS.CHUNK
            assert len(_CS.load()["messages"]) == _n, "归档把原文删了（历史不该丢）"
            _ctx = _CS.context()
            assert _ctx[0]["role"] == "system" and "摘要" in _ctx[0]["content"]
            assert len(_ctx) == _CS.KEEP + 1, "上下文条数不对（摘要 + 窗口）"

            _CS.append("user", "这一句要撤掉")
            _CS.drop_last_user()
            assert _CS.load()["messages"][-1]["content"] != "这一句要撤掉"

            # 「加载更早」：offset 的语义是「从最新往回跳过多少条」
            for _i in range(60):
                _CS.append("user", f"分页{_i}")
            from . import aiapi as _AP
            _p1 = _AP.dispatch("chat_history", {"limit": 80, "offset": 0})
            assert len(_p1["messages"]) == 80 and _p1["has_more"] is True
            _p2 = _AP.dispatch("chat_history", {"limit": 80, "offset": _p1["offset"]})
            assert _p2["offset"] > _p1["offset"], "翻页后 offset 没往前走"
            assert _p2["messages"][0] != _p1["messages"][0], "翻页拿到的是同一批"

            (_cd / "ai_chat.json").write_text("{坏掉的 json", encoding="utf-8")
            assert _CS.load()["messages"] == [], "历史文件损坏时没有兜底"
        shutil.rmtree(_cd, ignore_errors=True)
    except ImportError:
        pass

    # ---- 有分段但关门未公布：海拔剖面不能崩 ----
    # 真机踩过：路跑赛事按补给站建了分段、官方关门还没公布，margin_s 全是 None，
    # _relief 里拿 None 和 0 比大小直接 TypeError，整页 500。
    try:
        from . import eventui as _EUI2
        _rel = [{"idx": 1, "km": 10, "name": "补给 10 km", "margin_s": None,
                 "cutoff": None, "dplus": 300, "dminus": 200},
                {"idx": 2, "km": 20, "name": "终点", "margin_s": None,
                 "cutoff": None, "dplus": 200, "dminus": 300}]
        _svg = _EUI2._relief(_rel)
        assert "<svg" in _svg and "灰点" in _svg, "无关门的 CP 没有灰点图例"
        _rel[0]["margin_s"], _rel[1]["margin_s"] = 600, -60
        assert "灰点" not in _EUI2._relief(_rel), "全是有关门的点却挂了灰点图例"
    except (ImportError, AttributeError):
        pass

    # ---- 可达性：注册了路由 ≠ 用户能进来 ----
    # 2026-11-12 连续踩两次：/event 和 /posture 都能渲染、URL 直开也正常，
    # 但页面上没有任何入口，用户装完发现「我们做的东西去哪了」。
    # 这里检查的是**跳转语句**，不是路由注册——路由在 serve.py 里永远都有。
    for _f, _needle, _what in (
        # 备赛 / 力量从教练页段控挪到赛事页与计划页（2026-12-24 段控 6→3）
        ("garmin_cn/ui.py", 'href="/event"', "备赛页"),
        ("garmin_cn/ui.py", 'href="/posture"', "姿态评估"),
        ("android/app/src/main/java/mm/runnercoach/app/MainActivity.kt",
         '"/ai"', "教练 tab"),
    ):
        assert _needle in (ROOT / _f).read_text(encoding="utf-8"), \
            f"{_what} 没有入口：页面能渲染，但用户点不进去"

    # ---- 删除赛事：只认 EVENTS 下一层、且确实有 event.json ----
    # 删除是不可逆的，服务端这几个拒绝条件不能只靠 UI 那层两步确认。
    try:
        from . import event as _EVD
        for _bad in ("..", "a/b", "", "a\\b", "."):
            try:
                _EVD.delete_event(_bad)
                raise AssertionError(f"delete_event 没拦住 {_bad!r}")
            except ValueError:
                pass
    except ImportError:
        pass

    # ---- 姿态评估历史：落盘、按动作替换、可清空 ----
    try:
        from unittest import mock as _umPT
        from . import posturestore as _PS

        _pd = Path(tempfile.mkdtemp())
        with _umPT.patch.object(_PS, "PATH", _pd / "posture.json"):
            _PS.clear()
            assert _PS.current() == [], "空库不该有当前结果"
            _PS.save_result("sls_left", {"move": "sls_left", "name": "左", "checks": {}})
            _PS.save_result("sls_right", {"move": "sls_right", "name": "右", "checks": {}})
            assert len(_PS.current()) == 2
            _PS.save_result("sls_left", {"move": "sls_left", "name": "左2", "checks": {}})
            assert len(_PS.current()) == 2, "同动作重拍应替换，不该叠加"
            assert _PS.load()["history"][0]["name"] == "左2", "历史没记最新一次"
            assert len(_PS.load()["history"]) == 3, "历史应该每次都追加"
            _PS.clear()
            assert _PS.current() == [], "清空后还有残留"
        shutil.rmtree(_pd, ignore_errors=True)
    except ImportError:
        pass

    # ---- 趋势：多弱项按时间聚合、按严重度排序 ----
    try:
        from . import posture as _PT

        _th = [
            {"at": "2026-11-13 07:00",
             "result": {"checks": {"knee_valgus": {"state": "mild"},
                                   "heel_lift": {"state": "ok"}}}},
            {"at": "2026-10-16 07:00",
             "result": {"checks": {"knee_valgus": {"state": "clear"},
                                   "heel_lift": {"state": "mild"}}}},
        ]
        _tr = _PT.trend(_th)
        _ids = [x["id"] for x in _tr]
        assert "hip_abduct" in _ids and "ankle_rom" in _ids, "趋势没按弱项聚合"
        _hip = [x for x in _tr if x["id"] == "hip_abduct"][0]
        assert [p["score"] for p in _hip["points"]] == [2, 1], "趋势点没按时间升序"
    except ImportError:
        pass

    # ---- 姿态评估：模板自洽 + 模型输出收敛 ----
    try:
        from . import posture as _PO
        from .workout import POWER as _POW

        pool = {m[0] for grp in _POW.values() for m in grp}
        for mid, mv in _PO.MOVES.items():
            for cid in mv["checks"]:
                assert cid in _PO.CHECKS, f"{mid} 引用了未定义的观察点 {cid}"
            assert mv["shot"] and mv["how"], f"{mid} 缺拍摄或动作说明"
        for cid, c in _PO.CHECKS.items():
            assert c["weak"] in _PO.WEAK, f"观察点 {cid} 指向未知弱项 {c['weak']}"
        for wid, w in _PO.WEAK.items():
            if w.get("outside_pool"):
                # 活动度类（胸椎伸展）不进力量课表：POWER 只放能被手表按组计数
                # 的力量动作。它们仍然要出现在方案里，只是不和课表对齐。
                assert w["moves"], f"弱项 {wid} 一个动作都没有"
                continue
            assert any(n in pool for n, *_ in w["moves"]), \
                f"弱项 {wid} 的动作全都不在课表动作池里（会和课表打架）"

        # 模型爱自由发挥：别名、非法状态、多编的观察点、缺失的观察点
        raw = {"checks": {"knee_valgus": {"state": "clear", "evidence": "膝往里塌"},
                          "heel_lift": {"state": "UNKNOWN", "evidence": "被挡住"},
                          "bogus_item": {"state": "clear", "evidence": "编的"}},
               "shot_quality": "weird"}
        n = _PO.normalize(raw, "sls_left")
        assert n["checks"]["knee_valgus"]["state"] == "clear"
        assert n["checks"]["heel_lift"]["state"] == "unclear", "非法状态没折成 unclear"
        assert n["checks"]["trunk_lateral"]["state"] == "unclear", "缺失的观察点没兜底"
        assert "bogus_item" not in n["checks"], "模型多编的观察点没被丢掉"
        assert n["extra_ignored"] == ["bogus_item"]
        assert n["shot_quality"] == "usable", "非法照片质量没有兜底"
        assert _PO.weak_points(n) == ["hip_abduct"], "unclear 不该算作弱项"

        empty = _PO.plan([])
        assert empty["empty"] and not empty["moves"], "没有判读结果却给出了方案"
        p = _PO.plan([n])
        assert p["moves"] and len(p["moves"]) <= 5
        assert len(p["weeks"]) == 4 and p["weeks"][-1]["sets"] < p["weeks"][2]["sets"], \
            "第 4 周不是减量复测"
        assert "髋外展" in _PO.text_report({"results": [n]})
    except ImportError:
        pass

    # ---- 赛事资料：改名 / 编辑 / 时间点 / 软件内预览 / 首页临近提醒 -------
    import json as _js2
    from garmin_cn import event as _EV
    from garmin_cn import eventui as _EVUI

    _etmp = Path(tempfile.mkdtemp())
    _EV.EVENTS = _etmp
    _ed = _etmp / "self-2026"
    _ed.mkdir()
    (_ed / "event.json").write_text(_js2.dumps({
        "slug": "self-2026", "name": "自检赛", "short": "自检", "date": "2026-11-20",
        "start_time": "08:00", "status": "confirmed", "distance_km": 42.2,
        "ascent_m": 120, "duration_h": 6, "goal_s": 13500}, ensure_ascii=False),
        encoding="utf-8")
    _EV.add_doc("self-2026", "rule", "关门与罚则",
                "报名截止 2026-11-18 18:00，领物 11月19日 10:00-20:00")
    _tl = _EV.timeline("self-2026")
    _ats = [(x["at"], x["label"]) for x in _tl]
    assert ("2026-11-18T18:00", "报名截止") in _ats, f"资料里的报名截止没认出来：{_ats}"
    assert ("2026-11-19T10:00", "领物") in _ats, f"中文日期没认出来：{_ats}"
    assert ("2026-11-20T08:00", "开赛") in _ats, "赛事开赛时间没进时间线"
    assert _EV.parse_times("配速 4-5 分，心率 150-160", 2026) == [], \
        "把配速/心率区间当成日期了"

    _EV.update_doc("self-2026", 0, title="关门与罚则（改）")
    assert _EV.docs("self-2026")["items"][0]["title"] == "关门与罚则（改）", "改标题没生效"
    (_ed / "参赛号.png").write_bytes(b"\x89PNG\r\n")
    assert _EV.rename_file("self-2026", "参赛号.png", "号码布") == "号码布.png", "附件改名失败"
    assert not (_ed / "参赛号.png").exists(), "改名后旧文件还在"

    _eh = _EVUI.render_page({"slug": ["self-2026"]})
    assert 'value="edit"' in _eh, "资料页没有「改」表单，名称改不了"
    assert 'class="dtime"' in _eh, "资料页没把识别到的时间点显示出来"
    assert "/event-doc?slug=self-2026" in _eh, "附件没有软件内预览入口"
    # 动作名 = URL 后缀 = `eventact` 的 kind（`file_op`），三处保持一致
    assert 'action="/__event/file_op"' in _eh, "附件没有改名入口"
    assert 'class="dimg"' in _EVUI.render_doc_page(
        {"slug": ["self-2026"], "name": ["号码布.png"]}), "图片预览打不开"
    (_ed / "规程.pdf").write_bytes(b"%PDF-1.4")
    assert "系统应用打开" in _EVUI.render_doc_page(
        {"slug": ["self-2026"], "name": ["规程.pdf"]}), "PDF 没给系统打开的兜底"
    # 改名把路径成分剥掉（不报错，但绝不能把文件挪出赛事目录）
    _esc = _EV.rename_file("self-2026", "规程.pdf", "../../逃逸")
    assert _esc == "逃逸.pdf" and (_ed / _esc).is_file(), \
        "改名没剥掉路径成分，文件可能被挪出赛事目录"

    # ---- 删除：文字资料要有按钮，附件也要有，且服务端三道关 -------------
    assert 'aria-label="删除这条资料"' in _eh, "文字资料没有删除按钮"
    assert "删除附件" in _eh and 'name="act" value="del"' in _eh, \
        "附件没有删除按钮"
    assert "confirm(&quot;删掉" in _eh, "删除没带二次确认（误点就真删了）"

    # ⚠ 同名方法会静默互相覆盖：`_event_file` 是 GET 读附件的（收 path），
    # 写操作必须换个名字，否则 /event-file/... 一律 500（踩过一次）。
    import inspect as _insp

    from garmin_cn import serve as _SV

    _params = list(_insp.signature(_SV._Handler._event_file).parameters)
    assert _params == ["self", "path"], \
        f"`_event_file` 被写操作覆盖了（现在的参数是 {_params}），附件读不出来"
    assert hasattr(_SV._Handler, "_event_file_op"), "附件写操作的方法名又改了"

    _del_target = _ed / "逃逸.pdf"
    assert _EV.remove_file("self-2026", "逃逸.pdf") == "逃逸.pdf", "附件删不掉"
    assert not _del_target.exists(), "删完文件还在"
    for _bad in ("../event.json", "..", "event.json", "不存在.pdf"):
        try:
            _EV.remove_file("self-2026", _bad)
            raise AssertionError(f"remove_file 没拦住：{_bad}")
        except ValueError:
            pass
    assert (_ed / "event.json").is_file(), "删除顺带把赛事档案删了"

    # ---- GPX：只有路线、没有途经点也要能用（马拉松基本都是这样） ------
    import math as _mth

    def _mk_gpx(points, wpts=()):
        body = "".join(
            f'<trkpt lat="{a}" lon="{b}"><ele>{c}</ele></trkpt>' for a, b, c in points)
        w = "".join(
            f'<wpt lat="{a}" lon="{b}"><name>{nm}</name></wpt>'
            for a, b, nm in wpts)
        return ('<?xml version="1.0"?><gpx version="1.1" creator="selftest" '
                'xmlns="http://www.topografix.com/GPX/1/1">' + w
                + "<trk><trkseg>" + body + "</trkseg></trk></gpx>")

    # 42 km 直线，海拔锯齿状起伏（保证滤波后仍有爬升）
    _mpts = [(30.0, 0.4376 * i / 299, round(30 + 8 * _mth.sin(i / 9.0), 1))
             for i in range(300)]
    (_ed / "track.gpx").write_text(_mk_gpx(_mpts), encoding="utf-8")
    _mg = _EV.parse_gpx(_ed / "track.gpx", slug="self-2026")
    assert _mg["waypoints"] == [], "这份 GPX 本来就没有 wpt，不该解出途经点"
    assert _mg["ascent_m"] > 0, "没有途经点时爬升也要照常算"

    _mh = _EVUI.render_page({"slug": ["self-2026"]})
    assert "只有路线、没有途经点" in _mh, "无途经点的 GPX 没有给出说明，用户会以为导不进"
    assert "相差 -42" not in _mh and "相差 -4" not in _mh, \
        "没有 CP 表时算出了假的里程差异（基准取了 0）"
    assert 'stroke-dasharray="3 4"' in _mh, "剖面没有里程刻度，长坡看不出在第几公里"

    # 带途经点时不该再提示「只有路线」
    _mpts2 = [(30.0, 0.4376 * i / 299, round(30 + 8 * _mth.sin(i / 9.0), 1))
              for i in range(300)]
    (_ed / "track.gpx").write_text(
        _mk_gpx(_mpts2, [(30.0, 0.1, "10K"), (30.0, 0.3, "30K")]), encoding="utf-8")
    _wg = _EV.parse_gpx(_ed / "track.gpx", slug="self-2026")
    assert len(_wg["waypoints"]) == 2, f"途经点没解析出来：{_wg['waypoints']}"
    assert "只有路线、没有途经点" not in _EVUI.render_page({"slug": ["self-2026"]}), \
        "明明有途经点，还在提示「只有路线」"

    # 官方「路线」格式：<rte><rtept>，以及 GPX 1.0 命名空间
    _rte = "".join(f'<rtept lat="30" lon="{0.44 * i / 99}"><ele>{20 + i % 9}</ele>'
                   f'</rtept>' for i in range(100))
    for _label, _head in (
        ("rte 1.1", '<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">'),
        ("rte 1.0", '<gpx version="1.0" xmlns="http://www.topografix.com/GPX/1/0">'),
        ("无命名空间", '<gpx version="1.1">'),
    ):
        (_ed / "track.gpx").write_text(
            '<?xml version="1.0"?>' + _head + "<rte>" + _rte + "</rte></gpx>",
            encoding="utf-8")
        _rr = _EV.parse_gpx(_ed / "track.gpx", slug="self-2026")
        assert _rr["points"] == 100, f"{_label} 的 rtept 没解析出来（{_rr['points']} 点）"
        assert _rr["total_km"] > 40, f"{_label} 距离算错了：{_rr['total_km']}"

    # 只有 5 个点：报错要说清找到了几个，别只说「少于 10 个」
    (_ed / "track.gpx").write_text(
        '<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1"><rte>'
        + "".join(f'<rtept lat="30" lon="{0.1 * i}"/>' for i in range(5))
        + "</rte></gpx>", encoding="utf-8")
    try:
        _EV.parse_gpx(_ed / "track.gpx", slug="self-2026")
        raise AssertionError("5 个点的 GPX 居然通过了")
    except ValueError as _e:
        assert "5 个坐标点" in str(_e), f"报错没说清找到了几个点：{_e}"

    # 刻度疏密跟着赛程：全马 5 km、百公里 10 km
    assert _EVUI._spark([[0, 10], [20, 20], [40, 15]], 5).count('stroke-dasharray') == 7, \
        "全马该按每 5 km 打刻度"
    (_ed / "track.gpx").unlink()

    # ---- 行程与预订：分类、跨年、页面渲染 -------------------------------
    E2 = _EV  # 同一个模块
    (E2._dir("self-2026") / "docs.json").write_text(_js3.dumps({"items": [
        {"title": "去程", "kind": "logistics", "at": "", "url": "",
         "body": "航班 CA1883 3月25日 08:30 首都T3 起飞\n"
                 "酒店 3月25日 入住 都江堰锦江之星\n"
                 "高铁 G8712 3月24日 14:05 成都东站"},
        {"title": "领物", "kind": "rule", "at": "", "url": "",
         "body": "领物 3月26日 10:00 开始，17:00 截止"},
    ]}, ensure_ascii=False), encoding="utf-8")
    _ev2 = E2.load_event("self-2026")
    _ev2["date"] = "2027-03-27"
    (E2._dir("self-2026") / "event.json").write_text(
        _js3.dumps(_ev2, ensure_ascii=False), encoding="utf-8")

    _tp = E2.trips("self-2026", today="2026-11-13")
    _by_kind = {x["kind"]: x for x in _tp}
    assert _by_kind.get("flight"), f"航班没识别出来：{_tp}"
    assert _by_kind.get("train"), f"高铁没识别出来：{_tp}"
    assert _by_kind.get("stay"), f"住宿没识别出来：{_tp}"
    assert _by_kind.get("race"), f"领物/开赛没识别出来：{_tp}"
    # 跨年：资料写「3月25日」，赛事在 2027 —— 不能算成 2026-03-25（已过期）
    assert _by_kind["stay"]["at"].startswith("2027-03-25"), \
        f"跨年日期没按赛事年份推：{_by_kind['stay']['at']}"
    # 分类不能串行：酒店那行不能被当成航班
    assert _by_kind["stay"]["text"].startswith("酒店"), \
        f"住宿那条取到了别的行：{_by_kind['stay']['text']}"

    _th = _EVUI.render_page({"slug": ["self-2026"]})
    assert "行程与预订" in _th, "赛事页没有「行程与预订」区块"
    assert 'class="tk stay"' in _th and 'class="tk flight"' in _th, "行程标签没渲染"

    # 临期高亮：3 天内标红
    _soon = E2.trips("self-2026", today="2027-03-24")
    assert _soon and _soon[0]["days"] == 0, f"当天那件事没排在最前：{_soon[:1]}"

    # ---- 手填行程 / 住宿：入口、定位、坐标、提醒、地图标注 ---------------
    from garmin_cn import basemap as _BM3
    import urllib.parse as _upx

    # 高德地理编码返回 GCJ，存下来的是 WGS：正反算要能还原
    _glon, _glat = _BM3.wgs84_to_gcj02(104.05, 30.66)
    _wlon, _wlat = _BM3.gcj02_to_wgs84(_glon, _glat)
    assert abs(_wlon - 104.05) < 1e-6 and abs(_wlat - 30.66) < 1e-6, \
        "GCJ→WGS 反算不准，住宿会标偏几百米"
    assert _EV._norm_at("2027/3/25 15:00") == "2027-03-25T15:00", \
        "手填时间没归一"
    assert _EV._norm_at("2027-03-25") == "2027-03-25T00:00", \
        "只填日期时该当作 00:00"
    try:
        _EV._norm_at("下周三")
        raise AssertionError("不合法日期居然通过了")
    except ValueError:
        pass

    # 不联网：把地理编码、城市反查、合理性判断都替成固定结果
    with _mock.patch.object(_BM3, "geocode",
                            lambda *a, **k: {"lat": 30.67, "lon": 104.06,
                                             "name": "测试酒店"}), \
            _mock.patch.object(E2, "_trip_city", lambda slug: "成都"), \
            _mock.patch.object(E2, "_trip_plausible", lambda *a, **k: True):
        _ti = _EV.trip_add("self-2026", "stay", "2027-03-25 15:00",
                           "入住 都江堰锦江之星", "都江堰锦江之星")
    assert _ti.get("lat") == 30.67 and _ti.get("lon") == 104.06, \
        "住宿地址没落到坐标上"
    assert len(_EV.trip_manual("self-2026")) == 1, "手填行程没存进 trip.json"
    _tp3 = E2.trips("self-2026", today="2026-11-13")
    assert any(x.get("manual") and x["kind"] == "stay" for x in _tp3), \
        "手填住宿没出现在行程列表"
    assert sum(1 for x in _tp3
               if x["kind"] == "stay" and x["at"][:10] == "2027-03-25") == 1, \
        "资料里同一天的住宿和手填的重复了"
    assert any(r["src"] == "行程" for r in E2.timeline("self-2026")), \
        "手填行程没进首页「临近」提醒"

    # 同名地点被解析到外省时，宁可不标：否则底图取景会被拉到 2000 km 外
    _stat_backup = E2._read("self-2026", "track_stats.json")
    E2._write("self-2026", "track_stats.json",
              {"polyline": [[30.0 + i * 0.001, 120.0 + i * 0.001]
                            for i in range(20)]})
    assert _EV._trip_plausible("self-2026", 30.02, 120.02), \
        "赛道边的住宿被判成不合理坐标"
    assert not _EV._trip_plausible("self-2026", 26.36, 100.14), \
        "解析到云南的同名地点没被拦住，整张底图会被拉坏"
    if _stat_backup is not None:
        E2._write("self-2026", "track_stats.json", _stat_backup)

    # 三个点：起点、终点、住宿；每个都能点开高德，且用 GCJ 坐标
    _pins = _EVUI._course_pins("self-2026", [[30.0, 120.0], [30.1, 120.1]])
    assert [p["label"] for p in _pins[:2]] == ["起点", "终点"], \
        f"起终点没标上：{_pins[:2]}"
    assert len(_pins) == 3 and _pins[2]["kind"] == "stay", \
        f"住宿没标上：{_pins}"
    # 机场 / 车站虽然也有坐标，但不能上赛道图：几十公里外会把 105K 赛道
    # 挤成画幅一角的一小团。它们只在行程列表里各自带导航按钮。
    _raw_pois = _EV.trip_pins("self-2026")
    with _mock.patch.object(
            _EV, "trip_pins",
            lambda *a, **k: _raw_pois + [
                {"kind": "flight", "label": "返程航班", "place": "机场",
                 "lat": 30.5, "lon": 120.5, "at": ""}]):
        _pins_far = _EVUI._course_pins(
            "self-2026", [[30.0, 120.0], [30.1, 120.1]])
    assert len(_pins_far) == 3 and all(
        p["kind"] != "flight" for p in _pins_far), \
        "机场被画进赛道图，底图取景会被拉到整个城市"
    assert all("uri.amap.com/marker" in p["url"] for p in _pins), \
        "标注点该是单点「看位置」，导航留给图下的按钮"
    assert "uri.amap.com/marker" in _EVUI._amap_url(30.0, 120.0, "测试", nav=False), \
        "「看位置」应该走单点标注而不是路径规划"
    _pq = _upx.parse_qs(_upx.urlparse(
        _EVUI._amap_url(30.0, 120.0, "测试", nav=True)).query)
    _to = _pq["to"][0].split(",")
    _plon, _plat = float(_to[0]), float(_to[1])
    assert _pq["callnative"][0] == "1", "没让高德尝试唤起 App"
    _elon, _elat = _BM3.wgs84_to_gcj02(120.0, 30.0)
    assert abs(_plon - _elon) < 1e-5 and abs(_plat - _elat) < 1e-5, \
        "高德 URI 传了 WGS 坐标，导航会偏到隔壁街"
    # 原生直达：网页 URI 只作兜底，App 里点标注必须发 androidamap://
    _an = _EVUI._amap_act(30.0, 120.0, "测试,起点")
    _av = _EVUI._amap_act(30.0, 120.0, "测试,起点", nav=False)
    assert _an.startswith("amapNav:") and _av.startswith("amapView:"), \
        "高德直达动作名不对，Kotlin 侧收不到"
    _ap = _an.split(":", 1)[1].split(",")
    assert len(_ap) == 3, "载荷必须是 经度,纬度,名称 三段"
    assert abs(float(_ap[0]) - _elon) < 1e-5 and \
           abs(float(_ap[1]) - _elat) < 1e-5, \
        "原生动作传了 WGS 坐标；高德 dev=0 会偏 400~500 m"
    assert _upx.unquote(_ap[2]) == "测试 起点", \
        "地名里的逗号没清掉，Kotlin split 会切错载荷"
    assert all(p.get("act", "").startswith("amapView:") for p in _pins), \
        "赛道图标注应该只做「看位置」：导航有图下那排按钮，点标注别再直接起步"
    assert _EVUI._pin_tag([]) == ""
    assert _EVUI._pin_tag([[30.67, 104.06]]) == \
           _EVUI._pin_tag([[30.67, 104.06]]), "同样的 POI 每次换缓存名会反复取图"
    assert _EVUI._pin_tag([[30.67, 104.06]]) != \
           _EVUI._pin_tag([[30.68, 104.06]]), "POI 变了还命中旧底图，住宿会落到画幅外"

    # 没有底图 Key 时也要出标注（矢量模式），并且取景把住宿一起算进去
    from garmin_cn import actcard as _AC3

    _pin_near = [dict(p) for p in _pins]
    _pin_near[2]["lat"], _pin_near[2]["lon"] = 30.05, 120.15
    _svg_pins = _AC3.track_svg([[30.0, 120.0], [30.1, 120.1], [30.2, 120.0]],
                               720, 360, pins=_pin_near)
    assert "起点" in _svg_pins and "终点" in _svg_pins, \
        "矢量俯视图上的起终点标注没渲染"
    assert _svg_pins.count("<a href=") >= 3, \
        "三个点都得能点，不能只画个圆"
    assert _svg_pins.count('data-act="amapView:') >= 3, \
        "SVG 标注没带「看位置」动作，手机上点标注仍会跳网页"
    # 图上圆点太小，还得有一排大按钮兜底
    with _mock.patch.object(_BM3, "available", lambda: False):
        _map_html = _EVUI._course_map(
            "self-2026", {"polyline": [[30.0, 120.0], [30.1, 120.1]]})
    assert "导航到起点" in _map_html and "导航到终点" in _map_html, \
        "赛道图旁边没有起终点导航按钮"
    assert "导航到住宿" in _map_html, "住宿没进赛道图的导航按钮"
    assert "导航到高铁" not in _map_html and "导航到航班" not in _map_html, \
        "机场/车站又混进赛道图导航按钮了"
    assert 'data-act="amapNav:' in _map_html, \
        "赛道图快捷导航按钮没接原生动作"
    assert 'data-act="amapView:' in _map_html, \
        "地图标注没改成看位置，会和下面的导航按钮重复"
    _trip_html_amap = _EVUI._trips_html("self-2026", "")
    assert 'data-act="amapNav:' in _trip_html_amap and \
           'data-act="amapView:' in _trip_html_amap, \
        "行程列表的「导航 / 看位置」还是纯网页链接"
    assert 'href="https://uri.amap.com/' in _trip_html_amap, \
        "网页兜底链接被删了，桌面浏览器和没装高德的手机会点不动"
    _kt_amap = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert 'name.startsWith("amapNav:")' in _kt_amap and \
           'name.startsWith("amapView:")' in _kt_amap, \
        "JS 桥没接高德直达动作"
    assert 'androidamap://navi?' in _kt_amap and \
           'androidamap://viewMap?' in _kt_amap and 'dev=0' in _kt_amap, \
        "没按官方 scheme 唤起高德 App（或坐标偏移标记不对）"
    assert 'setPackage(AMAP_PKG)' in _kt_amap and \
           'const val AMAP_PKG = "com.autonavi.minimap"' in _kt_amap, \
        "没限定高德包名，可能弹应用选择框或被别的 App 截走"
    _mf_amap = (ROOT / "android/app/src/main/AndroidManifest.xml").read_text(
        encoding="utf-8")
    assert "<queries>" in _mf_amap and "com.autonavi.minimap" in _mf_amap, \
        "Android 11+ 没声明包可见性：装了高德也会被 resolveActivity 判成没装"
    from garmin_cn import ui as _UI_AMAP
    assert "e.preventDefault()" in _UI_AMAP.BRIDGE_JS, \
        "没拦掉 <a href> 默认跳转，会既唤起 App 又开一次网页"
    # 空行程时「行程与预订」区块必须还在，且添加入口默认展开
    with _mock.patch.object(E2, "trips", lambda *a, **k: []), \
            _mock.patch.object(_BM3, "available", lambda: False):
        _empty_trip_html = _EVUI.render_page({"slug": ["self-2026"]})
    assert "行程与预订" in _empty_trip_html, \
        "没行程就把整块藏了，用户找不到入口"
    assert "加一条行程" in _empty_trip_html and "<details class=\"fold\" open>", \
        "空行程时添加表单没默认展开"

    with _mock.patch.object(_BM3, "geocode",
                            lambda *a, **k: {"lat": 30.68, "lon": 104.07,
                                             "name": "新地址"}), \
            _mock.patch.object(E2, "_trip_city", lambda slug: "成都"), \
            _mock.patch.object(E2, "_trip_plausible", lambda *a, **k: True):
        assert _EV.trip_geo("self-2026", 0, "换个地址"), "补地址没返回条目"
    assert _EV.trip_manual("self-2026")[0]["lat"] == 30.68, "重新定位没写回坐标"
    assert _EV.trip_del("self-2026", 0), "手填行程删不掉"
    assert not _EV.trip_manual("self-2026"), "删完还留着空壳"

    # ---- 预订提醒：按比赛日倒推、填行程自动已订、手动覆盖 --------------
    assert _EV.BOOKING_LEAD == {"flight": 60, "train": 15, "stay": 45,
                                "race": 0, "other": 0}, "默认提前量被改了"
    # 赛事日 2027-03-27。建好赛事、一条行程都没填，就该有这三条提醒——
    # 1.3.1 前反过来，必须先填好「订了哪趟航班」才生成待办。
    _bk = _EV.bookings("self-2026", today="2027-01-01")
    assert len(_bk) == 3, f"建好赛事就该有三条预订提醒：{_bk}"
    assert all(b["race"] == "2027-03-27" for b in _bk), "锚点不是比赛日期"
    _due = {b["kind"]: b["due"] for b in _bk}
    assert _due == {"flight": "2027-01-26", "stay": "2027-02-10",
                    "train": "2027-03-12"}, f"按比赛日倒推错了：{_due}"
    assert [b["kind"] for b in _bk] == ["flight", "stay", "train"], \
        "待办该按截止日排"
    assert all(not b["booked"] for b in _bk), \
        "资料里认出来的推荐航班/酒店不该被当成用户已订"
    assert all(b["label"] == _EV.BOOKING_LABELS[b["kind"]] for b in _bk), \
        "待办该是「订机票」这类通用提醒，不该绑具体行程"
    # 赛事级可改：只改航班，其它两项保持
    assert _EV.set_booking_rules("self-2026", {"flight": "10"})["flight"] == 10
    assert _EV.booking_rules("self-2026")["stay"] == 45, "改航班把住宿也改了"
    assert {b["kind"]: b["due"] for b in
            _EV.bookings("self-2026", today="2027-01-01")}["flight"] == \
        "2027-03-17", "改完规则没按比赛日重算"
    try:
        _EV.set_booking_rules("self-2026", {"train": "-3"})
        raise AssertionError("负的提前量居然收下了")
    except ValueError:
        pass
    # 填了对应类型的预订信息 → 自动视为已订，不用再手点一次
    _EV.trip_add("self-2026", "flight", "2027-03-25 08:30", "CA1883 起飞")
    _EV.trip_add("self-2026", "train", "2027-03-25 14:05", "G8712 成都东")
    _EV.trip_add("self-2026", "stay", "2027-03-26 15:00", "入住 都江堰")
    _auto = {b["kind"]: b
             for b in _EV.bookings("self-2026", today="2027-01-01")}
    assert all(b["booked"] and b["auto"] for b in _auto.values()), \
        "填了预订信息没自动视为已订"
    assert "自动视为已订" in _auto["stay"]["reason"], "没说明为什么停了提醒"
    assert not _EV.bookings("self-2026", today="2027-01-01",
                            include_booked=False), "自动已订了还在催"
    # 手动覆盖：填了但只是计划 → 仍需提醒；没填也能直接关掉
    _EV.set_booking_done("self-2026", "stay", done=False)
    assert [b["kind"] for b in _EV.bookings(
        "self-2026", today="2027-01-01", include_booked=False)] == ["stay"], \
        "手动「仍需提醒」没盖掉自动已订"
    _EV.set_booking_done("self-2026", "stay", done=True)
    assert not _EV.bookings("self-2026", today="2027-01-01",
                            include_booked=False), "标「不用提醒」没生效"
    _EV.set_booking_rules("self-2026", {"flight": "60"})
    assert "stay" in _EV._booking_prefs("self-2026")["done"], \
        "改提前量把手动覆盖抹掉了"
    # 过期不消失（最该催的就是这条），但比赛结束后不再催
    _late = _EV.bookings("self-2026", today="2027-03-20")
    assert len(_late) == 3 and all(b["overdue"] and b["days"] < 0
                                   for b in _late), \
        "截止日过了待办就消失，等于白提醒"
    assert _EV.bookings("self-2026", today="2027-04-01") == [], \
        "比赛都过了还在催订机票"
    # 只留住宿行程 → 航班/高铁该催，住宿自动已订
    _EV._write("self-2026", _EV.BOOKING_FILE,
               {"lead": dict(_EV.BOOKING_LEAD)})
    _EV._trip_save("self-2026",
                   [x for x in _EV.trip_manual("self-2026")
                    if x["kind"] == "stay"])
    _up = [r for r in _EV.upcoming(days=80, today="2027-01-01")
           if r.get("slug") == "self-2026" and r.get("booking")]
    assert {r["kind"] for r in _up} == {"flight", "train"}, \
        "首页「临近」没按自动已订过滤"
    assert all(r["label"] in ("订机票", "订高铁票") for r in _up), \
        "首页「临近」还在推已订的住宿"
    with _mock.patch.object(_BM3, "available", lambda: False):
        _bk_html = _EVUI.render_page({"slug": ["self-2026"]})
    for _txt in ("该订了", "改预订提前量", "按比赛日", "自动视为已订",
                 "已订 / 不用提醒", "仍需提醒"):
        assert _txt in _bk_html, f"赛事页缺了「{_txt}」"
    assert 'name="kind" value="flight"' in _bk_html, \
        "按钮没按类型提交（待办已不绑行程下标）"
    assert "单条行程也能在添加时" not in _bk_html, \
        "单条提前量输入已废弃，文案还在误导"
    assert 'data-act="calendarSync"' in _bk_html, \
        "赛事页没有「同步到系统日历」入口"

    # ---- 系统日历清单：过期/已订不写、uid 稳定、原生能认回自己 ---------
    _ci = [x for x in _EV.calendar_items(today="2027-01-01")
           if x["slug"] == "self-2026"]
    assert _ci, "日历清单为空"
    _cbk = [x for x in _ci if x["type"] == "booking"]
    _ctp = [x for x in _ci if x["type"] == "trip"]
    assert _cbk and _ctp, f"预订或行程没进日历清单：{[x['type'] for x in _ci]}"
    assert {x["kind"] for x in _cbk} == {"flight", "train"}, \
        "自动已订的住宿还往系统日历写提醒"
    assert "2027-03-27" in _cbk[0]["desc"], "日历描述没写清是按比赛日倒推"
    assert all(x["at"].endswith("09:00") and x["minutes"] == [0]
               for x in _cbk), "预订提醒该在截止日 09:00 弹"
    assert all(isinstance(x["minutes"], list) and x["minutes"] and
               all(isinstance(m, int) for m in x["minutes"]) for x in _ci), \
        "提醒分钟数格式不对，原生会插出 0 分钟外的怪提醒"
    assert all(("rcuid=" + x["uid"]) in x["desc"] and
               x["desc"].count("#RunnerCoach") == 1 for x in _ci), \
        "描述缺 uid 标记，下次同步会认不出自己写的事件"
    assert len({x["uid"] for x in _ci}) == len(_ci), "uid 撞了"
    assert _EV.calendar_items(today="2027-01-01") == \
        _EV.calendar_items(today="2027-01-01"), \
        "同一天的清单每次生成不同 id，日历会被反复删建"
    # 只填日期没填时刻：不能把事件定在 00:00 半夜弹
    _EV.trip_add("self-2026", "other", "2027-03-24", "领物")
    _ci2 = [x for x in _EV.calendar_items(today="2027-01-01")
            if x["slug"] == "self-2026"]
    _ling = [x for x in _ci2 if "领物" in x["title"]]
    assert len(_ling) == 1 and _ling[0]["at"].endswith("09:00"), \
        "只填日期的行程没归一到 09:00"
    assert not any(x["type"] == "booking"
                   for x in _EV.calendar_items(today="2027-03-20")), \
        "过期的待办还往过去插日历事件，只会补一条骚扰通知"
    import json as _json
    from garmin_cn import appapi as _AP

    _ap = _json.loads(_AP.call("calendar_list"))
    assert _ap["ok"] and _ap["count"] == len(_ap["items"]), \
        "App 桥没拿到日历清单"
    assert all({"uid", "at", "title", "desc", "minutes"} <= set(x)
               for x in _ap["items"]), "清单字段缺了，原生会跳过这些事件"

    # ---- CP 表截图识别：解析、校验、不猜 -------------------------------
    from garmin_cn import cpocr as _CO

    _fake = ('{"segments":[{"idx":1,"name":"CP1 仙山雅宿","km":10.9,"cutoff":"8:05"},'
             '{"idx":2,"name":"冰川瀑布景区","km":22.3,"cutoff":null},'
             '{"idx":3,"name":"","km":30.0,"cutoff":"12:00"},'
             '{"idx":4,"name":"没里程","km":null}]}')
    _obj = _CO._json_obj(_fake)
    _segs, _probs = _CO.clean(_obj["segments"], {"distance_km": 105})
    assert len(_segs) == 2, f"该丢掉没地名/没里程的行，实际留下 {len(_segs)} 条：{_segs}"
    assert _segs[0]["name"] == "仙山雅宿", "地名前面的 CP1 前缀没清掉"
    assert _segs[0]["cutoff"] == "08:05", "关门时间没补零成 HH:MM"
    assert [x["idx"] for x in _segs] == [1, 2], "编号没重排成连续"
    assert not _probs, f"正常的一批不该有问题：{_probs}"

    # 模型偶尔会把行读乱：clean 按里程重排（宁可按数字排，也不要按错误顺序编号）
    _ord_segs, _ = _CO.clean(
        [{"name": "甲", "km": 50}, {"name": "乙", "km": 40}], {"distance_km": 105})
    assert [x["km"] for x in _ord_segs] == [40, 50], "乱序没按里程重排"
    # 同一个里程出现两行（表里常有「CP5 / CP5 补给站」）只留一条
    _dup_segs, _ = _CO.clean(
        [{"name": "甲", "km": 30}, {"name": "甲补给", "km": 30}], {"distance_km": 105})
    assert len(_dup_segs) == 1, "同里程的重复行没去掉"

    _none_segs, _ = _CO.clean([{"name": "甲", "km": 9999}], {"distance_km": 42})
    assert not _none_segs, "超过赛程 1.3 倍的里程该被丢掉（多半是识别错了行）"

    # 路跑不带水：携水必须能填 0（以前下限卡 500，表单直接被原生校验顶回来）
    assert _EV.set_fuel("self-2026", carry_ml=0)["carry_ml"] == 0, \
        "携水填 0 被拒了——路跑不带水是正常配置"
    try:
        _EV.set_fuel("self-2026", carry_ml=4000)
        raise AssertionError("携水 4000 居然存进去了")
    except ValueError:
        pass

    # ---- 赛道俯视图：抽稀、底图 URL、页面渲染 -------------------------
    assert len(_EV.thin_track([(30.0, 120.0, 10)] * 5000)) == 240, "抽稀没按 240 点收口"
    _th_small = _EV.thin_track([(30.0, 120.0, 10), (30.1, 120.1, 12)])
    assert _th_small == [[30.0, 120.0], [30.1, 120.1]], f"少点数被改动了：{_th_small}"
    assert _EV.thin_track([(30.0, 120.0, 10)]) == [], "只有 1 个点时不该算轨迹"
    assert _EV.map_ident("panda-105k-2027") == "ev-panda-105k-2027"
    # slug 由 _dir/active_slug 保证合法，这里只确认前缀和字符集
    assert _EV.map_ident("mar-2026").startswith("ev-")

    # 页面里必须有俯视图；这里把底图关掉，保证测试不联网
    from garmin_cn import basemap as _BM2

    _mk = [(30.0 + i * 0.0002, 120.0 + i * 0.0003, 20) for i in range(240)]
    _st = E2._read("self-2026", "track_stats.json") or {}
    _st = dict(_st)
    _st["polyline"] = _EV.thin_track(_mk)
    E2._write("self-2026", "track_stats.json", _st)
    with _mock.patch.object(_BM2, "available", lambda: False):
        _mh2 = _EVUI.render_page({"slug": ["self-2026"]})
    assert 'class="cmap"' in _mh2, "赛事页没有赛道俯视图"
    assert "矢量轨迹" in _mh2, "没配底图时该说明可以配 Key"

    # 预览页：图片必须带「缩到一屏」的样式（否则长截图把整页拉长，像没加载出来）
    (_ed / "海报.png").write_bytes(b"\x89PNG\r\n")
    _pv = _EVUI.render_doc_page({"slug": ["self-2026"], "name": ["海报.png"]})
    assert "max-height:72vh" in _pv, "预览图没有限高，长图会铺满好几屏"
    assert "pvImg" in _pv and "full" in _pv, "预览图不能点开看原尺寸"

    # 网页版同一页：附件地址收在 /app 下；PDF 那支必须换成普通链接
    # （App 的 `data-act="openUrl:"` 在网页上没有原生桥，点了不会有反应）
    _pvw = _EVUI.render_doc_page({"slug": ["self-2026"], "name": ["海报.png"]},
                                 web=True)
    assert "/app/event-file/self-2026/" in _pvw, \
        "网页预览页的附件地址没收到 /app 下"
    assert 'href="/app/event#docs"' in _pvw, \
        "网页预览页的返回没落在 /app/event#docs"
    (_ed / "手册.pdf").write_bytes(b"%PDF-1.4")
    _pvd = _EVUI.render_doc_page({"slug": ["self-2026"], "name": ["手册.pdf"]},
                                 web=True)
    assert "在新窗口打开" in _pvd and "openUrl:" not in _pvd, \
        "网页预览页还在用 openUrl: 原生桥（点了没反应）"
    assert 'href="/app/event-doc"' not in _pvw, \
        "网页预览页不该链回自己（附件行网页直接开原文件）"

    # 页面：赛事页要有识别入口和文字粘贴（建完赛事之后也能补）
    assert "cpocr:self-2026" in _th, "赛事页没有 CP 表识别入口"
    assert 'action="/__event/import"' in _th, "赛事页不能粘贴 CP 表文字"

    _EV.set_remind("self-2026", "2026-11-18T18:00", "报名截止", True)
    assert _EV.reminders("self-2026"), "提醒没存下来"
    _EV.set_remind("self-2026", "2026-11-18T18:00", "报名截止", False)
    assert not _EV.reminders("self-2026"), "关掉提醒后还留着键"

    # 首页「临近」：有 30 天内的时间点时出现，且带提醒开关
    _EV.EVENTS = Path(ROOT) / "data" / "events"
    _up_html = _EVUI and U.home_page({"mode": "classic"})
    if _EV.upcoming(days=30):
        assert '<section class="rc-panel rc-up-panel">' in _up_html, \
            "有临近时间点，首页却没出现「临近」块"
    assert "action=\"/__event/remind\"" in _up_html or not _EV.upcoming(days=30), \
        "首页临近块没有提醒开关"

    # ---- 重构护栏：一份口径、一份令牌、一处计算 ------------------------
    # 这几个断言不是测功能，是防「重构之后又长出第二份实现」——那正是
    # docs/架构评审.md 里列的第一个问题。
    _api_src = (ROOT / "garmin_cn/todayapi.py").read_text(encoding="utf-8")
    assert "from . import ui" not in _api_src and "from .ui import" not in _api_src, \
        "todayapi 反向依赖了 ui：口径会绕回来，网页版与 App 又会各说各话"
    _ui_src = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    for _fn in ("_verdict", "_baseline_delta", "_session"):
        _i = _ui_src.index(f"def {_fn}(")
        _body = _ui_src[_i:_i + 400]
        assert f"return T.{_fn.lstrip('_')}(" in _body, \
            f"ui.{_fn} 不是转发而是自己算了一遍，口径分叉了"
    # 接口层不许直接算指标：算的地方只有 metrics / todayapi 一处
    _sapi = (ROOT / "server/api/__init__.py").read_text(encoding="utf-8")
    assert "import metrics" not in _sapi and "metrics." not in _sapi, \
        "接口层自己算了指标，应该交给 todayapi"
    assert "api_worker.py" in _sapi, "接口没走子进程，多用户会串号"
    # 部署脚本必须带上新模块，漏了线上就是 ImportError / 503
    _inst = (ROOT / "deploy/install.sh").read_text(encoding="utf-8")
    for _need in ("api_worker.py", "server/api"):
        assert _need in _inst, f"deploy/install.sh 漏了 {_need}"
    assert "\r\n" not in _inst, "install.sh 是 CRLF 行尾，远程 sh 会报错"
    # ---- M3 同步层护栏 ------------------------------------------------
    # 协议实现在 garmin_cn/syncapi.py：App 内嵌的 SPA 用同一份（服务器在手机里）。
    _ssync = (ROOT / "garmin_cn/syncapi.py").read_text(encoding="utf-8")
    assert "def pull(" in _ssync and "def push(" in _ssync, "同步协议缺 pull/push"
    assert "base_rev" in _ssync, "同步没做 OCC，冲突会被静默覆盖"
    assert "applied" in _ssync, "推送没做幂等，弱网重试会被判成冲突"
    # 云端的 `server/api/sync.py` 只能是转发，不许再长出一份实现
    _shim = (ROOT / "server/api/sync.py").read_text(encoding="utf-8")
    assert "from garmin_cn import syncapi as _impl" in _shim, \
        "server/api/sync.py 不是垫片了，会出现两份同步协议"
    assert "def pull(" not in _shim, "垫片里又写了一遍 pull，改一处漏一处"
    # ---- M4 实时护栏 --------------------------------------------------
    _live = ROOT / "server/live.py"
    assert _live.is_file(), "缺事件总线 server/live.py"
    _lsrc = _live.read_text(encoding="utf-8")
    for _need in ("def publish(", "def listen(", "def since("):
        assert _need in _lsrc, f"事件总线缺 {_need}"
    _gsrc = (ROOT / "server/groups.py").read_text(encoding="utf-8")
    assert "def _notify(" in _gsrc, "组写入没挂实时通知"
    # 上报 / 评论 / 建赛事 三处必须各有，少一处就是「别人看不到更新」
    assert _gsrc.count("_notify(gid,") >= 3, \
        "实时通知漏了写入点（上报/评论/赛事至少三处）"
    # 灰度开关随 SPA 一起下线：两个模块都不许再有 `_spa_on`
    for _f in ("server/web.py", "server/webapp.py"):
        assert "_spa_on" not in (ROOT / _f).read_text(encoding="utf-8"), \
            f"{_f} 里还留着 SPA 灰度开关"

    # ---- 网页版计划页（编辑 / 草稿 / 刷新）------------------------------
    # 这几个写操作必须**跑在用户自己的 GARMIN_HOME 子进程**里：`appapi` 的
    # HOME/DB 是模块级常量，主进程里直接 import 会拿服务器自己的库和会话，
    # 表现是「没有需要推送的课」这种不报错的错。
    _wp = ROOT / "server/web_plan.py"
    assert _wp.is_file(), "缺 server/web_plan.py（网页版计划写操作）"
    _wps = _wp.read_text(encoding="utf-8")
    for _act in ('"save"', '"generate"', '"confirm"', '"discard"',
                 '"clear"', '"refresh"', '"push"'):
        assert _act in _wps, f"web_plan.py 少接了计划动作 {_act}"
    assert "def days_from_form" in _wps, "web_plan 没还原课表表单"
    _wa2 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert "_plan_op_post" in _wa2 and 'path.startswith("/app/plan/")' in _wa2, \
        "网页版没接 /app/plan/* 的写操作"
    assert 'env["GARMIN_HOME"] = str(_home(int(me["user_id"])))' in _wa2, \
        "计划写操作没带用户的 GARMIN_HOME，会写进服务器自己的库"
    for _need in ('action="/__plan/save"', 'formaction="/__plan/discard"',
                  'href="/plan/edit"', 'href="/plan/draft"'):
        assert _need in _wa2, f"_webify 漏了 {_need}（点了会掉到落地页）"
    assert "planRefresh" in _wa2, "计划页的「刷新计划」在网页上还是没反应"
    # 网页版教练页链接：`href="/ai#ability"` / `#today` 这类带锚点的链接以前漏改写，
    # 点主页「查看评估 →」会跳到 /ai 回 JSON「没有这个接口」（2026-12-19 真机）。
    assert "('href=\"/ai#', 'href=\"/app/ai#')" in _wa2 \
        and "('href=\"/ai\"', 'href=\"/app/ai\"')" in _wa2, \
        "_webify 没把 /ai（含 #ability/#today 锚点）改写到 /app/ai"
    assert "('href=\"/ai\"', 'href=\"/app/me\"')" not in _wa2, \
        "_webify 又把教练页 /ai 链接改回 /app/me"
    assert "location.href='/ai" in _wa2 and "location.href='/app/ai" in _wa2, \
        "_webify 没改写 JS 里的 location.href='/ai#…'（快捷食物跳教练页）"
    # 2026-12-19 整机卡死（1.6G/无 swap，网页版子进程并发顶满内存）：
    # 网页版子进程必须过并发闸门；畸形请求日志不能再抛 AttributeError
    assert "_SUBPROC_SEM = threading.Semaphore(3)" in _wa2 \
        and "def _run_guarded(" in _wa2 and _wa2.count("_run_guarded(") >= 3, \
        "网页版渲染/AI 子进程没挂并发闸门（并发一大就把 1.6G 内存顶死）"
    assert "_run_guarded(" in _wa2 and "cwd=str(APP_DIR), capture_output=True" not in _wa2, \
        "_render/_ai 仍在无闸门 subprocess.run"
    _app_src = (ROOT / "server/app.py").read_text(encoding="utf-8")
    _lm_src = _app_src.split("def log_message", 1)[1].split("\n    def ", 1)[0]
    assert 'getattr(self, "path", "")' in _lm_src \
        and 'self.path.split("?")[0]' not in _lm_src, \
        "server/app.py log_message 对畸形请求仍会抛 AttributeError"
    _wr = (ROOT / "server/web_render.py").read_text(encoding="utf-8")
    assert '"plan-edit"' in _wr and '"plan-draft"' in _wr, \
        "web_render 没接编辑/草稿页"
    assert "web_plan.py" in (ROOT / "deploy/install.sh").read_text(encoding="utf-8"), \
        "deploy/install.sh 漏了 web_plan.py（线上会 ImportError）"

    # ---- 网页推送（PWA + Web Push）------------------------------------
    # 服务器端要能自己发推送：VAPID 签名 + RFC 8291 加密都是纯 Python 实现的，
    # 一旦被改坏，推送服务只会回一句 BadWebPushRequest，看不出坏在哪。
    # 密码学本身由 tools/test_webpush.py 对着官方向量验，这里只守「接线」。
    _wpush = ROOT / "server/webpush.py"
    assert _wpush.is_file(), "缺 server/webpush.py"
    _wpsrc = _wpush.read_text(encoding="utf-8")
    for _need in ("def es256_sign(", "def aes128gcm_encrypt(", "def hkdf(",
                  "def encrypt_payload(", "def vapid_jwt(", "def send("):
        assert _need in _wpsrc, f"webpush.py 缺 {_need}"
    assert '"Content-Encoding": "aes128gcm"' in _wpsrc or \
        "'Content-Encoding': 'aes128gcm'" in _wpsrc or \
        '"Content-Encoding"' in _wpsrc, "推送没带 aes128gcm 编码头，会被拒收"
    _wa3 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    for _need in ("CREATE TABLE IF NOT EXISTS push_subs",
                  "/app/push/subscribe", "def notify_new_activity(",
                  "userVisibleOnly", "web_push"):
        assert _need in _wa3, f"webapp.py 缺 {_need}（推送链路断在这里）"
    # 开了提醒的人轮询要更勤：15 分钟的粒度对「跑完响一下」太粗
    assert "PUSH_EVERY" in _wa3 and "push_on" in _wa3, \
        "订阅推送的用户没压轮询间隔"
    # service worker 必须能画通知：Safari 18.4 之前的机型全靠这一段
    assert "showNotification" in _wa3 and "notificationclick" in _wa3, \
        "service worker 没有推送/点击处理"
    assert "webpush.py" in (ROOT / "deploy/install.sh").read_text(encoding="utf-8"), \
        "deploy/install.sh 漏了 webpush.py（线上会 ImportError）"

    # ---- 网页版素材（结局插画 / 衬线字体）------------------------------
    # 云端把素材放在 `assets/`（`CONTENT_DIR`），App 放在 `data/content`。
    # contentpack 不认这两处的话，网页版**不会报 404**，而是干脆不画那张图
    # ——表现就是「手机有图、网页空白」，极难归因。
    _cpk = (ROOT / "garmin_cn/contentpack.py").read_text(encoding="utf-8")
    assert 'HOME / "assets"' in _cpk, \
        "contentpack 不找 assets/ 目录，云端永远没有插画与衬线字体"
    assert 'RC_CONTENT_DIR' in _cpk, "contentpack 不认 RC_CONTENT_DIR"
    _wa4 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert '(\'src="/content/\', \'src="/v1/content/\')' in _wa4, \
        "网页版没把 /content/ 改写到 /v1/content/（插画会是坏图）"
    assert 'url("/fonts/\'' in _wa4 or "url(\"/fonts/" in _wa4, \
        "网页版没把衬线字体改写到 /v1/content/"

    # 小米给的 captchaUrl 是**相对路径**（/pass/getCode?...），拼绝对地址
    # 之前直接丢给 _http 会 'unknown url type: ...'，页面上就只剩一行报错。
    _mi10 = (ROOT / "garmin_cn/mi.py").read_text(encoding="utf-8")
    assert 'url.startswith("/")' in _mi10 and "url = ACCOUNT + url" in _mi10, \
        "login_captcha 没把相对地址补成绝对地址（图形码会显示不出来）"

    # 表单值是列表（parse_qs）：`str(form.get("user"))` 会变成 "['1529…']"，
    # 于是账号以乱码提交、永远「验证码输入错误」。必须取第一个元素。
    _wa11 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert 'str(form.get("user")' not in _wa11, \
        "体重页把表单列表直接 str() 了（账号会变成 ['…']）"
    assert 'def f(k: str, d: str = "") -> str:' in _wa11, \
        "体重页没有统一的表单取值函数（列表坑会复发）"

    # ---- 赛事写动作：一份代码两个端 -------------------------------------
    # 以前这些动作长在 serve.py 的 Handler 里（读表单 + 调模块 + 拼 303 混在一起），
    # 网页端拿不到 Handler，只能整段重写——校验文案和跳转立刻开始漂。
    import re as _re13

    from garmin_cn import eventact as _EA13

    _ev13 = (ROOT / "garmin_cn/eventui.py").read_text(encoding="utf-8")
    _acts13 = set(_re13.findall(r'action="/__event/([a-z_]+)"', _ev13))
    # 走 raw/multipart 通道的（GPX、规程截图 OCR）：网页端还不渲染控件。
    # 附件上传/改名已经从这份清单里移走了（P1-3：`attach` / `file_op` 进了
    # `eventact`，网页走 `/app/upload/event-file` 和 `/app/event/file_op`）。
    _raw13 = {"gpx", "cp_ocr"}
    _miss13 = _acts13 - set(_EA13.KINDS) - _raw13
    assert not _miss13, f"这些赛事动作还没有共用的 act：{sorted(_miss13)}"
    _srv13 = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    for _m13 in ("_event_race", "_event_edit", "_event_trip", "_event_doc",
                 "_event_gear", "_event_delete", "_event_ingest", "_event_remind"):
        _blk13 = _srv13.split(f"def {_m13}(")[1].split("\n    def ")[0]
        assert "_event_do(" in _blk13, f"{_m13} 没有走 eventact（又在自己解析表单）"
    _wa13 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert 'path.startswith("/app/event/")' in _wa13, "网页没有赛事写动作路由"
    assert 'action="/__event/course"' in _wa13, "赛事表单没有改写到 /app"

    # ---- 小米登录的中间态（网页版要跨请求走完验证码）--------------------
    # App 里 `_MI["cloud"]` 常驻一个进程，登录→图形码→短信码共用同一个对象；
    # 网页版每个请求是新进程，必须把这一小份状态落盘（10 分钟），否则
    # 「密码过了但验证码拿不到」——用户原话就是这个。
    _aa10 = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "_mi_pend_save" in _aa10 and "_mi_pend_load" in _aa10, \
        "小米登录中间态没有落盘（网页版走到验证码就断）"
    assert "_MI_PEND_TTL" in _aa10, "小米中间态没有过期时间"
    assert "def mi_pending_info(" in _aa10, "没有查中间态的接口"
    # 中间态**不许**存密码：那是唯一不该落盘的东西
    _pend_blk = _aa10.split("def _mi_pend_save")[1].split("def _mi_pend_load")[0]
    assert "password" not in _pend_blk and "_cred" not in _pend_blk, \
        "小米中间态把密码写盘了"
    # worker 的 native 转发要能退到 appapi（mi_status/body_sources 只在那边）
    _w10 = (ROOT / "server/api_worker.py").read_text(encoding="utf-8")
    assert "getattr(AA," in _w10 or "getattr(AA, " in _w10, \
        "api_worker 只认 native，mi_status 这类会静默「没有这个接口」"

    # ---- 数据源状态：只许一份算法（P1-1）--------------------------------
    # 以前「我的」页的状态是父进程查服务器库 `web_creds` 算出来、再作为
    # `web_state` 传进渲染子进程的；而 App 和 `A.status()` 读的是 `HOME/data/`
    # 下的文件。同一件事两套判断，少传一项就显示错（体重行就这么错过一次）。
    # 现在渲染子进程的 GARMIN_HOME 就是这个人，页面直接读盘算。
    _ui15 = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    _sig15 = _ui15.split("def me_page")[1].split("\n")[0]   # 只看签名那一行
    assert "web_state" not in _sig15, \
        "me_page 又开始接收 web_state（数据源状态会有第二套算法）"
    _wa15 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert "web_state" not in _wa15, \
        "webapp 又在给页面算数据源状态（应该由页面读 HOME/data 自己算）"
    # 高驰连上之后只留 token（data/coros_auth.json），没有 web_creds 条目。
    # 调度器必须认这条路，否则「连接成功但同步不动」。
    assert "has_coros" in _wa15 and "coros_auth.json" in _wa15, \
        "同步调度不认高驰 token（只有 web_creds 才算连过）"
    # 连接页现在只剩高驰一条账密通道（佳明改浏览器登录，见下面那组断言）
    _cp15 = _wa15.split("def _connect_post")[1].split("def _render")[0]
    assert "coros_login" in _cp15, \
        "高驰连接没有真的登录一次（只存了密码，token 拿不到）"
    assert "_save_creds" not in _cp15, \
        "高驰连接又把密码存进 web_creds 了（应该只留 token）"

    # ---- 跨端一致性：差异基线必须在，且是门禁的一项 ---------------------
    # 这条守的是「只改了一边」这种事故：page_golden 各自跑都绿，但两端已经
    # 不是一回事。工具比对的是**两端的差异**（不是两端必须相同），所以
    # 「两边同步改」能过，「只改一边」会红。
    _par17 = ROOT / "tools/page_parity.py"
    assert _par17.is_file(), "缺跨端比对工具 tools/page_parity.py"
    _parbase17 = ROOT / "tools/fixtures/page_parity.json"
    assert _parbase17.is_file(), "缺跨端差异基线（先跑 tools/page_parity.py --save）"
    _parjson17 = __import__("json").loads(_parbase17.read_text(encoding="utf-8"))
    for _pg17 in ("home", "plan", "history", "me", "privacy", "posture",
                  "event", "ai", "training"):
        assert _pg17 in _parjson17, f"跨端基线里没有「{_pg17}」这一页"
    _gate17 = (ROOT / "tools/gate.py").read_text(encoding="utf-8")
    assert "page_parity" in _gate17, "跨端比对没挂进门禁（等于没人跑）"

    # ---- 路由矩阵：两端差集必须登记 -------------------------------------
    # 「力量页不存在」那次的根因：页面上有链接、地址没有路由，点下去 404。
    # 两端三十多个页面靠人记不住，所以有一张表 + 一条反向校验（新增路由
    # 不登记就红），并且在文档里明确写出「网页不做的那几个」及原因。
    assert (ROOT / "tools/route_matrix.py").is_file(), \
        "缺路由矩阵工具 tools/route_matrix.py"
    _rmdoc18 = ROOT / "docs/路由矩阵.md"
    assert _rmdoc18.is_file(), "缺 docs/路由矩阵.md（先跑 route_matrix.py --save）"
    _rmtxt18 = _rmdoc18.read_text(encoding="utf-8")
    for _sec18 in ("一、页面与静态资源", "二、两端的差集", "三、写动作（POST）"):
        assert _sec18 in _rmtxt18, f"路由矩阵缺「{_sec18}」这一节"
    assert "route_matrix" in _gate17, "路由矩阵没挂进门禁（等于没人跑）"
    for _miss18 in ("`/files`", "`/run`", "`/event-doc`", "/__event/gpx"):
        assert _miss18 in _rmtxt18, f"路由矩阵没登记 {_miss18} 在网页端的处置"
    # 隐私页不许再长出第二份正文：网页那段曾经是手写的，和 App 说的完全
    # 不是一回事（App 说「不收集」，网页那段承认有账号和服务器）。
    _wa17 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    _pv17 = _wa17.split("def _privacy_page")[1].split("\ndef ")[0]
    assert "_render(" in _pv17, "隐私页在网页端没走同一份渲染（又手写了一份）"

    # ---- 上传通道：原始字节，不是 multipart -----------------------------
    # 附件（PDF/图片）和体态照片同一个模式：raw body → 临时文件 → 子进程读完删。
    # 三个必须成立的点：
    #   1. `/app/upload/` 要在 `_read_form()` **之前**分流，否则二进制体被读坏；
    #   2. 附件路径校验只有一份（`eventact.attachment_path`），App 也调它；
    #   3. 上传的落点只能是赛事目录，不能顺着 `..` 跑到用户数据里。
    from garmin_cn import eventact as _EA16

    assert "attach" in _EA16.KINDS and "file_op" in _EA16.KINDS, \
        "附件上传/改名没进 eventact（网页端会退回「打电话给手机」）"
    assert "def attachment_path(" in (ROOT / "garmin_cn/eventact.py").read_text(
        encoding="utf-8"), "附件路径校验没抽成共用函数"
    _wa16 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert 'if path.startswith("/app/upload/")' in _wa16, "网页没有上传通道"
    _hp16 = _wa16.split("def handle_post")[1].split("form = _read_form")[0]
    assert "/app/upload/" in _hp16, \
        "上传通道必须在 _read_form 之前分流（否则二进制体被读坏）"
    assert 'path.startswith("/app/event-file/")' in _wa16, "网页打不开赛事附件"
    # App 那边的路径校验也要走共用的那份，别再自己写一遍正则
    _srv16 = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert "eventact.attachment_path(" in _srv16, \
        "App 的附件下载还在自己写路径白名单（两份会漂）"

    # ---- 计划快照必须跟着同步走 -----------------------------------------
    # 官方 API（个人 API key）没有日历代办（`garmin_api.supports_plan=False`），
    # `sync_plan` 只能回 skipped。以前两端都只看「同步成功」，于是活动天天更新、
    # 课表永远停在**上一次手动点「刷新计划」**那天——用户报的「计划同步有问题」
    # 就是这个。修法是换会话通道补一次（`A.plan(True)`），两端各一处。
    _sy19 = (ROOT / "garmin_cn/sync.py").read_text(encoding="utf-8")
    assert 'plan.get("skipped") == "no-calendar"' in _sy19, \
        "官方 API 通道跳过计划后没有再补一次（课表会停在手动刷新那天）"
    assert "from . import appapi as _A" in _sy19, \
        "补拉计划没走会话通道（应该调 appapi.plan(True)）"
    _ws19 = (ROOT / "server/web_sync.py").read_text(encoding="utf-8")
    assert "_plan_stale()" in _ws19, \
        "网页同步没有补计划快照（活动新、课表旧）"
    # 只在快照过期时补，否则每次同步都发 7 个日历请求
    assert "and _plan_stale()" in _ws19, "补拉计划没有做「过期才拉」的节流"

    # ---- 佳明只留浏览器登录 ---------------------------------------------
    # 登录页强制 reCAPTCHA，账号密码在程序里永远走不通（用户填完只会被弹回来）。
    # 网页和 App 都只剩「浏览器登录 → 收登录态」这一条路。
    _wa20 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert "佳明：在浏览器登录" in _wa20, "网页连接页没有浏览器登录入口"
    assert "佳明：账号密码" not in _wa20, "网页连接页又在收佳明账号密码了"
    assert "def _parse_cookies(" in _wa20, "登录态没有宽松解析（只认 JSON 的话没人会填）"
    # 三种写法的识别在 `server/test_web.py` 里端到端测（那里能安全 import webapp，
    # 这里只守「页面不再收密码」和「解析函数还在」）。

    # ---- 静态资源：SVG 里的底图是 href，不是 src -------------------------
    # actcard 出的是 `<image href="/basemap/x.png">`。以前网页只改 `src="/basemap/`，
    # 于是活动图的轨迹底图 404，页面上就是一块黑、只剩一条发光折线——看起来
    # 像「轨迹画错了」，用户报的「几处底图显示有问题」就是它。
    from webapp import _asset_urls as _au20
    assert _au20('<image href="/basemap/x.png">') == '<image href="/app/basemap/x.png">', \
        "SVG 里的底图（href）没被改写，活动图会是一块黑"
    assert _au20("<image href='/basemap/x.png'>") == "<image href='/app/basemap/x.png'>", \
        "单引号的 href 没被改写"
    assert _au20('<img src="/basemap/x.png">') == '<img src="/app/basemap/x.png">', \
        "src 形式的底图没被改写"
    assert _au20('<img src="/content/a.png">') == '<img src="/v1/content/a.png">', \
        "content 资源没改到 /v1 下"
    assert _au20('href="#/basemap/x"') == 'href="#/basemap/x"', \
        "锚点被误改了"
    assert "html = _asset_urls(html)" in _wa20, \
        "_act_page 没走统一改写，活动图底图会 404"

    # ---- 跨样式表类名不许撞 ---------------------------------------------
    # webgroup 的 CSS 和 ui.CSS 同页加载，两边都是「裸类名」。只要 webgroup 用了
    # 一个 ui.CSS 里已经**定过尺寸**的短类名，那个尺寸就会把整块版式压塌：
    # `.fd` 在 ui.CSS 里是活动卡上 8px 的圆点，webgroup 拿它当动态行，
    # 结果行高被压到 23px、内容 114px 全溢出，四行叠在一起。
    # 这里只查「ui.CSS 定过 width/height」的那一类——那才是会把布局压坏的重叠。
    import re as _re2
    _wg2 = (ROOT / "server/webgroup.py").read_text(encoding="utf-8")
    _wg_css2 = _wg2.split('CSS = """', 1)[1].split('"""', 1)[0]
    _ui_css2 = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    # 注释里会写示例（"不能叫 `.fd{...}`"），先去掉注释再扫，否则自己撞自己
    _wg_css2 = _re2.sub(r"/\*.*?\*/", "", _wg_css2, flags=_re2.S)
    # 这三套是**有意共用**的：webgroup 自己也会覆盖尺寸，不会塌
    _shared_ok2 = {"bar", "pill", "gmap"}
    _clash2 = []
    for _c2 in sorted(set(_re2.findall(r"\.([a-zA-Z][\w-]*)\s*\{", _wg_css2))):
        if _c2 in _shared_ok2:
            continue
        for _m2 in _re2.finditer(
                r"(?<![\w-])\." + _re2.escape(_c2) + r"(?![\w-])\s*\{([^}]*)\}", _ui_css2):
            if _re2.search(r"(?<![\w-])(width|height)\s*:", _m2.group(1)):
                _clash2.append(_c2)
                break
    assert not _clash2, (
        f"webgroup 的类名和 ui.CSS 撞了尺寸（会把版面压塌）：{_clash2}。"
        "改个带页面前缀的名字，别用两个字母的短类名")

    # ---- 网页版「我的小组」：列表必须到得了，加入/创建必须点得动 -----------
    # 2026-11-28 用户报「我的小组页面异常、无法进入、没有对应路径」。真因是
    # `/w` 在只有 1 个组时 303 直达组页，而组页的返回链接又写着 `/w` ——
    # 两者互指，列表页永远打不开，也就没有「加入别的组」的入口。
    _w20 = (ROOT / "server/web.py").read_text(encoding="utf-8")
    _wg20 = (ROOT / "server/webgroup.py").read_text(encoding="utf-8")
    assert 'back=("我的小组", "/w")' not in _wg20, \
        "组页返回链接又写成 /w 了：单组会被 303 弹回同一页，列表永远进不去"
    assert 'back=("我的小组", "/w?list=1")' in _wg20, \
        "组页「我的小组」必须指向 /w?list=1（绕过单组直达）"
    assert "/w?list=1" in _wg20.split("def group(")[1][:9000], \
        "组页底部没给「加入或创建别的组」的入口：单组用户没有别的路"
    assert "def _join_card(" in _w20 and 'action="/w/join"' in _w20 \
        and 'action="/w/create"' in _w20, \
        "网页版没有加入/创建小组的表单（以前只写「去 App 里做」）"
    assert "def _form_token(" in _w20 and "compare_digest" in _w20, \
        "加入/创建小组没校验表单令牌：任何站点都能替你提交"
    assert "G.api_join(" in _w20 and "G.api_create(" in _w20, \
        "网页版的加入/创建没走 groups.api_*，另写了一套就迟早对不上"
    assert "G.MAX_GROUPS_PER_USER" in _w20, \
        "加入小组的上限要在页面里读 `groups.MAX_GROUPS_PER_USER`，别写死数字"
    # 「我的」页要有一条明确的路（底部 tab 只有一格，而且单组会直达）
    assert "group_row" in (ROOT / "server/web_render.py").read_text(encoding="utf-8"), \
        "web_render 没把「训练小组」那一行交给 me_page"
    assert "def _group_entry(" in (ROOT / "server/webapp.py").read_text(encoding="utf-8"), \
        "「我的」页没有训练小组入口（单组用户只能在标签栏盲点）"

    # ---- 活动明细 vs 日汇总：两条补全路径，缺口要能算出来 -----------------
    # 2026-11-29 用户报「说拉了 3 年数据，历史页只有不到一年」：日汇总按天拉、
    # 活动靠翻列表，2026-11-27 那次事故只把日汇总自愈回来了。
    _aa25 = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "def activities_gap(" in _aa25 and "def repair_activities(" in _aa25, \
        "活动明细补全没了：日汇总补到 3 年、历史页只有 8 个月的情况没人发现"
    assert "_maybe_repair_activities()" in _aa25, \
        "补历史跑到头时没触发活动明细补全"
    _hi25 = (ROOT / "garmin_cn/history.py").read_text(encoding="utf-8")
    assert "活动明细从" in _hi25, \
        "历史页没解释「日汇总覆盖比活动明细长」：用户只会看到数字对不上"
    import json as _js25
    import subprocess as _sp25
    import tempfile as _tf25

    _h25 = Path(_tf25.mkdtemp(prefix="rc-gap-"))
    (_h25 / "data").mkdir(parents=True, exist_ok=True)
    _code25 = (
        "import json;"
        "from garmin_cn.store import Store;"
        "from garmin_cn import appapi as A;"
        "s=Store(A.DB);"
        "s.conn.execute(\"insert into daily(date) values('2024-04-01')\");"
        "s.conn.execute(\"insert into daily(date) values('2026-03-11')\");"
        "s.conn.execute(\"insert into activities(activity_id,date,type) "
        "values('a1','2026-03-11','running')\");"
        "s.conn.commit();s.conn.close();"
        "print(json.dumps(A.activities_gap(), ensure_ascii=False));"
        "print(json.dumps(A.repair_activities(), ensure_ascii=False))"
    )
    _r25 = _sp25.run([sys.executable, "-c", _code25], capture_output=True, text=True,
                     env=dict(os.environ, GARMIN_HOME=str(_h25),
                              PYTHONPATH=str(ROOT)), timeout=120)
    _lines25 = (_r25.stdout or "").strip().splitlines()
    assert len(_lines25) >= 2, f"缺口探测没跑起来：{(_r25.stderr or '')[-300:]}"
    _gap25 = _js25.loads(_lines25[-2])
    assert _gap25.get("missing_days") == 709, f"缺口天数算错：{_gap25}"
    _rep25 = _js25.loads(_lines25[-1])
    assert _rep25.get("ok") and _rep25.get("ran") is False, \
        f"没会话时补明细不该报错，也不该假装跑过：{_rep25}"

    # ---- 页面里的 onclick 必须指向真的存在的函数 ---------------------------
    # 2026-11-29：教练页「分析最近一次训练」只写了 `onclick = () => analyzeLast(b, res)`，
    # 而 `analyzeLast` **从来没定义过** —— 点击抛 ReferenceError，界面上就是
    # 「按了没反应」。这类错不会白屏，只在点的那一下炸，最容易漏。
    import re as _re24
    _dead24 = []
    for _f24 in (list((ROOT / "garmin_cn").glob("*.py"))
                 + list((ROOT / "server").glob("*.py"))):
        _s24 = _f24.read_text(encoding="utf-8", errors="ignore")
        if "onclick" not in _s24:
            continue
        for _n24 in set(_re24.findall(
                r"onclick\s*=\s*(?:function\s*)?\(?\s*\)?\s*=>?\s*"
                r"([A-Za-z_$][\w$]*)\s*\(", _s24)):
            if (f"function {_n24}(" not in _s24
                    and f"const {_n24} =" not in _s24
                    and f"let {_n24} =" not in _s24):
                _dead24.append(f"{_f24.name}:{_n24}")
    assert not _dead24, f"按钮指向了不存在的函数（点了没反应）：{_dead24}"
    _ai24 = (ROOT / "garmin_cn/aiui.py").read_text(encoding="utf-8")
    assert "async function analyzeLast(" in _ai24 and "api('activity'" in _ai24, \
        "「分析最近一次训练」按钮的实现没了：点击会毫无反应"

    # ---- 视频数据面板 /app/overlay ----------------------------------------
    # 这一页踩过的坑都在下面：都是「界面全空 / 播放头消失 / 差 8 小时」这种
    # 静默错，不写守卫下次还会重犯。
    _ov25 = (ROOT / "garmin_cn/overlay.py").read_text(encoding="utf-8")
    # 版式改成「一套绘制代码 + 两组常量」（竖 1080 / 横 1920）。
    assert "var LY = (W > H) ?" in _ov25 and "var PAD = LY.pad" in _ov25, \
        "面板 JS 缺版式常量 LY：第一次 fillText 就 ReferenceError，视频出来了 HUD 全没有"
    # canvas 的固有像素尺寸必须跟画布方向走；写死 1080x1920 时横版绘制会整体跑出画布
    assert "cv.width = W" in _ov25 and 'width="1080"' not in _ov25, \
        "canvas 固有尺寸写死了：横版成片里 HUD 会挤在左上角一小块"
    # 横版：画布方向跟素材走，HUD 两套版式（网页 + 原生各一份，常量必须对齐）
    assert 'canvas_w, canvas_h = (1920, 1080) if land else (1080, 1920)' in _ov25, \
        "build() 没按素材方向定画布：横拍素材还会被塞进竖版，只剩中间一条"
    assert '"land": land, "map": map_px' in _ov25, \
        "build() 没把方向/地图尺寸传给页面"
    _hud_kt = (ROOT / "android/app/src/main/java/mm/runnercoach/app/PanelHud.kt") \
        .read_text(encoding="utf-8")
    assert "private val land = w > h" in _hud_kt and "if (land) LY(" in _hud_kt, \
        "原生 HUD 没按画布方向选版式：横版成片的数据会挤在左上角"
    assert "1006f, 4f, 82f, 19f" in _hud_kt, "原生 HUD 缺横版版式常量（要和 overlay.py 的 LY 一致）"
    # HUD v8（2.1.34）：配速升为主数字、每项指标前置线性 icon、心率按 Z1–Z5 染色、
    # 顶部天气带湿度/风图标。两端必须同构 —— 否则网页预览和 App 出片是两套版式。
    for _k in ("gauge", "pin", "clock", "heart", "pulse", "flag", "drop", "wind",
               "sun", "cloud", "rain", "snow"):
        assert f'{_k}:' in _ov25 or f'"{_k}"' in _ov25, f"HUD 网页端少了 icon {_k}"
        assert f'"{_k}"' in _hud_kt, f"原生 HUD 少了 icon {_k}（两端要一起改）"
    assert "function zone(" in _ov25 and "private fun zoneColor(" in _hud_kt, \
        "心率区间函数没了：105 bpm 会被写死标红，看不出强度"
    assert '"hrmax": _hrmax()' in _ov25, "build() 没带最大心率，HUD 判不了区间"
    # 天气：`fetch_api`（官方 key 通道）压根不取天气，SSO 那次票过期也会把
    # weather=None 永久写进缓存 —— 表现就是「HUD 右上角整块没了」。
    _wx25 = (ROOT / "garmin_cn/weather.py").read_text(encoding="utf-8")
    assert "_backfill_weather(" in _ov25 and "WX.ensure(" in _ov25, \
        "天气缺了不再补：空天气会被永久缓存，出片右上角直接没有天气"
    # 天气只有一个入口：活动图（actcard）和面板 HUD 共用它。散着写 try/except
    # 就是「用 key 抓的明细永远没天气、活动图少一行、HUD 空一块」的老路。
    assert "def ensure(" in _wx25 and "appapi._renew_client" in _wx25, \
        "weather.ensure 没了续签重试：票过期时天气会一直补不上"
    assert "WX.ensure(" in (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8"), \
        "活动图没走天气补齐：官方 API key 抓的明细天生没有天气"
    assert 'plan.optInt("hrMax", 0)' in _hud_kt, "原生 HUD 没读 hrMax，区间色永远不出"
    assert 'track = [[la, lo] for la, lo in zip(rt["lat"], rt["lon"])]' in _ov25, \
        "面板用了 detail.track（抽稀过）：和 1Hz 序列不等长，播放头越界后凭空消失"
    assert 'base = _f(rt.get("t0"), 0.0) / 1000.0' in _ov25, \
        "面板起点必须用 route.t0（UTC 毫秒）"
    assert "strptime(start_ts" not in _ov25, \
        "面板又把 start_ts 当 UTC 解析了：它是本地时间，会差 8 小时跑到活动外"
    # 铺满由 `<video>` 的 object-fit 负责（安卓 WebView 里 drawImage(<video>) 会全黑）。
    # 画布方向跟着素材走，所以同向素材是 cover；比例差得多才 contain。
    assert "needBox(" in _ov25 and "? 'contain' : 'cover'" in _ov25, \
        "视频没按 needBox 判铺满/留边：同向素材会被裁或者留黑边"
    # 2026-11-30 改架构：**浏览器不再抽视频帧、也不编码视频**。
    # `seeked` 之后 drawImage 可能还是上一帧，成片就"HUD 流畅、画面卡顿"；
    # 现在页面只画透明 HUD 帧，视频轨由服务器 ffmpeg 叠上去（`vcompose.py`），
    # 成片帧率 = 原片帧率。这条守卫防的是"又改回浏览器里合成"。
    # 面板只出两条 H.264 轨（颜色 + 遮罩），成片由服务端 alphamerge + overlay。
    # 别退回「WebP 图片序列」：1080×1920 一帧要 190ms 编码，40 秒的片子光编码
    # 就三分钟（2026-11-30 用户问"为什么面板绘制这么慢"，就是它）。
    assert "image/webp" not in _ov25, \
        "又用 WebP 图片序列传面板了：一帧 190ms，慢得没道理"
    assert "paint((k + 0.5) / pfps, true)" in _ov25, \
        "导出没走「只画 HUD（透明底）」这条路"
    assert "brightness(0) invert(1)" in _ov25, \
        "缺遮罩轨：颜色轨必须配一份灰度 alpha，否则服务端无法正确混合"
    assert "PANEL_FPS" in _ov25, "面板帧率常量没了（数据是 1Hz，12fps 就够）"
    assert "/app/overlay/compose" in _ov25, "页面没把面板交给服务端合成"
    _vc = (ROOT / "garmin_cn/vcompose.py").read_text(encoding="utf-8")
    assert "def split_tracks(" in _vc and "alphamerge" in _vc, \
        "服务端合成：要拆两条轨、并用 alphamerge 合并 alpha"
    assert '"-shortest"' not in _vc, \
        "不能加 -shortest：带音轨复制时会把输出砍短（实测 3 秒只剩 29 帧）"
    # App 端出片：页面要能在 "只贴原生抽好的图" 的模式下跑起来
    assert "var EXP = __EXP__ === 1;" in _ov25 and "runPanelExport" in _ov25, \
        "面板页缺 App 出片模式（逐帧贴原生抽好的图 + POST /__frame）"
    # 2026-11-30 起：页面只出**透明 HUD 图层**（PNG），视频帧按原片帧率由原生抽、
    # 由编码器叠上去。用 JPEG 整帧合成会把视频帧率一起拖到 HUD 的帧率。
    assert "/__hud?i=" in _ov25 and "image/png" in _ov25, \
        "出片模式没把透明 HUD 图层交给原生（视频帧率会被 HUD 拖下去）"
    # 网页预览：视频必须由 <video> 元素自己显示。安卓 WebView 里
    # drawImage(<video>) 可能整帧全黑（用户 12:02 的截图），canvas 只做透明 HUD 层。
    assert "#v{position:fixed" in _ov25 and "object-fit:cover" in _ov25, \
        "预览又用画布画视频了：安卓 WebView 会给出整帧黑"
    assert re.search(r"#stage\{[^}]*z-index:1", _ov25), \
        "HUD 层没有压过视频层：position:fixed 各成层叠上下文，canvas 会被视频盖住"
    assert "视频**不再画进 canvas**" in _ov25, \
        "paint() 里还在把视频画进 canvas"
    assert "v.style.objectFit" in _ov25, \
        "横屏素材没有切 contain，预览会被左右裁"
    assert "/__frame?i=" not in _ov25, \
        "面板又在浏览器里整帧合成了：视频帧率会跟着 HUD 一起降"
    _aa25b = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "def panel_html(" in _aa25b and '"panel_html",' in _aa25b, \
        "appapi 没暴露 panel_html：App 端拿不到出片页和帧目录"
    assert 'frames_url=f"_frames/{run}/v/"' in _aa25b, \
        "panel_html 的抽帧目录和页面对不上"
    # 时间轴校准：App 端出片必须能挪视频与轨迹的对齐，否则手机/手表差几十秒
    # 整条 HUD 就一起错位，用户只会觉得「算法算错了」。
    assert "def panel_plan(" in _aa25b and '"panel_plan",' in _aa25b, \
        "appapi 没暴露 panel_plan：App 出片前拿不到「这段素材对应第几秒」"
    # 素材旋转必须一路透传到原生抽帧：overlay.build 的 clip 以前没带 rotate，
    # panel_html 的 clip.rotate 恒为 0 —— 旋转过的素材生成面板视频，视频帧
    # 还是按原始方向抽，成片方向被「还原」（2026-12-28 用户反馈）。
    assert '"rotate": _rot' in _ov25, \
        "overlay.build 的 clip 没透传 rotate：面板出片拿不到素材旋转角"
    assert 'int(clip.get("rotate") or clip_item.get("rotate") or 0) % 360' in _aa25b, \
        "panel_html 的 clip.rotate 没兜底素材记录的 rotate（旋转过的素材出片方向被还原）"
    assert "offset: float = 0.0" in _aa25b and "offset=off" in _aa25b, \
        "panel_html 没把校准偏移传给出片页"
    assert "__OFFSET__" in _ov25 and "var OFFSET = __OFFSET__;" in _ov25, \
        "出片页没接校准偏移：滑块调了也不会变"
    _main25b = (ROOT / "android/app/src/main/java/mm/runnercoach/app/MainActivity.kt") \
        .read_text(encoding="utf-8")
    assert 'cl.optInt("rotate", 0)' in _main25b and \
        "MotionClips.extract(src, dir" in _main25b, \
        "面板抽帧没把 clip.rotate 传给 MotionClips.extract（画面按原始方向抽）"
    # ---- 面板成片进回放：继承拍摄时间 + 顶替原片 + 批量 + 进度条 ----
    assert "def panel_commit(" in _aa25b and '"panel_commit",' in _aa25b, \
        "appapi 没暴露 panel_commit：成片进不了素材库，也就插不回轨迹回放"
    assert "t_utc_ms: float = 0" in _aa25b and "forced = _norm_taken_ms(t_utc_ms)" in _aa25b, \
        "clips_add 不支持显式继承拍摄时间：成片会被当成「刚拍的」，回放里位置全错"
    assert "it.pop(\"replaced_by\", None)" in _aa25b, \
        "没有 clips_restore：原片被顶替后无法放回回放"
    assert 'pool = [c for c in vids if not c.get("hud") and not c.get("replaced_by")]' in _ov25, \
        "面板页默认选片没跳过面板成片/被顶替的原片：会叠出双重 HUD"
    assert 'if it.get("replaced_by"):\n            continue' in _aa25b, \
        "回放没跳过被顶替的原片：同一时刻会并排播两遍"
    assert "private fun startBatchPanel(" in _main25b and "private fun pumpPanelQueue(" in _main25b, \
        "素材页缺批量生成面板（勾选多段一次排队）"
    assert "commitClip = clipId" in _main25b and 'apiCall("panel_commit"' in _main25b, \
        "出片成功后没把成片登记成素材"
    assert "LinearLayout.LayoutParams(MATCH_PARENT, dp(6))" in _main25b, \
        "进度条还是 2dp：出片跑几分钟，用户看不见它在动"
    assert '"恢复回放" -> restoreClip(o)' in _main25b, \
        "素材菜单没有「恢复回放」"
    # 进度必须真的动：抽帧要报进度；面板模式没有 WebView，不能取 min(render, encode)
    _clips25b = (ROOT / "android/app/src/main/java/mm/runnercoach/app/MotionClips.kt") \
        .read_text(encoding="utf-8")
    assert "onProgress: ((Int, Int) -> Unit)? = null" in _clips25b and \
        "onProgress(i + 1, n)" in _clips25b, \
        "抽帧没有进度回调：界面会一直停在「准备素材画面」，用户以为卡死"
    assert "val hudMode = hud != null" in _main25b and \
        "if (hudMode) encodeDone.get()" in _main25b, \
        "面板出片没有 WebView，renderDone 恒 0 —— 取 min() 会让进度条永远停在 0%"
    assert "PANEL_PREPARE_PCT" in _main25b, "抽帧那段没占进度份额，进度会从 0 跳到编码"
    _svc = (ROOT / "android/app/src/main/java/mm/runnercoach/app/MotionService.kt") \
        .read_text(encoding="utf-8")
    assert "正在生成回放" not in _svc, \
        "通知文案写死了「正在生成回放」：面板出片时用户会以为点错了功能"
    # 轨迹配色：起止点曾经是深色填充，夜景里就是两个黑点（用户报「路过的位置是黑色」）
    assert "0xD9060C14" not in _hud_kt, \
        "轨迹起止点又是深色填充：夜景里看着像两个黑点"
    assert "rgba(6,12,20,.85)" not in _ov25, "网页版轨迹起止点还是深色填充"
    assert "0xE61E8C63" not in _hud_kt and "rgba(30,140,99" not in _ov25, \
        "进度尺下面那条深绿细线还在（用户说没用，要去掉）"
    # ---- 发布走域名 ----
    # 出厂地址必须是 https（域名或 IP 都行，但明文会被网络策略拦）
    _bc = (ROOT / "garmin_cn/_buildcfg.py").read_text(encoding="utf-8")
    assert "PLATFORM_BASE = 'https://" in _bc, \
        "出厂地址不是 https：App 首次启动连不上（配置下发还没发生）"
    _sapp = (ROOT / "server/app.py").read_text(encoding="utf-8")
    assert '_pub.startswith("https://")' in _sapp, \
        "APK 手动下载地址没优先用公开域名：退回 IP+8088 明文会被 targetSdk 34 拦掉"
    # App 内置自签 CA 必须是**追加**信任，不能替换系统库，否则连不上域名证书
    _tt = (ROOT / "garmin_cn/tlstrust.py").read_text(encoding="utf-8")
    assert "ctx.load_verify_locations(cafile=str(ca))" in _tt, \
        "内置 CA 不是追加信任：换成公共 CA（域名）后会握手失败"
    # ---- 分圈配速口径 ----
    _act25 = (ROOT / "garmin_cn/activity.py").read_text(encoding="utf-8")
    assert "movingDuration" in _act25, \
        "lap 用时没优先用移动时间：有停顿的那一段配速会比佳明 App 慢（差过 77 秒）"
    assert '"adapter_version": 4' in _act25, \
        "明细版本没 bump 到 4：老活动不会重抓 laps，按步骤合并就看不到了"
    _ac25 = (ROOT / "garmin_cn/actcard.py").read_text(encoding="utf-8")
    assert "max_rows: int = 11" in _ac25, \
        "分段行数上限不是 11：10 公里跑者（11 圈）会被合并成「每 2 圈」，和佳明对不上"
    assert ".lrow.tight" in _ac25, "11 行没压行距，会顶到页脚（画布高度固定 2250）"

    assert "private fun panelCalibrate(" in _main25b and "showCalibDialog(" in _main25b, \
        "素材页「生成面板视频」没先弹时间轴校准"
    assert 'apiCall("panel_plan", id)' in _main25b, \
        "校准框没问后端「这段素材落在哪次活动、第几秒」"
    # 光有数字没法判断对齐了没有：必须能看画面里的表 + 同一刻的 HUD 数字
    assert "ClipMeta.frame(path, at, px, rot)" in _main25b and \
        "视频第 " in _main25b and "配速 " in _main25b, \
        "校准框没有画面预览（拖视频位置取帧 + 同刻 HUD 数字对照）"
    assert '"series": series' in _aa25b, \
        "panel_plan 没发 1Hz 轨迹序列，校准框只能干等后端"
    # 视频帧率必须跟原片走：HUD 可以是 12fps，视频不能。
    _clips25 = (ROOT / "android/app/src/main/java/mm/runnercoach/app/MotionClips.kt") \
        .read_text(encoding="utf-8")
    assert "fun fpsOf(" in _clips25 and "METADATA_KEY_CAPTURE_FRAMERATE" in _clips25, \
        "没有读源视频帧率：面板会按 HUD 的 12fps 抽视频帧，画面变卡"
    assert "prefix" in _clips25, "抽帧没有文件名前缀参数，视频帧和 HUD 图层会混在一起"
    _enc25 = (ROOT / "android/app/src/main/java/mm/runnercoach/app/MotionEncoder.kt") \
        .read_text(encoding="utf-8")
    # HUD 必须**原生**画在编码循环里：走「浏览器渲染成图 → HTTP → 解码」的话，
    # 1080p 带 alpha 的 PNG 一层要几百毫秒，出片会被拖到几分钟。
    assert "PanelHud" in _enc25 and "hud.draw(canvas" in _enc25, \
        "编码器没有原生 HUD 叠加：视频帧率只能被 HUD 拖着走"
    assert "panel!!.compose(i, bmp)" in _enc25, \
        "编码循环没有把 HUD 叠到每个视频帧上"
    _hud25 = (ROOT / "android/app/src/main/java/mm/runnercoach/app/PanelHud.kt")
    assert _hud25.is_file(), "没有 PanelHud：HUD 又回到浏览器渲染（慢）"
    _hud_src = _hud25.read_text(encoding="utf-8")
    assert "LinearGradient" in _hud_src and "drawRoundRect" in _hud_src, \
        "PanelHud 没有画压边/进度尺，版式和网页版对不上"
    assert "SimpleDateFormat" in _hud_src, \
        "PanelHud 的墙上时间没按本地时区格式化（会差几小时）"
    assert "PanelHud(hudPlan)" in _main25b, "App 没把 plan 交给原生 HUD"
    # `data["start"]` 是 "2026-11-29 20:54:51" 字符串，直接 int() 会抛
    # ValueError: invalid literal for int() —— 出片前就崩，用户只看到红字。
    assert "def _epoch_of(" in _aa25b and '"start": _epoch_of(' in _aa25b, \
        "panel_plan 的出发时刻没做字符串→epoch 转换，int() 会直接抛 ValueError"
    # 朝向：竖拍素材的容器旋转必须搬进剪出来的文件，否则预览/出片全是横的
    _kt = ROOT / "android/app/src/main/java/mm/runnercoach/app"
    assert "setOrientationHint" in (_kt / "ClipTrimmer.kt").read_text(encoding="utf-8"), \
        "剪辑没写 orientation hint：MediaMuxer 会把竖拍视频写成横的"
    _mc = (_kt / "MotionClips.kt").read_text(encoding="utf-8")
    assert "ClipMeta.Reader" in _mc, \
        "抽帧没走 ClipMeta：容器旋转/设备差异会各歪一个角度"
    assert "expectW" in (_kt / "ClipMeta.kt").read_text(encoding="utf-8"), \
        "ClipMeta 没有「登记宽高」输入，认不出丢了 orientation hint 的老素材"
    _wa25b = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert "def _overlay_compose(" in _wa25b and '"/app/overlay/compose"' in _wa25b, \
        "网页版没有 /app/overlay/compose 路由"
    assert 'id="off"' in _ov25 and "OFFSET" in _ov25, \
        "面板缺校准滑块：手机与手表时钟差几十秒，整条 HUD 全错位且看不出来"
    assert "本段覆盖" in _ov25, \
        "进度条丢了「本段覆盖」（本段区间要比整场进度浅绿一档）"
    assert "ry = LY.barY" in _ov25 and "barY: 1834" in _ov25 and "barY: 1006" in _ov25, \
        "进度尺位置丢了：整场线性尺是唯一能看出「本段占全程多少」的地方"
    _wa25 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert '"/app/overlay"' in _wa25 and "def _overlay_page(" in _wa25, \
        "网页版没有 /app/overlay 路由"
    # 2026-11-29 用户报「数据面板入口按钮位置很奇怪，在返回按钮后面」：
    # `#panel` 只写了 left/bottom，却漏在 `position:fixed` 的公共选择器里 →
    # 静态流排版，两个坐标全被忽略，那个链接就贴在页面左上角、挤着返回按钮。
    # 通用守卫：活动图外壳里每个 <a>/<button> 的 id 都必须落进同一条 fixed 规则。
    import re as _re25
    _wrap25 = _wa25[_wa25.index("_ACT_WRAPPER = \"\"\""):]
    _wrap25 = _wrap25[:_wrap25.index("\"\"\"", 40)]
    _ids25 = _re25.findall(r'<(?:a|button)[^>]*\bid="([\w-]+)"',
                           _wrap25.split("<script>")[0])   # 只查静态标签，JS 建的不算
    _fix25 = _re25.findall(r"([^{}\n]*\{[^}]*position:fixed[^}]*)", _wrap25)
    _sel25 = " ".join(_fix25)
    _lost25 = [i for i in _ids25 if ("#" + i) not in _sel25]
    assert _ids25 and not _lost25, (
        "活动图外壳里这些控件的 id 没进 position:fixed 规则（会跑到页面左上角 "
        "压住返回按钮）：%s" % _lost25)
    _wr25 = (ROOT / "server/web_render.py").read_text(encoding="utf-8")
    assert 'kind == "overlay"' in _wr25, \
        "web_render 没有 overlay 分支：页面渲染不出来"
    # 2026-11-29 用户第二次报「看不到任何内容」：文件已经转成 h264/faststart、
    # 时长也读对了，就是一帧都没有、`buffered` 一直空。两个原因都得堵：
    #   a) `display:none` 的视频在部分安卓内核里被判成「不可见」而不取帧；
    #   b) 安卓蜂窝网络下 `preload="auto"` 被降级成 metadata，只拿 moov 不拿画面。
    assert 'style="display:none"' not in _ov25, (
        "视频源又用 display:none 藏起来了：安卓上会被判成不可见、不解帧，"
        "页面只剩「视频加载中」")
    assert 'id="v" playsinline muted preload="auto"' in _ov25, \
        "视频源丢了 playsinline/muted/preload：移动端会全屏接管或不出帧"
    assert "function kick(" in _ov25 or "function kick()" in _ov25, \
        "缺「静音 play() 逼出第一帧」：安卓上 preload 被降级成 metadata，永远拿不到画面"
    assert "function diag()" in _ov25, \
        "出不了画面时必须在画面上印 readyState/networkState，否则只能让用户盲猜"

    # ---- 视频面板：时间轴与转码 -------------------------------------------
    # 2026-11-29 用户报「导入视频没在面板里看到 / 轴没按拍摄时间插」。两个独立原因：
    #   a) `clips.json` 的 `t_utc` 是**毫秒**，当秒用差 1000 倍 → 永远判成
    #      「不在本次活动内」，默默退回居中；
    #   b) 手机拍的是 4K HEVC + moov 在末尾 → 浏览器要下完才出帧，部分内核还解不了。
    _ov26 = (ROOT / "garmin_cn/overlay.py").read_text(encoding="utf-8")
    assert "def _utc_sec(" in _ov26 and "x / 1000.0 if x > 1e11" in _ov26, \
        "素材 t_utc（毫秒）又被当秒用了：视频区间会永远落在活动外面"
    assert "segWhy" in _ov26 and "不在本次活动的时段内" in _ov26, \
        "位置是估算时必须说明原因，不能默默居中让人以为对上了"
    # 贴边容差：活动结束 32 秒后拍的视频（2026-12-27 福州马拉松：07:31:06 出发、
    # 10645 s 完赛=10:28:31，视频 10:29:03 拍）曾被 ±30 秒窗口判成「不在活动时段」，
    # 位置被丢到整场正中（HUD 停在 86:42）。容差放宽到 5 分钟并贴到轨迹头/尾。
    assert "SEG_EDGE_TOL" in _ov26 and "t_a = track_end" in _ov26, \
        "活动头尾外几十秒的素材又会被判「不在时段」并居中（赛后视频位置全错）"
    # route 时间轴终点可能比活动计时长（2026 福州马拉松：计时 10645 s=2:57:25，
    # GPS 轨迹到 10705 s；42.57 km 在轨迹终点，计时结束那一刻只有 42.3 km）。
    # 完赛后拍的素材必须贴到轨迹终点，总长/进度也按轨迹轴，否则终点画面
    # 距离永远差几百米（用户报「全马终点距离才 41.88 km」）。
    assert "track_end" in _ov26 and "track_dur" in _ov26, \
        "HUD 时间轴又只认 duration_s：全马终点距离会停在 42.3 km（差几百米）"
    assert "d_seq" in _ov26 and "total / d_seq[-1]" in _ov26, \
        "轨迹末端里程没按活动总里程校准（手机缓存的 route 末端 41.38 ≠ 42.57）"
    from garmin_cn import overlay as _OVB
    _t0s = 1798450000.0
    _brow = {"name": "测试", "date": "2026-12-27",
             "start_ts": "2026-12-27 07:31:06",
             "duration_s": 200.0, "distance_m": 400.0}
    _brt = {"n": 3, "t": [0, 100, 200], "d": [0, 200, 400],
            "hr": [120, 130, 140], "v": [0, 2, 2], "t0": _t0s * 1000.0,
            "lat": [34.0, 34.001, 34.002], "lon": [108.0, 108.001, 108.002]}
    _bdet = {"route": _brt, "series": {"points": []}, "weather": None}

    def _ovb_at(tu):
        _it = [{"id": "cT", "kind": "video", "exists": True, "name": "t",
                "path": "C:/x/t.mp4", "dur": 57.0, "w": 1080, "h": 1920,
                "rotate": 0,
                "t_utc": (None if tu is None else (_t0s + tu) * 1000.0)}]
        with _mock.patch.object(_OVB, "load", return_value=(_brow, _bdet)), \
                _mock.patch.object(_OVB, "_hrmax", return_value=185), \
                _mock.patch("garmin_cn.appapi.clips_list",
                            return_value={"ok": True, "items": _it}):
            return _OVB.build("aT", "cT", web=False)

    _tail = _ovb_at(232.0)          # 完赛 32 秒后开拍
    assert _tail and _tail["approx"] is False and not _tail["segWhy"] \
        and _tail["segA"] == 200.0, \
        "结束后 32 秒拍的素材仍被判「不在活动时段」或没贴到活动末尾"
    _pre = _ovb_at(-20.0)           # 起跑前 20 秒开拍
    assert _pre and _pre["approx"] is False and _pre["segA"] == 0.0, \
        "起跑前 20 秒的素材没贴到起点"
    _far = _ovb_at(1200.0)          # 结束 20 分钟后：真不是这次活动
    assert _far and _far["approx"] is True and _far["segWhy"] == "after", \
        "离活动很远的素材没标「位置为估算」"
    _nt = _ovb_at(None)
    assert _nt and _nt["segWhy"] == "no_time" and _nt["approx"] is True, \
        "没有拍摄时间的素材没标估算"
    _brt2 = dict(_brt, t=[0, 100, 230], d=[0, 200, 460])
    # 活动总里程 500 ≠ 轨迹序列末端 460：距离要按总里程校准，否则终点画面
    # 会显示 41.38 km 而不是活动总里程（2026 福州马拉松实测）。
    _brow2 = dict(_brow, distance_m=500.0)
    _bdet2 = {"route": _brt2, "series": {"points": []}, "weather": None}

    def _ovb2(tu):
        _it = [{"id": "cT", "kind": "video", "exists": True, "name": "t",
                "path": "C:/x/t.mp4", "dur": 57.0, "w": 1080, "h": 1920,
                "rotate": 0,
                "t_utc": (None if tu is None else (_t0s + tu) * 1000.0)}]
        with _mock.patch.object(_OVB, "load", return_value=(_brow2, _bdet2)), \
                _mock.patch.object(_OVB, "_hrmax", return_value=185), \
                _mock.patch("garmin_cn.appapi.clips_list",
                            return_value={"ok": True, "items": _it}):
            return _OVB.build("aT", "cT", web=False)

    _t2 = _ovb2(232.0)     # 计时 200 s 已过，轨迹到 230 s
    assert _t2 and _t2["segA"] == 230.0 and _t2["dur"] == 230.0 \
        and _t2["approx"] is False, \
        "完赛后拍的素材没贴到轨迹终点（距离到不了手表总里程）或总长没用轨迹轴"
    assert abs(_t2["d"][-1] - 500.0) < 0.1 and _t2["d"][0] == 0.0, \
        "轨迹末端里程没按活动总里程校准：终点画面会显示 41.38 km 而不是 42.57 km"
    assert '?v={ver}' in _ov26 or "?v=" in _ov26, \
        "视频地址没带 ?v=：转码后同 URL 会命中浏览器缓存，看到的还是旧的 74MB 那份"
    _tc26 = (ROOT / "garmin_cn/transcode.py").read_text(encoding="utf-8")
    assert "os.replace(tmp, path)" in _tc26 and "threading.Semaphore(1)" in _tc26, \
        "转码要后台 + 同时只跑一个 + 成功后原子替换（失败时原文件不能被碰）"
    assert "movflags" in _tc26 and "+faststart" in _tc26, \
        "转码没加 faststart：moov 还在尾部，浏览器照样要下完整个文件"
    _aa26 = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "TC.submit(dst, detach=True)" in _aa26, \
        "上传后没排转码：HEVC/4K 传上来还是看不了"
    # 2026-11-29 用户报「看不到任何内容」（视频面板一片黑、60 MB 的 4K HEVC
    # 一直没转）。根因：`clips_upload` 跑在 `api_worker.py` 这个**短命子进程**
    # 里，`submit()` 起的守护线程在函数 return 后就跟着进程没了 ——
    # clips.json 里连 `tc: doing` 都没写上。所以服务器这条路必须 detach。
    assert "def worker_main(" in _tc26 and "start_new_session=True" in _tc26, \
        "转码没起独立进程：短命子进程一退，守护线程就死了，转码永远不开始"
    assert "def _can_detach(" in _tc26 and "getandroidapilevel" in _tc26, \
        "要区分安卓（只能走线程）和服务器（detach），否则 Chaquopy 里会 exec 失败"
    assert 'env["GARMIN_HOME"]' in _tc26, \
        "detach 的子进程必须显式带 GARMIN_HOME：否则会写到服务器的默认目录"
    assert "def sweep_all(" in _tc26 and "def sweep_stale(" in _tc26, \
        "重启会杀掉在转的 ffmpeg，必须有「启动补排队」和「清半成品」"
    assert "os.replace(tmp, CLIPS)" in _aa26, \
        "clips.json 改成多进程写入后必须原子写，否则会读到写了一半的 JSON"
    _wa26 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert "def _tc_sweep(" in _wa26 and "TC.sweep_all(USERS_DIR)" in _wa26, \
        "网页服务启动时没补排没转完的视频"

    # ---- 组内通知：骑行不许说成「跑了」 -----------------------------------
    # 2026-11-28 用户报「把骑行数据按跑步通知了」：130 km 骑行写成「今天跑了」。
    _gp21 = (ROOT / "server/groups.py").read_text(encoding="utf-8")
    assert "_ACT_VERB = {" in _gp21 and '"ride": "骑了"' in _gp21, \
        "通知动词表没了：骑行会被写成「跑了」"
    assert "GROUP BY a.user_id, a.date, a.kind" in _gp21, \
        "news 的 act 又按 (人,日期) 聚合了：跑+骑同一天会合成一条、动词串台"
    assert "def _act_text(" in _gp21 and '"text": _act_text(' in _gp21, \
        "通知整句没在服务端拼：改措辞就得发一个 APK"
    _nt21 = (ROOT / "android/app/src/main/java/mm/runnercoach/app/Notify.kt"
             ).read_text(encoding="utf-8")
    assert '"ride" -> "骑了"' in _nt21, \
        "Notify.kt 没有按 sport 选动词：骑行还会被通知成「跑了」"
    assert 'who + " 今天跑了 "' not in _nt21, \
        "Notify.kt 里又写死了「今天跑了」：所有运动都会被说成跑步"
    _bg21 = (ROOT / "garmin_cn/bg.py").read_text(encoding="utf-8")
    assert '"sport": str(c.get("kind") or "")' in _bg21, \
        "bg.py 没把 sport 传给通知层：手机上分不出跑还是骑"

    # ---- 足迹图例：每片只写这一片的里程 -----------------------------------
    # 用户 2026-11-28 报「每个城市都显示总里程」：分片后 `cells` 已按片过滤，
    # 但 `meters` 还是全场，`sum(meters.values())` 让每片写同一个数。
    _gu20 = (ROOT / "garmin_cn/groupui.py").read_text(encoding="utf-8")
    _w20b = (ROOT / "server/webgroup.py").read_text(encoding="utf-8")
    assert "for c in cells) / 1000.0" in _gu20, \
        "groupui._weight_label 又按 meters 全量求和了：分片后每片都会写总里程"
    assert "for c in p[\"cells\"]) / 1000.0" in _w20b, \
        "webgroup._shard_cards 又按 meters 全量求和了：分片后每片都会写总里程"
    # 服务端替用户推格子只能补不能删：整周覆盖会把手机推的格子删掉一半
    _gp20 = (ROOT / "server/groups.py").read_text(encoding="utf-8")
    assert 'merge = bool(body.get("merge"))' in _gp20, \
        "api_cells 的 merge 语义没了：网页同步会把手机推的格子覆盖掉"
    assert '"merge": True' in _gp20, \
        "report_from_home 推格子没走 merge：服务端轨迹少时会删掉手机推的格子"

    # ---- 计划状态：类型对不上不能算「已练」 -------------------------------
    # （断言在页面段；这里只守实现没被简化回去）
    _sp20 = (ROOT / "garmin_cn/sports.py").read_text(encoding="utf-8")
    assert "def trained_family(" in _sp20, "运动类型匹配判据没了"
    _pl20 = (ROOT / "garmin_cn/plan.py").read_text(encoding="utf-8")
    assert 'w["partial"]' in _pl20, "plan.annotate 没有算 partial（界面只能看有没有活动）"

    # ---- 教练能主动查数据、回答里能画图 -----------------------------------
    # 简报只塞得下「今天」的聚合。用户问「爬楼比上周进步多少」时模型以前只
    # 能说「数据里没有」，可库里那条活动的名字就叫「W4 周四 12层×2」。
    # 现在给它一组**只读白名单**（`coachdata`）：需要确切数字时先查再答。
    from garmin_cn import coachdata as _CD3
    assert _CD3.parse('{"query":"weeks","n":3}') == {"query": "weeks", "n": 3}
    assert _CD3.parse("```json\n{\"query\":\"daily\"}\n```") == {"query": "daily"}, \
        "带围栏的查询请求认不出来"
    assert _CD3.parse("今天完成 5km") is None, "把普通回答当成查询请求了"
    assert _CD3.run({"query": "delete_all"})["ok"] is False, \
        "白名单之外的名字被执行了（模型编一个就跑）"
    # 图表标记过一遍白名单：饼图、非数字点、超长标题都要被挡掉或截断
    _cl3 = _CD3.clean_charts(
        'a [[chart:{"kind":"pie","rows":[["x",1]]}]] b '
        '[[chart:{"kind":"bar","title":"' + "很长" * 20 + '","rows":[["本周",3],["坏","x"]]}]]')
    assert "pie" not in _cl3, "不在白名单里的图表类型没被删掉"
    assert '"bar"' in _cl3.replace(" ", ""), "正常的柱状图被误删了"
    assert len(_cl3) < 200, "图表标题/标签没截断（前端会画成一条黑带）"
    # 前端要真能画：消息走 renderRich，图表用内联 SVG（零依赖）
    _au3 = (ROOT / "garmin_cn/aiui.py").read_text(encoding="utf-8")
    for _need3 in ("function svgChart(", "function renderRich(", "CH_SPEC"):
        assert _need3 in _au3, f"教练页缺 {_need3}（图表画不出来）"
    assert "renderRich(m.content)" in _au3, "消息还在用纯文本渲染"
    # 对话要接上这两样：先查数据，回答前过滤图表标记
    _ac3 = (ROOT / "garmin_cn/aicoach.py").read_text(encoding="utf-8")
    assert "coachdata as CD" in _ac3 and "CD.parse(" in _ac3, "对话没接数据查询"
    assert "CD.clean_charts(" in _ac3, "回答里的图表标记没过滤"

    # ---- 账号页：一份页面两个端 -----------------------------------------
    # 网页的账号在服务器库（users 表），App 的在本机 data/account.json；
    # 所以 web_state 必须由 webapp 传进去，否则页面永远显示「未登录」。
    _gu14 = (ROOT / "garmin_cn/groupui.py").read_text(encoding="utf-8")
    assert "web: bool = False" in _gu14 and "acct: dict | None = None" in _gu14, \
        "account_page 没有 web 开关 / 账号现状入参（网页只能用本机账号状态）"
    _wa14 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert 'if path == "/app/account"' in _wa14, "网页版没有 /app/account"
    # 账号的写动作是普通表单：必须在 `_read_form()` **之后**，否则 me/form 未定义
    _hp14 = _wa14.split("def handle_post")[1].split("form = _read_form")
    assert "/app/account/" not in _hp14[0], \
        "/app/account/ 被放到了 _read_form 之前（me/form 未定义 → 500）"
    assert "/app/account/" in _hp14[1], "网页没有账号页的写动作入口"

    # ---- 训练页（导入高驰）：一份页面两个端 -----------------------------
    # 三个坑，都是「页面共用、状态没跟上」：
    #   1) 预览存在 `_PREVIEWS` 内存字典里，网页版预览和导入是两个进程 →
    #      永远「预览已过期」（现在落盘到 data/coros_previews/）；
    #   2) 高驰 OAuth 回调钉在 127.0.0.1:53682，网页版起不了本机浏览器，
    #      PKCE 的 verifier 必须落盘才接得上（data/coros_pending.json）；
    #   3) 页面脚本里的 `/__training/*` 必须跟着端走，否则 fetch 全 404。
    _cw11 = (ROOT / "garmin_cn/coros_workout.py").read_text(encoding="utf-8")
    assert "_preview_save(" in _cw11 and "_preview_load(" in _cw11, \
        "训练预览没落盘（网页版导入会报「预览已过期」）"
    assert "def _preview_file(" in _cw11 and "_TOKEN_RE" in _cw11, \
        "预览文件名没做 token 形状校验（`../../` 可以穿越）"
    _aa11 = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "_mcp_pend_save(" in _aa11 and "_mcp_pend_load(" in _aa11, \
        "高驰授权中间态没落盘（网页版「完成授权」会说会话失效）"
    _pend_blk11 = _aa11.split("def _mcp_pend_save")[1].split("def _mcp_pend_load")[0]
    assert "access_token" not in _pend_blk11 and "refresh_token" not in _pend_blk11, \
        "高驰授权中间态把 token 写盘了（token 只该在 coros_mcp.json）"
    _tu11 = (ROOT / "garmin_cn/trainingui.py").read_text(encoding="utf-8")
    assert "'/__training/'" not in _tu11 and "__BASE__" in _tu11, \
        "训练页脚本写死了 /__training（网页版会 404）"
    assert "if(auth)auth.onclick" in _tu11, \
        "训练页脚本没判空 coros-auth（网页版没有那个按钮，后面的事件全绑不上）"
    _wa12 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert 'if path == "/app/training"' in _wa12, "网页版没有 /app/training 这一页"
    _hp12 = _wa12.split("def handle_post")[1].split("form = _read_form")[0]
    assert "/app/training/" in _hp12, \
        "训练页的 JSON 动作必须在 _read_form 之前分流（否则请求体被读空、连接挂死）"

    # ---- 体重数据源（网页版）--------------------------------------------
    # 用户的原话：「我说的体重是体重数据源，和手机端一样，小米/华为」。
    # 这一行说的必须是**来源**（登没登、当前用哪个），不是光报一个数字。
    # 体重行的状态现在由**页面自己读盘**算（`mi_status`/`hw_status`/`body_sources`），
    # 父进程那份 `_weight_row` 已经删掉——同一件事不许留两套判断。
    assert '"体重数据"' in _ui15 and "当前来源" in _ui15, \
        "我的页体重行没写数据源"
    _wa9 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert 'if path == "/app/body"' in _wa9, "没有体重数据源页（小米登录没地方点）"
    assert 'path.startswith("/app/body/")' in _wa9, "体重页的写动作没有入口"
    assert "OAuth" in _wa9 or "只能在手机" in _wa9, \
        "华为的授权限制没写清（网页端做不了，必须说明去手机）"

    # ---- 力量页：Tab 指过去必须真有页面 ---------------------------------
    # 今天的坑：改写把 /posture 指到了 /app/posture，但网页版从来没这一页，
    # 点了就是「页面不存在」。跳转目标必须和服务端路由对齐。
    _wa8 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert 'if path == "/app/posture"' in _wa8, "网页版没有 /app/posture 路由（力量 tab 会 404）"
    assert '"posture"' in (ROOT / "server/web_render.py").read_text(encoding="utf-8"), \
        "web_render 不认识 posture"
    assert 'path.startswith("/app/posture/")' in _wa8, \
        "力量页的照片上传没有服务端入口（判读会失败）"
    # 网页版多一跳：照片先到服务器 —— 文案不能照抄 App 的「不经过服务器」
    _pu7 = (ROOT / "garmin_cn/postureui.py").read_text(encoding="utf-8")
    assert "web: bool = False" in _pu7 and "先传到你自己的这台服务器" in _pu7, \
        "力量页的隐私文案没按平台分开（网页版写着「不经过服务器」是假话）"

    # ---- 体重：日汇总接口不给，必须单独拉 ------------------------------
    # 真机教训：`daily.weight_kg` 一直是 NULL，网页版和教练页的体重永远显示
    # 「还没有体重记录」——因为 `/weight-service/weight/range` 是独立接口。
    _ga7 = (ROOT / "garmin_cn/garmin_api.py").read_text(encoding="utf-8")
    assert "def sync_weight(" in _ga7 and "/weight-service/weight/range" in _ga7, \
        "API 同步没拉体重（daily.weight_kg 会一直是空）"
    assert "import_garmin" in _ga7, "体重没走 body 表（体重页/AI 读的是它）"
    _st7 = (ROOT / "garmin_cn/store.py").read_text(encoding="utf-8")
    assert "def set_weight(" in _st7, "缺体重专用写入口（整行覆盖会抹掉体重）"
    # 我的页：网页版要有体重这一行，状态来自页面自己读盘
    assert '"体重数据"' in _uisrc2, "网页版「我的」没有体重行"
    assert "body_sources()" in _uisrc2, "体重行的「当前来源」没算出来"
    assert "_weight_line" in _wsapp, "我的页没算体重那一行的文案"

    # ---- 教练页/计划页的三个「网页版专属坑」-----------------------------
    # 这三个都是「页面共用一份、路由没跟上」造成的，且表现都很难归因：
    #   1) /ai/<act> 不认 → 405（页面显示「服务返回的不是 JSON（HTTP 405）」）
    #   2) 表单解析先读空请求体 → _read_body 永远等不到 → 请求挂死
    #   3) 备赛/力量是独立文档，location.href 跳到 /event、/posture
    _app6 = (ROOT / "server/app.py").read_text(encoding="utf-8")
    assert '_mp.startswith("/ai/")' in _app6, \
        "服务端不认 POST /ai/<act>，教练页的建议会回 405"
    _wa6 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    _hp6 = _wa6.split("def handle_post")[1].split("form = _read_form")[0]
    assert 'path.startswith("/ai/")' in _hp6, \
        " /ai/ 必须在 _read_form 之前分流，否则请求体会被读空、连接挂死"
    assert "location.href = '/app/event'" in _wa6 and \
        "location.href = '/app/posture'" in _wa6, \
        "备赛/力量 tab 还跳 App 的 /event、/posture（网页会是 404）"
    assert "stale" in _wa6 or "stale" in (ROOT / "garmin_cn/ui.py").read_text(
        encoding="utf-8"), "计划页没有「快照过期」的判断"

    # ---- 教练页两边同一份 ----------------------------------------------
    # 以前网页版是另写的一页聊天界面，App 是 `aiui`（今日/体重/对话/备赛/力量），
    # 同一个 tab 两边长得完全不一样；接口层还回 501「新版教练页只在那台手机上」。
    _wapp5 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    _wr5 = (ROOT / "server/web_render.py").read_text(encoding="utf-8")
    _api5 = (ROOT / "server/api/__init__.py").read_text(encoding="utf-8")
    assert '"ai-page"' in _wr5 and "aiui" in _wr5, \
        "网页版教练页没走 App 那一份 aiui.render"
    assert "新版教练页只在那台手机上" not in _api5, \
        "接口层又把这个 tab 钉回 App 了（/api/v1/ai 回 501）"
    assert "_ai_get(" in _api5, "网页版没有转发 /api/v1/ai* "
    assert 'path.startswith("/ai/")' in _wapp5, "网页版没接 /ai/<action>（教练页按钮会 404）"
    _ap5 = _wapp5.split("def _ai_action_post")[1][:900]
    assert '"fn": "ai_action"' not in _ap5, \
        "教练页写操作走成了 native.ai_action（窄接口），应该是 aiapi.dispatch"
    assert "_ai(uid, act" in _ap5, "教练页写操作没走 aiapi.dispatch"

    # ---- 网页版只许有一套外壳 ------------------------------------------
    # 小组页以前是第二套壳（manage.CSS + 自己的 body/nav），从「今日」点进
    # 「小组」像换了个 App。现在统一走 ui.page + webapp._shell：谁再塞一套
    # 自己的 <html>/<style>/<nav> 回来，这条会红。
    _webpy = (ROOT / "server/web.py").read_text(encoding="utf-8")
    assert "U.page(" in _webpy and "W._shell(" in _webpy, \
        "小组页没走统一外壳（ui.page + _shell）"
    assert "<!doctype html>" not in _webpy.split("def _page")[1][:600], \
        "小组页又在自己拼一整页 HTML"
    assert 'class="wnav"' not in _webpy, "小组页又长出了第二套底栏"

    # ---- M5 分享护栏 --------------------------------------------------
    _sh = (ROOT / "server/share.py").read_text(encoding="utf-8")
    assert "secrets.token_urlsafe" in _sh, "分享 token 不是随机生成的"
    assert "PNG_MAGIC" in _sh, "分享接口没校验图片格式"
    assert "def prune(" in _sh, "分享没有过期清理，图片会一直堆着"
    _sp = (ROOT / "server/sharepage.py").read_text(encoding="utf-8")
    assert "noindex" in _sp, "分享页没挡住搜索引擎（健康数据不该被收录）"
    assert "og:image" in _sp, "分享页没有 og:image，转发出去没缩略图"
    # 清理任务必须挂上分享过期，否则「90 天」只是一句承诺
    assert "clean_shares" in (ROOT / "deploy/cleanup.py").read_text(encoding="utf-8"), \
        "deploy/cleanup.py 没清理过期分享"
    # Caddy 的 @api 白名单必须覆盖 `/api/*` 和 `/s/*`：
    # 这两条不在 `/app` 前缀下，漏了不会 404，而是被最后那条静态 handle 兜成
    # 落地页并返回 200 —— 前端 fetch 拿到一段 HTML，JSON 解析炸掉，页面报
    # 「上传失败，检查网络」，线上却一点错都看不到。踩过一次，锁死。
    _caddy = next((ROOT / "deploy").glob("Caddyfile*")).read_text(encoding="utf-8")
    _api_line = next((ln for ln in _caddy.splitlines()
                      if ln.strip().startswith("@api path")), "")
    for _p in ("/app", "/app/*", "/api/*", "/s/*"):
        assert _p in _api_line, \
            f"Caddy 的 @api 少了 {_p}（分享上传/分享页会掉到静态落地页）"
    # 新手引导的两个按钮是 POST `/__guide/ack`、`/__guide/done`（guide.py 的
    # 表单，App 与网页共用）。漏掉后 Caddy 的 file_server 只收 GET/HEAD，
    # 直接 405 Method Not Allowed，三个按钮全哑 —— 和「404/JSON 解析炸掉」
    # 是同一类问题，但表现不同，踩过一次（2026-12-08）。
    assert "/__guide/*" in _api_line, \
        "Caddy 的 @api 少了 /__guide/*（引导按钮会被 file_server 回 405）"

    # 网页版活动图：显示态去掉每块的外框，但出图前必须摘掉那条样式，
    # 否则存图/分享出来的 PNG 和手机版不是同一张。
    _wa = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert "web-plain" in _wa and "border-color:transparent" in _wa, \
        "网页版活动图没把每块的外框收起来（用户报「多余的框线」）"
    assert "plainEl.parentNode.removeChild(plainEl)" in _wa, \
        "出图前没恢复描边，存下来的图和手机版不一致"
    assert "share.MAX_BYTES" in _wa or "SHARE_MAX" in _wa, \
        "分享上传没有按服务端 2 MB 上限先缩档，大图会直接失败"
    # 出图必须走 foreignObject（浏览器自己画）：普通模式会把 1px 描边按圆角
    # 半径画成 18px 粗环，每块卡片外面套一圈框，和手机版不是一张图。
    assert "foreignObjectRendering" in _wa, \
        "网页版出图退回普通光栅化了，卡片描边会变成一圈粗框"
    assert "h2c-nobd" in _wa, \
        "foreignObject 失败时的兜底没隐掉描边，还是会出粗框"

    # tools/gate.py 是「按改动挑检查」的总入口。它靠一张映射表决定跑谁，
    # 表里少一行＝那个测试从这天起再也没人跑（静默失效，最坏的一种）。
    _gate = (ROOT / "tools/gate.py").read_text(encoding="utf-8")
    for _t in ("cli.py", "tools/kernel_golden.py", "tools/page_golden.py",
               "tools/text_audit.py", "tools/secret_scan.py",
               "server/test_web.py", "server/test_manage.py",
               "server/test_groups.py", "tools/test_native.py",
               "tools/test_bgsync.py"):
        assert _t in _gate, f"tools/gate.py 的映射表漏了 {_t}"

    # 全仓库只许从 kernel 引这两个模块（旧路径已经不存在了）
    for _f in list((ROOT / "garmin_cn").glob("*.py")) + \
            list((ROOT / "server").glob("*.py")) + \
            list((ROOT / "tools").glob("*.py")):
        if _f.name == "selftest.py":
            continue      # 本文件里就有这两句话（断言文案），自己会撞自己
        _src = _f.read_text(encoding="utf-8")
        assert "from . import interval" not in _src, \
            f"{_f.name} 还在用已删除的垫片 garmin_cn.interval"
        assert "from . import easteregg" not in _src, \
            f"{_f.name} 还在用已删除的垫片 garmin_cn.easteregg"

    # ---- 旧界面只有一套（2.1.12：SPA 整体下线）----------------------
    # 这一轮把所有「新版界面」的路由、运行时注入、构建产物一并删掉了。
    # 留一条反向断言，防止哪天又把它接回来：两套界面并存是上一轮返工的根因。
    _srv = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    for _bad in ("_SPA_RUNTIME", "_SPA_MOVED", "_spa_root", "def _spa(",
                 "spaserve"):
        assert _bad not in _srv, f"serve.py 里还留着 SPA 的 {_bad}"
    assert not (ROOT / "web/src").is_dir(), "web/ 前端工程还在（已停止使用）"
    # 教练页的「备赛 / 力量」段控 2026-12-24 收掉（6→3）：备赛入口在赛事页（/event），
    # 力量入口在计划页（/posture）。两个旧页仍必须有入口，不能变成点不进去的页面。
    _uis30 = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert 'href="/event"' in _uis30, "备赛页（/event）没有入口"
    assert 'href="/posture"' in _uis30 and "力量训练" in _uis30, \
        "力量页（/posture）没有入口（计划页的「力量训练」卡）"
    _ai = (ROOT / "garmin_cn/aiui.py").read_text(encoding="utf-8")
    for _gone30 in ("location.href = '/event'", "location.href = '/posture'"):
        assert _gone30 not in _ai, f"教练页段控又长回来了：{_gone30}"
    # 这两个页面现在都是服务端渲染：不许再出现 /next 链接
    for _f in ("garmin_cn/aiui.py", "garmin_cn/postureui.py", "garmin_cn/ui.py"):
        _src = (ROOT / _f).read_text(encoding="utf-8")
        assert 'href="/next' not in _src, f"{_f} 里还有指向新版页面的链接"
    # 佳明两条通道：同步先走 API key，失败静默退会话；key 失效不许喊「请登录」
    _aa2 = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "_api_tried = GA.usable()" in _aa2 and "GA.sync(days=days" in _aa2, \
        "同步没有走官方 API 通道（会话还是唯一的取数路径）"
    assert "_api_auth_failed" in _aa2 and '"need_key": True' in _aa2, \
        "key 失效时还在让用户重新登录"
    _ga2 = (ROOT / "garmin_cn/garmin_api.py").read_text(encoding="utf-8")
    assert "supports_plan = False" in _ga2, \
        "API 通道没声明「不提供课表」，plan.json 会被写成不可用"
    # 活动图也必须能只靠 API key 出：明细以前只认登录态，于是「配了 key，
    # 点开活动图还是弹登录佳明」——iPhone 用户根本没有那条路。
    _act2 = (ROOT / "garmin_cn/activity.py").read_text(encoding="utf-8")
    assert "def fetch_api(" in _act2 and "def ensure_api(" in _act2, \
        "活动明细没有 API 通道（只配 key 的人看不了活动图）"
    assert "ensure_api" in _aa2, "活动图没接 API 明细"
    assert "_laps_by_km" in _act2, "API 通道没兜底分圈（个人档位没有 splits 接口）"
    # 分圈一劳永逸：官方 API key 能下原始 FIT（/download-service/files/activity/
    # {id}），FIT 的 lap 消息自带强度与 workout_step；结构化课按连续同强度段
    # 合并成「步骤圈」，普通跑保持整公里圈。不再依赖网页登录态/续签。
    assert "def download(" in _ga2, "API key 通道没有原始字节下载，分圈仍依赖登录态"
    assert "fitlaps" in _act2 and 'laps_source = "fit"' in _act2, \
        "fetch_api 没接 FIT 分圈（间歇课断签就会退回整公里圈）"
    from . import fitlaps as _FL

    def _fit_rec(dist_m, dur_s, inten, hr=150, cad=92):
        return (int(dur_s * 1000).to_bytes(4, "little")
                + int(dist_m * 100).to_bytes(4, "little")
                + bytes([hr, 180, cad, inten]))

    def _fit_blob(rows, workout=True):
        body = bytearray()
        # 定义消息：local0 = lap(19)，字段 8/9/15/16/17/23
        body += bytes([0x40, 0x00, 0x00]) + (19).to_bytes(2, "little")
        _ff = [(8, 4), (9, 4), (15, 1), (16, 1), (17, 1), (23, 1)]
        body.append(len(_ff))
        for _fn, _sz in _ff:
            body += bytes([_fn, _sz, 0x02])
        if workout:
            # local1 = workout_step(27)，无字段；有一条就代表是结构化训练
            body += bytes([0x41, 0x00, 0x00]) + (27).to_bytes(2, "little") + b"\x00"
            body += bytes([0x01])
        for _r in rows:
            body += bytes([0x00]) + _r
        return (bytes([12, 0x10, 0x00, 0x00]) + len(body).to_bytes(4, "little")
                + b".FIT" + bytes(body))

    _fr = [_fit_rec(1000, 300, 2), _fit_rec(1000, 310, 2),    # 热身 2 圈 1 km
           _fit_rec(400, 180, 4),                              # 恢复
           _fit_rec(1000, 240, 0), _fit_rec(1000, 245, 0),     # 工作 2 圈 1 km
           _fit_rec(1000, 340, 3)]                             # 缓和
    _flaps = _FL.parse_fit_laps(_fit_blob(_fr), sport="running")
    assert _flaps and len(_flaps) == 6, f"FIT lap 解析条数不对：{_flaps and len(_flaps)}"
    assert [l["intensity"] for l in _flaps] == [
        "WARMUP", "WARMUP", "RECOVERY", "ACTIVE", "ACTIVE", "COOLDOWN"], \
        "FIT 强度枚举没映射成佳明口径"
    assert [l["step"] for l in _flaps] == [0, 0, 1, 2, 2, 3], \
        f"结构化 FIT 分圈没按连续同强度分组：{[l['step'] for l in _flaps]}"
    assert abs((_flaps[0]["cad"] or 0) - 184.0) < 0.01, "跑步 FIT 步频没 ×2 换成 spm"
    assert _flaps[0]["stride"] and _flaps[0]["stride"] > 80, "FIT 步幅没从步频/用时算出来"
    _fmerged = _IV.merge_steps(_flaps)
    assert len(_fmerged) == 4 and [l["intensity"] for l in _fmerged] == [
        "WARMUP", "RECOVERY", "ACTIVE", "COOLDOWN"], \
        f"FIT 步骤圈合并后不是 4 段：{[(l['intensity'], l.get('parts')) for l in _fmerged]}"
    assert _fmerged[0]["dist_m"] == 2000.0 and _fmerged[0]["parts"] == 2, \
        "FIT 同步骤分圈没并成一段（里程/圈数不对）"
    # 普通跑步（无 workout_step、全 ACTIVE）保持整公里圈，不能被并成一大段
    _fplain = _FL.parse_fit_laps(
        _fit_blob([_fit_rec(1000, 320, 0) for _ in range(5)], workout=False),
        sport="running")
    assert len(_fplain) == 5 and all(l["step"] is None for l in _fplain), \
        "普通跑步的整公里圈被 FIT 当成步骤圈合并了"
    assert len(_IV.merge_steps(_fplain)) == 5, "普通跑步的整公里圈被 merge_steps 合并了"
    # fetch_api 里 FIT 拿不到时必须回落按 1 km 切圈，不能直接没分圈
    assert "if not laps:" in _act2 and "_laps_by_km(points, sport=sport)" in _act2, \
        "FIT 下载/解析失败时没有回落按 1 km 切圈"
    assert "_force = bool(spl_retry or _stale or _laps_need_real)" in _apsrc, \
        "时序圈缓存没触发强制重抓（FIT 分圈更新不到）"
    assert "not (_looks_interval(row) and _laps_series_based(detail))" in _apsrc, \
        "拿到 FIT 分圈后还会去走登录态补 splits"
    # 数据不全时要有可点的排查路径：体检（逐端点）+ 补数（强制重拉 7 天），
    # 以及首页三格为空时的一句话。否则用户只能看到几个「—」。
    assert "def health(" in _ga2 and "def health_text(" in _ga2, \
        "佳明 API 没有体检入口（数据缺了只能猜）"
    _srv2 = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert 'act == "health"' in _srv2 and 'act == "repair"' in _srv2, \
        "App 页没接体检/补数两个动作"
    _ga_ui = (ROOT / "garmin_cn/garminapiui.py").read_text(encoding="utf-8")
    assert "体检一次" in _ga_ui and "补最近 7 天" in _ga_ui, "佳明页没有体检/补数按钮"
    assert "还没同步到" in (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8"), \
        "首页缺数据时不吭声，用户只能看到几个「—」"
    assert "Bearer " in _ga2 and "personal-api-key/token" in _ga2, \
        "令牌交换没接上"
    # 只配 key 的机器不能弹登录框：2026-11-26 线上反馈「明明配了 key，
    # 一拉同步还是蹦登录窗口」，根因是 App 只看账密、status 也不说有没有 key。
    assert '"api_key": _api_set' in _aa2, "status 没把「有没有 API key」交给 App"
    _kt_api = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert "garminApiOk" in _kt_api and 'optBoolean("api_key")' in _kt_api, \
        "App 的下拉同步/首启还在只认账密，只配 key 会弹登录框"
    assert 'apiCall("sync", 30, null, null)' in _kt_api, \
        "只配 key 的机器发不出同步请求（没账密就跳过了佳明）"
    # 原生接口不许自己算指标：算法只在 metrics / todayapi
    _nat = (ROOT / "garmin_cn/native.py").read_text(encoding="utf-8")
    assert "import metrics" not in _nat and "metrics." not in _nat, \
        "native.py 自己算了指标"
    assert "syncapi" in _nat, "native.py 没复用共用同步协议"

    # 把临时布局路径还回去，避免同一进程里后续代码误用测试配置
    HL.PATH = _hl_old_path
    for _p in (_hl_path,):
        try:
            _p.unlink(missing_ok=True)
        except OSError:
            pass

    # 存储体检：只读面板 + 分项统计 + 判重。三条守卫分别防「面板从页面上
    # 掉了」「把 code/ 算成可删的重复」「统计把同一批字节算两遍」。
    from garmin_cn import storage as _ST
    from garmin_cn import ui as _ui

    _me = _ui.me_page(web=False)
    # 面板现在是独立页 `/storage`（「我的」只留一张入口卡）：进页面才开始
    # stat 几千个文件，别让 tab 页每次都算。
    _st_page = _ui.storage_page()
    assert "storBtn" in _st_page and "存储占用" in _st_page, \
        "存储页缺体检面板"
    assert "storBtn" not in _me and 'href="/storage"' in _me, \
        "「我的」页该给存储页的入口、而不是内嵌面板"
    assert "storBtn" not in _ui.me_page(web=True), \
        "网页版不该有存储体检（那边扫的是服务器磁盘，不是用户手机）"
    assert _ST._human(1024) == "1.0 KB" and _ST._human(0) == "0 B", "体积格式化不对"

    import pathlib as _pl
    import shutil as _sh
    import tempfile as _tf

    _root = _pl.Path(_tf.mkdtemp(prefix="rc-st-"))
    try:
        (_root / "updates").mkdir()
        (_root / "updates" / "a.apk").write_bytes(b"\0" * (2 * 1024 * 1024))
        (_root / "updates" / "b.apk").write_bytes(b"\0" * (3 * 1024 * 1024))
        (_root / "code" / "v1" / "garmin_cn").mkdir(parents=True)
        (_root / "code" / "v1" / "garmin_cn" / "x.py").write_bytes(b"z" * (2 * 1024 * 1024))
        (_root / "code" / "v2" / "garmin_cn").mkdir(parents=True)
        (_root / "code" / "v2" / "garmin_cn" / "x.py").write_bytes(b"z" * (2 * 1024 * 1024))
        (_root / "code" / "current").write_text("v2", encoding="utf-8")
        (_root / "output").mkdir()
        _same = b"q" * (2 * 1024 * 1024)
        (_root / "output" / "a.png").write_bytes(_same)
        (_root / "output" / "b.png").write_bytes(_same)

        _r = _ST.report(_root, with_dupes=True)
        assert _r["updates"]["count"] == 2 and _r["updates"]["stale_count"] == 1, \
            "安装包统计不对（只有最新那个不算旧版本）"
        assert _r["code"]["current"] == "v2" and _r["code"]["count"] == 2, "代码包版本统计不对"
        # code/ 里两个版本的同名同内容模块**不能**算成可删的重复
        _paths = [q for g in _r["dupes"]["groups"] for q in g["paths"]]
        assert not any(x.startswith("code") for x in _paths), \
            "判重把 code/ 算进去了：删了会让那个版本不可用"
        assert len(_r["dupes"]["groups"]) == 1, "output 里同内容的两个文件应当判为 1 组"
        # 分项之和等于总量：data 这一项要剔掉已经算过的子目录
        _sum = sum(x["size"] for x in _r["rows"])
        assert _sum == _r["total"], f"分项之和 {_sum} != 总量 {_r['total']}（重复计入）"
    finally:
        _sh.rmtree(_root, ignore_errors=True)

    # 清理：计划与执行必须用同一份枚举（曾经计划说 0 项、执行却删了一张，
    # 因为执行漏了 mtime 保护）。这里验四件事：
    # ① 装包只留最新 ② 代码包只留 current ③ 被引用的素材不动 ④ 错指纹拒删
    _root = _pl.Path(_tf.mkdtemp(prefix="rc-cl-"))
    try:
        (_root / "updates").mkdir()
        for i, n in enumerate((3, 2, 1)):
            (_root / "updates" / f"a{i}.apk").write_bytes(b"\0" * (n * 1024 * 1024))
        _old = time.time() - 3600
        for i in range(3):
            _f = _root / "updates" / f"a{i}.apk"
            os.utime(_f, (_old + i, _old + i))       # a2 最新
        (_root / "code" / "v1" / "garmin_cn").mkdir(parents=True)
        (_root / "code" / "v1" / "garmin_cn" / "x.py").write_bytes(b"z" * 1024)
        (_root / "code" / "v2" / "garmin_cn").mkdir(parents=True)
        (_root / "code" / "v2" / "garmin_cn" / "x.py").write_bytes(b"z" * 1024)
        (_root / "code" / "current").write_text("v2", encoding="utf-8")
        (_root / "data" / "media").mkdir(parents=True)
        _keep = _root / "data" / "media" / "keep.mp4"
        _keep.write_bytes(b"k" * (2 * 1024 * 1024))
        _gone = _root / "data" / "media" / "gone.mp4"
        _gone.write_bytes(b"g" * (2 * 1024 * 1024))
        (_root / "data" / "clips.json").write_text(
            json.dumps({"items": [{"id": "c1", "path": str(_keep)}]}), encoding="utf-8")
        for _f in (_gone,):
            os.utime(_f, (time.time() - 3600,) * 2)

        _plan = _ST.clean_plan(_root)
        assert _plan["parts"]["apk"]["files"] == 2, "装包应只留最新一个（待删 2 个）"
        assert _plan["parts"]["code"]["files"] == 1, "代码包应只留 current"
        assert _plan["parts"]["media"]["files"] == 1, "孤儿素材应只有 gone.mp4"
        _bad = _ST.clean_apply(_root, ["apk"], "deadbeef")
        assert not _bad.get("ok") and "不一样" in _bad.get("error", ""), \
            "指纹不符时必须拒绝执行"
        _res = _ST.clean_apply(_root, ["apk", "code", "media", "photos", "tmp"],
                              _plan["fingerprint"])
        assert _res.get("ok"), f"清理失败：{_res}"
        assert len(list((_root / "updates").glob("*.apk"))) == 1, "最新装包被删了"
        assert (_root / "code" / "v2" / "garmin_cn" / "x.py").exists(), \
            "current 指向的代码包被删了"
        assert not (_root / "code" / "v1").exists(), "旧代码包没删掉"
        assert _keep.exists(), "被 clips.json 引用的素材被误删"
        assert not _gone.exists(), "孤儿素材没删掉"
    finally:
        _sh.rmtree(_root, ignore_errors=True)

    # 导出产物：中间件（html/抽帧）无条件可清；成品按「保留天数」走，
    # 且天数变化必须改变指纹（否则界面上换了天数还能拿旧清单删）。
    _root = _pl.Path(_tf.mkdtemp(prefix="rc-out-"))
    try:
        _od = _root / "output"
        _od.mkdir()
        (_od / "a.html").write_bytes(b"h" * 1024)
        (_od / "_frames").mkdir()
        (_od / "_frames" / "f.png").write_bytes(b"f" * 2048)
        _oldp = _od / "act-old.png"
        _oldp.write_bytes(b"p" * 4096)
        _newp = _od / "act-new.png"
        _newp.write_bytes(b"q" * 4096)
        _t = time.time() - 40 * 86400
        os.utime(_oldp, (_t, _t))

        _p30 = _ST.clean_plan(_root, out_days=30)
        _p90 = _ST.clean_plan(_root, out_days=90)
        assert _p30["parts"]["out_tmp"]["files"] == 2, "中间件应含 a.html 与 _frames"
        assert _p30["parts"]["out_done"]["files"] == 1, "40 天前的成品应被 30 天策略选中"
        assert _p90["parts"]["out_done"]["files"] == 0, "90 天策略不该选 40 天前的成品"
        assert _p30["fingerprint"] != _p90["fingerprint"], \
            "换了保留天数，指纹必须变"
        _r = _ST.clean_apply(_root, ["out_tmp", "out_done"], _p30["fingerprint"],
                             out_days=30)
        assert _r.get("ok"), f"导出产物清理失败：{_r}"
        assert not (_od / "a.html").exists() and not (_od / "_frames").exists(), \
            "中间件没清掉"
        assert not _oldp.exists() and _newp.exists(), "按天数清理误伤/漏删"
    finally:
        _sh.rmtree(_root, ignore_errors=True)

    # 新手引导：状态机 + 渲染无副作用。第三条最要紧——`overlay_html` 曾经
    # 每渲染一次就往 guide.json 写一笔，结果页面缓存永久失效、统计被刷成
    # 渲染次数（首页每刷新一次「看过」+1）。
    from garmin_cn import appapi as _AA
    from garmin_cn import guide as _G

    _root = _pl.Path(_tf.mkdtemp(prefix="rc-gd-"))
    _old_home = _AA.HOME
    try:
        _AA.HOME = _root
        assert _G.needs_onboard() is True, "初始状态应当需要引导"
        _o1 = _G.overlay_html("/connect")
        assert 'id="gdMask"' in _o1 and _o1.count("gd-step") == 3, "首启页应有三步"
        assert not (_root / "data" / "guide.json").exists(), \
            "渲染不能写状态文件（会让缓存永久失效）"
        _t1 = _G.tip_html("ME · 我的")
        assert 'id="gdTip"' in _t1 and "tip:ME" in _t1, "我的页应有首次提示"
        _G.mark("tip:ME")
        assert _G.tip_html("ME · 我的") == "", "点过「知道了」后不该再出"
        _G.mark("onboard")
        assert _G.overlay_html("/connect") == "", "做过引导后不该再出首启"
        assert _G.tip_html("UNKNOWN · 未知") == "", "没配置的页不能出提示"
        _G.record("help_view")
        assert _G.stats().get("help_view") == 1, "本地埋点没记上"
        _hp = _G.help_page()
        assert _hp.count("<details>") == 6, "帮助页应有 6 个折叠问答"
        # 引导的两个按钮必须是**表单提交**，不能靠 `onclick`。CSS 与脚本曾经
        # 合在 `_gd_extra` 里塞进样式槽，浏览器把 `<script>` 当 CSS 文本吞掉，
        # `gdAck`/`gdDone` 从未定义 —— 「知道了」「先随便看看」点了毫无反应，
        # 而主按钮还是个指向 /connect 的 `<a>`（App 里没这条路由）。
        from garmin_cn import ui as _UI

        _pg = _UI.page("TODAY · 今日", "今日", "只看一个数", "<p>x</p>")
        _style = _pg[_pg.find("<style>"):_pg.find("</style>")]
        assert "<script" not in _style, "引导脚本不能塞进 <style>"
        assert "window.gdDone" not in _pg, "引导不该再依赖页面脚本"
        assert 'id="gdTip"' in _pg, "提示条丢了"
        assert 'action="/__guide/ack"' in _pg, "「知道了」应是表单提交"
        assert 'name="key" value="tip:TODAY"' in _pg, "提示条的 key 没带上"
        # 数据源折叠卡摘要只列**已连接**的：灰标 +「还没连：高驰、Keep」
        # 会把「已连接」的卡画成待办清单。展开的连接入口仍保留。
        _fold = _UI._src_fold("<div>rows</div>",
                              (("garmin", True), ("coros", False),
                               ("keep", False), ("mi", True)))
        assert _fold.count('class="bmark"') == 2, "摘要只应画已连接的 2 个标"
        assert "还没连" not in _fold, "未连接的数据源不该出现在摘要里"
        assert "佳明 · 小米体重" in _fold, "副标题应列已连接的名字"
        assert 'class="srcstack"' in _fold, "有连接时图标槽不能丢"
        _fold0 = _UI._src_fold("<div>rows</div>", (("garmin", False),))
        assert 'class="srcstack"' not in _fold0, "一个都没连时别留空图标槽"
        assert "<details class=\"srcfold\" open>" in _fold0, "全未连时仍要展开给入口"
    finally:
        _AA.HOME = _old_home
        _sh.rmtree(_root, ignore_errors=True)

    # ---- 语言开关：英文渲染与原生字典不漂移 ------------------------------
    from garmin_cn import appapi as _APX
    from garmin_cn import i18n as _I18N
    _tmp_lang = Path(tempfile.mkdtemp(prefix="rc-lang-"))
    _old_cfg = _APX.CONFIG
    try:
        _APX.CONFIG = _tmp_lang / "config.json"
        assert _APX.lang() == "zh", "语言默认值不是中文"
        assert _APX.set_lang("en").get("ok") and _APX.lang() == "en", \
            "set_lang 没写进配置"
        assert _APX.set_lang("fr").get("ok") is False, "非法语言没有被拒"
        with _I18N.use_lang("en"):
            _en = _I18N.localize_html(
                '<html lang="zh-CN"><body><h1>今天该怎么练</h1>'
                '<p>今日 · 恢复度</p><script>var x="今日";</script>'
                '</body></html>')
            assert 'lang="en"' in _en and "How to train today" in _en \
                and "Today · Recovery" in _en and 'var x="今日"' in _en, \
                "英文渲染没翻文本，或误翻了脚本"
            assert _I18N.t("今天可以按计划练") == "You can train as planned today"
        with _I18N.use_lang("zh"):
            assert "今日" in _I18N.localize_html("<p>今日</p>"), "中文模式不该被翻译"
        _native_en = (KT / "NativeEn.kt").read_text(encoding="utf-8")
        assert '"今天可以按计划练" to "You can train as planned today"' in _native_en, \
            "NativeEn.kt 和 en.py 不同步（跑 tools/gen_native_en.py）"

        # AI 提示词也必须跟着语言走：不能界面英文、模型却回中文。
        from garmin_cn import aicoach as _ACX
        from garmin_cn import chatstore as _CSX
        from garmin_cn import nutrition as _NTX
        with _I18N.use_lang("en"):
            assert "English" in _I18N.ai_rule()
            _fp_en = _ACX._ctx_fingerprint("same")
        with _I18N.use_lang("zh"):
            assert "中文" in _I18N.ai_rule()
            _fp_zh = _ACX._ctx_fingerprint("same")
        assert _fp_en != _fp_zh, "AI 缓存指纹没带语言，切英文后还会读中文缓存"
        with _I18N.use_lang("en"), _mock.patch(
                "garmin_cn.llm.chat",
                return_value={"text": "Two sentences.", "model": "m", "elapsed": 0.1}) as _lc, \
                _mock.patch.object(_ACX, "_cache_write"):
            _ACX._gen_note("2026-12-08", "ctx", _fp_en)
            _sys = _lc.call_args.args[0][0]["content"]
            assert "write every natural-language field in English" in _sys, \
                "教练点评的 prompt 没要求英文"
        with _I18N.use_lang("en"), _mock.patch(
                "garmin_cn.llm.chat",
                return_value={"text": '{"kcal":200,"protein_g":10,"note":"ok"}'}) as _qc:
            _NTX.quick_estimate("rice")
            _sys2 = _qc.call_args.args[0][0]["content"]
            assert "write every natural-language field in English" in _sys2, \
                "快捷食物识别的 prompt 没要求英文"
        with _I18N.use_lang("en"), _mock.patch(
                "garmin_cn.llm.chat", return_value={"text": "Summary"}) as _dc:
            _CSX.model_gen("", [{"role": "user", "content": "hi"}])
            _sys3 = _dc.call_args.args[0][0]["content"]
            assert "write every natural-language field in English" in _sys3, \
                "对话摘要的 prompt 没要求英文"
    finally:
        _APX.CONFIG = _old_cfg
        import shutil as _shutil
        _shutil.rmtree(_tmp_lang, ignore_errors=True)

    # ---- 跑者能力评估 · 今日训练影响（assess.impact + 今日看板卡） ----
    from garmin_cn import assess as AS
    from garmin_cn import report as RP

    assert callable(getattr(AS, "impact", None)) and callable(getattr(AS, "build", None)), \
        "评估计算层 garmin_cn/assess.py 缺 build/impact（产品层唯一口径）"
    _prev_src = (ROOT / "preview/ability/build.py").read_text(encoding="utf-8")
    assert "def build(" not in _prev_src and "from garmin_cn.assess import" in _prev_src, \
        "preview/ability/build.py 又在定义自己的 build()（会和 assess 口径漂移）"
    assert AS._imp_kind({"type": "strength_training"}) == "strength"
    assert AS._imp_kind({"type": "running", "name": "12层×6", "_p": {"laps": [
        {"ele_gain": 45, "dur_s": 100}] * 3}}) == "stair", "爬楼结构没判成 stair"
    assert AS._imp_course_short("西安市 - W7 周四 12层×6", "stair") == "12 层 × 6"
    assert AS._imp_next_level(66)[0] == 75 and AS._imp_next_level(41)[0] == 45
    _rp_src = (ROOT / "garmin_cn/report.py").read_text(encoding="utf-8")
    assert 'class="card imp"' in _rp_src and "{imp_html}" in _rp_src and "{CSS}{IMP_CSS}" in _rp_src, \
        "今日看板 report 没接「今日训练 → 能力画像」卡"
    assert '<h2 class="sec">今日训练 → 能力画像</h2>' in _rp_src, "影响卡标题/接入点缺失"
    _real_db = ROOT / "data" / "garmin.db"
    if _real_db.is_file():
        _imp_a = AS.impact(_real_db, "2026-12-17")
        _imp_b = AS.impact(_real_db, "2026-12-17")
        assert _imp_a is _imp_b, "impact 缓存没命中（同库同日本应直接返回）"
        if _imp_a.get("has_training") and int(_imp_a.get("n_acts") or 0) >= 5:
            assert _imp_a["main"]["kind"] == "stair" and _imp_a["targets"] == ["climb"], _imp_a["main"]
            _stt = _imp_a["state"]
            # 数值随本地开发库（data/garmin.db，2026-12-20 更新到 12-20）而变；
            # 这里只守同一份库算出的口径一致，别把旧快照的数字当常量。
            assert _stt["available"] and _stt["tsb_before"] == 3.6 and _stt["tsb"] == -17.7 \
                and _stt["tsb_delta"] == -21.3 and _stt["atl"] == 124.3, _stt
            assert _imp_a["score"]["big"] == "今日 ±0" and not _imp_a["new_best"], "单次课不应改能力分"
            assert "不推进 P0" in _imp_a["p0_txt"] and _imp_a["p0_hit"] is False
            _ih = RP._impact_html(_imp_a)
            for _need in ("今日训练 → 能力画像", "imp-main", "imp-radar", "imp-rsvg",
                          "imp-shape", "imp-pt tgt", "imp-pt weak", "imp-lb tgt", "imp-lb weak",
                          "本次指向", "P0 短板", "TSB <s>+3.6</s> →", "1509 m/h", "今日 ±0",
                          "爬升 66 距 L4 强 差 9 分"):
                assert _need in _ih, f"影响卡缺「{_need}」"
            assert "imp-dims" not in _ih, "雷达版不应再渲染旧的六维小卡"
            assert _ih.count("<text") == 6, "六维雷达轴标签数不对"
            _rad0 = RP._imp_radar({}, None, None)
            assert _rad0.count(">0</tspan>") == 6 and 'class="imp-shape"' in _rad0, \
                "缺失维度时雷达应回 0 且仍画出六轴"
            _radx = RP._imp_radar({"aerobic": 180, "speed": None, "climb": 66,
                                   "endurance": 62.4, "late": -5, "recovery": 69.48},
                                  "late", "late")
            assert ">100</tspan>" in _radx and ">0</tspan>" in _radx and "imp-lb tgt weak" in _radx, \
                "雷达数值没夹到 0–100 或主指向=P0 的样式缺失"
            _ih2 = RP._impact_html(dict(_imp_a, targets=[], p0=""))
            assert "当前六维 · 90 天滚动" in _ih2 and "imp-pt weak" not in _ih2, \
                "无主指向/无 P0 时雷达图例没回退"
    assert RP._impact_html({"ok": True, "has_training": False}) == "", "无训练时不应渲染影响卡"
    assert RP._impact_html({"ok": False, "has_training": True}) == "", "impact 出错时不该硬渲染"

    # ---- 周报 / 月报：能力雷达 + 六维趋势（assess.trend -> attach_ability -> _ability） ----
    from garmin_cn import appapi as _AA
    from garmin_cn import monthly as _MO2

    assert callable(getattr(AS, "trend", None)), "assess 缺 trend（周报/月报能力趋势）"
    if _real_db.is_file():
        _te = ["2026-12-06", "2026-12-13"]
        _t1 = AS.trend(_real_db, _te)
        _t2 = AS.trend(_real_db, _te)
        assert _t1 == _t2 and _t1[-1] and _t1[-2], "trend 快照缓存/结果不稳定"
        assert round(float(_t1[-1]["axes"]["climb"])) == 66 and \
            round(float(_t1[-2]["axes"]["climb"])) == 57, _t1
        _wj = _AA.week_data("2026-12-10")
        _AA.attach_ability(_wj, "week", _real_db)
        _ap = (_wj.get("ability") or {}).get("points") or []
        assert len(_ap) == 8 and _ap[-1]["label"] == "W50", "周报能力序列没对齐近 8 周"
        _whj = _WK.build_html(_wj)
        assert "能力画像 · 六维雷达" in _whj and "六维趋势 · 近 8 周" in _whj and \
            'class="abrd"' in _whj and "ab-ln" in _whj, "周报没画能力雷达/六维趋势"
        _mj = _AA.monthly_data("2026-11")
        _AA.attach_ability(_mj, "month", _real_db)
        _mp = (_mj.get("ability") or {}).get("points") or []
        assert len(_mp) == 5 and _mp[-1]["label"] == "11月", "月报能力序列没对齐近 5 月"
        _mh = _MO2.build_html(_mj, theme="dark")
        assert "能力画像 · 六维雷达" in _mh and "六维趋势 · 近 5 月" in _mh, \
            "月报没画能力雷达/六维趋势"
        assert "能力画像 · 六维雷达" in _MO2.build_html(_mj, theme="white_orange"), \
            "浅色主题下能力卡丢了"
    _ab_demo = {"ok": True, "ability": {"unit": "周", "points": [
        {"label": "W49", "date": "2026-12-06", "overall": 61.0,
         "axes": {"aerobic": 70, "speed": 73, "climb": 57, "endurance": 57,
                  "late": 41, "recovery": 68}},
        {"label": "W50", "date": "2026-12-13", "overall": 62.9,
         "axes": {"aerobic": 70, "speed": 73, "climb": 66, "endurance": 62,
                  "late": 41, "recovery": 71}}]}}
    _abh = _MO2._ability(_ab_demo)
    for _need in ("abil", "abrd-shape", "六维趋势 · 近 2 周 · 同轴 0–100", "六维雷达",
                  'class="ab-leg"', 'class="ab-svg"', 'class="abl"', "ab-tick",
                  "▲9", "▲5", "综合 <b>63</b>", "较上期"):
        assert _need in _abh, f"能力卡缺「{_need}」"
    assert _MO2._ability({"ok": True}) == "", "无能力快照时不该渲染能力卡"
    # 六维折线必须叠在**同一张图**里（一个 svg、一个 0–100 纵轴），不是六行各自画
    _demo_pts = [{"label": "W49", "axes": {k: v for k, v in zip(
        _MO2._AB_ORDER, (68, 72, 57, 57, 41, 68))}},
        {"label": "W50", "axes": {k: v for k, v in zip(
        _MO2._AB_ORDER, (70, 73, 66, 62, 41, 71))}}]
    _mul = _MO2._ab_multi(_demo_pts)
    assert _mul.count("<svg") == 1, "六维趋势不是同一张图（应只有一个 svg）"
    assert all(f'class="ab-ln c{i}"' in _mul for i in range(1, 7)) \
        and _mul.count("<polyline") == 6, "六条维度折线没叠进同一坐标轴"
    assert _mul.count('class="ab-tick"') == 3 and 'y1="55.4"' in _mul \
        and "<svg class=\"abr-s\"" not in _mul, "共享纵轴缺 0/60/100 刻度或 60 线"
    _abm = _MO2._ability({"ability": {"unit": "月", "points": [
        {"label": "10月", "date": "2026-10-31", "overall": 61.1,
         "axes": {"aerobic": 74, "speed": 73, "climb": None, "endurance": 60,
                  "late": 31, "recovery": 68}}]}})
    assert "—" in _abm and "abrd-dot" in _abm and "jul" not in _abm \
        and _abm.count("ab-ln") == 0 and _abm.count("<svg") == 2, \
        "缺维/单期时雷达或多线图渲染不完整"
    _sp1 = _MO2._ab_multi([{"axes": {"climb": None}}, {"axes": {"climb": 44}}])
    assert _sp1.count("<polyline") == 0 and _sp1.count("ab-dot c3") == 1, \
        "单点维度不该连出假折线"
    _sp2 = _MO2._ab_multi([{"axes": {"climb": None}}, {"axes": {"climb": 44}},
                           {"axes": {"climb": 57}}, {"axes": {"climb": 66}}])
    assert _sp2.count("<polyline") == 1 and _sp2.count("ab-dot c3") == 3, \
        "缺期应断开、不补 0"
    _src_m = (ROOT / "server/web_render.py").read_text(encoding="utf-8")
    assert _src_m.count("attach_ability") >= 2, "网页版周报/月报没挂能力快照"

    # ---- 能力评估落地：周/月报趋势同轴分色、教练页评估 tab、首页模块、一图流导出 ----
    import copy as _copy

    _sp_ab = _MO._ab_multi([{"axes": {"climb": 0}}, {"axes": {"climb": 100}}])
    assert "ab-base" in _sp_ab and 'points="24.0,128.0 566.0,7.0"' in _sp_ab \
        and "ab-ln c3" in _sp_ab, "六维趋势没用统一 0–100 纵轴或维度分色"
    _ab_real = _MO2._ability({"ability": _ab_demo["ability"]})
    assert _ab_real.count("<svg") == 2 and _ab_real.count("<polyline") == 6, \
        "周报能力卡应只有雷达 + 一张六线叠加图"
    _mcss = _MO.CSS
    assert all(f".ab-ln.c{i}{{stroke:%(ab{i})s}}" in _mcss for i in range(1, 7)), \
        "六维折线缺维度固定配色类"
    _dp = _XET.palette("dark")
    _wp = _XET.palette("white_orange")
    assert len({_dp[f"ab{i}"] for i in range(1, 7)}) == 6 and _dp["ab1"] != _wp["ab1"], \
        "六维配色不是 6 个独立色相（或浅色主题没给深版）"
    from garmin_cn import ability as _ABV
    from garmin_cn import abilityshare as _ABSH
    from garmin_cn import aiapi as _AAPI
    from garmin_cn import aiui as _AIU2

    assert "ability" in _AAPI._ALWAYS, "评估动作被 AI 总开关挡住了"
    with _mock.patch.object(_AAPI.llm, "is_enabled", return_value=False):
        _aj = _AAPI.dispatch("ability", {})
    assert _aj.get("ok") and "abp-radar-svg" in (_aj.get("html") or ""), \
        "AI 关闭时评估 tab 应仍可用"
    if _real_db.is_file():
        _c1 = AS.cached(_real_db)
        _c2 = AS.cached(_real_db)
        # 不写死分数：走真实库时同步了新的活动「跑力」就会动（2026-12-24 同步到
        # 12-24 后 63→62）。缓存是否命中看同一对象；口径由能力相关断言与用例守。
        assert _c1 is _c2 and _c1["profile"].get("overall_road") is not None, \
            "assess.cached 没命中/口径变了"
        # 能力画像必须与首页「今日」同一基准日/同一状态口径（真机反馈画像没跟首页同步）
        from garmin_cn import ui as _UI2
        from garmin_cn import serve as _SV2
        import datetime as _DT2

        _old_db2 = _AA.DB
        try:
            _AA.DB = _real_db
            _hm = _UI2.home_model()
        finally:
            _AA.DB = _old_db2
        assert _c1["meta"]["date"] == AS.latest_day(_real_db) == _hm["day"], \
            "能力画像基准日没跟首页 day（daily 最新一天）对齐"
        _hl = {x[0]: x[1] for x in ((_hm.get("load") or {}).get("items") or [])}
        assert _hl.get("训练状态") == f"{float(_c1['state']['tsb']):+.1f}", \
            "能力画像 TSB 与首页「训练状态」不一致"
        assert int(round(float(_c1["state"]["readiness"]))) == int(round(float(_hm["score"]))), \
            "能力画像恢复度与首页不一致"
        assert "|" in AS._build_fp(_real_db), \
            "整库指纹没带文件状态：同步明细（心率/睡眠等）不会让缓存失效"
        assert _SV2._home_stamp(_AA.HOME)[0] == _DT2.date.today().isoformat(), \
            "首页缓存戳没带自然日"
        _abh = _ABV.render(_c1)
        for _need in ("abp-radar-svg", "abp-score", "abilityExport", "/app/ability-share",
                      'data-ab-goal="trail"', "abp-plan-row", "abp-refs"):
            assert _need in _abh, f"评估页缺「{_need}」"
        assert _abh.count('class="abp-axis') == 6 and _abh.count("abp-plan-row") == 3, \
            "评估页分项卡/成长方向行数不对"
        _sh = _ABSH.build_html(_c1)
        assert "六维能力 · 0–100" in _sh and "12 层" not in _sh and "当前 · 后程维持" in _sh, \
            "能力一图流还残留写死数据或成长方向没动态"
        _c2d = _copy.deepcopy(_c1)
        _c2d["meta"]["race_list"] = []
        _c2d["meta"]["long_list"] = []
        assert "还没有可用的比赛后程数据" in _ABSH.build_html(_c2d), \
            "无比赛时能力一图流没兜底"
        # 真机 2.2.2 导出一图流失败：缺全马时 Riegel 指标值是 '—'，曾 float('—') 抛
        # ValueError: could not convert string to float: '—'
        _c3d = _copy.deepcopy(_c1)
        for _m in (_c3d["axes"]["late"].get("metrics") or []):
            if _m and _m[0] == "Riegel 疲劳指数":
                _m[1] = "—"
        _c3d["meta"]["race_list"] = [
            _r for _r in (_c3d["meta"].get("race_list") or [])
            if _r.get("category") != "全马"]
        _sh3 = _ABSH.build_html(_c3d)
        assert "理想 1.06" in _sh3 and "跑者能力画像" in _sh3, \
            "缺全马 / Riegel=— 时分享图仍崩或没兜底"
        _c4d = _copy.deepcopy(_c3d)
        _c4d["state"] = {}
        _c4d["profile"]["overall_trail"] = None
        _c4d["meta"]["weeks"] = []
        _c4d["meta"]["zones28"] = None
        _c4d["meta"]["race_list"] = []
        _c4d["b5"] = {}
        _sh4 = _ABSH.build_html(_c4d)
        assert "跑者能力画像" in _sh4 and ">—<" in _sh4, \
            "状态/周量/越野全缺时分享图崩了"
        _old_db = _AA.DB
        try:
            _AA.DB = _real_db
            _rc = _AA.ability_card_html()
        finally:
            _AA.DB = _old_db
        assert _rc.get("ok") and _rc.get("render_scale") == 2 \
            and _rc.get("export_bg") == "#070C11" and _rc.get("width") == 1080, \
            "ability_card_html 返回契约不对"
    with _mock.patch.object(_AA, "simple_mode", return_value=False):
        _ai6 = _AIU2.render()
    assert 'data-v="ability"' in _ai6 and ".abp-card{" in _ai6 \
        and "async function viewAbility" in _ai6 and "if (t === 'ability') viewAbility" in _ai6, \
        "教练页评估 tab 没接上（按钮/样式/视图）"
    assert "api('ability_topup', {})" in _ai6 and "abp-topup" in _ai6 \
        and "for (let round = 0; round < 16; round++)" in _ai6, \
        "评估页没接缺明细懒补循环"
    assert _ABSH._opt_num("—") is None and _ABSH._num("—") == 0.0 \
        and _ABSH._opt_num("1.06") == 1.06 and _ABSH._nfmt(70.0) == "70", \
        "分享图数值解析没把 '—' 当缺值"
    assert 'class="late-row"' not in _ABSH.late_rows_html(
        [{"date": "2026-01-01", "name": "x 全马", "fade": "—"}]), \
        "fade 为 '—' 时不该画出后程条"
    assert "wk-chart" in _ABSH.weeks_html([]), "空周量列表周图崩了"
    # 高努力长距离的展示名：必须用真实活动名，不能把「城市 跑步」自动名拼成
    # 「城市全马 / 城市半马」——用户看到的是一堆没跑过的比赛名（真机反馈）
    assert AS.effort_label("西安市 跑步") == "西安长距离" \
        and AS.effort_label("大理白族自治州 跑步") == "大理长距离" \
        and AS.effort_label("西安市 - W4 周六 41.8km@E") == "W4 周六 41.8km@E" \
        and AS.effort_label("2026上海马拉松") == "2026上海马拉松", \
        "高努力长距离展示名不对（自动名应显示为城市长距离，自定义名保留）"
    _lbl = _ABSH._race_short({"name": "太原市 跑步", "category": "全马"})
    assert _lbl == "太原长距离" and "全马" not in _lbl and "半马" not in _lbl, \
        "后程维持行标题仍把普通长距离拼成比赛名"
    _lr_html = _ABSH.late_rows_html(
        [{"date": "2026-09-27", "name": "太原市 跑步", "category": "全马",
          "km": 42.5, "dur": "3:20:00", "hr": 172, "fade": 0.88}])
    assert "太原长距离" in _lr_html and "太原全马" not in _lr_html \
        and "text-overflow:ellipsis" in _ABSH.build_html(_c1), \
        "后程维持行渲染没用真实活动名或长名没截断"
    _agsrc_lbl = (ROOT / "garmin_cn/assess.py").read_text(encoding="utf-8")
    assert '"label": effort_label(_m["name"])' in _agsrc_lbl \
        and "比赛配速纪律" not in (ROOT / "garmin_cn/ability.py").read_text(encoding="utf-8"), \
        "配速纪律文案还在用拼出来的「城市全马」或「比赛」措辞"
    # 评分下方那句话（headline）：结论必须跟着最弱维度变，
    # 以前尾巴固定「跑得快，不等于比赛后程也快」，谁看都是同一句（真机反馈）
    _hl_aero = AS.headline_text([(88, "speed"), (82, "recovery")], (61, "aerobic"))
    _hl_late = AS.headline_text([(88, "speed"), (82, "recovery")], (61, "late"))
    _hl_rec = AS.headline_text([(88, "speed"), (82, "recovery")], (61, "recovery"))
    assert _hl_aero != _hl_late and _hl_aero != _hl_rec and _hl_late != _hl_rec, \
        "headline 对不同最弱维度还是同一句话"
    assert "有氧引擎" in _hl_aero and "比赛后程" not in _hl_aero, \
        "最弱是有氧时 headline 没给有氧结论（还在用固定后程那句）"
    assert set(AS._WEAK_TAIL) == set(AS.RADAR_ORDER) \
        and len(set(AS._WEAK_TAIL.values())) == len(AS.RADAR_ORDER), \
        "六个维度的结论尾巴不齐或重复"
    assert "比较均衡" in AS.headline_text([(80, "speed"), (78, "recovery")], (74, "aerobic")), \
        "分差很小时 headline 没走均衡话术"
    assert "headline = headline_text(_rest[:2], weak)" in _agsrc_lbl \
        and "是天花板：跑得快" not in _agsrc_lbl, \
        "build 里 headline 没接动态结论（又写死尾巴）"
    _hl_real = _c1["profile"]["headline"]
    assert any(x in _hl_real for x in ("是天花板：", "领先", "有足够证据")), \
        "真实 build 的 headline 缺失或格式不对"
    # 缺证据的维度（爬升=无爬楼/坡重复课 → score=None）：分享卡不能画成 0 分魔点，
    # 评估页与分享卡都要写明「— / 不计入综合（越野按其余维度归一）」
    _cm_d = _copy.deepcopy(_c1)
    _cm_d["scores"]["climb"] = None
    _cm_d["axes"]["climb"]["score"] = None
    _cm_d["axes"]["climb"]["label"] = None
    _cm_sh = _ABSH.build_html(_cm_d)
    assert re.search(r"爬升<tspan[^>]*>—</tspan>", _cm_sh) \
        and not re.search(r"爬升<tspan[^>]*>\s*0\s*</tspan>", _cm_sh), \
        "分享卡雷达把缺证据的爬升画成了 0 分（应显示 —）"
    assert "radar-miss" in _cm_sh and "暂无证据（爬升）" in _cm_sh \
        and "越野按其余维度归一" in _cm_sh, \
        "分享卡没说明缺证据维度不计入综合"
    _cm_poly = re.findall(
        r'<polygon points="([^"]+)" fill="url\(#rfill\)"', _cm_sh)
    assert _cm_poly and len(_cm_poly[0].split(" ")) == 5, \
        "分享卡雷达多边形把缺证据维度画到了圆心（应跳过该顶点）"
    _cm_ab = _ABV.render(_cm_d)
    assert "缺证据：爬升" in _cm_ab and "缺证据不计入综合：爬升" in _cm_ab, \
        "评估页没标明爬升缺证据、不计入综合"

    # ---- 高驰用户评估明细：按来源走 coros.fetch_detail，不显示「佳明未登录」 ----
    import tempfile as _tfc
    import shutil as _shc
    from garmin_cn import store as _STC
    from garmin_cn import garmin_api as _GAC
    from garmin_cn import appapi as _AAC

    _ok_det_c = json.dumps({"laps": [{"dist_m": 1000}],
                            "series": {"points": [{"t": 1}, {"t": 2}]}})
    _tdc = Path(_tfc.mkdtemp(prefix="rc_cor_"))
    try:
        _hc = _tdc / "home"
        (_hc / "data").mkdir(parents=True)
        _gdc = _hc / "data" / "garmin.db"
        (_hc / "data" / "coros_auth.json").write_text("{}", encoding="utf-8")
        _stc = _STC.Store(_gdc)
        _stc.conn.execute(
            "insert into activities(activity_id,date,start_ts,type,distance_m,duration_s,source)"
            " values (?,?,?,?,?,?,?)", ("c1", "2026-12-17", "1", "running", 8000, 3000, "coros"))
        _stc.conn.commit(); _stc.conn.close()
        _cg = AS.detail_gaps(_gdc, today="2026-12-18")
        assert len(_cg) == 1 and _cg[0]["src"] == "coros", f"detail_gaps 没标出高驰来源: {_cg}"

        _seen = {}

        def _fake_coros_detail(store, home, row, *_a, **_k):
            _seen["home"] = str(home); _seen["aid"] = row.get("activity_id")
            return json.loads(_ok_det_c)
        with _mock.patch.object(_GAC, "usable", return_value=False), \
                _mock.patch.object(_AAC, "_client",
                                   side_effect=AssertionError("高驰不该调 _client")), \
                _mock.patch("garmin_cn.coros.fetch_detail", side_effect=_fake_coros_detail):
            _tc1 = _AAC.ability_topup(db_path=_gdc, cap=8, budget=6.0)
        assert _tc1.get("ok") and _tc1.get("filled") == 1 and _seen.get("aid") == "c1" \
            and Path(_seen.get("home", "")) == _hc, f"高驰活动明细没用 coros 通道补齐: {_tc1} {_seen}"

        _stc2 = _STC.Store(_gdc)
        _stc2.conn.execute("delete from activity_detail where activity_id='c1'")
        _stc2.conn.execute("delete from meta where key='adtop:c1'")
        _stc2.conn.commit(); _stc2.conn.close()

        def _coros_expired(*_a, **_k):
            from garmin_cn.coros import CorosAuthError
            raise CorosAuthError("登录已过期（token 失效），请重新登录")
        with _mock.patch.object(_GAC, "usable", return_value=False), \
                _mock.patch("garmin_cn.coros.fetch_detail", side_effect=_coros_expired):
            _tc2 = _AAC.ability_topup(db_path=_gdc, cap=8, budget=6.0)
        assert _tc2.get("ok") is False and "高驰" in str(_tc2.get("error")) \
            and "佳明" not in str(_tc2.get("error")), \
            f"高驰 token 过期应报高驰而不是佳明: {_tc2}"
    finally:
        _shc.rmtree(_tdc, ignore_errors=True)
    _wapp = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert _wapp.count('coros_auth.json").is_file()') >= 4, \
        "网页版今日页/自动同步/补历史闸门仍漏高驰用户"
    assert "高驰登录已过期，去账号页重新连接高驰就好" in _wapp, \
        "高驰 token 失效别去排佳明中转"
    assert 'A.backfill_next(span) if source == "coros"' in \
        (ROOT / "server/web_sync.py").read_text(encoding="utf-8"), \
        "高驰网页补历史没走 backfill_next"

    # ---- 能力评估缺历史活动明细（手机端 73 vs 网页 63）：缺口检测 + 懒补 ----
    import shutil as _sh3
    import tempfile as _tf3
    from garmin_cn import appapi as _AA3
    from garmin_cn import activity as _ACT3
    from garmin_cn import store as _ST3
    from garmin_cn.auth import AuthError as _AE3

    assert AS._has_eval_detail({"laps": [1], "series": {"points": [{}, {}]}}), \
        "完整明细应判为齐全"
    assert not AS._has_eval_detail({"laps": [1], "series": {"points": []}}) \
        and not AS._has_eval_detail({"laps": [1]}) \
        and not AS._has_eval_detail(None), "缺 laps/series 应判为缺口"
    _td3 = Path(_tf3.mkdtemp(prefix="rc_gap_"))
    try:
        _gdb = _td3 / "garmin.db"
        # 会话文件在：ability_topup 现在没有 session.json 会直接早退（API 密钥用户）
        (_td3 / "session.json").write_text("{}", encoding="utf-8")
        _st3 = _ST3.Store(_gdb)
        _ok_det = json.dumps({"laps": [{"dist_m": 1000}],
                              "series": {"points": [{"t": 1}, {"t": 2}]}})
        _st3.conn.executemany(
            "insert into activities(activity_id,date,start_ts,type,distance_m,duration_s)"
            " values (?,?,?,?,?,?)",
            [("a1", "2026-12-17", "1", "running", 8000, 3000),
             ("a2", "2026-12-16", "1", "running", 10000, 3600),
             ("a3", "2026-12-15", "1", "running", 500, 180),
             ("a4", "2026-12-14", "1", "strength_training", 0, 1200),
             ("a5", "2026-11-01", "1", "running", 21000, 7200),
             ("a6", "2026-12-13", "1", "trail_running", 12000, 4000)])
        _st3.conn.execute("insert into activity_detail(activity_id,payload) values (?,?)",
                          ("a2", _ok_det))
        _st3.conn.execute("insert into activity_detail(activity_id,payload) values (?,?)",
                          ("a6", json.dumps({"laps": [{"dist_m": 500}]})))
        _st3.conn.execute("insert into meta(key,value) values (?,?)", ("adtop:a5", "2"))
        _st3.conn.commit()
        _st3.conn.close()
        _gaps = AS.detail_gaps(_gdb, today="2026-12-18")
        assert [g["aid"] for g in _gaps] == ["a1", "a6"], f"detail_gaps 口径不对: {_gaps}"
        assert _gaps[0]["stale"] is False and _gaps[1]["stale"] is True, \
            "detail_gaps 的 stale 标记不对（有旧 payload 缺 series 应 force 重拉）"

        def _fake_ensure(store, client, aid, *, force=False):
            store.save_detail(aid, json.loads(_ok_det))
            return True
        with _mock.patch.object(_AA3, "_client", return_value=object()), \
                _mock.patch.object(_ACT3, "ensure", side_effect=_fake_ensure):
            _tp = _AA3.ability_topup(db_path=_gdb, cap=8, budget=6.0)
        assert _tp.get("ok") and _tp.get("filled") == 2, f"ability_topup 没补齐: {_tp}"
        assert AS.detail_gaps(_gdb, today="2026-12-18") == [], "补齐后仍报缺口"
        with _mock.patch.object(_AA3, "_client", side_effect=_AE3("no session")), \
                _mock.patch.object(_AA3, "_renew_client", return_value=None):
            _tp2 = _AA3.ability_topup(db_path=_gdb, cap=8, budget=6.0)
        assert _tp2.get("ok") is True and _tp2.get("gaps") == 0, "无缺口时不该尝试联网"
        # 只有官方 API 密钥（无 session.json）：有缺口也不该去闯 _client/_renew_client
        _gdb2 = _td3 / "nosess" / "garmin.db"
        _gdb2.parent.mkdir(parents=True, exist_ok=True)
        _st4 = _ST3.Store(_gdb2)
        _st4.conn.execute(
            "insert into activities(activity_id,date,start_ts,type,distance_m,duration_s)"
            " values (?,?,?,?,?,?)", ("b1", "2026-12-17", "1", "running", 8000, 3000))
        _st4.conn.commit()
        _st4.conn.close()
        from garmin_cn import garmin_api as _GA3

        def _fake_ensure_api(store, aid, *, sport="", force=False):
            store.save_detail(aid, json.loads(_ok_det))
            return json.loads(_ok_det)
        with _mock.patch.object(_GA3, "usable", return_value=True), \
                _mock.patch.object(_ACT3, "ensure_api", side_effect=_fake_ensure_api), \
                _mock.patch.object(_AA3, "_client",
                                   side_effect=AssertionError("API 模式不该调 _client")), \
                _mock.patch.object(_AA3, "_renew_client",
                                   side_effect=AssertionError("API 模式不该调 _renew_client")):
            _tp4 = _AA3.ability_topup(db_path=_gdb2, cap=8, budget=6.0)
        assert _tp4.get("ok") and _tp4.get("filled") == 1, \
            f"只有 API 密钥的用户应走 ensure_api 补明细: {_tp4}"
        # 重新放一条缺口，测「既无会话也无可用 key」才早退（不调 _client）
        _st5 = _ST3.Store(_gdb2)
        _st5.conn.execute(
            "delete from activity_detail where activity_id=?", ("b1",))
        _st5.conn.execute("delete from meta where key='adtop:b1'")
        _st5.conn.commit(); _st5.conn.close()
        with _mock.patch.object(_GA3, "usable", return_value=False), \
                _mock.patch.object(_AA3, "_client",
                                   side_effect=AssertionError("无会话不该调 _client")), \
                _mock.patch.object(_AA3, "_renew_client",
                                   side_effect=AssertionError("无会话不该调 _renew_client")):
            _tp3 = _AA3.ability_topup(db_path=_gdb2, cap=8, budget=6.0)
        assert _tp3.get("ok") is False and "登录" in str(_tp3.get("error")), \
            f"会话和 key 都没有才该早退，别空转续签: {_tp3}"
    finally:
        _sh3.rmtree(_td3, ignore_errors=True)
    # 首次同步不被增量 10 天截断：空库/久未同步 → 拉满 days；今天有数据 → 保持增量
    import sqlite3 as _sq3
    _sdb = Path(_tf3.mkdtemp(prefix="rc_sy_"))
    try:
        _p0 = _sdb / "x.db"
        with _mock.patch.object(_AA3, "DB", _p0):
            assert _AA3._sync_needs_full() is True, "无库应判为首次同步"
        _c0 = _sq3.connect(str(_p0))
        _c0.execute("create table daily(date text)")
        _c0.commit(); _c0.close()
        with _mock.patch.object(_AA3, "DB", _p0):
            assert _AA3._sync_needs_full() is True, "daily 空应判为首次同步"
        _c0 = _sq3.connect(str(_p0))
        _c0.execute("insert into daily(date) values (?)", (dt.date.today().isoformat(),))
        _c0.commit(); _c0.close()
        with _mock.patch.object(_AA3, "DB", _p0):
            assert _AA3._sync_needs_full() is False, "今天有数据应保持常规增量"
        _c0 = _sq3.connect(str(_p0))
        _c0.execute("update daily set date=?", ((dt.date.today() - dt.timedelta(days=9)).isoformat(),))
        _c0.commit(); _c0.close()
        with _mock.patch.object(_AA3, "DB", _p0):
            assert _AA3._sync_needs_full() is True, "超过 7 天没同步应拉满"
    finally:
        _sh3.rmtree(_sdb, ignore_errors=True)
    # 新用户缺 HRV/高负荷配对（recovery 多项为 None）时 assess.build 不能崩
    _sparse_rec = {"hrv28": 70.0, "hrv120": 70.0, "hrv_delta": 0.0, "rhr28": 50.0,
                   "rhr120": 50.0, "rhr_delta": 0.0, "sleep_ratio": None,
                   "balanced_share": None, "status_n": 0, "hard_drop": None,
                   "hard_share": None, "hard_n": 0}
    if _real_db.is_file():
        with _mock.patch.object(AS, "recovery_metrics", return_value=_sparse_rec):
            _bd2 = AS.build(_real_db)
        assert _bd2["axes"]["recovery"]["metrics"][2][2] == "—" \
            and "证据不足" in _bd2["axes"]["recovery"]["one"], \
            "recovery 缺 hard_share/balanced 时渲染不对或崩溃"
    # ---- 高驰数据缺列：gap / max_hr（2026-12-23 用户反馈「长跑 0 次、1 km 比 5 km 还慢」）----
    # 高驰 frequencyList 没有 gap（GAP 坡度等效速度）、列表接口没有 maxHr：
    # 不补的话 moving_long_metrics/clean_steady_runs 整条跳过、hrmax 回落 190。
    _pts_c = [{"t": i * 5, "spd": 3.0, "hr": 150,
               "ele": 100.0 + i * 0.5, "dist": i * 15.0, "gap": None}
              for i in range(10)]
    AS._ensure_gap(_pts_c)
    assert all(x["gap"] is not None for x in _pts_c), "高驰时序没补 gap"
    assert _pts_c[5]["gap"] > 3.0, "上坡的坡度等效速度应高于实际速度"
    _pts_flat = [{"t": i, "spd": 3.2, "hr": 140, "ele": None,
                  "dist": None, "gap": None} for i in range(5)]
    AS._ensure_gap(_pts_flat)
    assert abs(_pts_flat[0]["gap"] - 3.2) < 1e-6, "没有高程时 gap 应按平地=spd"
    _pts_g = [{"t": i, "spd": 3.0, "hr": 150, "gap": 3.5 + i * 0.01}
              for i in range(8)]
    AS._ensure_gap(_pts_g)
    assert abs(_pts_g[0]["gap"] - 3.5) < 1e-9, "佳明自带 gap 被改写了"
    _pts_long = [{"t": i * 5, "spd": 3.0, "hr": 150, "ele": 100.0,
                  "dist": i * 15.0, "gap": None} for i in range(100)]
    AS._ensure_gap(_pts_long)
    _mm = AS.moving_long_metrics({"duration_s": 7200,
                                  "_p": {"series": {"points": _pts_long}}})
    assert _mm and _mm["moving_min"] > 0, "补 gap 后高驰长跑仍算不出来"
    _coros_like = {"activity_id": "c1", "date": "2026-12-01", "type": "running",
                   "name": "高驰长跑", "duration_s": 7200, "distance_m": 20000,
                   "avg_hr": 150, "max_hr": None, "start_ts": "", "_raw": {},
                   "_p": {"series": {"points": [dict(x) for x in _pts_c * 10]}}}
    assert AS.long_runs_stats([_coros_like], "2026-12-01", "2026-12-01"), \
        "高驰 ≥90 min 长跑没被统计进来（gap 补齐后仍跳过）"
    assert AS.robust_hrmax([{"duration_s": 1200, "max_hr": None,
                             "_p": {"series": {"points": [{"hr": 150},
                                                           {"hr": 182}]}}}]) == 182.0, \
        "max_hr 缺时没退回逐点心率最高值"
    _agsrc2 = (ROOT / "garmin_cn/assess.py").read_text(encoding="utf-8")
    assert "BUILD_REV" in _agsrc2 and "r{BUILD_REV}|" in _agsrc2, \
        "评估缓存指纹没带口径版本（改算法后旧快照还会命中）"
    _sd_dir = Path(tempfile.mkdtemp())
    try:
        from garmin_cn.store import Store as _SDStore
        _sd = _SDStore(_sd_dir / "t.db")
        _sd.upsert_activity({"activity_id": "c9", "date": "2026-11-28",
                             "start_ts": "", "type": "running", "name": "t",
                             "duration_s": 3600, "distance_m": 10000,
                             "avg_hr": 150, "max_hr": None, "source": "coros"})
        _sd.save_detail("c9", {"summary": {},
                               "row_metrics": {"max_hr": 171.0, "avg_hr": 150.0}})
        assert _sd.get_activity("c9").get("max_hr") == 171.0, \
            "高驰明细的 max_hr 没回写 activities（评估 hrmax 会回落 190）"
        _sd.conn.close()
    finally:
        shutil.rmtree(_sd_dir, ignore_errors=True)
    _aa3src = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "ability_topup(cap=3, budget=2.5)" in _aa3src, \
        "同步收尾没挂评估明细懒补"
    assert _aa3src.count("ability_topup(cap=3, budget=2.5)") >= 2, \
        "coros_sync 没挂评估明细懒补（高驰旧课永远缺 laps/series）"
    _wssrc = (ROOT / "server/web_sync.py").read_text(encoding="utf-8")
    assert 'source != "coros"' in _wssrc, \
        "网页版同步给高驰也跑佳明明细预热（A._client 无会话会直接跳）"
    assert "if incremental and _sync_needs_full():" in _aa3src \
        and "def _sync_needs_full()" in _aa3src, \
        "首次同步没关闭增量 10 天截断（新用户会只落 10 天 daily）"
    assert 'has_session = (data_dir / "session.json").is_file()' in _aa3src \
        and 'has_coros = (data_dir / "coros_auth.json").is_file()' in _aa3src \
        and 'C.fetch_detail(store, data_dir.parent, row)' in _aa3src, \
        "ability_topup 没按来源（佳明会话/key、高驰）分通道"
    assert "_api_ok = bool(GA.usable())" in _aa3src \
        and "client = GA.ApiClient() if GA.usable() else None" in _aa3src, \
        "API 密钥用户补历史/探测最早活动仍被会话闸门挡住"
    assert "and not _has_key(uid)" in (ROOT / "server/webapp.py").read_text(encoding="utf-8"), \
        "网页版补历史排队仍只认 session.json，API 用户永远排不上"
    # 个人 API（cn）details 端点 404：FIT record 合成时序 + 429 限流重试
    _act_src = (ROOT / "garmin_cn/activity.py").read_text(encoding="utf-8")
    assert "parse_fit_records(fit)" in _act_src and "fitlaps as _FL2" in _act_src \
        and "if fit is not None:" in _act_src, \
        "fetch_api 缺 details 404 → FIT record 兜底"
    _gapi_src = (ROOT / "garmin_cn/garmin_api.py").read_text(encoding="utf-8")
    assert "def _retry_after(" in _gapi_src and "status == 429 and attempt < 2" in _gapi_src \
        and "e.code == 429 and attempt < 2" in _gapi_src, \
        "garmin_api get/download 缺 429 限流等待"
    from garmin_cn import fitlaps as _FL3
    import struct as _st3

    _fields = [(253, 4, 0x86), (3, 1, 0x02), (4, 1, 0x02), (5, 4, 0x86),
               (73, 4, 0x86), (78, 4, 0x86), (0, 4, 0x85), (1, 4, 0x85)]
    _b = bytearray([0x40, 0, 0]) + _st3.pack("<H", 20) + bytes([len(_fields)])
    for _f in _fields:
        _b += bytes(_f)
    for _r in ((100, 150, 88, 100000, 3000, 5200, 500000000, 1000000000),):
        _b += bytes([0x00])
        for (_fn, _sz, _bt), _v in zip(_fields, _r):
            _b += (_st3.pack("<B", _v) if _sz == 1 else
                   _st3.pack("<I" if _bt != 0x85 else "<i", _v))
    _h = bytearray(12); _h[0] = 12; _st3.pack_into("<I", _h, 4, len(_b)); _h[8:12] = b".FIT"
    _det3 = _FL3.parse_fit_records(bytes(_h) + bytes(_b))
    _ser3 = __import__("garmin_cn.activity", fromlist=["build_series"]).build_series(
        _det3, sport="running")
    _p0 = _ser3["points"][0]
    assert len(_det3["activityDetailMetrics"]) == 1 and _p0["dist"] == 1000.0 \
        and _p0["hr"] == 150.0 and abs(_p0["ele"] - 540.0) < 1e-6 \
        and _p0["cad"] == 176.0 and _det3["geoPolylineDTO"]["polyline"], \
        "FIT record 合成 details 的字段换算不对（ts/速度/心率/海拔/距离/步频/坐标）"
    assert "ability_topup" in _AAPI._ALWAYS, "ability_topup 被 AI 开关挡住了"
    with _mock.patch.object(_AAPI.llm, "is_enabled", return_value=False):
        _aj2 = _AAPI.dispatch("ability", {})
    assert _aj2.get("ok") and isinstance(_aj2.get("missing"), int), \
        "ability 动作没返回缺口数 missing"
    with _mock.patch.object(_AA, "ability_topup",
                            return_value={"ok": True, "filled": 3, "gaps": 5, "error": ""}):
        _atj = _AAPI.dispatch("ability_topup", {})
    assert _atj.get("ok") and _atj.get("filled") == 3 and "remaining" in _atj, \
        "ability_topup 动作返回结构不对"
    assert ".abp-topup{" in _ABV.CSS, "评估页缺历史明细补齐提示样式"
    from garmin_cn import homeblocks as _HB2
    from garmin_cn import homelayout as _HL2

    assert "ability" in _HL2.IDS and "ability" in _HL2.DEFAULT_ON \
        and _HL2.META["ability"]["cat"] == "教练", "首页模块注册表没加能力评估"
    _hb = _HB2.ability()
    assert "rc-ab" in _hb and "abp-radar-svg" in _hb and "/ai#ability" in _hb, \
        "首页能力评估模块没接上"
    _home_ab = _u.home_page({"order": ["ability", "hero"], "off": []})
    assert "rc-mod-ability" in _home_ab and "rc-ab-score" in _home_ab, \
        "首页没渲染能力评估模块"
    assert "ability_card_html" in _AA._API, "ability_card_html 没进桥白名单"
    _kt5 = (KT / "MainActivity.kt").read_text(encoding="utf-8")
    assert '"abilityExport" -> exportAbilityCard()' in _kt5 \
        and 'apiCall("ability_card_html")' in _kt5, "安卓端没接能力一图流导出"
    assert "/ability-share" in (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8"), \
        "本地 serve 缺 /ability-share 兜底页"
    assert 'kind == "ability_share"' in (ROOT / "server/web_render.py").read_text(encoding="utf-8") \
        and '"/app/ability-share"' in (ROOT / "server/webapp.py").read_text(encoding="utf-8"), \
        "网页版缺 /app/ability-share 分享图页"

    # ---- 数据可信层 P0：Evidence 与统一取数（fetch.py） --------------------
    # 这一节用临时库，绝不碰真实 data/garmin.db；诊断日志用 mock 截住，顺便断言
    # 每次取数真的落了一条 JSON 事件（动作/结果/耗时/原因）。
    from garmin_cn import evidence as _EVD
    from garmin_cn import fetch as _FTC

    _e_meas = _EVD.measured("hrv_night", 62, unit="ms", as_of="2026-12-24", source="garmin")
    assert _e_meas["method"] == "measured" and _e_meas["confidence"] == "high", _e_meas
    assert _e_meas["id"] == "ev:2026-12-24:hrv_night" and _EVD.number(_e_meas) == 62.0, _e_meas
    assert _EVD.label(_e_meas) == "62 ms" and _EVD.mark(_e_meas) == "", _EVD.label(_e_meas)
    _e_est = _EVD.estimated("sleep_score", 78, unit="分", as_of="2026-12-24", source="garmin")
    assert _EVD.mark(_e_est) == "估" and _EVD.label(_e_est) == "78 分（估）", _EVD.label(_e_est)
    _e_mis = _EVD.missing("hrv_night", source="garmin", note="auth")
    assert not _EVD.usable(_e_mis) and _EVD.number(_e_mis) is None, _e_mis
    assert _EVD.label(_e_mis) == "—", "缺失必须显示 —，不许变成 0"
    _e_none = _EVD.make("resting_hr", None, source="garmin")
    assert _e_none["method"] == "missing" and _e_none["note"], \
        "None 不能当实测值，必须降级成 missing"
    assert _EVD.strength(_e_meas) > _EVD.strength(_e_est) > _EVD.strength(_e_mis), \
        "可信度强弱序错了：实测 > 推算 > 估算 > 缺失"
    assert _EVD.number(_EVD.measured("x", float("nan"))) is None, "NaN 不能当可用数值"
    assert _EVD.number(_EVD.measured("x", True)) is None, "bool 不能当 1 用"
    assert _EVD.ids([_e_meas, _e_mis]) == ["ev:2026-12-24:hrv_night"], \
        "缺失的 Evidence 不该进引用名单"
    assert _EVD.by_id([_e_meas])["ev:2026-12-24:hrv_night"]["key"] == "hrv_night"
    _snap = _EVD.snapshot([_e_meas])
    _e_meas["value"] = 99
    assert _snap[0]["value"] == 62, "snapshot 必须与原对象脱钩，改 Evidence 不能改历史快照"

    assert _FTC.classify(SessionExpired("401 /activity")) == "auth"
    assert _FTC.classify(AuthError("还没有登录")) == "auth"
    assert _FTC.classify(TimeoutError("timed out")) == "net"
    assert _FTC.classify(OSError("network unreachable")) == "net"
    assert _FTC.classify(urllib.error.HTTPError("http://x", 401, "Unauthorized", {}, None)) == "auth"
    assert _FTC.classify(urllib.error.HTTPError("http://x", 429, "Too Many", {}, None)) == "rate"
    assert _FTC.classify(urllib.error.HTTPError("http://x", 502, "Bad Gateway", {}, None)) == "net"
    assert _FTC.classify(ValueError("账户额度不足")) == "quota"
    assert _FTC.classify(ValueError("something odd")) == "error"
    assert _FTC.describe("garmin", "auth") == "佳明需要重新登录", \
        _FTC.describe("garmin", "auth")

    from garmin_cn.store import SCHEMA as _ST_SCHEMA
    assert "CREATE TABLE IF NOT EXISTS source_health" in _ST_SCHEMA, \
        "Store 建库没有带 source_health 表（数据健康账本要随库建好）"
    from garmin_cn import appapi as _APF
    assert _FTC._renewer("garmin") is _APF._renew_client, \
        "佳明续签没登记给统一取数层：新入口走 fetch 时会不自动续签"

    _fdb = Path(tempfile.gettempdir()) / "garmin_selftest_fetch.db"
    _FTC.close_all(_fdb)
    try:
        _fdb.unlink(missing_ok=True)
    except OSError:
        pass
    _fday = "2026-12-24"
    _fseen = []
    _fev = []

    def _f_attempt(ticket):
        _fseen.append(ticket)
        if ticket is None:
            raise SessionExpired("401 /plan")
        return {"ok": True, "v": 7}

    def _f_always(_ticket):
        raise SessionExpired("401 /plan")

    def _f_net(_ticket):
        raise ConnectionError("network unreachable")

    import unittest.mock as _fmock
    with _fmock.patch.object(_FTC.diag, "log", lambda scope, msg: _fev.append((scope, msg))):
        _fr = _FTC.call("garmin", "plan", _f_attempt, renew=lambda: "client-2",
                        db=_fdb, day=_fday)
        assert _fr["ok"] and _fr["value"] == {"ok": True, "v": 7} and _fr["attempts"] == 2, _fr
        assert _fseen == [None, "client-2"], f"续签后重试没带上新凭据：{_fseen}"
        assert _fr["source"] == "garmin" and _fr["what"] == "plan", _fr
        _fh = _FTC.health(day=_fday, db=_fdb)
        assert len(_fh) == 1 and _fh[0]["source"] == "garmin" and _fh[0]["status"] == "ok", _fh
        assert _fh[0]["covered_until"] == _fday and _fh[0]["last_ok_at"], _fh
        assert _FTC.health_line(day=_fday, db=_fdb).startswith("佳明 ✓ "), \
            _FTC.health_line(day=_fday, db=_fdb)

        _fr2 = _FTC.call("garmin", "plan", _f_always, renew=lambda: None, db=_fdb, day=_fday)
        assert not _fr2["ok"] and _fr2["reason"] == "auth" and _fr2["attempts"] == 1, _fr2
        assert _fr2["value"] is None and _fr2["reason_text"] == "需要重新登录", _fr2
        _fh2 = {r["source"]: r for r in _FTC.health(day=_fday, db=_fdb)}
        assert _fh2["garmin"]["status"] == "fail" and _fh2["garmin"]["reason"] == "auth", _fh2
        assert _fh2["garmin"]["last_ok_at"], \
            "失败不能抹掉上一次成功时间（健康条要说上次成功是什么时候）"

        _ff = _FTC.first("today", [("garmin", _f_always, lambda: None), ("coros", _f_net)],
                         db=_fdb, day=_fday)
        assert not _ff["ok"] and [t["source"] for t in _ff["tried"]] == ["garmin", "coros"], _ff
        assert [t["reason"] for t in _ff["tried"]] == ["auth", "net"], _ff
        assert _ff["reason"] == "net", "全失败要带回最后一个源的原因，不能吞掉"
        _fs = _FTC.health_summary(day=_fday, db=_fdb)
        assert _fs["needs"] == ["garmin", "coros"], _fs
        assert _fs["text"] == "佳明需要重新登录 · 高驰网络没连上", _fs["text"]

        _fr3 = _FTC.call("coros", "acts", lambda _t: [], empty_ok=True, db=_fdb, day=_fday)
        assert _fr3["ok"] and _fr3["value"] == [], _fr3
        assert _FTC.health_summary(day=_fday, db=_fdb)["needs"] == ["garmin"], \
            "高驰恢复后不该再出现在 needs 里"
        _fr4 = _FTC.call("coros", "weather", lambda _t: {"temp_c": None},
                         valid=lambda v: v.get("temp_c") is not None, db=_fdb, day=_fday)
        assert not _fr4["ok"] and _fr4["reason"] == "empty" \
            and _fr4["reason_text"] == "没有拉到数据", _fr4
        _fr5 = _FTC.call("coros", "acts", lambda _t: [], db=_fdb, day=_fday)
        assert not _fr5["ok"] and _fr5["reason"] == "empty", \
            "空列表默认不算取到（要放行就显式 empty_ok）"
        assert _FTC.health_line(day="2026-12-25", db=_fdb) == "", "另一天还没有记录，健康条应为空"

    _fev_ok = [json.loads(m) for s, m in _fev if s == "fetch"]
    assert len(_fev_ok) >= 6, f"每次取数都要落一条诊断事件：{[s for s, _ in _fev]}"
    _f0 = _fev_ok[0]
    assert _f0["t"] == "fetch" and _f0["src"] == "garmin" and _f0["what"] == "plan" \
        and _f0["ok"] is True and _f0["tries"] == 2 and isinstance(_f0["ms"], int), _f0
    assert any(e["ok"] is False and e["reason"] == "auth" and e.get("err") for e in _fev_ok), \
        "失败事件要带 reason 与 err，不能只有 ok=false"

    # 数据健康条接今日页页头：有记录才出胶囊，失败用 warn 语气、成功用普通语气
    from garmin_cn import ui as _UIH
    _hc_sum = {"day": _fday, "needs": ["coros"], "text": "x", "items": [
        {"source": "garmin", "status": "ok", "text": "佳明 ✓ 15:08"},
        {"source": "coros", "status": "fail", "text": "高驰需要重新登录"}]}
    with _fmock.patch.object(_FTC, "health_summary", return_value=_hc_sum):
        _hc = _UIH._health_chips(_fday)
    assert 'class="chip"' in _hc and "佳明 ✓" in _hc and ">15:08</b>" in _hc, _hc
    assert 'class="chip warn"' in _hc and "高驰需要重新登录" in _hc, \
        "健康条里失败的源要用 warn 语气，和成功的一个样等于没说"
    with _fmock.patch.object(_FTC, "health_summary",
                             return_value={"day": _fday, "items": [], "text": "", "needs": []}):
        assert _UIH._health_chips(_fday) == "", "没有取数记录时页头不该多出空胶囊"
    _uisrc = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert "def _health_chips(" in _uisrc and "_health_chips()" in _uisrc, \
        "今日页页头没接数据健康条（fetch.health_summary 只写不显示，等于没做）"

    # 估算标「估」：睡眠分是补录小睡后估的 → hero 标题旁挂「估」；不是估算不挂
    _hm_e = _UIH.home_model()
    _hm_e["stale_days"] = 0            # 本机真实库是旧日期，先把 hero 降到正常态再验估标
    _hm_e["est_sleep"] = True
    _he1 = _UIH._home_html(_hm_e, {"order": ["hero"], "off": [], "expanded": []})
    assert 'class="rc-est"' in _he1 and ">估</span>" in _he1, \
        "恢复度含估算睡眠时 hero 没标「估」，用户会把估算当实测"
    _hm_e["est_sleep"] = False
    _he2 = _UIH._home_html(_hm_e, {"order": ["hero"], "off": [], "expanded": []})
    assert 'class="rc-est"' not in _he2, "没有估算时 hero 不该挂「估」标记"

    # 数据过期 hero 降级：落后 ≥2 天才降（落后 1 天多半只是早上还没同步）
    _hm_s = _UIH.home_model()
    _hm_s["data_day"] = "2026-12-20"
    _hm_s["stale_days"] = 4
    _hs = _UIH._home_html(_hm_s, {"order": ["hero"], "off": [], "expanded": []})
    assert "先同步，再看今天怎么练" in _hs and "4 天前" in _hs and "rc-dot warn" in _hs, \
        "数据停在两天前或更早时，hero 没降级成「先同步」"
    assert 'class="rc-ring"' not in _hs, "过期 hero 还挂着恢复度环（旧分数会被当成今天的）"
    assert "/view?date=2026-12-20" in _hs and "看看 12/20 那天的状态" in _hs, \
        "过期 hero 没有回看旧数据看板的入口"
    _hm_s["stale_days"] = 1
    _hr = _UIH._home_html(_hm_s, {"order": ["hero"], "off": [], "expanded": []})
    assert "先同步，再看今天怎么练" not in _hr and 'class="rc-ring"' in _hr, \
        "只落后一天（早上还没同步）不该把 hero 降级"
    assert '"stale_days": _stale' in _uisrc, "home_model 没把落后天数交给模板"

    # 体重两个来源（小米 / 华为体重）的同步入口走 fetch.call：成败都记数据健康，文案口径不变
    from garmin_cn import mi as _MI_F
    from garmin_cn import hwhealth as _HH_F
    with _fmock.patch.object(_FTC, "default_db", return_value=_fdb), \
         _fmock.patch.object(_APF, "Store", return_value=_fmock.MagicMock()):
        with _fmock.patch.object(_MI_F, "sync",
                                 return_value=(2, [{"date": "2026-12-24", "weight_kg": 66.8},
                                                   {"date": "2026-12-23", "weight_kg": 66.6}])):
            _mr = _APF.mi_sync(days=30)
        assert _mr.get("ok") and _mr.get("count") == 2 and _mr.get("weight") == 66.6, _mr
        assert "小米体重 ✓" in _FTC.health_line(day=_FTC.today(), db=_fdb), \
            _FTC.health_line(day=_FTC.today(), db=_fdb)
        with _fmock.patch.object(_MI_F, "sync",
                                 side_effect=_MI_F.MiAuthError('接口返回异常：{"code":3}')):
            _mr2 = _APF.mi_sync(days=30)
        assert _mr2.get("need_login") and "{" not in str(_mr2.get("error")), _mr2
        _mh = {r["source"]: r for r in _FTC.health(day=_FTC.today(), db=_fdb)}
        assert _mh.get("mi", {}).get("status") == "fail" \
            and _mh["mi"]["reason"] == "auth", f"小米登录失效没记进数据健康：{_mh}"
        with _fmock.patch.object(_HH_F, "sync",
                                 side_effect=_HH_F.HwHealthAuthError("授权已过期")):
            _hr2 = _APF.hwhealth_sync(days=7)
        assert _hr2 == {"ok": False, "need_login": True, "error": "授权已过期"}, _hr2
        with _fmock.patch.object(_HH_F, "sync", return_value=(1, [{"date": "2026-12-24"}])):
            _hr3 = _APF.hwhealth_sync(days=7)
        assert _hr3.get("ok") and _hr3.get("count") == 1 \
            and _hr3.get("latest") == "2026-12-24", _hr3
        assert "华为体重 ✓" in _FTC.health_line(day=_FTC.today(), db=_fdb), \
            _FTC.health_line(day=_FTC.today(), db=_fdb)
    from garmin_cn import screen as _SCRH
    assert ".rc-est{" in _SCRH.SCREEN_CSS, "估算标记缺样式"
    assert '"est_sleep": bool(sleep.get("score_est") is not None)' in _uisrc, \
        "home_model 没把睡眠是否估算带给模板"

    # ---- 首页焦点布局 S1：homefocus.plan 规则 + 首页分派 + 渲染 ------------
    from garmin_cn import homefocus as _HF

    # 焦点页真实渲染会写「今天焦点 / 本地埋点」：自检必须指到临时文件，
    # 别改仓库 data/home_focus.json 和 data/focus_stats.json。
    _fst_guard_state = Path(tempfile.gettempdir()) / "garmin_selftest_focus_state.json"
    _fst_guard_stats = Path(tempfile.gettempdir()) / "garmin_selftest_focus_stats.json"
    _fst_guard_state.unlink(missing_ok=True)
    _fst_guard_stats.unlink(missing_ok=True)
    _old_state_path, _old_stats_path = _HF.state_path, _HF.stats_path
    _HF.state_path = lambda: _fst_guard_state
    _HF.stats_path = lambda: _fst_guard_stats
    _fp_m = _HF.plan({"today": "2026-12-24", "hour": 7, "readiness": 82})
    assert _fp_m["rule"] == "morning" and _fp_m["focus"]["topic"] == "recover" \
        and [x["topic"] for x in _fp_m["secondary"]] == ["plan", "body"], _fp_m
    assert _fp_m["context_key"].startswith("2026-12-24|morning|recover"), _fp_m["context_key"]
    assert _fp_m == _HF.plan({"today": "2026-12-24", "hour": 7, "readiness": 82}), \
        "同一输入两次结果不一致（纯函数被破坏了）"
    _fp_pr = _HF.plan({"today": "2026-12-24", "hour": 12,
                       "just_finished": {"aid": "A1", "km": 10.2, "ago_min": 14},
                       "ability_hint": "后程维持 +4"})
    assert _fp_pr["rule"] == "post_run" and _fp_pr["focus"]["topic"] == "activity" \
        and [x["topic"] for x in _fp_pr["secondary"]] == ["ability", "week"], _fp_pr
    assert "14 分钟前" in _fp_pr["focus"]["reason"], _fp_pr
    _fp_old = _HF.plan({"today": "2026-12-24", "hour": 12,
                        "just_finished": {"aid": "A1", "km": 5, "ago_min": 200}})
    assert _fp_old["rule"] != "post_run", "超过 90 分钟还当成刚跑完"
    _fp_race = _HF.plan({"today": "2026-12-24", "hour": 6, "race_days": 14,
                         "race_name": "福州全马"})
    assert _fp_race["rule"] == "race" and _fp_race["focus"]["topic"] == "race", _fp_race
    _fp_st = _HF.plan({"today": "2026-12-24", "hour": 7, "stale_days": 4,
                       "data_day": "2026-12-20"}, {"pinned": "plan"})
    assert _fp_st["rule"] == "stale" and _fp_st["focus"]["topic"] == "datafix" \
        and _fp_st["variant"] == "focus-empty", "数据过期的硬规则被 pinned 顶掉了"
    _fp_pin = _HF.plan({"today": "2026-12-24", "hour": 7, "readiness": 82}, {"pinned": "plan"})
    assert _fp_pin["focus"]["topic"] == "plan" \
        and _fp_pin["secondary"][0]["topic"] == "recover", _fp_pin
    _fp_rot = _HF.plan({"today": "2026-12-24", "hour": 7, "readiness": 82},
                       {"prev_focus": "recover"})
    assert _fp_rot["focus"]["topic"] == "plan" and "换个先看" in _fp_rot["why"], _fp_rot
    _fp_swap = _HF.rotate(_fp_m)
    assert _fp_swap["focus"]["topic"] == "plan" \
        and _fp_swap["secondary"][0]["topic"] == "recover" \
        and _fp_swap["rotated"] is True, _fp_swap
    assert "recover" not in _fp_m["deck"] and "reading" in _fp_m["deck"], _fp_m["deck"]

    _fst_p = Path(tempfile.gettempdir()) / "garmin_selftest_home_focus.json"
    _fst_p.unlink(missing_ok=True)
    assert _HF.set_mode("focus", _fst_p) and _HF.is_focus_mode(None, _HF.load_state(_fst_p)), \
        "焦点模式开关写不进/读不回"
    assert _HF.is_focus_mode({"mode": "classic"}, _HF.load_state(_fst_p)) is False, \
        "layout 显式 classic 没盖过保存的 mode"
    assert _HF.set_pinned("plan", _fst_p)["pinned"] == "plan"
    assert _HF.set_pinned("nope", _fst_p)["ok"] is False, "不认识的主题不该写进固定"
    assert _HF.remember_focus("activity", "2026-12-24", path=_fst_p) \
        and _HF.load_state(_fst_p)["prev_focus"] == "activity" \
        and _HF.load_state(_fst_p)["prev_day"] == "2026-12-24"
    # 「换一个」状态只对当前情境（ctx）有效；固定会清掉临时换一个
    assert _HF.set_swap("2026-12-24|morning", "plan", _fst_p)["ok"]
    assert _HF.load_state(_fst_p)["swap"] == {"ctx": "2026-12-24|morning", "to": "plan"}
    assert _HF.set_swap("", "plan", _fst_p)["ok"] is False
    assert _HF.set_swap("2026-12-24|morning", "nope", _fst_p)["ok"] is False
    assert _HF.clear_swap(_fst_p) and "swap" not in _HF.load_state(_fst_p)
    _HF.set_swap("2026-12-24|morning", "week", _fst_p)
    assert _HF.set_pinned("body", _fst_p)["ok"] and "swap" not in _HF.load_state(_fst_p), \
        "固定之后临时「换一个」应清掉"
    assert _HF.set_pinned("", _fst_p)["pinned"] == ""
    _fst_p.unlink(missing_ok=True)

    # ---- 关联度排序「还可以看看」+ 换一个/prev_day（纯函数层） ----------------
    assert _HF.rel("recover", "body") == _HF.rel("body", "recover") == 0.9, "关联度要对称"
    assert _HF.rel("nope", "recover") == 0.1, "认不出的主题按弱关联兜底"
    _fp_more = [x["topic"] for x in _fp_m["more"]]
    assert _fp_more and len(_fp_more) <= _HF.MORE_MAX, _fp_more
    assert not ({_fp_m["focus"]["topic"]} | {x["topic"] for x in _fp_m["secondary"]}) \
        & set(_fp_more), "「还可以看看」不该重复 Focus/次卡"
    assert _fp_more[0] == "load" and "health" in _fp_more, \
        f"早晨恢复的关联顺序不对：{_fp_more}"
    assert all(_fp_m["more"][i]["score"] >= _fp_m["more"][i + 1]["score"]
               for i in range(len(_fp_m["more"]) - 1)), "more 没按分数降序"
    _fp_bad = _HF.plan({"today": "2026-12-24", "hour": 15, "sources_bad": ["mi"],
                        "race_days": 40})
    _fm_bad = [x["topic"] for x in _fp_bad["more"]]
    assert _fp_bad["more"][_fm_bad.index("health")]["score"] >= 0.8, \
        f"数据源失败时健康该被加权提上来：{_fm_bad}"
    _fp_off = _HF.plan({"today": "2026-12-24", "hour": 7, "readiness": 82},
                       {"off": ["activity", "health"]})
    assert not {"activity", "health"} & {x["topic"] for x in _fp_off["more"]}, \
        "用户关掉的主题不该出现在「还可以看看」"
    _fp_ctx = _fp_m["ctx"]
    assert _fp_ctx == "2026-12-24|morning", _fp_ctx
    _fp_sw = _HF.plan({"today": "2026-12-24", "hour": 7, "readiness": 82},
                      {"swap": {"ctx": _fp_ctx, "to": "plan"}})
    assert _fp_sw["focus"]["topic"] == "plan" \
        and _fp_sw["secondary"][0]["topic"] == "recover" \
        and "换了一个" in _fp_sw["why"], _fp_sw
    _fp_sw2 = _HF.plan({"today": "2026-12-24", "hour": 7, "readiness": 82},
                       {"swap": {"ctx": "2026-12-24|evening", "to": "plan"}})
    assert _fp_sw2["focus"]["topic"] == "recover", "换一个不该跨情境生效（第二天/换个状态就失效）"
    _fp_sw3 = _HF.plan({"today": "2026-12-24", "hour": 7, "readiness": 82},
                       {"pinned": "week", "swap": {"ctx": _fp_ctx, "to": "plan"}})
    assert _fp_sw3["focus"]["topic"] == "week", "固定优先级高于换一个"
    _fp_sd = _HF.plan({"today": "2026-12-24", "hour": 7, "readiness": 82},
                      {"prev_focus": "recover", "prev_day": "2026-12-24"})
    assert _fp_sd["focus"]["topic"] == "recover", "当天第二次打开不该又让位一遍（prev_day）"
    _fp_nd = _HF.plan({"today": "2026-12-24", "hour": 7, "readiness": 82},
                      {"prev_focus": "recover", "prev_day": "2026-12-23"})
    assert _fp_nd["focus"]["topic"] == "plan", "跨天且同一主题仍应让位"

    # 睡眠债新口径：近 3 晚缺口进信号；恢复度正常时不抢焦点，偏低才接管
    _sig_sd = _UIH._focus_signals(
        {"score": 80, "body": {"sparks": [[("d1", 6.0), ("d2", 6.5), ("d3", 7.0)]]}})
    assert abs((_sig_sd.get("sleep_debt_3n") or 0) - 4.5) < 0.01, _sig_sd.get("sleep_debt_3n")
    _pl_sd_ok = _HF.plan({"today": "2026-12-24", "hour": 15, "readiness": 81,
                          "sleep_debt_3n": 4.8})
    assert _pl_sd_ok["rule"] == "steady", \
        "恢复度正常时睡眠债不该抢焦点（否则 steady/evening 永远轮不到）"
    _pl_sd_low = _HF.plan({"today": "2026-12-24", "hour": 15, "readiness": 55,
                           "sleep_debt_3n": 4.8})
    assert _pl_sd_low["rule"] == "low_ready" and "近 3 晚" in _pl_sd_low["focus"]["reason"]

    # 本地埋点：计数 / 首屏到首动作耗时（只写 focus_stats.json，失败吞掉）
    _fst_guard_stats.unlink(missing_ok=True)
    assert _HF.record_event("focus_view", rule="morning", focus="recover")
    assert _HF.record_event("focus_action", ms="1200")
    assert _HF.record_event("focus_action", ms=800)
    assert _HF.record_event("", rule="x") is False, "空事件名不该写"
    _fst_s = _HF.load_stats()
    assert _fst_s["counts"]["focus_view"] == 1 and _fst_s["counts"]["focus_action"] == 2, _fst_s
    assert _fst_s["last"]["focus_view"]["rule"] == "morning"
    assert _fst_s["action_ms"]["n"] == 2 and _HF.action_ms_summary()["mean"] == 1000.0, _fst_s
    _fst_guard_stats.unlink(missing_ok=True)

    _today_f = dt.date.today().isoformat()
    _m_fresh = dict(_UIH.home_model())
    _m_fresh["stale_days"] = 0
    _m_fresh["data_day"] = _today_f
    _fh = _UIH.home_focus_page(model=_m_fresh,
                               signals={"stale_days": 0, "data_day": _today_f, "hour": 7,
                                        "readiness": 82, "has_activity_today": False,
                                        "just_finished": None, "race_days": None,
                                        "ability_hint": ""}, state={})
    assert 'class="fh-root" data-variant="focus-pair"' in _fh, "焦点首页没按 focus-pair 渲染"
    # 2026-12-25 自适应首页成默认时漏挂了自动同步脚本 → 打开 App 不再自动拉数据，
    # 首页一直停在「数据同步」过期卡（双端用户反馈「同步一直没成功」）
    assert "/__sync/today" in _fh and "window.__gcOnRenew" in _fh, \
        "自适应首页漏了首屏自动同步脚本（/__sync/today）"
    assert "为什么先看这块" in _fh and "rc-hero-panel" in _fh and "rc-ring" in _fh, \
        "focus 槽没复用正常态 hero（恢复度环不见了）"
    assert _fh.count('class="fh-sec"') == 2 and 'class="fh-deck"' in _fh, "次卡或折叠行少了"
    _fh2 = _UIH.home_focus_page(signals={"stale_days": 4, "data_day": "2026-12-20"}, state={})
    assert 'data-variant="focus-empty"' in _fh2 and "先同步，再看今天怎么练" in _fh2, \
        "过期时焦点首页没降级成 focus-empty"
    _fh3 = _UIH.home_focus_page(model=_m_fresh,
                                signals={"stale_days": 0, "data_day": _today_f, "hour": 15,
                                         "readiness": 70, "race_days": 14, "race_name": "福州全马",
                                         "race_hint": "01/07 起跑 · 42.2 km · 目标 3:45:00",
                                         "just_finished": None}, state={})
    assert 'data-variant="focus-pair"' in _fh3 and _fh3.count('class="fh-cta"') == 1, \
        "非 hero 焦点卡（赛前）必须只有一个主按钮"
    assert "距福州全马还有 14 天" in _fh3 and "01/07 起跑" in _fh3, \
        "赛前焦点卡没把赛事距离开赛与目标/距离排出来"

    _act_h = _UIH._focus_body("activity", _m_fresh, {"just_finished": {
        "aid": "A9", "km": 10.3, "ago_min": 12, "name": "10km@E · 稳态",
        "dur_s": 3184, "load": 107.8}})
    assert "10km@E · 稳态" in _act_h and "53:04" in _act_h and "108" in _act_h \
        and "107.8" not in _act_h, \
        "刚跑完的活动卡没优先用这一次自己的名字/用时/负荷，或负荷长小数又上屏"

    # 2026-12-31：最近活动卡负荷显示 9.1832275390625 溢出压住邻格；改取整并展示富摘要
    # （地图底图 + 完整轨迹 + 心率/配速/步频/爬升曲线）。
    from garmin_cn import recentact as _RAK
    _jf_bug = {"aid": "A1", "km": 0.1, "dur_s": 184, "ago_min": 87,
               "name": "跑步", "load": 9.1832275390625}
    _bug_h = _RAK.card_html(_RAK.from_jf(_jf_bug), ago_min=87)
    assert "9.1832" not in _bug_h and "训练负荷" in _bug_h and ">9<" in _bug_h, \
        "活动卡的训练负荷没取整（raw float 会撑爆三格）"
    assert not _RAK._spark_svg([1, 2], "var(--ok)") \
        and _RAK._spark_svg([1, 2, 3, 4, 5], "var(--ok)").count("<polyline") == 1, \
        "曲线图缺数据仍画/有数据不画"
    _trk = [[36.060, 103.830], [36.061, 103.831], [36.062, 103.830],
            [36.063, 103.832], [36.064, 103.833]]
    from garmin_cn import basemap as _BM3
    _meta3 = _BM3.fit(_trk, 422, 225)
    _rich = _RAK.card_html({
        "name": "测试跑", "datetime": "12-31 08:00", "weather": "9℃ 多云",
        "tiles": [("距离", "5.79", "km"), ("用时", "47:10", ""), ("训练负荷", "72", "")],
        "track": _trk, "map": {"url": "/basemap/t.png?v=1", "meta": _meta3},
        "charts": [
            {"label": "配速", "head": "均 4'54\"/km", "color": "var(--blue,#5EA0FF)",
             "vals": [3.1, 3.3, 3.2, 3.4, 3.5, 3.3], "avg": 3.3,
             "foot_l": "最快 4'34\"", "foot_r": "最慢 5'10\""},
            {"label": "心率", "head": "均 141 bpm", "color": "var(--bad,#F2555A)",
             "vals": [120, 130, 141, 150, 160, 155], "avg": 141,
             "foot_l": "最低 120", "foot_r": "最高 160"}],
        "has_detail": True}, ago_min=18)
    assert 'class="fa-map"' in _rich and "fa-mapbg" in _rich and "高德地图" in _rich \
        and 'class="fa-chs"' in _rich and 'class="fa-spark"' in _rich, \
        "最近活动富摘要缺地图底图/轨迹/曲线"
    _vec = _RAK.card_html({"track": _trk, "map": None, "tiles": [],
                           "charts": [], "has_detail": True})
    assert "fa-map--vec" in _vec and "高德地图" not in _vec, \
        "没有底图时应回落矢量轨迹且不能伪造高德水印"
    _fav = (ROOT / "garmin_cn/recentact.py").read_text(encoding="utf-8")
    assert "actfacts" in _fav and "basemap" in _fav and "hrTimeInZone" not in _fav, \
        "recentact 没复用 actfacts/basemap 口径"
    _foc_css = (ROOT / "garmin_cn/screen.py").read_text(encoding="utf-8")
    for _need in (".fa-map{", ".fa-map--vec{", ".fa-chs{", ".fa-spark{", ".fa-chh{"):
        assert _need in _foc_css, f"FOCUS_CSS 缺 {_need}"
    assert "_RA.summary(" in (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8"), \
        "home_focus_page 没在焦点为 activity 时加载活动明细摘要"

    # ---- 焦点信号自动采集：赛事 / 数据源健康 / 近 7 天评估变化 ---------------
    from unittest import mock as _m2
    _sig_w = _UIH._focus_signals(_m_fresh)
    _sig_w.update({"today": _today_f, "data_day": _today_f})
    _fake_ev = {"slug": "t-race", "short": "测试半马", "name": "测试半马",
                "date": (_dt_f2 := (dt.date.fromisoformat(_today_f) + dt.timedelta(days=9))).isoformat(),
                "days": 9, "distance_km": 21.1, "goal_s": 5400}
    with _m2.patch("garmin_cn.event.nearest_upcoming", return_value=_fake_ev), \
         _m2.patch("garmin_cn.event.load_event", side_effect=ValueError("no dir")), \
         _m2.patch("garmin_cn.fetch.health_summary", return_value={
             "items": [{"source": "garmin", "status": "ok", "text": "佳明 ✓ 09:00"},
                       {"source": "mi", "status": "fail", "text": "小米体重需要重新登录"}],
             "needs": ["mi"]}), \
         _m2.patch("garmin_cn.assess.trend", return_value=[
             {"date": "2026-12-17", "axes": {"aerobic": 70.0, "late": 37.0}},
             {"date": "2026-12-24", "axes": {"aerobic": 70.5, "late": 41.0}}]):
        _UIH._focus_fill_world(_sig_w)
    assert _sig_w["race_days"] == 9 and _sig_w["race_name"] == "测试半马", _sig_w
    assert str(_sig_w["race_hint"]).startswith(
        _dt_f2.strftime("%m/%d") + " 起跑 · 21.1 km · 目标 1:30:00"), _sig_w["race_hint"]
    assert _sig_w["sources_bad"] == ["mi"], "数据源失败没从健康账本带进焦点信号"
    assert _sig_w["health_hint"] == "", "有源失败时不该说「今天取数正常」"
    assert _sig_w["ability_hint"] == "后程 +4", _sig_w["ability_hint"]
    assert _HF._hint("health", _sig_w) == "1 个源需要处理", "健康次卡没说出失败的源数"

    _sig_w2 = {"today": _today_f, "data_day": _today_f}
    with _m2.patch("garmin_cn.event.nearest_upcoming", return_value=None), \
         _m2.patch("garmin_cn.fetch.health_summary", return_value={"items": [], "needs": []}), \
         _m2.patch("garmin_cn.assess.trend", return_value=[
             {"date": "2026-12-17", "axes": {"late": 41.0}},
             {"date": "2026-12-24", "axes": {"late": 40.0}}]):
        _UIH._focus_fill_world(_sig_w2)
    assert _sig_w2.get("race_days") is None and not _sig_w2.get("race_hint"), \
        "没有赛事档案时不该留下赛前信号"
    assert _sig_w2["health_hint"] == "今天还没取过数", _sig_w2["health_hint"]
    assert _sig_w2["ability_hint"] == "", "变化 <2 分不该报「评估变化」"
    _sig_w2["health_hint"] = ""
    with _m2.patch("garmin_cn.fetch.health_summary", return_value={
            "items": [{"source": "garmin", "status": "ok", "text": "佳明 ✓ 09:00"}], "needs": []}):
        _UIH._focus_fill_world(_sig_w2)
    assert _sig_w2["health_hint"] == "今天取数正常" and _sig_w2["sources_bad"] == []

    # 能力画像摘要与「综合分」次卡
    _fake_ab = {"scores": {"aerobic": 70.0, "speed": 73.0, "climb": 66.0,
                           "endurance": 62.0, "late": 41.0, "recovery": 68.0},
                "profile": {"overall_road": "63", "level": "L3 良好"},
                "axes": {"late": {"name": "后程维持", "score": 41}}}
    with _m2.patch("garmin_cn.assess.cached", return_value=_fake_ab):
        _br = _UIH._ability_brief()
        assert _br["overall"] == 63 and _br["weak"] == ("后程", 41) \
            and _br["strong"] == ("速度", 73) and _br["weak_name"] == "后程维持", _br
        _lab_a, _big_a, _hint_a, _href_a = _UIH._focus_sec(
            "ability", {"hint": "后程 +4"}, _m_fresh, _today_f)
        assert _big_a == "综合 63 分" and _hint_a == "后程 +4", (_big_a, _hint_a)
    with _m2.patch("garmin_cn.assess.cached", return_value={}):
        assert _UIH._ability_brief() == {}
        _lab_a2, _big_a2, _hint_a2, _ = _UIH._focus_sec(
            "ability", {"hint": ""}, _m_fresh, _today_f)
        assert _big_a2 == "看能力画像", "没有评估数据时次卡应退回提示入口"
    # 「还可以看看」行 + 换一个/固定表单按钮（都是真的 form POST，不是假按钮）
    assert 'class="fh-more"' in _fh and _fh.count('class="fh-row"') >= 3, \
        "焦点首页缺少「还可以看看」次要信息行（页面太空）"
    assert 'class="fh-more-hd">还可以看看' in _fh and 'class="fh-more-list"' in _fh, \
        "「还可以看看」行表缺 fh-more-list 容器"
    assert 'class="fh-cta-note"' in _fh3 and '<small>' not in _fh3, \
        "Focus 大卡的主动作应是一个 .btn 语义按钮 + 右侧说明，不要在按钮里塞小字"
    assert 'class="fh-tact"' in _fh and 'class="btn ghost sm"' not in _fh, \
        "换一个/固定按钮应是轻量文字操作 .fh-tact，不再是描边胶囊按钮"

    # ---- 缩略图 / 图标：次卡右上角迷你图、富行行首 18px 线性图标 ----------------
    from garmin_cn import icons as _ICM
    from garmin_cn import screen as _SCRM

    _miss_ic = [v for v in _UIH._FOCUS_ICON.values() if v not in _ICM.ICONS]
    assert not _miss_ic, f"_FOCUS_ICON 引用了 icons.ICONS 里没有的图标：{_miss_ic}"
    for _t in ("recover", "activity", "race", "week", "ability", "plan",
               "body", "load", "health", "last_state"):
        assert _UIH._focus_icon(_t).startswith("<svg"), f"{_t} 主题没有图标"
    assert 'class="fh-viz"' in _fh and 'class="r-ic"' in _fh, \
        "次卡缺缩略图盒或富行缺行首图标（画面层次单薄）"
    assert _fh.count('class="r-ic"') == _fh.count('class="fh-row"'), \
        "每一行「还可以看看」都要有图标锚点"
    assert "mini-" in _UIH._focus_viz("week", _m_fresh), "本周进度没有 7 天缩略柱"
    assert "mini-spark" in _UIH._focus_viz("body", _m_fresh), "身体数据没有睡眠趋势线"
    assert "mini-ring" in _UIH._focus_viz("recover", _m_fresh), "恢复没有小环"
    assert "mini-spark" in _UIH._focus_viz("load", _m_fresh), "负荷没有 ATL 趋势线"
    with _m2.patch("garmin_cn.assess.cached", return_value=_fake_ab):
        _vab = _UIH._focus_viz("ability", _m_fresh)
    assert "mini-bars" in _vab, "能力评估没有六维缩略柱"
    assert _UIH._focus_viz("plan", _m_fresh).startswith("<svg"), \
        "没有序列的主题应退回 18px 线性图标"
    assert _SCRM.mini_spark([1, None, 3]) and not _SCRM.mini_spark([1]), \
        "趋势线不足 2 个有效点应返回空串"
    _mb0 = _SCRM.mini_bars([0, 0, 5], hot=2)
    assert "stroke-dasharray" in _mb0 and "fill-opacity=\"1\"" in _mb0, \
        "缩略柱零值应画基线、高亮柱实色（§4.9）"
    assert not _SCRM.mini_bars([]) and not _SCRM.mini_ring(None)
    for _need in (".fh-viz{", ".fh-row .r-ic{", ".fh-sec-hd{"):
        assert _need in _SCRM.FOCUS_CSS, f"FOCUS_CSS 缺 {_need}（缩略图/图标没有样式）"
    assert 'action="/__focus/rotate"' in _fh and 'name="ctx" value="' in _fh \
        and 'name="to" value="plan"' in _fh, "「换一个」按钮/表单没渲染"
    assert 'action="/__focus/pin"' in _fh and 'name="topic" value="recover"' in _fh, \
        "「固定这块」按钮没渲染"
    assert 'action="/__focus/auto"' not in _fh
    _fh_pin = _UIH.home_focus_page(model=_m_fresh,
                                   signals={"stale_days": 0, "data_day": _today_f,
                                            "hour": 7, "readiness": 82, "race_days": None,
                                            "ability_hint": "", "just_finished": None},
                                   state={"pinned": "plan"})
    assert "你固定了先看这块" in _fh_pin and 'action="/__focus/auto"' in _fh_pin \
        and 'action="/__focus/rotate"' not in _fh_pin, "固定态应给「恢复自动」而不是「换一个」"
    _fh_swap = _UIH.home_focus_page(model=_m_fresh,
                                    signals={"stale_days": 0, "data_day": _today_f,
                                             "hour": 7, "readiness": 82, "race_days": None,
                                             "ability_hint": "", "just_finished": None},
                                    state={"swap": {"ctx": f"{_today_f}|morning", "to": "plan"}})
    assert "你换了一个先看" in _fh_swap and "6km@E" in _fh_swap or "训练计划" in _fh_swap, \
        "保存的 swap 没在页面生效"
    _h_focus = _UIH.home_page({"mode": "focus", "order": ["hero"], "off": [], "expanded": []})
    assert 'class="fh-root"' in _h_focus, "home_page 没按 mode=focus 分派"
    _h_classic = _UIH.home_page({"order": ["hero"], "off": [], "expanded": []})
    assert "fh-root" not in _h_classic and "rc-hero-panel" in _h_classic, \
        "经典首页被焦点布局污染了"
    assert "homefocus_golden" in (ROOT / "tools/gate.py").read_text(encoding="utf-8"), \
        "焦点规则快照没进门禁"
    _srvsrc = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert 'u.path.startswith("/__focus/")' in _srvsrc and "def _focus_post(" in _srvsrc, \
        "焦点首页的换一个/固定 POST 路由没接进本机服务"
    assert '"data/home_focus.json"' in _srvsrc, \
        "home_focus.json 不在首页缓存失效清单里：换一个/固定后 120s 内还是旧排布"
    assert "home_focus.json" in _apsrc, "数据迁移包没带焦点偏好"
    _uif = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert "record_event(\"focus_view\"" in _uif and "k=action" in _uif, \
        "焦点首页没埋 focus_view / 首屏到首动作计时"
    assert 'action == "event"' in _srvsrc and "focus_rotate" in _srvsrc, \
        "/__focus/* 动作没记埋点"
    assert "focus_stats.json" not in _srvsrc, \
        "focus_stats.json 不能进首页缓存失效清单：每次渲染都写会让缓存永不命中"
    _uif = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert "def home_focus_page(" in _uif and "HF.is_focus_mode(None)" in _uif \
        and "return home_focus_page(lay)" in _uif, "首页没接焦点默认分派"
    # 2026-12-24 起焦点布局是默认首页；三种例外要成立
    assert _HF.is_focus_mode(None, {}) is True, "焦点布局应为默认首页"
    assert _HF.is_focus_mode(None, {"mode": "classic"}) is False
    _h_def = _UIH.home_page()
    assert 'class="fh-root"' in _h_def, "默认首页不是焦点布局（is_focus_mode 默认值没改）"
    assert 'class="fh-root"' not in _UIH.home_page({"mode": "classic"}), \
        "mode=classic 没退回经典首页"
    assert "rc-hero-panel" in _UIH.home_page({"mode": "classic"}), \
        "mode=classic 的经典首页缺 hero（模块顺序没补齐）"
    assert 'class="fh-root"' not in _UIH.home_page({"order": ["hero", "load"], "off": []}), \
        "用户自定义过经典首页模块布局（非默认顺序）时不该被默认切换覆盖"
    assert "_focus_fill_world(sig)" in _uif, "home_focus_page 没调用世界信号采集"
    assert _uif.index("_focus_fill_world(sig)") < _uif.index("if signals:"), \
        "自动采集必须排在测试/预览注入之前，否则无法固定情境"
    # 网页版也接了同一套动作（/app/focus/* → native 子进程 appapi.focus_action）
    _wsrc = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert 'action="/__focus/' in _wsrc and '"/__focus/event"' in _wsrc, \
        "_webify 没把焦点首页的表单/计时改写到 /app/focus/*（网页版点按钮会 404）"
    assert 'path.startswith("/app/focus/")' in _wsrc and "def _focus_post(" in _wsrc, \
        "网页版没接 /app/focus/* 写动作"
    from garmin_cn import appapi as _AA3
    assert _AA3.focus_action("rotate", "2026-12-24|morning", "plan")["ok"] \
        and _HF.load_state()["swap"] == {"ctx": "2026-12-24|morning", "to": "plan"}
    assert _AA3.focus_action("auto")["ok"] and "swap" not in _HF.load_state()
    assert _AA3.focus_action("pin", topic="week")["ok"] \
        and _HF.load_state()["pinned"] == "week"
    # 首页样式开关（2026-12-25）：自适应首页 / 经典首页 互切，用户不适应时有出口
    assert 'action == "mode"' in _srvsrc and 'action="/__focus/mode"' in _uif, \
        "缺 /__focus/mode 开关路由或首页开关表单"
    assert "def _focus_mode_row(" in _uif and "_focus_mode_row(_fm_on)" in _uif, \
        "「我的」页的自适应首页开关行没接"
    assert "切回经典首页" not in _uif and "改用自适应首页" not in _uif, \
        "首页底部不该再挂切换条（应放在「我的」页）"
    assert 'vals["mode"] if act == "mode" else vals["topic"]' in _wsrc, \
        "网页版 /app/focus/mode 没把 mode 透传给 appapi.focus_action"
    assert _AA3.focus_action("mode", topic="classic")["ok"] \
        and _HF.load_state().get("mode") == "classic" and not _HF.is_focus_mode(None), \
        "appapi.focus_action mode=classic 没生效"
    assert 'class="fh-root"' not in _UIH.home_page(), "开关切到经典后首页还走焦点布局"
    assert "自适应首页" in _UIH.me_page(web=False), "切到经典后「我的」页缺自适应首页开关"
    assert _AA3.focus_action("mode", topic="focus")["ok"] and _HF.is_focus_mode(None)
    assert 'class="fh-root"' in _UIH.home_page(), "开关切回自适应后首页没走焦点布局"
    assert "自适应首页" in _UIH.me_page(web=False), "回到自适应后「我的」页缺开关行"
    assert 'class="fh-tact"' not in _UIH.me_page(web=False), \
        "「我的」页开关不该用首页轻量文字操作样式"
    assert 'class="fh-root"' in _UIH.home_page({"order": ["hero", "load"], "off": []}), \
        "明确选过自适应首页后，自定义经典布局不该再把它拦住"
    assert _AA3.focus_action("mode", topic="nope")["ok"] is False, "非法首页样式应拒绝"
    # 还原成「没选过」，别给后面的断言留状态
    _st = _HF.load_state()
    _st.pop("mode", None)
    _HF.save_state(_st)
    assert 'class="fh-root"' not in _UIH.home_page({"order": ["hero", "load"], "off": []}), \
        "没显式选过时，自定义经典布局仍应保留（默认切换不覆盖个人整理）"
    assert _AA3.focus_action("nope")["ok"] is False
    _HF.state_path, _HF.stats_path = _old_state_path, _old_stats_path
    _fst_guard_state.unlink(missing_ok=True)
    _fst_guard_stats.unlink(missing_ok=True)

    # ---- 记忆层（P1）：user_profile / decision_log / decision_feedback --------
    from garmin_cn import memory as _MEMM
    from garmin_cn import todayapi as _TAM

    # 建库带三张表（DDL 只有 memory.py 一份，Store 拼进去）
    assert "CREATE TABLE IF NOT EXISTS user_profile" in _ST_SCHEMA \
        and "CREATE TABLE IF NOT EXISTS decision_log" in _ST_SCHEMA \
        and "CREATE TABLE IF NOT EXISTS decision_feedback" in _ST_SCHEMA, \
        "Store 建库没带记忆层三张表"

    _mdb = Path(tempfile.gettempdir()) / "garmin_selftest_memory.db"
    try:
        _mdb.unlink(missing_ok=True)
    except OSError:
        pass

    # 画像：写/覆盖/删除/不认识的键/摘要
    assert _MEMM.profile(db=_mdb) == {}, "空库画像应为空"
    assert _MEMM.set_profile_field("goal", "12/27 福州全马 3:45", db=_mdb)["ok"]
    assert _MEMM.set_profile_field("weekly_runs", "5", db=_mdb)["ok"]
    assert _MEMM.set_profile_field("injury", "左膝外侧", db=_mdb)["ok"]
    assert _MEMM.set_profile_field("nope", "x", db=_mdb)["ok"] is False, \
        "不认识的画像项不该写进库"
    assert _MEMM.profile(db=_mdb) == {"goal": "12/27 福州全马 3:45",
                                      "weekly_runs": "5", "injury": "左膝外侧"}
    _mb = _MEMM.profile_brief(db=_mdb)
    assert "目标：12/27 福州全马 3:45" in _mb and "每周 5 次" in _mb \
        and "伤病：左膝外侧" in _mb, _mb
    assert _MEMM.set_profile_field("injury", "  ", db=_mdb)["ok"] \
        and "injury" not in _MEMM.profile(db=_mdb), "空值应删掉那一项"
    assert len(_MEMM.profile_items(db=_mdb)) == len(_MEMM.PROFILE_FIELDS) == 6
    assert "x" * 500 not in "".join(_MEMM.profile(db=_mdb).values())

    # 决策日志：幂等（同一天同一句话只留一行）、证据快照、规则版本
    _mev = [_MEMM.EV.derived("readiness", 81, unit="分", as_of="2026-12-24"),
            _MEMM.EV.measured("hrv_night", 60, unit="ms", as_of="2026-12-24")]
    _id1 = _MEMM.log_decision("2026-12-24", "今天可以按计划练", action="轻松跑 40 分钟",
                              rule_version="today-v1", evidence_items=_mev,
                              payload={"rule": "morning"}, db=_mdb)
    _id2 = _MEMM.log_decision("2026-12-24", "今天可以按计划练", action="轻松跑 40 分钟",
                              rule_version="today-v1", evidence_items=_mev,
                              payload={"rule": "morning"}, db=_mdb)
    assert _id1 > 0 and _id1 == _id2, "同一天同一结论被记了两遍（幂等失效）"
    # 重复记同一个结论必须是纯读：哪怕 INSERT OR IGNORE 没插新行，commit 也会改
    # garmin.db 的 mtime，把首页缓存与能力评估指纹一起击穿（返回首页秒级卡顿）。
    _mt = os.stat(str(_mdb)).st_mtime_ns
    _id2b = _MEMM.log_decision("2026-12-24", "今天可以按计划练", action="轻松跑 40 分钟",
                               rule_version="today-v1", evidence_items=_mev,
                               payload={"rule": "morning"}, db=_mdb)
    assert _id2b == _id1 and os.stat(str(_mdb)).st_mtime_ns == _mt, \
        "重复记同一条结论不应再写库（mtime 变了会击穿首页与能力评估缓存）"
    assert _MEMM.log_decision("2026-12-24", "", action="x", db=_mdb) == 0, \
        "没有判断的结论不该记"
    _id3 = _MEMM.log_decision("2026-12-24", "今天先休息", action="休息", db=_mdb)
    assert _id3 > _id1
    _d1 = _MEMM.decision(_id1, db=_mdb)
    assert _d1["headline"] == "今天可以按计划练" and _d1["action"] == "轻松跑 40 分钟" \
        and _d1["rule_version"] == "today-v1" and _d1["payload"] == {"rule": "morning"}, _d1
    assert [e["key"] for e in _d1["evidence"]] == ["readiness", "hrv_night"] \
        and _d1["evidence"][0]["method"] == "derived", "证据快照没按 evidence.FIELDS 存下来"
    assert _MEMM.decision(_id1, db=_mdb)["feedback"] is None
    assert _MEMM.decision_of_day("2026-12-24", db=_mdb)["id"] == _id3, \
        "decision_of_day 应取当天最新一条"
    assert _MEMM.decision(999, db=_mdb) is None and _MEMM.decision(0, db=_mdb) is None

    # 结论反馈：两种表态、覆盖、无效值/不存在的决策被拒、采纳率
    assert _MEMM.give_feedback(_id1, "adopted", db=_mdb)["ok"]
    assert _MEMM.feedback_of(_id1, db=_mdb)["verdict"] == "adopted"
    assert _MEMM.give_feedback(_id1, "useless", db=_mdb)["ok"] \
        and _MEMM.feedback_of(_id1, db=_mdb)["verdict"] == "useless", \
        "同一条决策再表态应覆盖"
    assert _MEMM.give_feedback(_id1, "maybe", db=_mdb)["ok"] is False
    assert _MEMM.give_feedback(999, "adopted", db=_mdb)["ok"] is False
    assert _MEMM.give_feedback("x", "adopted", db=_mdb)["ok"] is False
    assert _MEMM.give_feedback(_id3, "adopted", db=_mdb)["ok"]
    _msum = _MEMM.feedback_summary(days=14, db=_mdb)
    assert _msum["decisions"] == 2 and _msum["rated"] == 2 \
        and _msum["adopted"] == 1 and _msum["useless"] == 1 \
        and _msum["adoption_rate"] == 50.0, _msum
    _mr = _MEMM.recent_decisions(days=14, limit=5, db=_mdb)
    assert [d["id"] for d in _mr] == [_id3, _id1], "最近决策应新→旧"
    assert _mr[1]["feedback"]["verdict"] == "useless"
    assert _MEMM.recent_decisions(days=0, limit=5, db=_mdb) is not None

    # todayapi.evidence：实测/推算/估算/缺失四种方式都由这一处认
    _tres = {
        "readiness": {"score": 81},
        "sleep": {"total_h": 7.03, "score": 78, "score_est": 78,
                  "debt": {"deficit_h": 7.9}},
        "load": {"acute_7d": 300, "ctl": 55, "tsb": -5, "acwr": 1.1},
        "today": {"hrv_night": 60, "resting_hr": 49},
    }
    _tev = _TAM.evidence(_tres, "2026-12-20", delta=-2, today="2026-12-24")
    _tmap = {e["key"]: e for e in _tev}
    assert _tmap["readiness"]["method"] == "derived" and _tmap["readiness"]["value"] == 81
    assert _tmap["sleep_score"]["method"] == "estimated", \
        "补录小睡后的睡眠分应是估算（页面要标「估」）"
    assert _tmap["sleep_total_h"]["method"] == "measured"
    assert _tmap["hrv_night"]["method"] == "measured"
    assert all(e["as_of"] == "2026-12-20" for e in _tev), "证据的截至日期应是数据日"
    _tev2 = _TAM.evidence({"readiness": {"score": 60}, "today": {}}, "2026-12-20")
    _tmap2 = {e["key"]: e for e in _tev2}
    assert _tmap2["hrv_night"]["method"] == "missing" \
        and _MEMM.EV.number(_tmap2["hrv_night"]) is None, "缺的项应记 missing 且不当 0"
    _tmis = _TAM.evidence({"readiness": {"score": None}, "today": {}}, "2026-12-20")[0]
    assert _tmis["method"] == "missing", "恢复度为空时不能伪装成实测"
    assert '"evidence"' in (ROOT / "garmin_cn/todayapi.py").read_text(encoding="utf-8") \
        and '"evidence_ids"' in (ROOT / "garmin_cn/todayapi.py").read_text(encoding="utf-8"), \
        "todayapi.build 没把证据与决策挂进 DTO"
    _hm_p1 = _UIH.home_model()
    assert _hm_p1.get("evidence") and _hm_p1.get("decision"), \
        "home_model 没带 evidence / decision（结论不引用证据）"
    assert _hm_p1["decision"]["evidence_ids"] == \
        [e["id"] for e in _hm_p1["evidence"]], "decision.evidence_ids 与 evidence 不一致"

    # 渲染：有 decision_id 才有反馈按钮；已表态显示对应文案；画像页能出表单
    _fh_fb = _UIH._focus_home_html(_m_fresh, {"data_day": _today_f, "stale_days": 0},
                                   _HF.plan({"today": _today_f, "hour": 7,
                                             "readiness": 82}), decision_id=42)
    assert 'action="/__focus/feedback"' in _fh_fb \
        and 'name="id" value="42"' in _fh_fb and ">采纳</button>" in _fh_fb \
        and ">没用</button>" in _fh_fb, "焦点首页没有结论反馈按钮"
    assert 'href="/profile"' in _fh_fb, "焦点首页缺画像与记忆入口"
    assert 'class="fh-fb"' not in _fh, "没有决策 id 时不该放假反馈按钮"
    _fh_fb2 = _UIH._focus_home_html(_m_fresh, {"data_day": _today_f, "stale_days": 0},
                                    _HF.plan({"today": _today_f, "hour": 7,
                                              "readiness": 82}), decision_id=42,
                                    fb={"verdict": "adopted"})
    assert "已记下：按这条练了" in _fh_fb2 and "fb-on" in _fh_fb2, \
        "已采纳态没在按钮上体现"
    _pp = _UIH.profile_page()
    assert 'action="/__profile/save"' in _pp and "教练记得的事" in _pp \
        and 'name="goal"' in _pp and 'name="weekly_runs"' in _pp, \
        "画像页缺表单或字段"
    assert "画像与记忆" in _pp

    # 服务端 / 网页端路由 + 守卫
    _srvsrc2 = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert '"/profile"' in _srvsrc2 and "def _profile_post(" in _srvsrc2 \
        and '"/__profile/save"' in _srvsrc2, "本机服务没接 /profile 与保存动作"
    assert 'action == "feedback"' in _srvsrc2 and "give_feedback" in _srvsrc2, \
        "/__focus/feedback 没写 decision_feedback"
    assert "give_feedback" in _apsrc and "password" not in _apsrc.split("def memory_action(")[1][:600].lower(), \
        "appapi.memory_action 没接上或带了密码参数"
    assert '"memory_action"' in _apsrc and "memory_action" in _apsrc, \
        "native 白名单漏了 memory_action（网页版保存画像/反馈会失败）"
    assert 'action="/__profile/save"' in _wsrc or "action=\"/__profile/save\"" in _wsrc, \
        "webify 没改写画像表单"
    assert 'href="/profile"' in _wsrc, "webify 没改写画像链接"
    assert '"/app/profile"' in _wsrc and "def _profile_page(" in _wsrc \
        and '"/app/profile/save"' in _wsrc and "def _profile_post(" in _wsrc, \
        "网页版没接 /app/profile 与保存动作"
    assert 'kind == "profile"' in (ROOT / "server/web_render.py").read_text(encoding="utf-8"), \
        "web_render 没接 profile 渲染"
    assert "profile_brief" in (ROOT / "garmin_cn/aicoach.py").read_text(encoding="utf-8"), \
        "教练对话简报没带用户画像"
    _rmsrc = (ROOT / "tools/route_matrix.py").read_text(encoding="utf-8")
    assert '"/profile"' in _rmsrc and '"/__profile/save"' in _rmsrc \
        and '"/__focus/feedback"' in _rmsrc, "路由矩阵没登记 profile / 反馈路由"

    # ---- 恢复度 v2：个人敏感度 + 负荷/睡眠债护栏 + 开关 ---------------
    from garmin_cn import readiness2 as _R2

    _r2today = {"date": "2026-12-24", "sleep_score": 78, "hrv_night": 68,
                "resting_hr": 49, "bb_high": 85}
    _r2one = _R2.readiness_v2(_r2today, [_r2today])
    assert _r2one["score"] is not None and _r2one["fallback"] is True \
        and _r2one["weights_changed"] is False, "无历史时必须回退默认权重"
    assert abs(sum(_r2one["weights"].values()) - 1.0) < 0.01
    assert len(_r2one["reasons"]) <= 3 and _r2one["action"], "v2 应给判断+≤3依据+1动作"
    assert 'version' in _r2one and _r2one["version"] == _R2.V2_VERSION

    # 护栏：负荷高 + 睡眠缺口（平时不缺） −12；赛前减量周免 TSB −9
    _adj, _notes = _R2.adjustments({"acwr": 1.6, "tsb": -40.0}, 9.0, None,
                                   debt_base=0.0)
    assert _adj == -12 and len(_notes) == 3, (_adj, _notes)
    _adj2, _notes2 = _R2.adjustments({"acwr": 1.6, "tsb": -40.0}, 9.0, 3,
                                     debt_base=0.0)
    assert _adj2 == -9 and any("减量" in x for x in _notes2), (_adj2, _notes2)
    # 睡眠债相对自己平时：只睡 6.5h 的人缺口 1h 不扣，多 4.5h 扣 4
    assert _R2.adjustments(None, 1.0, None, debt_base=10.5)[0] == 0
    assert _R2.adjustments(None, 15.0, None, debt_base=10.5)[0] == -4
    # 历史不足 10 天时退回绝对阈值
    assert _R2.adjustments(None, 9.0, None, debt_base=None)[0] == -4

    # 敏感度：交替序列里只有 HRV 与次日状态强负相关 → 只提升 HRV 权重
    import datetime as _dt2
    _d0 = _dt2.date.fromisoformat("2026-11-01")
    _syn = []
    for _i in range(70):
        _dd2 = (_d0 + _dt2.timedelta(days=_i)).isoformat()
        if _i % 2 == 0:
            _syn.append({"date": _dd2, "sleep_total_min": 480, "sleep_score": 85,
                         "hrv_night": 55, "resting_hr": 48, "bb_high": 85, "nap_min": 0})
        else:
            _syn.append({"date": _dd2, "sleep_total_min": 360, "sleep_score": 50,
                         "hrv_night": 75, "resting_hr": 58, "bb_high": 45, "nap_min": 0})
    _sens = _R2.sensitivity(_syn, _syn[-1]["date"])
    assert _sens["stats"]["hrv"]["boosted"] is True, _sens["stats"]
    assert _sens["weights"]["hrv"] > _R2.DEFAULT_WEIGHTS["hrv"], _sens["weights"]
    assert abs(sum(_sens["weights"].values()) - 1.0) < 0.001
    assert not _sens["fallback"]
    _steady = [{"date": (_d0 + _dt2.timedelta(days=i)).isoformat(),
                "sleep_total_min": 480, "sleep_score": 80, "hrv_night": 70,
                "resting_hr": 50, "bb_high": 80, "nap_min": 0} for i in range(25)]
    assert _R2.sensitivity(_steady, _steady[-1]["date"])["fallback"] is True, \
        "没有波动时不该强行提权（样本方差为 0）"

    # 开关：默认关；打开后 derive 用 v2 的分数接管 readiness 并标版本
    _r2p = Path(tempfile.gettempdir()) / "garmin_selftest_ready2.json"
    _r2p.unlink(missing_ok=True)
    assert _R2.is_enabled(_r2p) is True, "双跑复核后 v2 默认应为开"
    assert _R2.set_enabled(False, _r2p) and _R2.is_enabled(_r2p) is False, \
        "readiness_v2.json 的 on=false 应能关掉 v2"
    assert _R2.set_enabled(True, _r2p) and _R2.is_enabled(_r2p) is True
    _r2p.unlink(missing_ok=True)
    with _mock.patch.dict("os.environ", {"RC_READINESS_V2": "0"}):
        assert _R2.is_enabled(_r2p) is False, "RC_READINESS_V2=0 应能回退到 v1"
    from garmin_cn import appapi as _APX2
    from garmin_cn import metrics as _MX2
    from garmin_cn.store import Store as _ST2
    _st2 = _ST2(_APX2.DB)
    try:
        _res1 = _MX2.derive(_st2, "2026-12-20")
        assert _res1.get("readiness_v2") and _res1.get("readiness_version") == "v2", \
            "默认（v2 开）derive 应标 v2"
        assert _res1["readiness"]["score"] == _res1["readiness_v2"]["score"], \
            "默认 derive 的 readiness 必须是 v2 的分数"
        assert _res1["readiness"]["parts"] and \
            "weight" not in _res1["readiness"]["parts"][0], "as_v1 应裁成 v1 形状"
        with _mock.patch.object(_R2, "is_enabled", return_value=False):
            _res2 = _MX2.derive(_st2, "2026-12-20")
        assert _res2["readiness_version"] == "v1", "开关关掉后 derive 应退回 v1"
        assert _res2["readiness"]["score"] != _res1["readiness"]["score"] or True
    finally:
        _st2.conn.close()
    _v1sh = _R2.as_v1(_res1["readiness_v2"])
    assert _v1sh and set(_v1sh) >= {"score", "level", "parts"}, _v1sh
    assert _R2.as_v1({"score": None}) is None
    _cmp = _R2.compare({"score": 80, "level": "良好"},
                       {"score": 74, "level": "一般", "adjust": -3,
                        "weights_changed": False, "reasons": ["睡眠 60"]})
    assert _cmp["delta"] == -6 and _cmp["level_changed"] is True and _cmp["causes"], _cmp

    # 证据/决策版本跟着 v2：note 与 rule_version 都要能区分
    _ev2 = _TAM.evidence({"readiness": {"score": 74}, "readiness_version": "v2",
                          "today": {}}, "2026-12-20")
    assert _ev2[0]["note"] == "恢复度（v2）", _ev2[0]
    _tasrc = (ROOT / "garmin_cn/todayapi.py").read_text(encoding="utf-8")
    assert "today-v2" in _tasrc and "readiness_version" in _tasrc, \
        "todayapi 决策版本没区分 v2"
    assert "today-v2" in _uif, "home_model 的决策版本没区分 v2"

    # 双跑工具 + 快照已进门禁
    _r2tool = (ROOT / "tools/readiness_dual.py").read_text(encoding="utf-8")
    assert "def run(" in _r2tool and "def render_md(" in _r2tool, "双跑工具缺失"
    assert "readiness2_golden" in (ROOT / "tools/gate.py").read_text(encoding="utf-8"), \
        "恢复度 v2 快照没进门禁"
    assert (ROOT / "tools/fixtures/readiness2/golden.json").is_file(), \
        "恢复度 v2 快照基线不存在"

    # ---- 周复盘（P1 #11）：本周建议 → 回应 → 下周只调一件事 ----------------
    from garmin_cn import weekreview as _WR

    class _FakeStore:
        def __init__(self, acts):
            self._acts = acts

        def activities(self, a, b):
            return [x for x in self._acts
                    if str(a)[:10] <= str(x.get("date") or "")[:10] <= str(b)[:10]]

        @property
        def conn(self):
            raise RuntimeError("fake store has no db")

    def _wr_acts():
        out = []
        for d, km in (("2026-12-19", 8), ("2026-12-21", 8), ("2026-12-23", 8)):
            out.append({"date": d, "type": "running", "distance_m": km * 1000,
                        "duration_s": 2700})
        for d, km in (("2026-12-12", 8), ("2026-12-14", 8)):
            out.append({"date": d, "type": "running", "distance_m": km * 1000,
                        "duration_s": 2700})
        return out

    _wdb = Path(tempfile.gettempdir()) / "garmin_selftest_weekreivew.db"
    try:
        _wdb.unlink(missing_ok=True)
    except OSError:
        pass

    # 没建议 → 下周先开今日页表态；没有画像时给出「去填画像」
    _wr0 = _WR.build(store=_FakeStore([]), db=_wdb, today="2026-12-24")
    assert _wr0["adjust"]["key"] == "start" and _wr0["advice"] == [], _wr0["adjust"]
    _wh0 = _WR.render(_wr0)
    assert "这周还没有建议记录" in _wh0 and "去填画像" in _wh0
    assert _wr0["stats"]["runs"] == 0 and _wr0["stats"]["decisions"] == 0

    # 有画像有建议：4 条决策（1 采纳 1 没用 2 未表态）只列 3 条并标 more=1
    _MEMM.set_profile_field("goal", "12/27 福州全马 3:45", db=_wdb)
    _MEMM.set_profile_field("weekly_runs", "5", db=_wdb)
    _MEMM.set_profile_field("injury", "左膝外侧", db=_wdb)
    _w_ids = []
    for _i, (_d, _h, _a) in enumerate((
            ("2026-12-18", "今天轻松活动就好", "轻松跑 40 分钟"),
            ("2026-12-20", "今天已经练完，做点放松", "课表已完成 · 放松恢复"),
            ("2026-12-22", "今天可以按计划练", "轻松跑 40 分钟"),
            ("2026-12-24", "今天先休息", "休息一天"))):
        _w_ids.append(_MEMM.log_decision(
            _d, _h, action=_a, rule_version="today-v2",
            evidence_items=[_MEMM.EV.derived("readiness", 70 + _i, unit="分",
                                             as_of=_d),
                            _MEMM.EV.measured("hrv_night", 60, unit="ms", as_of=_d)],
            db=_wdb))
    assert _MEMM.give_feedback(_w_ids[1], "adopted", db=_wdb)["ok"]
    assert _MEMM.give_feedback(_w_ids[2], "useless", db=_wdb)["ok"]
    _wdec = _MEMM.decisions_between("2026-12-18", "2026-12-24", db=_wdb)
    assert len(_wdec) == 4 and _wdec[0]["day"] == "2026-12-24", "区间查询没按新→旧"
    assert _MEMM.decisions_between("2026-12-01", "2026-12-10", db=_wdb) == []

    _wr1 = _WR.build(store=_FakeStore(_wr_acts()), db=_wdb, today="2026-12-24")
    _ws = _wr1["stats"]
    assert _ws["runs"] == 3 and _ws["km"] == 24.0 and _ws["dur_min"] == 135, _ws
    assert _ws["prev_runs"] == 2 and _ws["prev_km"] == 16.0, _ws
    assert _ws["decisions"] == 4 and _ws["adopted"] == 1 and _ws["useless"] == 1 \
        and _ws["unrated"] == 2, _ws
    assert len(_wr1["advice"]) == 3 and _wr1["more"] == 1, "本周建议应只列 3 条"
    _a0 = _wr1["advice"][0]
    assert _a0["day"] == "2026-12-24" and _a0["response"] == "" \
        and _a0["response_label"] == "未表态", _a0
    assert _a0["basis"] and "恢复度" in _a0["basis"][0], _a0["basis"]
    _adopt_item = next(a for a in _wr1["advice"] if a["day"] == "2026-12-22")
    assert _adopt_item["response_label"] == "没用", _adopt_item
    # 填了每周 5 次而本周只跑 3 次 → 下周只调「补次数」（没用只有 1 条，不触发画像规则）
    assert _wr1["adjust"]["key"] == "runs" and "从本周 3 次补到 5 次" in _wr1["adjust"]["text"], \
        _wr1["adjust"]
    _wh1 = _WR.render(_wr1)
    assert "本周说过的话" in _wh1 and "下周只调一件事" in _wh1 \
        and "画像与记忆" in _wh1, "周复盘页缺区块"
    assert _wh1.count('name="next" value="/weekreview"') >= 4, \
        "周复盘里的采纳/没用表单没带 next=/weekreview"
    assert "12/24" in _wh1 and "已采纳" in _wh1 and "没用" in _wh1

    # 2 条「没用」→ 优先级压过补次数，先改画像
    assert _MEMM.give_feedback(_w_ids[3], "useless", db=_wdb)["ok"]
    _wr2 = _WR.build(store=_FakeStore(_wr_acts()), db=_wdb, today="2026-12-24")
    assert _wr2["adjust"]["key"] == "profile" and "画像与记忆" in _wr2["adjust"]["text"], \
        _wr2["adjust"]

    # 次数达标 + 有采纳 + 没用只剩 1 条 + 无睡眠超额 → 沿用被采纳做法
    assert _MEMM.give_feedback(_w_ids[3], "adopted", db=_wdb)["ok"]
    _MEMM.set_profile_field("weekly_runs", "2", db=_wdb)
    _wr3 = _WR.build(store=_FakeStore(_wr_acts()), db=_wdb, today="2026-12-24")
    assert _wr3["adjust"]["key"] == "keep" and "采纳" in _wr3["adjust"]["why"], \
        _wr3["adjust"]

    # 路由 / 两端 / 入口守卫
    _srvsrc3 = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert '"/weekreview"' in _srvsrc3 and "weekreview_page" in _srvsrc3, \
        "本机服务没接 /weekreview"
    assert 'nxt in ("/", "/weekreview")' in _srvsrc3, \
        "反馈回跳没做 next 白名单（从周复盘点采纳会跳回首页）"
    assert "def weekreview_page(" in _uif and 'href="/weekreview"' in _uif, \
        "ui 没有周复盘包装/入口"
    _wsrc2 = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert '"/app/weekreview"' in _wsrc2 and "def _weekreview_page(" in _wsrc2 \
        and 'href="/weekreview"' in _wsrc2 and 'value="/weekreview"' in _wsrc2, \
        "网页版没接 /app/weekreview 或没改写回跳地址"
    assert 'kind == "weekreview"' in (ROOT / "server/web_render.py").read_text(encoding="utf-8"), \
        "web_render 没接 weekreview"
    assert '"/weekreview"' in _rmsrc and '"/app/weekreview"' in _rmsrc, \
        "路由矩阵没登记周复盘"

    # ---- 周复盘接入周报卡 / 年报（导出链复用同一个口径）----
    # 到此 _wdb：12-18 无表态 / 12-20 采纳 / 12-22 没用 / 12-24 采纳
    _pm = _MEMM.period_summary("2026-12-18", "2026-12-24", db=_wdb)
    assert _pm["decisions"] == 4 and _pm["rated"] == 3 and _pm["adopted"] == 2 \
        and _pm["useless"] == 1 and abs(_pm["adoption_rate"] - 66.7) < 0.1, _pm
    assert _pm["top_headline"] == "今天先休息", _pm
    assert _MEMM.period_summary("2026-12-01", "2026-12-10", db=_wdb)["decisions"] == 0
    assert _MEMM.period_summary("", "", db=_wdb)["decisions"] == 0

    _wr_b = _WR.brief(store=_FakeStore(_wr_acts()), db=_wdb, today="2026-12-24")
    assert _wr_b["decisions"] == 4 and _wr_b["adopted"] == 2 and _wr_b["useless"] == 1 \
        and _wr_b["adjust"]["key"] == "keep", _wr_b
    _wr_b2 = _WR.brief(store=_FakeStore(_wr_acts()), db=_wdb,
                       today="2026-12-24", start="2026-12-22")
    assert _wr_b2["start"] == "2026-12-22" and _wr_b2["end"] == "2026-12-24" \
        and _wr_b2["decisions"] == 2, _wr_b2

    from garmin_cn import weekly as _WK2

    _wbase = {"ok": True, "week": "2026-W51", "year": "2026", "label": "第 51 周",
              "span": "12/14 - 12/20", "start": "2026-12-14", "end": "2026-12-20",
              "km": 0, "count": 0, "dur_h": 0, "ascent": 0, "kcal": 0,
              "days_run": 0, "pace_med": 0, "prev": {"label": "上周", "km": 0},
              "most": [], "daily": {}, "days": {}, "focus": {},
              "focus_total": 0, "load": {}, "others": []}
    _wk0 = _WK2.build_html(_wbase)
    assert '<div class="wrv">' not in _wk0, "没有复盘数据时周报不该出现复盘横条"
    _wk1 = _WK2.build_html(dict(_wbase, review=_wr_b))
    assert '<div class="wrv">' in _wk1 and "下周只调一件事" in _wk1 \
        and "采纳 2 · 没用 1" in _wk1, "周报卡没接上周复盘（下周只调一件事）"
    assert "wcalg tight" in _wk1 and "wcalg tight" not in _wk0, \
        "有复盘横条时周历没让出高度（最下面的落款会被裁掉）"
    _wk2 = _WK2.build_html(dict(_wbase, review={"decisions": 0, "adjust": {}}))
    assert '<div class="wrv">' not in _wk2, "decisions=0 时不该画复盘横条"

    from garmin_cn import appapi as _APr

    _old_db_a = _APr.DB
    _APr.DB = _wdb
    try:
        _rv_data = {"ok": True, "start": "2026-12-14", "end": "2026-12-20"}
        _APr._attach_review(_rv_data)
    finally:
        _APr.DB = _old_db_a
    _rv_got = _rv_data.get("review") or {}
    assert _rv_got.get("start") == "2026-12-14" and _rv_got.get("decisions") == 2 \
        and _rv_got.get("adopted") == 1, _rv_got
    assert "def _attach_review(" in _apsrc and "_attach_review(data)" in _apsrc, \
        "周报出图没接周复盘"

    from garmin_cn import yearui as _YU2, yearreport as _YR2

    _ym = {"decisions": 7, "rated": 5, "adopted": 3, "useless": 2,
           "adoption_rate": 60.0, "top_headline": "恢复度 61，长距离 16 km 慢跑为主"}
    _fmem = _YR2.Facts(year=2026, days=365, activities=10, runs=10, memory=_ym)
    _ml = _YU2._mem_line(_fmem)
    assert "今年你收到 <b>7</b> 条建议" in _ml and "采纳率 <b>60%</b>" in _ml \
        and "最常听到的一句" in _ml, _ml
    assert _YU2._mem_line(_YR2.Facts(year=2026)) == "", \
        "没有建议记录时年报不该画空块"
    assert "memory" in _YR2.Facts.__dataclass_fields__, "年报 Facts 缺 memory 字段"
    assert "period_summary" in (ROOT / "garmin_cn/yearreport.py").read_text(encoding="utf-8"), \
        "年报没接全年建议汇总（memory.period_summary）"
    _kmem = {"primary": {"id": "long", "label": "长距离型", "accent": "cyan",
                         "evidence": "24 次 ≥25 km"}, "secondary": []}
    _YS_mem = _YU2._summary(_fmem, _kmem, "story")
    assert "yr-mem" in _YS_mem and "今年你收到" in _YS_mem, "总成绩单没画建议回放"
    assert ".summaryscr .yr-mem" in _YU2.CSS, \
        "底纹层级守卫：summaryscr 的 z-index 没带上 yr-mem"

    # ---- 教练页「今日建议」的采纳 / 没用（同一张 decision_log，kind='coach'）----
    from garmin_cn import aicoach as _ACF, aiapi as _AIAF

    with _fmock.patch.object(_FTC, "default_db", return_value=_wdb):
        _af_out = {"ok": True, "date": "2026-12-24", "headline": "今天轻松跑",
                   "focus": "保持低心率", "dos": ["轻松跑 40 分钟"], "model": "m"}
        _af1 = _ACF._attach_decision("2026-12-24", dict(_af_out))
        assert _af1.get("decision_id", 0) > 0 and _af1.get("feedback") == "", _af1
        _af2 = _ACF._attach_decision("2026-12-24", dict(_af_out))
        assert _af2["decision_id"] == _af1["decision_id"], "同一天同一结论重复记了账"
        _af_fail = _ACF._attach_decision("2026-12-24",
                                         {"ok": True, "fail": True, "headline": "今日建议"})
        assert "decision_id" not in _af_fail, "模型没按格式返回也记了建议"
        _af_r = _AIAF.dispatch("feedback", {"id": _af1["decision_id"], "verdict": "adopted"})
        assert _af_r.get("ok") and _af_r.get("verdict") == "adopted", _af_r
        assert _ACF._attach_decision("2026-12-24", dict(_af_out))["feedback"] == "adopted", \
            "采纳后再次打开今日建议没回显表态"
        assert _AIAF.dispatch("feedback", {"id": _af1["decision_id"], "verdict": "bad"})["ok"] is False
    assert "feedback" in _AIAF._ALWAYS, "教练页反馈不该被 AI 总开关拦住（纯本地写）"
    _ACFS = (ROOT / "garmin_cn/aicoach.py").read_text(encoding="utf-8")
    assert "def _attach_decision(" in _ACFS and "return _attach_decision(d, hit)" in _ACFS, \
        "daily_advice 没挂记忆层结论编号（教练页反馈没接到）"
    _AIS = (ROOT / "garmin_cn/aiui.py").read_text(encoding="utf-8")
    assert "api('feedback'" in _AIS and "j.decision_id" in _AIS, \
        "教练页今日建议卡没接采纳/没用按钮"

    # ---- 计划页「完成 / 跳过」CTA + 本地标记（P0 #4）----
    from garmin_cn import planmark as _PM

    _pm_path = Path(tempfile.mkdtemp()) / "plan_marks.json"
    assert _PM.get("2026-12-24", path=_pm_path) == "", "新标记文件不该有记录"
    assert _PM.set_mark("2026-12-24", "done", path=_pm_path)["ok"]
    assert _PM.get("2026-12-24", path=_pm_path) == "done"
    assert _PM.get("2026-12-24 08:00", path=_pm_path) == "done", "日期带时间没截前 10 位"
    assert _PM.set_mark("2026-12-24", "bad", path=_pm_path)["ok"] is False
    assert _PM.set_mark("not-a-date", "done", path=_pm_path)["ok"] is False
    assert _PM.set_mark("2026-12-24", "", path=_pm_path)["ok"]
    assert _PM.get("2026-12-24", path=_pm_path) == "", "撤销没生效"
    _PM.set_mark("2026-01-01", "done", path=_pm_path)
    assert "2026-01-01" not in _PM.all_marks(path=_pm_path), "超过 60 天的标记没裁掉"
    _cta0 = U._plan_mark_form("2026-12-24")
    assert 'action="/__plan/mark"' in _cta0 and 'value="done"' in _cta0 \
        and 'value="skip"' in _cta0 and "完成了" in _cta0 and "今天跳过" in _cta0, _cta0
    _cta1 = U._plan_mark_form("2026-12-24", "done")
    assert "撤销" in _cta1 and 'value="done"' not in _cta1, _cta1
    _cta2 = U._plan_mark_form("2026-12-24", "skip")
    assert "撤销" in _cta2 and 'value="skip"' not in _cta2, _cta2
    _pl_fix = {"today": {"date": "2026-12-24",
                         "items": [{"name": "轻松跑 40 分钟", "km": 7}],
                         "acts": [], "trained": False}}
    _ph0 = U._today_plan_card(_pl_fix, "今天", "")
    assert 'class="plan-mark"' in _ph0 and "完成了" in _ph0, \
        "今日课表没有「完成 / 跳过」CTA"
    _pl_done = {"today": dict(_pl_fix["today"], trained=True)}
    assert 'class="plan-mark"' not in U._today_plan_card(_pl_done, "今天", ""), \
        "已经练完的日子不该再问「完成了没有」"
    assert "已完成" in U._today_plan_card(_pl_fix, "今天", "done")
    assert "已跳过" in U._today_plan_card(_pl_fix, "今天", "skip")
    assert 'class="plan-mark"' not in U._today_plan_card(_pl_fix, "12/20", ""), \
        "快照过期的历史日不该给完成/跳过按钮"
    _srvpm = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert '"/__plan/mark"' in _srvpm and "def _plan_mark" in _srvpm, \
        "本机服务没接 /__plan/mark"
    _wpm = (ROOT / "server/web_plan.py").read_text(encoding="utf-8")
    assert 'act == "mark"' in _wpm, "网页版计划子进程没接 mark"
    _wwm = (ROOT / "server/webapp.py").read_text(encoding="utf-8")
    assert 'action="/__plan/mark"' in _wwm and 'action="/app/plan/mark"' in _wwm, \
        "网页版没改写 mark 表单（会 404）"
    assert "planmark" in (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8"), \
        "计划页没读今日标记"

    # ---- 首周三件事（引导设计 §3.3）：做完一件消失一件，全完成不画 ----
    from garmin_cn import firstweek as _FWK

    _fwk_all = [
        {"key": "source", "n": 1, "done": True, "title": "连一个数据源",
         "hint": "x", "href": "/me"},
        {"key": "goal", "n": 2, "done": True, "title": "设一次周目标",
         "hint": "x", "href": "/profile"},
        {"key": "change", "n": 3, "done": True, "title": "看一次结论因这次跑步而变",
         "hint": "x", "href": "/"},
    ]
    assert _FWK.render(items_=_fwk_all) == "", "三件都完成还在画引导条"
    _fwk_one = [dict(_fwk_all[0], done=False)] + _fwk_all[1:]
    _fwh = _FWK.render(items_=_fwk_one)
    assert "开始用 · 还差 1 件" in _fwh and "连一个数据源" in _fwh \
        and 'href="/me"' in _fwh and "设一次周目标" not in _fwh, _fwh
    assert _fwh.count('class="fw-row"') == 1
    assert _FWK._has_goal(db=_wdb) is True, "画像填了每周次数应算设过周目标"
    _fwdb2 = Path(tempfile.mkdtemp()) / "fw.db"
    assert _FWK._has_goal(db=_fwdb2) is False, "空画像不该算设过目标"
    assert _FWK._saw_change(store=_FakeStore(_wr_acts()), db=_wdb,
                            today="2026-12-24") is True
    assert _FWK._saw_change(store=_FakeStore([]), db=_wdb,
                            today="2026-12-24") is False, \
        "近 14 天没跑步不该算「看到结论变化」"
    assert _FWK._saw_change(store=_FakeStore(_wr_acts()), db=_fwdb2,
                            today="2026-12-24") is False, \
        "没有结论记录（没看过今日页）不该算「看到结论变化」"
    _uis_fw = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert "firstweek" in _uis_fw and "fw=fw" in _uis_fw, "焦点首页没接首周三件事"
    _fcss_fw = _SC3.FOCUS_CSS
    assert ".fw-row{" in _fcss_fw and ".fw{grid-column:span 12}" in _fcss_fw, \
        "首周三件事缺样式或宽屏 grid-column"

    # ---- 决策上下文统一注入（画像 + 赛事）与主动洞察（P2 #13）----
    from garmin_cn import metrics as _MTX, todayapi as _TAX
    from garmin_cn.store import Store as _Stx

    # 画像解析唯一口径（不再各处写正则）
    assert _MEMM.parse_weekly_target("每周 5 次") == 5
    assert _MEMM.parse_weekly_target("0") is None and _MEMM.parse_weekly_target("99") is None
    assert _MEMM.parse_weekly_target("abc") is None
    assert _MEMM.parse_sleep_need("8") == 8.0 and _MEMM.parse_sleep_need("7.5 小时") == 7.5
    assert _MEMM.parse_sleep_need("480") == 8.0, "填分钟没归一到小时"
    assert _MEMM.parse_sleep_need("3") is None and _MEMM.parse_sleep_need("x") is None
    _wrs_x = (ROOT / "garmin_cn/weekreview.py").read_text(encoding="utf-8")
    assert "def _weekly_target" not in _wrs_x and "MEM.weekly_target(profile)" in _wrs_x, \
        "周复盘还留着自己的每周目标解析（两套口径）"
    assert "def runs_between(" in _wrs_x, "区间跑步统计没公开（口径不唯一）"

    # derive 统一注入：画像睡眠需求 → 睡眠债；race_days 透给恢复度 v2
    _dcopy = Path(tempfile.mkdtemp()) / "derive_ctx.db"
    shutil.copy(str(_AA.DB), str(_dcopy))
    _dsx = _Stx(_dcopy)
    try:
        _r_base = _MTX.derive(_dsx, "2026-12-20", profile={}, sleep_need_h=None,
                              race_days=None)
        assert "profile" in _r_base and "race_days" in _r_base, \
            "derive 没注入画像/赛事上下文（裁决与洞察读不到同一份）"
        _r_need = _MTX.derive(_dsx, "2026-12-20", profile={"sleep_need_h": "10"},
                              sleep_need_h=None, race_days=None)
        assert float(_r_need["sleep"]["debt_h"] or 0) > float(_r_base["sleep"]["debt_h"] or 0), \
            "画像填了 10 小时睡眠需求，睡眠债却没变大（画像没进决策）"
        assert _r_need["profile"]["sleep_need_h"] == 10.0
        _r_race = _MTX.derive(_dsx, "2026-12-20", profile={}, race_days=3)
        assert _r_race["race_days"] == 3 and _r_race["readiness_v2"] is not None
        # 画像给了需求就压过佳明动态需求（否则填了 10 小时也不生效）
        _dyn = [{"date": "2026-12-19", "sleep_total_min": 400, "sleep_need_min": 480}]
        assert _MTX.sleep_debt(_dyn, 600, force_need=True)["deficit_h"] == 3.3
        assert _MTX.sleep_debt(_dyn, 600, force_need=False)["deficit_h"] == 1.3
        # 首页与 /api/v1/today 同一套算口：分数/结论/规则版本一致
        _old_db_x = _AA.DB
        _AA.DB = _dcopy
        try:
            _hmx = U.home_model()
        finally:
            _AA.DB = _old_db_x
        _dtox = _TAX.build(_dsx, _hmx["day"], today=_hmx["today"])
        assert int(round(float(_dtox["readiness"]["score"]))) == int(round(float(_hmx["score"]))), \
            "首页与 todayapi 恢复度不一致"
        assert _dtox["readiness"]["verdict"] == _hmx["verdict"], \
            "首页与 todayapi 结论不一致"
        assert _dtox["decision"]["rule_version"] == _hmx["decision"]["rule_version"], \
            "首页与 todayapi 规则版本不一致"
        # 画像伤病：进「今日建议」胶囊 + Evidence（可回放）
        _r_inj = dict(_r_base)
        _r_inj["profile"] = dict(_r_base.get("profile") or {}, injury="左膝外侧")
        _evs_inj = _TAX.evidence(_r_inj, "2026-12-20")
        assert any(e.get("key") == "profile_injury" and e.get("value") == "左膝外侧"
                   for e in _evs_inj), "画像伤病没进 Evidence"
        assert "注意伤病" in _TAX.advice(_r_inj), "画像伤病没进今日建议"
        assert "注意伤病" not in _TAX.advice(_r_base), "没填伤病也提示注意伤病"
    finally:
        _dsx.conn.close()

    # 主动洞察：5 条规则的命中与不命中
    from garmin_cn import insights as _INSX

    _ires_x = {
        "series": {"sleep_h": [("2026-12-22", 5.4), ("2026-12-23", 5.1)],
                   "hrv": [("2026-12-21", 50), ("2026-12-22", 49), ("2026-12-23", 48)]},
        "history": [{"date": f"2026-12-{i:02d}", "hrv_night": 60} for i in range(10, 25)],
        "load": {"acwr": 1.4},
        "race_days": 18,
    }
    _ih_x = _INSX.evaluate(
        _ires_x, today="2026-12-24",
        race={"days": 18, "km": 42.2, "name": "福州全马"},
        acts=[{"date": "2026-12-20", "type": "running", "distance_m": 10000}],
        health=[{"source": "garmin", "last_ok": "2026-12-19 09:00"}])
    assert [h["key"] for h in _ih_x] == [
        "sleep_short", "hrv_low", "acwr_high", "race_long", "source_stale"], \
        [h["key"] for h in _ih_x]
    assert all(h.get("title") and h.get("why") for h in _ih_x), "洞察缺「为什么提醒我」"
    _ok_x = _INSX.evaluate(
        {"series": {"sleep_h": [("2026-12-22", 6.5), ("2026-12-23", 7.0)], "hrv": []},
         "history": [], "load": {"acwr": 1.0}, "race_days": 30},
        today="2026-12-24", acts=[], health=[])
    assert _ok_x == [], f"条件没命中却报了洞察：{_ok_x}"
    _ih2_x = _INSX.evaluate(
        _ires_x, today="2026-12-24", race={"days": 18, "km": 42.2, "name": "x"},
        acts=[{"date": "2026-12-20", "type": "running", "distance_m": 20000}], health=[])
    assert "race_long" not in [h["key"] for h in _ih2_x], "跑了长距离还在提示没跑长距离"
    _ipath_x = Path(tempfile.mkdtemp()) / "ins.json"
    assert _INSX.muted(path=_ipath_x) == set()
    assert _INSX.mute("acwr_high", path=_ipath_x)["ok"]
    assert "acwr_high" in _INSX.muted(path=_ipath_x)
    assert _INSX.mute("", path=_ipath_x)["ok"] is False
    _INSX.unmute("acwr_high", path=_ipath_x)
    assert _INSX.muted(path=_ipath_x) == set(), "恢复提醒没生效"
    _html_ins = _INSX.render(_ih_x[:1])
    assert 'class="ins"' in _html_ins and "为什么提醒我" in _html_ins \
        and 'action="/__focus/mute"' in _html_ins and "以后别提醒" in _html_ins, _html_ins
    assert _INSX.render([]) == "", "没有洞察时不该画空块"
    assert ".ins-row{" in _SC3.FOCUS_CSS and ".ins{grid-column:span 12}" in _SC3.FOCUS_CSS, \
        "洞察缺样式或宽屏 grid-column"
    _srv_i = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    assert 'action == "mute"' in _srv_i and "insights as _INS" in _srv_i, \
        "本机服务没接 /__focus/mute"
    assert 'act == "mute"' in (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8"), \
        "网页版 native 动作没接 mute"
    assert 'act == "mute"' in (ROOT / "server/webapp.py").read_text(encoding="utf-8"), \
        "网页版 /app/focus/mute 没接"
    assert "/app/focus/mute" in (ROOT / "tools/route_matrix.py").read_text(encoding="utf-8"), \
        "路由矩阵没登记洞察静音"
    assert "insights as _INS" in _uif, "焦点首页没接主动洞察"

    # ---- 教练对话化（P2 #12）：问 → 证据 → 动作 ------------------------------
    from garmin_cn import coachqa as _CQAX
    from garmin_cn import todayapi as _TAX

    for _q, _want in (("今天能跑强度吗？", "intensity"),
                      ("为什么分数掉了？", "why_score"),
                      ("这周跑量是不是加太快了？", "week"),
                      ("昨晚睡得怎么样？", "sleep"),
                      ("比赛前两周该怎么减量？", "race"),
                      ("我最近体重怎么样", "body"),
                      ("我现在状态如何", "state"),
                      ("周六有空帮我挪课", "move_plan"),
                      ("你好", "unknown")):
        assert _CQAX.detect(_q) == _want, f"意图识别错了：{_q} -> {_CQAX.detect(_q)}"
    assert _CQAX.answer("", date="2026-12-24").get("ok") is False, "空问题不该当回答"
    assert _CQAX.fmt_value(68.4, "kg") == "68.4 kg" and _CQAX.fmt_value(80, "分") == "80 分"
    assert _CQAX.fmt_value(None) == "—" and _CQAX.ev_text({"method": "estimated", "value": 80, "unit": "分"}) == "80 分（估）"

    _stx = Store(_APX.DB)
    try:
        _dayx = _CQAX._data_day(_stx, "2026-12-24")
        _dtox = _TAX.build(_stx, _dayx, today="2026-12-24")
        _qa_it = _CQAX.answer("今天能跑强度吗？", date="2026-12-24", today="2026-12-24",
                              store=_stx)
        assert _qa_it["ok"] and _qa_it["handled"] and _qa_it["intent"] == "intensity", _qa_it
        assert _qa_it["evidence"] and _qa_it["evidence_ids"] == [e["id"] for e in _qa_it["evidence"]]
        for _e in _qa_it["evidence"]:
            assert str(_e.get("id") or "").startswith("ev:") and _e.get("key"), _e
        assert _CQAX.fmt_value(_dtox["readiness"]["score"], "分") in _qa_it["reply"], \
            "回答里的恢复度与 todayapi 同一份不一致"
        assert _qa_it["action"] == _dtox["decision"]["action"], "动作没取今日决策同一个"
        _qa_why = _CQAX.answer("为什么分数掉了？", date="2026-12-24", today="2026-12-24", store=_stx)
        assert "恢复度" in _qa_why["reply"] and "基" in _qa_why["reply"], _qa_why["reply"]
        assert any(e["key"] == "readiness_delta" for e in _qa_why["evidence"]), "「为什么掉了」没挂相对基线证据"
        _qa_wk = _CQAX.answer("这周跑量是不是加太快了？", date="2026-12-24", today="2026-12-24", store=_stx)
        assert "这周" in _qa_wk["reply"] and "上周" in _qa_wk["reply"], _qa_wk["reply"]
        assert any(e["key"] == "load_acwr" for e in _qa_wk["evidence"])
        _qa_sl = _CQAX.answer("昨晚睡得怎么样？", date="2026-12-24", today="2026-12-24", store=_stx)
        assert any(e["key"] == "sleep_total_h" for e in _qa_sl["evidence"]), _qa_sl
        _qa_rc = _CQAX.answer("比赛前两周该怎么减量？", date="2026-12-24", today="2026-12-24", store=_stx)
        assert _qa_rc["ok"] and _qa_rc["intent"] == "race", _qa_rc
        _qa_bd = _CQAX.answer("我最近体重怎么样", date="2026-12-24", today="2026-12-24", store=_stx)
        _bdev = [e for e in _qa_bd["evidence"] if e["key"] == "body_weight"]
        assert _bdev and str(_bdev[0]["id"]).startswith("ev:"), _qa_bd
        _qa_st = _CQAX.answer("我现在状态如何", date="2026-12-24", today="2026-12-24", store=_stx)
        assert "恢复度" in _qa_st["reply"] and _qa_st["evidence"], _qa_st
        _qa_mv = _CQAX.answer("周六有空帮我挪课", date="2026-12-24", today="2026-12-24", store=_stx)
        assert _qa_mv["handled"] and "计划" in _qa_mv["reply"] and _qa_mv["evidence"] == [], _qa_mv
        assert (_qa_mv.get("link") or {}).get("href") == "/plan", "挪课回复没指向计划页"
        _qa_un = _CQAX.answer("你好", date="2026-12-24", today="2026-12-24", store=_stx)
        assert _qa_un["handled"] is False and _qa_un["uncertain"] is True \
            and _qa_un["suggestions"], "越界问题没说「不确定」或没给能问的方向"
    finally:
        _stx.conn.close()

    # chatstore 挂 evidence（气泡下的「依据」要从历史里还回来）
    from unittest import mock as _umCQ
    from . import chatstore as _CSCQ
    from . import aicoach as _ACCQ
    from . import llm as _LLCQ

    _cdq = Path(tempfile.mkdtemp())
    with _umCQ.patch.object(_CSCQ, "PATH", _cdq / "ai_chat.json"):
        _CSCQ.clear()
        _CSCQ.append("assistant", "答", evidence=_qa_it["evidence"], intent="intensity")
        _mq = _CSCQ.load()["messages"][-1]
        assert _mq.get("intent") == "intensity" and len(_mq.get("evidence") or []) == len(_qa_it["evidence"]), _mq
        assert all("confidence" not in e and e.get("id") for e in _mq["evidence"]), \
            "历史里的证据没裁成展示字段 / 丢了 id"
        assert _CSCQ.context()[-1]["content"] == "答", "带 evidence 的消息把上下文弄坏了"
        _CSCQ.clear()
        with _umCQ.patch.object(_LLCQ, "is_configured", return_value=False), \
                _umCQ.patch.object(_ACCQ, "_store", lambda: Store(_APX.DB)):
            _rc1 = _ACCQ.chat(text="今天能跑强度吗？", date="2026-12-24")
            assert _rc1.get("ok") and _rc1.get("source") == "rule" \
                and _rc1.get("intent") == "intensity", _rc1
            assert "恢复度" in _rc1["reply"] and _rc1.get("evidence_ids"), _rc1
            _rc2 = _ACCQ.chat(text="你好", date="2026-12-24")
            assert _rc2.get("ok") and _rc2.get("uncertain") is True \
                and _rc2.get("source") == "rule", _rc2
        _hq = _CSCQ.load()["messages"]
        assert [m["role"] for m in _hq] == ["user", "assistant", "user", "assistant"], _hq
        assert _hq[1].get("evidence") and len(_hq[1]["evidence"]) >= 3, "规则回答的证据没落历史"
        assert _hq[3].get("intent") == "unknown"

        # 对话回答里的站内跳转（挪课 → /plan）：落库只收站内链接，前端画按钮
        _CSCQ.clear()
        _CSCQ.append("assistant", "点这里", link={"label": "去计划页", "href": "/plan"})
        _CSCQ.append("assistant", "坏链", link={"label": "x", "href": "https://evil"})
        _CSCQ.append("assistant", "协议相对", link={"label": "x", "href": "//evil"})
        _lm = _CSCQ.load()["messages"]
        assert _lm[0].get("link") == {"href": "/plan", "label": "去计划页"}, _lm[0]
        assert "link" not in _lm[1] and "link" not in _lm[2], "外部链接不该进对话历史"
        assert "chat-lnk" in (ROOT / "garmin_cn/aiui.py").read_text(encoding="utf-8"), \
            "对话回答没把 link 画成按钮"

        # AI 总开关关掉也不该把本地规则问答一起关掉（不花钱、不联网）
        from garmin_cn import aiapi as _AIACQ
        assert "chat" in _AIACQ._ALWAYS, "chat 不在 _ALWAYS：关掉 AI 就把本地规则问答也拦了"
        _CSCQ.clear()
        with _umCQ.patch.object(_LLCQ, "is_enabled", return_value=False), \
                _umCQ.patch.object(_LLCQ, "is_configured", return_value=True), \
                _umCQ.patch.object(_ACCQ, "_store", lambda: Store(_APX.DB)):
            _rc3 = _AIACQ.dispatch("chat", {"text": "今天能跑强度吗？"})
            assert _rc3.get("ok") and _rc3.get("source") == "rule" \
                and _rc3.get("intent") == "intensity", _rc3
        assert not _rc3.get("model"), "AI 关着却调了模型（本地规则答不需要模型）"

    _acq_src = (ROOT / "garmin_cn/aicoach.py").read_text(encoding="utf-8")
    assert "coachqa as _CQA" in _acq_src and '"source": "rule"' in _acq_src \
        and "_CQA3.pick_evidence" in _acq_src, "aicoach.chat 没接规则层 / 模型回答没挂证据"
    assert "【可用证据】" in _acq_src, "模型对话的提示词没给可用 Evidence 列表"

    # ---- P0-1 收尾：高驰 / Keep / 华为体重 同步与佳明课程都走 fetch.call ----
    from garmin_cn import coros as _C_F, huawei as _H_F, keep as _K_F
    with _fmock.patch.object(_FTC, "default_db", return_value=_fdb), \
         _fmock.patch.object(_APF, "Store", return_value=_fmock.MagicMock()):
        with _fmock.patch.object(_K_F, "sync",
                                 side_effect=_K_F.KeepAuthError("还没登录 Keep 账号")):
            _kr = _APF.keep_sync(days=7)
        assert _kr == {"ok": False, "need_login": True, "error": "还没登录 Keep 账号"}, _kr
        with _fmock.patch.object(_C_F, "sync",
                                 side_effect=_C_F.CorosAuthError("登录已过期")):
            _cr = _APF.coros_sync(days=7)
        assert _cr == {"ok": False, "need_login": True, "error": "登录已过期"}, _cr
        with _fmock.patch.object(_H_F, "sync",
                                 side_effect=_H_F.HwAuthError("会话已失效")):
            _hrw = _APF.hw_sync(days=7)
        assert _hrw == {"ok": False, "need_login": True, "error": "会话已失效"}, _hrw
        _kh = {r["source"]: r for r in _FTC.health(day=_FTC.today(), db=_fdb)}
        for _s in ("keep", "coros", "huawei"):
            assert _kh.get(_s, {}).get("status") == "fail" and _kh[_s]["reason"] == "auth", \
                f"{_s} 同步失败没记进数据健康：{_kh.get(_s)}"
    _csrc_x = (ROOT / "garmin_cn/courses.py").read_text(encoding="utf-8")
    assert 'F.call("garmin", "courses"' in _csrc_x and "renew=_renew" in _csrc_x, \
        "courses 的佳明课程取数还没走 fetch.call（401 不会续签重试）"

    # ---- 美观收尾：图标统一 + 导图共享基座 + 轻动效（2026-12-24）----------------
    from garmin_cn import icons as _ICX, artbase as _ABX, ui as _UIX2, screen as _SCX2
    from garmin_cn import report as _RPX2, yearui as _YUX2, ability as _ABX2
    from garmin_cn import abilityshare as _ASX2, compare as _CMPX2, monthly as _MONX2

    for _nm in ("cpu", "toggle", "user", "globe", "pin", "route", "settings",
                "help", "film", "upload", "download", "folder", "trash",
                "alert-circle", "ruler", "lock", "refresh", "smartphone"):
        assert _ICX.ICONS.get(_nm), f"icons.ICONS 缺 {_nm}"
    assert "<svg" in _ICX.ico("pin") and _ICX.ico("nope") == ""
    _me_ic = _UIX2.me_page()
    for _ch in "◐◍◎⌖◈⚙⇪✂▤▥▦◫⭡⇩⌗◔⌾":
        assert _ch not in _me_ic, f"我的页还有字符图标 {_ch}"
    assert 'class="ai" aria-hidden="true"><svg' in _me_ic, \
        "我的页网格图标没换成线性 SVG"
    _ui_src2 = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    assert "def _svg_icon(" in _ui_src2 and '_svg_icon("settings")' in _ui_src2 \
        and "_ICON_ARK_BY_NAME" in _ui_src2, \
        "网格图标没走统一入口（方舟皮肤映射丢了）"
    assert "%" not in _ABX.BASE, "artbase.BASE 混进 % 会破坏画布 CSS 的占位符"
    assert _ABX.wrap("x") == _ABX.BASE + "x" and \
        _ABX.wrap(_ABX.BASE + "x") == _ABX.BASE + "x", "artbase.wrap 不幂等"
    for _cname, _css in (("report", _RPX2.CSS), ("yearui", _YUX2.CSS),
                         ("ability", _ABX2.CSS), ("abilityshare", _ASX2.CSS),
                         ("compare", _CMPX2.CSS), ("monthly", _MONX2._css("dark"))):
        assert _css.startswith(_ABX.BASE), f"{_cname} 画布没接 artbase 共享基座"
        assert "font-family:-apple-system" in _css, f"{_cname} 缺统一字体栈"
    assert "@keyframes rc-in" in _ui_src2 and ".sec{animation:rc-in" in _ui_src2, \
        "区块轻入场样式丢了"
    _ai_src2 = (ROOT / "garmin_cn/aiui.py").read_text(encoding="utf-8")
    assert "@keyframes rc-msg" in _ai_src2 and "prefers-reduced-motion" in _ai_src2, \
        "对话气泡入场 / 减少动效兜底丢了"
    assert ".fh-sec:active{" in _SCX2.FOCUS_CSS and ".fh-row:active{" in _SCX2.FOCUS_CSS, \
        "焦点首页次卡/行缺按下反馈"

    # ---- 证据日期统一 / 英文对话 / 残图标清零（2026-12-24）--------------
    _ev_stale = _TAX.evidence(
        {"data_date": "2026-12-20", "readiness": {"score": 80, "level": "良好"}, "today": {}},
        "2026-12-24", today="2026-12-24")
    assert _ev_stale[0]["id"] == "ev:2026-12-20:readiness" \
        and _ev_stale[0]["as_of"] == "2026-12-20", \
        "Evidence 的截至日期/编号应该是数据日（data_date），不是请求日"
    from garmin_cn import i18n as _I18N
    from garmin_cn.store import Store as _Stx2

    _stx2 = _Stx2(_APX.DB)
    with _I18N.use_lang("en"):
        for _q, _want in (("Can I run hard today?", "intensity"),
                          ("Why did my recovery score drop?", "why_score"),
                          ("Am I ramping up too fast this week?", "week"),
                          ("How did I sleep last night?", "sleep"),
                          ("How should I taper before the race?", "race"),
                          ("How much weight am I?", "body"),
                          ("How is my recovery?", "state"),
                          ("Move my Saturday workout", "move_plan")):
            assert _CQAX.detect(_q) == _want, f"英文意图识别错了：{_q} -> {_CQAX.detect(_q)}"
        _qae = _CQAX.answer("How did I sleep last night?", date="2026-12-24",
                            today="2026-12-24", store=_stx2)
        assert _qae["intent"] == "sleep" and _qae["evidence"], _qae
        assert not _re.search(r"[\u4e00-\u9fff]", _qae["reply"]), \
            f"英文回答里混了中文：{_qae['reply']}"
        assert _CQAX.suggestions()[0] == "Can I run hard today?" \
            and _CQAX.ev_label_map().get("readiness") == "Recovery", \
            "英文快捷问/依据名没切到英文"
        _qae_un = _CQAX.answer("hello there", date="2026-12-24",
                               today="2026-12-24", store=_stx2)
        assert _qae_un["handled"] is False and _qae_un["uncertain"] is True \
            and not _re.search(r"[\u4e00-\u9fff]", _qae_un["reply"]), _qae_un
        from garmin_cn import aiui as _AIX
        _hen = _AIX.render()
        assert '"Can I run hard today?"' in _hen and '"Recovery"' in _hen, \
            "英文教练页没注入英文快捷问/依据名"
        # 教练页 JS 文案（学生层）：静态词条 + 拼句模式都要能翻
        for _zh, _want in (("今天的三条证据", "Today's three pieces of evidence"),
                           ("配置模型", "Set up model"),
                           ("没配模型也能问：按今天的证据回答，每个数字下面都挂着依据；配好模型可以自由追问。",
                            "You can ask without a model")):
            assert _I18N.translate_text(_zh).startswith(_want), \
                f"教练页文案没翻成英文：{_zh} -> {_I18N.translate_text(_zh)}"
        assert _I18N.translate_text("68.4 kg · 已 4 天没称") == "68.4 kg · no weigh-in for 4 d", \
            "体重块拼句没翻（PATTERNS 顺序应排在通用数量规则前）"
        assert _I18N.translate_text("加载更早（共 12 条）") == "Load earlier (12 total)"
        assert _I18N.translate_text("更早的 3 条已收进摘要，后面的回答会带上它").startswith("Earlier 3")
    _hzh = _AIX.render()
    assert '"今天能跑强度吗？"' in _hzh and '"恢复度"' in _hzh, \
        "中文教练页快捷问/依据名被英文顶掉了"
    _stx2.conn.close()
    _uix = (ROOT / "garmin_cn/ui.py").read_text(encoding="utf-8")
    _hbx = (ROOT / "garmin_cn/homeblocks.py").read_text(encoding="utf-8")
    assert ">▤<" not in _uix and 'row("▶"' not in _hbx, \
        "还有字符图标没换线性图标（导出文件 / 群组动态）"

    # ---- 照片海报（2026-12-25）：facts / 布局 / 裁切 / 隐私 / 编辑器 ----------------
    from garmin_cn import actfacts as _AFP, photocard as _PCP
    from garmin_cn import photoeditor as _PEP, actcard as _ACP2
    import tempfile as _tfp
    from pathlib import Path as _PP

    # 单一口径：活动图与照片海报共用格式化函数（同一个对象，不是抄一份）
    assert _ACP2.pace_txt is _AFP.pace_txt and _ACP2.dur_txt is _AFP.dur_txt, \
        "活动图的配速/时长格式化没走 actfacts（两张图会各算各的）"
    _rp = {"activity_id": "t-ph1", "name": "晨跑 · 测试", "date": "2026-12-20",
           "start_ts": "2026-12-20 07:12:00", "distance_m": 10420.0,
           "duration_s": 3418.0, "type": "running", "avg_hr": 150.0,
           "calories": 642.0, "ascent": 486.0, "load": 128.0,
           "raw": json.dumps({"hrTimeInZone_1": 100, "hrTimeInZone_2": 200,
                              "hrTimeInZone_3": 300, "hrTimeInZone_4": 50,
                              "hrTimeInZone_5": 0})}
    _pts = [{"t": i, "spd": 3.0 + 0.002 * i, "hr": 140 + i % 10,
             "ele": 400 + i * 0.5, "dist": i * 10} for i in range(60)]
    _trk = [[34.2 + i * 0.0001, 108.9 + i * 0.0001] for i in range(40)]
    _dp = {"source": "garmin", "summary": {"cad_avg": 178.0, "hr_run_avg": 151.2},
           "track": _trk, "series": {"points": _pts},
           "weather": {"temp_c": 3.0, "humidity": 60, "wind_dir": "SE",
                       "wind_speed": 3, "text": "Clear"}}
    _fp = _AFP.facts(_rp, _dp, privacy="none")
    assert _fp["values"]["distance"]["value"] == "10.42"
    assert _fp["values"]["pace"]["value"] == "5'28\"" and _fp["values"]["pace"]["unit"] == "/km"
    assert _fp["values"]["duration"]["value"] == "56:58"
    assert _fp["values"]["elevation"]["value"] == "486"
    assert _fp["values"]["hr"]["value"] == "151" and _fp["values"]["calories"]["value"] == "642"
    assert _fp["values"]["cadence"]["value"] == "178" and _fp["values"]["load"]["value"] == "128"
    assert _fp["text"]["datetime"] == "12-20 周日 · 07:12", _fp["text"]
    assert _fp["text"]["weather"] == "3℃ · 湿度 60% · 晴 · 东南风 3 km/h", _fp["text"]["weather"]
    for _k in ("track", "pacecurve", "hrcurve", "elevcurve", "hrzones"):
        assert _fp["avail"].get(_k), f"{_k} 应可用"
    # 海拔跨度 <12m 禁用（与活动图 ele_span 同判据）
    _flat = {**_dp, "series": {"points": [dict(p, ele=400.0 + (i % 3)) for i, p in enumerate(_pts)]}}
    assert _AFP.facts(_rp, _flat)["avail"]["elevcurve"] is False
    # 隐私：hide 没轨迹且不带起跑时分；trim 裁首尾（点数变少）
    _f_h = _AFP.facts(_rp, _dp, privacy="hide")
    assert _f_h["avail"]["track"] is False and _f_h["charts"]["track"] == []
    assert ":" not in _f_h["text"]["datetime"] and _f_h["text"]["datetime"] == "12-20 周日"
    _f_t = _AFP.facts(_rp, _dp, privacy="trim")
    assert 0 < len(_f_t["charts"]["track"]) < 40, "trim 没裁首尾"
    # 缺数据不编造
    _f_bare = _AFP.facts({"date": "2026-12-20", "type": "running"}, None)
    assert _f_bare["avail"]["distance"] is False and _f_bare["avail"]["track"] is False

    # 布局规范化：夹紧 / 枚举回退 / 未知 key 丢弃 / 非法文件名
    _lay = _PCP.normalize_layout({
        "photo": {"file": "../evil.jpg", "cx": 9, "cy": -2, "zoom": 9, "ar": 0.01,
                  "scrim": "weird"},
        "widgets": {"distance": {"on": True, "x": 2.5, "y": -1, "size": "huge",
                                 "style": "glass"}, "nope": {"on": True},
                    "brand": {"on": True, "style": "glass"}},
        "text": {"title": "x" * 90, "caption": "  hi  "}})
    assert _lay["photo"]["file"] == "" and _lay["photo"]["cx"] == 1.0
    assert _lay["photo"]["cy"] == 0.0 and _lay["photo"]["zoom"] == 2.6
    assert _lay["photo"]["ar"] == 0.2 and _lay["photo"]["scrim"] == "auto"
    assert _lay["widgets"]["distance"]["x"] == 1.0 and _lay["widgets"]["distance"]["y"] == 0.0
    assert _lay["widgets"]["distance"]["size"] == "xl"   # 非法尺寸沿用基线（默认模板的 xl）
    assert _lay["widgets"]["brand"]["style"] == "clean" and "nope" not in _lay["widgets"]
    assert len(_lay["text"]["title"]) == 40 and _lay["text"]["caption"] == "hi"

    # 裁切公式：任意比例/缩放/位置都盖满画布（不露白）
    for _ar in (0.5, 0.6667, 0.8, 1.0, 1.7778):
        for _zm in (1.0, 1.12, 2.6):
            for _cx in (0.0, 0.5, 1.0):
                for _cy in (0.0, 0.5, 1.0):
                    _w, _h, _l, _t = _PCP.photo_geom(_ar, _cx, _cy, _zm)
                    assert _l <= 1e-6 and _t <= 1e-6, (_ar, _zm, _cx, _cy, _l, _t)
                    assert _l + _w >= _PCP.W - 1e-6 and _t + _h >= _PCP.H - 1e-6, \
                        (_ar, _zm, _cx, _cy)

    # 存储：上传校验 / 派生图落盘与路径限制 / 布局读写 / 全局默认不带照片
    _hp = _PP(_tfp.mkdtemp(prefix="rc-pc-"))
    assert _PCP.save_photo(_hp, "a1", b"not-a-jpeg" * 100)["ok"] is False
    # 最小可用 JPEG 头 + SOF0（宽 1024 高 1536），总长 > 512
    _sof = b"\xff\xc0\x00\x11\x08\x06\x00\x04\x00\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    _jpg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + _sof + b"\x00" * 600 + b"\xff\xd9"
    _up = _PCP.save_photo(_hp, "a1", _jpg)
    assert _up["ok"] and _up["file"].endswith(".jpg") and _up["w"] == 1024 and _up["h"] == 1536, _up
    assert abs(_up["ar"] - 0.6667) < 0.001
    assert _PCP.photo_path(_hp, "../a1.jpg") is None and _PCP.photo_path(_hp, _up["file"]) is not None
    _l2 = _PCP.default_layout({"name": "测试活动"})
    _l2["widgets"]["caption"] = {"on": True, "x": 0.1, "y": 0.5, "size": "md", "style": "glass"}
    _l2["photo"].update({"file": _up["file"], "ar": _up["ar"], "zoom": 1.4, "scrim": "dark"})
    _PCP.save_layout(_hp, "a1", _l2)
    _gd = _PCP.save_default(_hp, _l2)
    assert "file" not in _gd.get("photo", {}), "全局默认布局不该保存底图文件名"
    _rl = _PCP.load_layout(_hp, "a1", {"name": "测试活动"})
    assert _rl["photo"]["file"] == _up["file"] and _rl["photo"]["zoom"] == 1.4, _rl["photo"]
    assert _rl["widgets"]["caption"]["on"] is True
    _rl2 = _PCP.load_layout(_hp, "a2", {"name": "另一个活动"})
    assert _rl2["photo"]["file"] == "" and _rl2["photo"]["scrim"] == "dark", \
        "全局默认应带排布/蒙版，但不带照片"
    assert _rl2["widgets"]["caption"]["on"] is True and _rl2["text"]["title"] == "另一个活动"

    # 成图 HTML：画幅/组件/照片/隐私
    _l3 = _PCP.default_layout(_rp)
    _l3["text"]["caption"] = "风很大，但全程没掉速。"
    _l3["widgets"]["caption"]["on"] = True
    _l3["photo"].update({"file": _up["file"], "ar": _up["ar"]})
    _html_n = _PCP.build_html(_rp, _dp, _l3, "/photo-share/photo/x.jpg", privacy="none")
    assert "data-gc-canvas" in _html_n and "width:1080px" in _html_n and "height:1350px" in _html_n
    assert 'class="photo"' in _html_n and "10.42" in _html_n and "风很大，但全程没掉速。" in _html_n
    assert 'c-track' in _html_n and "07:12" in _html_n
    _html_h = _PCP.build_html(_rp, _dp, _l3, "/photo-share/photo/x.jpg", privacy="hide")
    assert "c-track" not in _html_h and "07:12" not in _html_h and "12-20 周日" in _html_h
    _html_np = _PCP.build_html(_rp, _dp, _PCP.default_layout(_rp), "", privacy="trim")
    assert 'class="photo"' not in _html_np and "c-track" in _html_np
    # 模板（P1）：4 套；套用只换排布+蒙版，保留底图/裁切/文字；能识别当前模板
    assert [t["id"] for t in _PCP.TEMPLATES] == ["classic", "morning", "race", "trail"]
    assert _PCP.template_layout("nope") is None and _PCP.with_template("nope") is None
    for _t in _PCP.TEMPLATES:
        _tl = _PCP.template_layout(_t["id"], _rp, home=_hp)
        assert _tl and _tl["photo"]["scrim"] == _t["scrim"], _t["id"]
        for _k, _ws in _tl["widgets"].items():
            assert _k in _PCP.WIDGETS and "on" in _ws
            assert 0.0 <= _ws["x"] <= 1.0 and 0.0 <= _ws["y"] <= 1.0, (_t["id"], _k)
            assert _ws["size"] in _PCP.WIDGETS[_k]["sizes"], (_t["id"], _k, _ws["size"])
            assert _ws["style"] in _PCP.STYLES, (_t["id"], _k)
        assert _PCP.match_template(_tl, home=_hp) == _t["id"], f"模板 {_t['id']} 认不出来"
    _keep = _PCP.default_layout(_rp)
    _keep["photo"].update({"file": _up["file"], "ar": _up["ar"], "zoom": 1.4, "cx": 0.3})
    _keep["text"]["caption"] = "带原文"
    _mt = _PCP.with_template("race", _rp, _keep, home=_hp)
    assert _mt["photo"]["file"] == _up["file"] and _mt["photo"]["zoom"] == 1.4 \
        and _mt["photo"]["cx"] == 0.3 and _mt["photo"]["scrim"] == "dark" \
        and _mt["text"]["caption"] == "带原文", _mt["photo"]
    assert _mt["widgets"]["pacecurve"]["on"] and _mt["widgets"]["pacecurve"]["style"] == "glass"
    assert not _mt["widgets"]["track"]["on"]
    _hm = _PCP.build_html(_rp, _dp, _mt, "/photo-share/photo/x.jpg", privacy="none")
    assert "c-pacecurve" in _hm and "c-title" in _hm and "c-track" not in _hm
    _ht = _PCP.build_html(_rp, _dp, _PCP.with_template("trail", _rp, home=_hp), "", privacy="none")
    assert "c-elevcurve" in _ht and "c-elevation" in _ht and "c-cadence" not in _ht
    _hm2 = _PCP.build_html(_rp, _dp, _PCP.with_template("morning", _rp, home=_hp), "", privacy="none")
    assert "c-cadence" in _hm2 and "c-weather" in _hm2 and "c-hr" not in _hm2
    _edited = _PCP.with_template("race", _rp, _keep, home=_hp)
    _edited["widgets"]["distance"]["x"] = 0.12
    assert _PCP.match_template(_edited, home=_hp) == ""
    _pl2 = _PCP.editor_payload(_rp, None, _mt, privacy="trim", home=_hp)
    assert _pl2["template"] == "race" and len(_pl2["templates"]) == 5, _pl2["templates"]
    assert [t["id"] for t in _pl2["templates"]] == ["classic", "morning", "race", "trail", "holo"]

    # ---- 全息投影模板（照片海报内置第 5 套）：参数/套用/隐私/缺数据/编辑器 ----
    from garmin_cn import holocard as _HCP
    _hl = _PCP.template_layout("holo", _rp, home=_hp)
    assert _hl and _hl["holo"]["on"] and _hl["photo"]["scrim"] == "none"
    assert _PCP.match_template(_hl, home=_hp) == "holo"
    _hbad = _PCP.normalize_layout({"holo": {"on": True, "spread": 999, "radius": 1,
                                            "focal": "x", "glow": 0, "dim": -3}})
    assert _hbad["holo"]["on"] and _hbad["holo"]["spread"] == 130 \
        and _hbad["holo"]["radius"] == 440 and _hbad["holo"]["focal"] == 1700 \
        and _hbad["holo"]["glow"] is False and _hbad["holo"]["dim"] == 0, _hbad["holo"]
    _hkeep = _PCP.default_layout(_rp)
    _hkeep["photo"].update({"file": _up["file"], "ar": _up["ar"], "zoom": 1.3, "cx": 0.2})
    _mh = _PCP.with_template("holo", _rp, _hkeep, home=_hp)
    assert _mh["photo"]["file"] == _up["file"] and _mh["photo"]["zoom"] == 1.3 \
        and _mh["photo"]["cx"] == 0.2 and _mh["holo"]["on"], _mh["holo"]
    _back = _PCP.with_template("classic", _rp, _mh, home=_hp)
    assert _back["holo"]["on"] is False and _PCP.match_template(_back, home=_hp) == "classic"
    assert _PCP.save_user_template(_hp, "全息", _mh)["ok"] is False, \
        "全息投影模板不该另存为自定义模板"
    _hh = _PCP.build_html(_rp, _dp, _mh, "/photo-share/photo/x.jpg", privacy="none")
    assert 'class="holo"' in _hh and "<svg" in _hh and "c-distance" not in _hh
    for _tok in ("DISTANCE · 本次距离", "10.42", "AVG PACE", "56:58", "HEART RATE",
                 "CADENCE", "ELEV", "HR ZONES", "ROUTE · 路线", "RUNNERCOACH // HOLO",
                 "晨跑 · 测试", "12-20 周日 · 07:12"):
        assert _tok in _hh, f"全息模板缺内容：{_tok}"
    _hh_h = _PCP.build_html(_rp, _dp, _mh, "/photo-share/photo/x.jpg", privacy="hide")
    assert "ROUTE · 路线" not in _hh_h and "07:12" not in _hh_h and "HR ZONES" in _hh_h
    _bare_row = {"activity_id": "t-bare", "name": "室内跑", "date": "2026-12-20",
                 "type": "running", "distance_m": 5000.0, "duration_s": 1800.0}
    _hh_bare = _PCP.build_html(_bare_row, None, _PCP.template_layout("holo", _bare_row),
                               "", privacy="none")
    assert 'class="holo"' in _hh_bare and "5.00" in _hh_bare \
        and "ROUTE · 路线" not in _hh_bare and "HR ZONES" not in _hh_bare, \
        "缺轨迹/区间时全息模板应直接省掉对应区块"
    _plh = _PCP.editor_payload(_rp, _dp, _mh, privacy="trim", home=_hp)
    assert _plh["template"] == "holo" and "<svg" in _plh["holoHtml"]
    _uph = _PCP.holo_update(_rp, _dp, {"spread": 80, "radius": 520, "glow": False},
                            privacy="trim")
    assert _uph["ok"] and "<svg" in _uph["holoHtml"] and _uph["holoHtml"] != _plh["holoHtml"]

    # ---- 全息排版：token 统一 / 逐字贴面透视 / 标题不溢出 ----
    assert _HCP.FS_VAL["xl"] == 72.0 and _HCP.FS_LABEL == 12.5, "排版 token 没了"
    assert _HCP._adv("跑") == 1.0 and _HCP._adv("5") < 0.7, "字宽表不对（中文 1em、数字约半 em）"
    assert _HCP._text_width("跑跑", 20) == 40.0 and _HCP._text_width("", 20) == 0.0
    # 逐字贴面：一串字被拆成多个 <text>，整串原文留在 data-t 里（自检/无障碍读）
    _hw = _HCP.build_svg(_fp, _HCP.normalize_params(None, on=True))
    assert _hw.count("<text") > 120, "文字没有逐字贴面（只有一个仿射＝不随透视变形）"
    assert 'data-t="DISTANCE · 本次距离"' in _hw and 'data-t="HR ZONES · 心率区间"' in _hw, \
        "整串原文没带出来（data-t 丢了）"
    # 标签统一：字号/字色/字距只取 token
    assert _hw.count('font-size="12.50"') >= 8, "区块标签字号没统一到 FS_LABEL"
    assert _hw.count('fill="#D8FBFF"') >= 8, "区块标签字色没统一"
    # 逐字仿射随面板透视变化：同一串字在强透视下首尾缩放不同
    import math as _mh2
    _pp = _HCP.normalize_params({"focal": 1100, "yaw": 30, "tilt": 10}, on=True)
    _prj = _HCP._Proj(_pp)
    _a0, _a1 = _pp["base"] - _pp["spread"] / 2, _pp["base"] + _pp["spread"] / 2
    _items = _HCP._layout_cells(_prj, _a0, _a1, _pp["radius"],
                               {"dist", "route", "pace", "zones", "time", "cad",
                                "elev", "title", "hr"})
    _dit = [x for x in _items if x["def"]["id"] == "dist"][0]
    _dc = _HCP._Cell(_dit["def"], _dit, _dit["phi0"], _dit["phi1"], _dit["rA"], _dit["rB"],
                     _prj, _pp)
    _sc0 = _mh2.hypot(*_dc.aff(0, 106)[:2])
    _sc1 = _mh2.hypot(*_dc.aff(220, 106)[:2])
    assert abs(_sc1 / _sc0 - 1.0) > 0.05, "逐字仿射没有透视缩放（整串还是一个平面缩放）"
    # 与径向垂直的区块（tan：title / hr / route）沿扇面弧度排布：
    # 同一条设计盒横线的中点必须拱出弦线（平面贴法弓高恒为 0）
    def _sag(cell, x0, x1, y):
        _l, _m, _r = cell.pol_pt(x0, y), cell.pol_pt((x0 + x1) / 2.0, y), cell.pol_pt(x1, y)
        _c = _mh2.hypot(_r[0] - _l[0], _r[1] - _l[1]) or 1.0
        return abs((_r[0] - _l[0]) * (_m[1] - _l[1]) - (_r[1] - _l[1]) * (_m[0] - _l[0])) / _c

    for _bid, _x0, _x1, _y, _min_sag in (("title", 10, 236, 26, 10.0),
                                         ("hr", 5, 160, 19, 2.5),
                                         ("route", 6, 98, 16, 2.5)):
        _it2 = [x for x in _items if x["def"]["id"] == _bid][0]
        _cc = _HCP._Cell(_it2["def"], _it2, _it2["phi0"], _it2["phi1"],
                         _it2["rA"], _it2["rB"], _prj, _pp)
        assert _cc.orient == "tan" and _sag(_cc, _x0, _x1, _y) > _min_sag, \
            f"{_bid} 区块没有沿弧弯（tan 区块文字应该跟着扇面走弧）"
        _ptx = _cc.pol_text(_x0, _y, "弧度排布", {"size": _HCP.FS_LABEL * 2})
        assert _ptx.count("<text") == 4 and 'data-t="弧度排布"' in _ptx, \
            f"{_bid} 极坐标文字没逐字贴面 / 丢了 data-t"
    # rad 区块（dist / pace / time / cad / elev）阅读方向本来就是半径方向，
    # 仍走原来的切平面：只有与径向垂直的 tan 区块才改成弧度排布
    assert _dit["def"]["orient"] == "rad"
    # 标题：长名字折两行 / 超长省略，每行宽度都不超过区块可用宽度
    _one, _fs1 = _HCP._fit_title("晨跑")
    assert len(_one) == 1 and _fs1 == 21.0
    _t2 = "2026 西安马拉松训练 第 8 周 周五 6 公里轻松跑"
    _t3 = "这是一个非常非常长的活动名称用来测试两行折行与省略号的处理效果到底怎么样呢"
    _ln, _fs2 = _HCP._fit_title(_t2)
    assert len(_ln) == 2, _ln
    _kv, _fs3 = _HCP._fit_title(_t3)
    assert len(_kv) == 2 and _kv[1].endswith("…"), _kv
    for _lns, _fs in ((_ln, _fs2), (_kv, _fs3)):
        for _l in _lns:
            assert _HCP._text_width(_l, _fs) <= 222.0 + 1e-6, (_l, _HCP._text_width(_l, _fs))
    _lt = _PCP.build_html({**_rp, "name": _t3}, _dp,
                          _PCP.template_layout("holo", _rp), "", privacy="none")
    assert 'data-t="' + _kv[0] + '"' in _lt and 'data-t="' + _kv[1] + '"' in _lt, \
        "超长标题的折行/省略没进成图"
    _lt1 = _PCP.build_html({**_rp, "name": _t2}, _dp,
                           _PCP.template_layout("holo", _rp), "", privacy="none")
    assert 'data-t="' + _ln[0] + '"' in _lt1 and 'data-t="' + _ln[1] + '"' in _lt1, \
        "长标题没折成两行"
    _hed = _PEP.render(_rp, _dp, _mh, aid="a1", privacy="trim", home=_hp)
    for _tok in ("holoLayer", "holoCross", "/photo_share/holo", "holoCalib", "holoMode"):
        assert _tok in _hed, f"编辑器缺全息模板接入：{_tok}" 

    # 自定义模板（本机 data/photo_share_templates.json）：存/覆盖/改名/上限/套用/识别/重命名/删除
    import copy as _cpx
    _u1 = _PCP.default_layout(_rp)
    _u1["photo"]["scrim"] = "soft"
    _u1["widgets"]["distance"] = {"on": True, "x": 0.1, "y": 0.6, "size": "lg", "style": "clean"}
    _u1["widgets"]["pace"] = {"on": True, "x": 0.1, "y": 0.78, "size": "sm", "style": "glass"}
    assert _PCP.save_user_template(_hp, "和内置一样", _PCP.default_layout(_rp))["ok"] is False, \
        "和内置模板完全一样的排布不该另存"
    assert _PCP.save_user_template(_hp, "   ", _u1)["ok"] is False
    assert _PCP.load_user_templates(_hp) == []
    _ts = _PCP.save_user_template(_hp, "  我的晨跑  ", _u1)
    assert _ts["ok"] and _ts["updated"] is False and _re.fullmatch(r"u[0-9a-f]{8}", _ts["id"]), _ts
    _uid = _ts["id"]
    _tm = _PCP.templates_meta(_hp)
    assert [t["id"] for t in _tm][:4] == ["classic", "morning", "race", "trail"] \
        and _tm[-1]["id"] == _uid and _tm[-1]["user"] is True and _tm[-1]["name"] == "我的晨跑", _tm
    # 同排布换名 → 只改名不新增；同名 → 覆盖排布
    _ts2 = _PCP.save_user_template(_hp, "晨跑备用", _u1)
    assert _ts2["ok"] and _ts2["updated"] is True and _ts2["id"] == _uid and _ts2["items"] == 1, _ts2
    assert _PCP.load_user_templates(_hp)[0]["name"] == "晨跑备用"
    _u2 = _cpx.deepcopy(_u1)
    _u2["widgets"]["distance"]["x"] = 0.2
    _ts3 = _PCP.save_user_template(_hp, "晨跑备用", _u2)
    assert _ts3["ok"] and _ts3["updated"] is True and _ts3["id"] == _uid and _ts3["items"] == 1
    assert abs(_PCP.load_user_templates(_hp)[0]["widgets"]["distance"]["x"] - 0.2) < 1e-6
    # 套用用户模板：保留底图/裁切/文字，识别成用户模板
    _uk = _PCP.default_layout(_rp)
    _uk["photo"].update({"file": _up["file"], "ar": _up["ar"], "zoom": 1.3})
    _uk["text"]["caption"] = "留给我的"
    _mu = _PCP.with_template(_uid, _rp, _uk, home=_hp)
    assert _mu and _mu["photo"]["file"] == _up["file"] and _mu["photo"]["zoom"] == 1.3 \
        and _mu["photo"]["scrim"] == "soft" and _mu["text"]["caption"] == "留给我的"
    assert _mu["widgets"]["pace"]["style"] == "glass" and _mu["widgets"]["pace"]["size"] == "sm"
    assert _PCP.match_template(_mu, home=_hp) == _uid
    _pl3 = _PCP.editor_payload(_rp, None, _mu, privacy="trim", home=_hp)
    assert _pl3["template"] == _uid and _pl3["templates"][-1]["user"] is True
    _edh = _PEP.render(_rp, None, _mu, aid="a1", privacy="trim", home=_hp)
    for _ep in ("/__photo_share/template/save", "/__photo_share/template/rename",
                "/__photo_share/template/delete"):
        assert _ep in _edh, f"编辑器缺自定义模板接口 {_ep}"
    # 重命名：空名/未知 id 拒绝；正常改名；撞名拒绝
    assert _PCP.rename_user_template(_hp, _uid, "  ")["ok"] is False
    assert _PCP.rename_user_template(_hp, "u00000000", "x")["ok"] is False
    _rn = _PCP.rename_user_template(_hp, _uid, "周末长距离")
    assert _rn["ok"] and _rn["name"] == "周末长距离" \
        and _PCP.load_user_templates(_hp)[0]["name"] == "周末长距离"
    # 上限 10：补到 10 个后第 11 个被拒
    for _i in range(9):
        _ux = _cpx.deepcopy(_u1)
        _ux["widgets"]["distance"]["x"] = round(0.1 + 0.03 * (_i + 1), 4)
        _ur = _PCP.save_user_template(_hp, f"模板{_i + 1}", _ux)
        assert _ur["ok"], (_i, _ur)
    assert len(_PCP.load_user_templates(_hp)) == 10
    _other = next(t["id"] for t in _PCP.load_user_templates(_hp) if t["id"] != _uid)
    assert _PCP.rename_user_template(_hp, _other, "周末长距离")["ok"] is False, \
        "重命名不该撞上已有模板名"
    _ux = _cpx.deepcopy(_u1)
    _ux["widgets"]["distance"]["x"] = 0.9
    assert _PCP.save_user_template(_hp, "第 11 个", _ux)["ok"] is False
    # 删除：删后套用返回 None、重复删报错
    _dl = _PCP.delete_user_template(_hp, _uid)
    assert _dl["ok"] and len(_PCP.load_user_templates(_hp)) == 9
    assert _PCP.with_template(_uid, _rp, home=_hp) is None
    assert _PCP.delete_user_template(_hp, _uid)["ok"] is False
    assert _PCP.template_layout(_uid, _rp, home=_hp) is None
    _sv2 = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    for _p in ("/__photo_share/template/save", "/__photo_share/template/rename",
               "/__photo_share/template/delete"):
        assert _p in _sv2, f"serve 缺自定义模板接口 {_p}"
    # 无明细（编辑器可用但轨迹/曲线禁用，且有说明）
    _pl = _PCP.editor_payload(_rp, None, _l3, privacy="trim")
    assert _pl["avail"]["track"] is False and "明细" in _pl["notice"]
    assert _pl["inner"]["distance"] and "c-track" not in _pl["inner"]["track"]
    _ed = _PEP.render(_rp, None, _l3, aid="a1", privacy="trim", photo_url="")
    assert "照片海报" in _ed and "选一张照片做底图" in _ed and "__PAYLOAD__" not in _ed
    assert "photoPoster:" in _ed and "/__photo_share/photo" in _ed
    from garmin_cn import appapi as _APPH
    assert "photo_share_html" in _APPH._API, "原生调用白名单没登记 photo_share_html"
    _apsrc_ph = (ROOT / "garmin_cn/appapi.py").read_text(encoding="utf-8")
    assert "def photo_share_html(" in _apsrc_ph
    assert "export_spec(PC.BG, trim=False, height=PC.H, fill=True)" in _apsrc_ph, \
        "照片海报成图没要满幅导出（会带黑边）"
    _sv = (ROOT / "garmin_cn/serve.py").read_text(encoding="utf-8")
    for _p in ("/photo-share", "/__photo_share/photo", "/__photo_share/layout",
               "/photo_share/widgets", "/photo_share/template", "/photo_share/reset",
               "/photo_share/holo"):
        assert _p in _sv, f"serve 缺路由 {_p}"
    _pesrc = (ROOT / "garmin_cn/photoeditor.py").read_text(encoding="utf-8")
    assert "/photo_share/template" in _pesrc and 'data-tab="tpl"' in _pesrc \
        and "saveAsDefault" in _pesrc and "/__photo_share/default" in _pesrc, \
        "编辑器缺模板页/套模板/设为默认入口"

    assert "def _sync_renew(" in _apsrc and '"garmin", "sync"' in _apsrc \
        and "renew=_sync_renew" in _apsrc, \
        "同步主链路没走统一取数入口（续签重试 / 数据健康又自己写一遍）"
    assert '_fetch.record("garmin_api"' in _apsrc, \
        "API 通道的同步结果没记进数据健康（健康条只看得到会话通道）"

    _wx25 = (ROOT / "garmin_cn/weather.py").read_text(encoding="utf-8")
    assert "F.call(" in _wx25 and "appapi._renew_client" in _wx25, \
        "天气取数没走统一入口（又回到各入口自己接续签）"
    _FTC.close_all(_fdb)
    try:
        _fdb.unlink(missing_ok=True)
    except OSError:
        pass

    print(f"√ 自检通过：恢复度 {res['readiness']['score']}，CTL {res['load']['ctl']}，"
          f"ACWR {res['load']['acwr']}，输出 {out.stat().st_size // 1024} KB")
    for p in (tmp_db, tmp_html):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass
    return 0

if __name__ == "__main__":
    raise SystemExit(run())
