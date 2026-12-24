"""后台补传的离线回归：只查源码与清单，不跑 Android、不联网。

为什么用静态断言守
------------------
这条链路的每一环都在别的文件里，少一环不会报错，只会「任务排上了但永远
不跑」——那种故障在真机上表现为「队友就是看不到我的里程」，靠肉眼很难
归因。所以把已经踩过的坑固化成断言：

- `SyncJob` 少 `BIND_JOB_SERVICE` → 系统绑定抛 SecurityException，静默不跑
- `setPersisted(true)` 缺 `RECEIVE_BOOT_COMPLETED` → schedule 直接抛
- Kotlin 调错函数名 → Python 侧返回 `没有这个接口`，日志里才有痕迹
- `catch_up` 里若出现 `_client(` → 说明有人把「去佳明拉数据」加回来了，
  那会重新引入 401 与验证码分支，违背这一版「只补传本地」的约定

    python tools/test_bgsync.py
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

AND = ROOT / "android" / "app" / "src" / "main"
MANIFEST = (AND / "AndroidManifest.xml").read_text(encoding="utf-8")
BGSYNC_KT = (AND / "java" / "mm" / "runnercoach" / "app" / "BgSync.kt").read_text(
    encoding="utf-8")
SYNCJOB_KT = (AND / "java" / "mm" / "runnercoach" / "app" / "SyncJob.kt").read_text(
    encoding="utf-8")
NOTIFY_KT = (AND / "java" / "mm" / "runnercoach" / "app" / "Notify.kt").read_text(
    encoding="utf-8")
MAIN_KT = (AND / "java" / "mm" / "runnercoach" / "app" / "MainActivity.kt").read_text(
    encoding="utf-8")
BG_PY = (ROOT / "garmin_cn" / "bg.py").read_text(encoding="utf-8")


class ManifestTest(unittest.TestCase):
    def test_service_declared(self):
        m = re.search(r'<service[^>]*android:name="\.SyncJob"(?P<rest>[^>]*)/?>', MANIFEST)
        self.assertIsNotNone(m, "Manifest 里没有 .SyncJob，任务排上了也没人来跑")
        body = MANIFEST[m.start():m.start() + 400]
        self.assertIn("BIND_JOB_SERVICE", body,
                      "SyncJob 缺 BIND_JOB_SERVICE，系统绑定时会抛 SecurityException")
        self.assertIn('android:exported="false"', body, "SyncJob 不该对外暴露")

    def test_boot_permission(self):
        self.assertIn("RECEIVE_BOOT_COMPLETED", MANIFEST,
                      "setPersisted(true) 需要这条权限，否则 schedule 直接抛异常")


class KotlinTest(unittest.TestCase):
    def test_period_is_quarter_hour(self):
        # 原先是 6 小时 → 30 分钟 → 现在 15 分钟（JobScheduler 的最小周期，
        # 再短就只能常驻前台服务，耗电且会被国产 ROM 杀）。佳明不给 Push，
        # 周期是「跑完多久收到」的物理下限；每轮真正打网络的闸门在
        # bg.py 的 BG_SYNC_GAP（10 分钟），所以 15 分钟不会翻倍费流量。
        self.assertRegex(BGSYNC_KT, r"PERIOD_MS\s*=\s*15\s*\*\s*60\s*\*\s*1000L",
                         "周期不是 15 分钟，改这里要连 BgSync 的类注释一起改")

    def test_schedule_is_idempotent(self):
        self.assertIn("getPendingJob(JOB_PERIODIC)", BGSYNC_KT,
                      "少了 getPendingJob 检查，每次启动都会排一个新的，堆一堆重复任务")

    def test_persisted(self):
        self.assertIn("setPersisted(true)", BGSYNC_KT,
                      "重启后任务就没了：用户不重启还好，一重启彻底断掉")

    def test_network_constraint(self):
        self.assertIn("NETWORK_TYPE_ANY", BGSYNC_KT, "没网时也会被唤起，白耗电")

    def test_calls_python_wrong_name_guard(self):
        self.assertIn('"bg_catch_up"', SYNCJOB_KT,
                      "SyncJob 调的名字必须与 appapi._API 里的一致")
        self.assertIn("jobFinished", SYNCJOB_KT,
                      "不调 jobFinished，系统会一直持有唤醒锁")

    def test_wired_into_activity(self):
        self.assertIn("BgSync.schedule(this)", MAIN_KT, "启动时没排周期任务")
        self.assertIn("onResume", MAIN_KT, "缺 onResume，回前台不会补传")
        self.assertIn("BgSync.nudge(this)", MAIN_KT, "onResume 里没排补传")


class PythonTest(unittest.TestCase):
    def test_api_whitelisted(self):
        from garmin_cn import appapi as A

        for name in ("bg_catch_up", "bg_status", "note_notify", "notify_state"):
            self.assertIn(name, A._API, f"{name} 没进 _API 白名单，App 调会报「没有这个接口」")

    def test_run_notify_plumbing(self):
        """跑完提醒：Kotlin 发得出去，Python 说得清状态。

        线上踩过的坑：通知代码一直有，但「我的」页看不到通知开没开、也看不到
        后台任务跑没跑，用户只能说「没有推送」，我们只能说「代码是通的」。
        """
        self.assertIn("fun emitRun(", NOTIFY_KT, "跑完提醒的入口没了")
        self.assertIn("fun test(", NOTIFY_KT, "缺「发一条测试通知」的实现")
        self.assertIn("fun statusText(", NOTIFY_KT, "缺通知状态文案")
        self.assertIn('"notifyTest" ->', MAIN_KT, "我的页的测试按钮没人处理（data-act 没接）")
        self.assertIn("note_notify", MAIN_KT, "Kotlin 没把通知权限回写给 Python")
        self.assertIn("run_new", SYNCJOB_KT, "后台拉到新活动没交给通知")
        self.assertIn("notify_state", (ROOT / "garmin_cn" / "ui.py").read_text(
            encoding="utf-8"), "我的页没显示通知状态/测试入口")
        # 2026-12-24 我的页改三段后，通知从独立卡片收成「通知与提醒」一行，
        # 标记从 action= 变成 act=（row() 生成的 data-act），断言跟着改。
        self.assertIn('act="notifyTest"', (ROOT / "garmin_cn" / "ui.py").read_text(
            encoding="utf-8"), "我的页没有通知与提醒入口")

    def test_throttle(self):
        self.assertRegex(BG_PY, r"MIN_GAP\s*=\s*20\s*\*\s*60",
                         "节流不是 20 分钟")
        self.assertIn("force", BG_PY, "缺 force 就没法手动验证")

    def test_no_garmin_client(self):
        # 后台可以**复用已有会话**去补抓活动明细（足迹格子是从明细里的轨迹
        # 算出来的，不补就永远是空的），但绝不能拿邮箱密码去登录：后台没有
        # 输入验证码的地方，密码登录在佳明这边也过不了。
        # 所以这里只守「无参构造」这一条：出现 `_client(email` / 带密码的调用
        # 就说明有人把密码登录加回后台了。
        self.assertNotRegex(BG_PY, r"_client\([^)]*password",
                            "后台不许用密码登录佳明，见 bg.py 文件头")
        self.assertNotRegex(BG_PY, r"_client\([^)]*email",
                            "后台不许用账号登录佳明，见 bg.py 文件头")
        # 补抓失败必须静默：401/离线都只记 diag，不能让整轮上报失败
        self.assertIn('diag.log_exc("bg.group_client"', BG_PY,
                      "建客户端失败要静默兜住，否则整轮补传会挂")

    def test_no_account_is_quiet(self):
        self.assertIn("no_account", BG_PY,
                      "没登录要静默跳过，不能每轮往 diag.log 写一条")
    def test_failure_keeps_stamp(self):
        # 失败不写 KEY_AT：否则用户重登后要白等一个节流周期
        self.assertIn("KEY_AT", BG_PY)
        self.assertNotRegex(BG_PY, r"return \{[^}]*error[^}]*\}\s*\n\s*stamp",
                            "失败路径不该落节流时间")


class NotifyTest(unittest.TestCase):
    """小组通知这条链：bg.news → SyncJob → Notify → 点通知回到那个组。

    每一环单独看都没错，少一环的表现是「后台跑了、通知没出现」或者
    「通知出现了、点了没反应」，都很难从现象反推。
    """

    def test_channel_and_permission(self):
        self.assertIn("CH = \"group_news\"", NOTIFY_KT, "通知渠道名变了要一起改")
        self.assertIn("IMPORTANCE_DEFAULT", NOTIFY_KT,
                      "渠道重要度低于 DEFAULT 就不会弹出来，等于没通知")
        self.assertIn("POST_NOTIFICATIONS", NOTIFY_KT,
                      "13+ 没权限时 notify 会被静默丢弃，必须自己先查")

    def test_grouped_by_group(self):
        self.assertIn("byGid", NOTIFY_KT,
                      "不按组汇总会按事件一条一条弹，11 人的组一天能刷满通知栏")
        self.assertIn("notify(gid", NOTIFY_KT,
                      "通知 id 用 gid：同组只留最新一条，不然会堆成一列")

    def test_click_opens_group(self):
        self.assertIn("putExtra(\"gid\"", NOTIFY_KT, "通知里没带组 id")
        self.assertIn("getIntExtra(\"gid\"", MAIN_KT, "MainActivity 没读组 id")
        self.assertIn("openGroup(", MAIN_KT, "读了 gid 却没跳转")

    def test_emitted_from_sync_job(self):
        self.assertIn("Notify.emit", SYNCJOB_KT,
                      "补传跑完没发通知，news 白拉了")
        self.assertIn("\"news\"", SYNCJOB_KT, "没从 Python 结果里取 news 字段")

    def test_teammate_run(self):
        self.assertIn('"act" ->', NOTIFY_KT,
                      "队友跑步没有通知文案分支，会被归到兜底那句")
        self.assertIn('Locale.US', NOTIFY_KT,
                      "没用固定 Locale，某些区域设置会把小数点写成逗号")
        self.assertIn('"km"', BG_PY, "没把里程传给原生")

    def test_python_side(self):
        self.assertIn("KEY_NEWS", BG_PY, "通知游标没地方存")
        self.assertIn("on_my_act", BG_PY, "评论「是不是在我动态下」没传给原生")
        # 第一次只取起点：装完就弹一屏三个月前的评论，用户会直接关通知
        self.assertIn("if since:", BG_PY, "第一次拉取就返回了历史条目")


class BehaviourTest(unittest.TestCase):
    """跑一遍真实入口：没登录时必须是安静跳过，且不写节流时间。"""

    def test_skip_without_account(self):
        import tempfile

        from garmin_cn import account as A
        from garmin_cn import bg as B
        from garmin_cn.store import Store

        old = A.logged_in
        d = Path(tempfile.mkdtemp())
        st = Store(d / "t.db")
        try:
            A.logged_in = lambda: False
            r = B.catch_up(store=st, force=True)
            self.assertEqual(r.get("skip"), "no_account")
            self.assertFalse(st.get_meta(B.KEY_AT), "没登录却记了「上次跑过」")
        finally:
            A.logged_in = old
            st.conn.close()
            import shutil

            shutil.rmtree(d, ignore_errors=True)


class FootprintTest(unittest.TestCase):
    """足迹上传链路：明细 → 格子 → 回填。

    2026-11-27 线上实况：14 人的组里 8 人开着路线共享，只有 5 人在地图上有
    格子；其中一位日汇总、动态都传了，但**一格都没有**。根因是
    `explore.week_cell_meters()` 用 `INNER JOIN activity_detail` 取轨迹，
    而 App 的同步从不抓明细——里程报了、榜上有名，地图上一片空白。
    这组用例把这个顺序和回填节流钉死。
    """

    def setUp(self):
        import tempfile

        self.dir = tempfile.mkdtemp(prefix="rc-foot-")
        import os

        os.environ["GARMIN_HOME"] = self.dir
        from garmin_cn.store import Store

        self.store = Store(Path(self.dir) / "g.db")
        # 本周两条跑步（没有明细）、上周一条
        for aid, day in (("a1", "2026-11-26"), ("a2", "2026-11-25"),
                         ("a3", "2026-11-19")):
            self.store.conn.execute(
                "INSERT INTO activities(activity_id,date,type,name,distance_m,duration_s)"
                " VALUES(?,?,?,?,?,?)", (aid, day, "running", "t", 6000.0, 1800.0))
        self.store.conn.commit()

    def tearDown(self):
        import shutil

        try:
            self.store.conn.close()
        finally:
            shutil.rmtree(self.dir, ignore_errors=True)

    def _run(self, client):
        from garmin_cn import activity as ACT, group as G, explore as EX

        order: list[str] = []
        pushed: list[tuple] = []
        track = [[34.20 + i * 0.002, 108.90 + i * 0.001] for i in range(12)]

        def fake_api(store, aid, sport="", force=False):
            order.append(f"detail:{aid}")
            store.save_detail(str(aid), {"track": track, "series": {"points": []}})
            return store.get_detail(str(aid))

        old_api, old_push = ACT.ensure_api, G.push_cells
        old_cells = EX.week_cell_meters

        def fake_cells(store, day, *a, **k):
            order.append("cells")
            return old_cells(store, day, *a, **k)      # 真算，只是记一笔顺序

        try:
            ACT.ensure_api = fake_api
            EX.week_cell_meters = fake_cells
            G.push_cells = lambda gid, cells, meters=None, today=None: (
                pushed.append(today) or {"ok": True})
            r = G.push_my_cells(self.store, 1, "2026-11-27", client=client)
        finally:
            ACT.ensure_api, G.push_cells = old_api, old_push
            EX.week_cell_meters = old_cells
        return order, pushed, r

    def test_detail_before_cells(self):
        # 补抓必须在算格子之前——反了格子就永远落后一轮
        from garmin_cn import group as G  # noqa: F401

        order, _pushed, _r = self._run(client=object())
        self.assertTrue(order, "什么都没做")
        first_cells = order.index("cells")
        self.assertIn("detail:a1", order[:first_cells],
                      "算格子之前没补抓明细，地图上不会有这一周的痕迹")

    def test_backfill_once_per_week(self):
        from garmin_cn import group as G  # noqa: F401

        _o1, p1, _r1 = self._run(client=object())
        self.assertGreaterEqual(len(p1), 2, f"没有回填上周：{p1}")
        # 同一周再跑一次：只推本周，不再回填
        _o2, p2, _r2 = self._run(client=object())
        self.assertEqual(len(p2), 1, f"回填没有节流，每轮都重推：{p2}")

    def test_no_client_still_pushes(self):
        # 没有客户端（没登录佳明）时不该崩：已经缓存过明细的照样推格子
        _o, _p, r = self._run(client=None)
        self.assertTrue(r.get("ok"), "没有客户端时直接失败了")


class RunNotifyTest(unittest.TestCase):
    """跑完提醒：判据是「库里有一条没通知过的刚跑完」，不是「这一轮新增几条」。

    2026-11-27 用户实况：跑完 20 分钟，App 里数据已经是新的，通知一条没有。
    原因是首页自动同步（`serve._auto_sync`）先把它写进了库，并且写了
    `auto_sync_at`；后台这一轮被 10 分钟闸挡掉 / 或者拉到的时候 `new` 已是 0，
    于是 `run_new` 永远为空。这条链一断，通知就永久丢了。
    """

    def setUp(self):
        import os
        import tempfile

        self.dir = tempfile.mkdtemp(prefix="rc-run-")
        os.environ["GARMIN_HOME"] = self.dir
        from garmin_cn.store import Store

        self.store = Store(Path(self.dir) / "g.db")
        # **登录态必须自己 stub**：`catch_up` 没账号时会回 `skip: no_account`，
        # 而这台机器上有没有账号令牌是另一回事。以前没 stub，结果开发机
        # `data/account.json` 一过期，这组用例就整片变红（2026-11-29 遇到）。
        # 需要「没登录」的用例自己在里面再 patch 一次。
        from garmin_cn import account as _acc
        from garmin_cn import group as _G

        self._old_logged_in = _acc.logged_in
        _acc.logged_in = lambda: True
        # 组列表也要 stub：`account.groups()` 在没账号令牌时回
        # `{"ok": false, "error": "还没登录"}`，_run 会据此直接返回错误，
        # 跑完提醒就带不出来了。这里给一个空组列表，等价于「登录了但没进组」。
        self._old_groups = _G.groups
        _G.groups = lambda: {"ok": True, "groups": []}

    def tearDown(self):
        import shutil

        from garmin_cn import account as _acc
        from garmin_cn import group as _G

        _acc.logged_in = self._old_logged_in
        _G.groups = self._old_groups
        try:
            self.store.conn.close()
        finally:
            shutil.rmtree(self.dir, ignore_errors=True)

    def _add_run(self, aid: str, minutes_ago: int = 20):
        import datetime as _dt
        import time

        end = time.time() - minutes_ago * 60
        # 日期**必须跟当天走**：`_pending_run` 有「(今天 - 活动日期) > 1 天就不提醒」
        # 这道卡，写死 2026-11-27 的用例在 11-29 之后会整片变红（2026-11-29 遇到）。
        self.store.conn.execute(
            "INSERT OR REPLACE INTO activities(activity_id,date,type,name,"
            "distance_m,duration_s,start_ts) VALUES(?,?,?,?,?,?,?)",
            (aid, _dt.date.today().isoformat(), "running", "晨跑", 8000.0, 2400.0,
             end - 2400))
        self.store.conn.commit()

    def _catch(self, force: bool):
        import datetime as _dt

        from garmin_cn import bg as B

        return B.catch_up(store=self.store, today=_dt.date.today().isoformat(),
                          force=force)

    def test_survives_page_sync(self):
        # 首页刚同步过：后台这一轮会被 10 分钟闸挡掉，没有网络请求
        import time

        self.store.set_meta("auto_sync_at",
                            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()))
        self._add_run("run1", minutes_ago=20)
        r = self._catch(force=False)
        run = r.get("run_new") or {}
        self.assertEqual(run.get("aid"), "run1",
                         f"首页同步过的跑步没被带出来，通知会永久丢失：{r}")
        # 弹过一次就不再重复
        r2 = self._catch(force=False)
        self.assertFalse(r2.get("run_new"), f"同一条跑步重复提醒了：{r2}")

    def test_nudge_does_not_eat_it(self):
        # nudge（force）在 Kotlin 侧刻意不弹，所以它不能推进游标
        self._add_run("run1", minutes_ago=20)
        self._catch(force=True)
        self.assertNotEqual(self.store.get_meta("notify_run"), "run1",
                            "nudge 把游标吃掉了，周期任务就再也不会弹这条")
        r = self._catch(force=False)
        self.assertEqual((r.get("run_new") or {}).get("aid"), "run1",
                         "nudge 之后周期性任务没补上这条提醒")

    def test_old_run_is_not_notified(self):
        # 半年前的跑步不该弹「刚跑完」：`_latest_run` 有 3 小时窗
        self._add_run("old", minutes_ago=6 * 60)
        r = self._catch(force=False)
        self.assertFalse(r.get("run_new"), f"把几小时前的跑步当成刚跑完：{r}")

    def test_no_start_ts_still_gated_by_date(self):
        # 高驰/Keep 的记录没有 start_ts，3 小时窗会被跳过——必须再按日期卡一道，
        # 否则升级后第一次跑就会把上周的跑步弹成「刚跑完」
        import time

        end = time.time() - 60
        self.store.conn.execute(
            "INSERT INTO activities(activity_id,date,type,name,distance_m,"
            "duration_s,start_ts) VALUES(?,?,?,?,?,?,?)",
            ("coros1", "2026-11-20", "running", "高驰跑步", 8000.0, 2400.0, 0))
        self.store.conn.commit()
        r = self._catch(force=False)
        self.assertFalse(r.get("run_new"), f"上周的跑步被当成刚跑完：{r}")

    def test_reported_even_when_groups_fail(self):
        # 组 token 过期（拉不到组列表）不该把「我刚跑完」这条也吞掉
        from garmin_cn import account, group as G

        self._add_run("run1", minutes_ago=20)
        old_in, old_grp = account.logged_in, G.groups
        try:
            account.logged_in = lambda: True
            G.groups = lambda: {"ok": False, "error": "token 过期"}
            r = self._catch(force=False)
        finally:
            account.logged_in, G.groups = old_in, old_grp
        self.assertEqual((r.get("run_new") or {}).get("aid"), "run1",
                         f"组同步失败时把跑完提醒一起丢了：{r}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
