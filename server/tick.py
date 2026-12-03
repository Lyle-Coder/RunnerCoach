# -*- coding: utf-8 -*-
"""定时预热：把该结算的组先结算掉，用户打开时就是最新状态。

    python tick.py              # 结算所有到期组 + 清一遍过期素材
    python tick.py --dry-run    # 只列出会结算哪些组，不写库
    python tick.py --quiet      # 没有要结算的就一声不吭（给高频 cron 用）
    python tick.py --no-media   # 只结算，不动素材（排查时用）
    python tick.py --no-members # 跳过「组员榜单兜底」（排查时用）
    python tick.py --no-mi      # 跳过小米票据续期（排查时用）
    python tick.py --no-garmin  # 跳过佳明票据续期（排查时用）

crontab（服务器是 UTC，脚本内部按北京时间算「今天」）：

    # 每天凌晨跑一次，把跨周的组结掉
    5 0 * * * cd /srv/runnercoach/server && /usr/bin/python3 tick.py >> /var/log/rc-tick.log 2>&1
    # 每 10 分钟兜一次：懒触发已经在管，这条只是让「周一第一个打开的人」更快
    */10 * * * * cd /srv/runnercoach/server && /usr/bin/python3 tick.py --quiet

为什么两段都要
--------------
cron 是**预热**，懒触发是**兜底**，两者不冲突：

- cron 在低峰期把重活做掉，用户请求时走热路径（只读，3 ms）
- cron 万一没跑（机器重启、任务被删、脚本报错），用户打开时 ensure 仍然会
  把该结算的补上，只是那一刻由这个用户承担 17 ms

四个设计约束
------------
1. **幂等**。`ensure` 用条件 UPDATE 抢 `settled_act`，跑一百次也只有一次生效。
2. **跨进程安全**。抢锁在数据库层（`BEGIN IMMEDIATE`），不是进程内锁——
   否则 cron 进程和 web 进程各算一遍。
3. **逐组短事务**。不要一个事务扫全表：结算一组几十毫秒，扫一百组会让写锁
   被占几秒，期间所有上报都排队。
4. **时区**。服务器多半是 UTC，直接用 `date.today()` 会在北京时间早上 8 点才
   跨日。所以按 `TICK_TZ_OFFSET`（默认 +8）算「今天」。
"""
from __future__ import annotations

import datetime as dt
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import expedition as EXP  # noqa: E402
import groups as G  # noqa: E402
import mediaclean as MC  # noqa: E402

TZ_OFFSET = int(os.environ.get("TICK_TZ_OFFSET", "8"))
USERS_DIR = Path(os.environ.get("RC_WEB_USERS")
                 or (Path(__file__).resolve().parent / "users"))


def today_local() -> dt.date:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=TZ_OFFSET)).date()


def due(today: dt.date) -> list[int]:
    """还没结算到位的组。只看已有赛季的——没开季的组等用户第一次打开再开，
    否则 cron 会给一堆三个月没人说话的组也造出赛季。"""
    with G.db() as c:
        rows = c.execute("SELECT * FROM group_run_season WHERE ended=0").fetchall()
    return [int(r["group_id"]) for r in rows if not EXP._is_ready(dict(r), today)]


def sweep_media(*, dry: bool = False, quiet: bool = False) -> dict:
    """网页上传素材的到期清理（默认 8 小时，见 `mediaclean.py`）。

    为什么挤在 tick 里：`tick` 已经是「每 10 分钟跑一次、以 `runnercoach`
    身份跑、幂等」的进程，素材清理需要的东西一模一样。另建一个 timer 只是
    多一份要记得装的东西（`deploy/install-*.sh` 漏一个就永远不生效）。

    读的是每个账号一个几 KB 的 `clips.json`，没有到期项就不写盘；
    实测几十个账号加起来不到 5 ms，不值得再加节流。
    """
    try:
        r = MC.sweep(USERS_DIR, apply=not dry)
    except Exception as e:      # noqa: BLE001 - 清理失败不该让赛季结算跑不掉
        if not quiet:
            print(f"素材清理失败：{type(e).__name__}: {e}", file=sys.stderr)
        return {"removed": 0, "freed": 0, "homes": 0}
    if r.get("removed") and not quiet:
        flag = "预计释放" if dry else "已释放"
        print(f"素材清理：{r['homes']} 个账号，删 {r['removed']} 项，"
              f"{flag} {r['freed'] / 1048576:.1f} MB（保留 {r['hours']} 小时）")
    return r


def run(*, dry: bool = False, quiet: bool = False,
        today: dt.date | None = None) -> dict:
    today = today or today_local()
    targets = due(today)
    if not targets:
        if not quiet:
            print(f"{today} 没有需要结算的组")
        return {"ok": True, "due": 0, "settled": 0, "failed": 0}

    if dry:
        print(f"{today} 需要结算 {len(targets)} 个组：{targets}")
        return {"ok": True, "due": len(targets), "settled": 0, "failed": 0,
                "groups": targets}

    t0 = time.perf_counter()
    ok = failed = 0
    for gid in targets:
        try:
            season, act, ended = EXP.ensure(gid, today)
            ok += 1
            if not quiet:
                flag = "已完结" if ended else f"第 {act} 幕"
                print(f"  [ok] 组 {gid} → {flag}")
        except Exception as e:  # noqa: BLE001 - 一个组坏了不能拖垮整轮
            failed += 1
            print(f"  [x]  组 {gid}: {type(e).__name__}: {e}", file=sys.stderr)
    cost = (time.perf_counter() - t0) * 1000
    if not quiet:
        print(f"{today} 扫描 {len(targets)} 组，成功 {ok}，失败 {failed}，"
              f"耗时 {cost:.0f} ms")
    return {"ok": failed == 0, "due": len(targets), "settled": ok,
            "failed": failed, "ms": round(cost)}


def mi_keepalive(quiet: bool = True) -> int:
    """网页版那份小米票据的续期。

    手机上是 App 的后台补传在续；**服务端这份是另一份独立凭据**（用户在网页
    登录小米时写的），以前没有任何东西碰它——放着一直凉到死，用户哪天在网页
    上同步体重才发现「登录已失效」。这里跟着 10 分钟的 tick 顺手续一下。

    真实请求受 `mi.keepalive` 内部的 12 小时节流约束（记账在该用户的 meta 表，
    失败会退避到最长一周），所以高频跑也不会拿一个死凭据去撞小米风控。

    返回真正换过票的账号数。一个账号出问题不能拖累别人，逐个 try。
    """
    from garmin_cn import mi as MI
    from garmin_cn.store import Store

    n = 0
    for auth in sorted(USERS_DIR.glob("*/data/mi_auth.json")):
        home = auth.parent.parent
        db = home / "data" / "garmin.db"
        if not db.is_file():
            continue
        st = None
        try:
            st = Store(db)
            r = MI.keepalive(home, store=st, min_hours=12)
            if r.get("ok") and not r.get("skip"):
                n += 1
            elif not quiet and r.get("skip") not in ("recent", "no_auth"):
                print(f"小米续期 {home.name}：{r.get('skip')} {r.get('reason', '')}")
        except Exception as e:      # noqa: BLE001 - 单个账号失败不影响其它人
            if not quiet:
                print(f"小米续期 {home.name} 失败：{type(e).__name__}: {e}",
                      file=sys.stderr)
        finally:
            try:
                if st is not None:
                    st.conn.close()
            except Exception:      # noqa: BLE001
                pass
    return n


GARMIN_KA = "garmin_ka_at"          # 上次成功续签（本地时间字符串）
GARMIN_KA_FAIL = "garmin_ka_fail"   # 上次续签失败：退避用，别拿死会话反复撞


def _minutes_ago(ts) -> float:
    """`YYYY-mm-dd HH:MM` 距现在多少分钟。读不到就当很久以前（0 太危险）。"""
    try:
        at = dt.datetime.strptime(str(ts or ""), "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return 1e9
    return (dt.datetime.now() - at).total_seconds() / 60


def garmin_keepalive(quiet: bool = True, min_hours: float = 12) -> int:
    """给每个有会话的账号续一次佳明票。

    以前服务端**完全没人管佳明凭据**：`JWT_WEB` 只有几小时，SSO 会话更久，
    但没人访问网页版就不会有人续——放着一路凉到 SSO 也过期，之后再想续都
    续不动，只能人登一次。用户看到的就是「网页版过一阵子就要重新登录」。

    这里跟着 10 分钟的 tick 顺手续：`auth.renew()` 不碰密码，靠 SSO 会话
    回门户走一趟换新票。12 小时节流（JWT 够撑到下一轮）；失败退避 6 小时，
    免得一个死会话每十分钟被撞一次。

    续不上不是 bug：SSO 真过期了，佳明要人机校验，只能人去登一次。这时记
    一笔失败时间，界面据此说「需要登录」，而不是含糊的「未登录」。

    返回真正换到新票的账号数。一个账号出问题不能拖累别人，逐个 try。
    """
    from garmin_cn.auth import GarminCNAuth
    from garmin_cn.store import Store

    n = 0
    for sess in sorted(USERS_DIR.glob("*/data/session.json")):
        home = sess.parent.parent
        db = home / "data" / "garmin.db"
        if not db.is_file():
            continue
        st = None
        try:
            st = Store(db)
            if _minutes_ago(st.get_meta(GARMIN_KA)) < min_hours * 60:
                continue
            if _minutes_ago(st.get_meta(GARMIN_KA_FAIL)) < 6 * 60:
                continue
            auth = GarminCNAuth(home)
            # 先留一份字节快照：`renew()` 的请求本身会轮换 Cookie 并**自动
            # 落盘**，续不上时那份半截状态就留在文件里了——下一次连原始
            # SSO Cookie 都没了，比不续还糟（2026-12-02 实测踩到：一次失败
            # 的续签把还能用的票写成了 401）。失败就原样写回。
            _snap = sess.read_bytes() if sess.is_file() else None
            ok = bool(auth.renew())
            if not ok and _snap is not None:
                try:
                    sess.write_bytes(_snap)
                except Exception:      # noqa: BLE001 - 写不回去也只能认了
                    pass
            stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
            if ok:
                st.set_meta(GARMIN_KA, stamp)
                st.set_meta(GARMIN_KA_FAIL, "")
                n += 1
            else:
                st.set_meta(GARMIN_KA_FAIL, stamp)
                if not quiet:
                    print(f"佳明续签 {home.name}：续不上（SSO 多半已过期，需要人登一次）",
                          file=sys.stderr)
        except Exception as e:      # noqa: BLE001 - 单个账号失败不影响其它人
            if not quiet:
                print(f"佳明续签 {home.name} 失败：{type(e).__name__}: {e}",
                      file=sys.stderr)
        finally:
            try:
                if st is not None:
                    st.conn.close()
            except Exception:      # noqa: BLE001
                pass
    return n


def main() -> int:
    dry = "--dry-run" in sys.argv
    quiet = "--quiet" in sys.argv
    # 建表是幂等的。第一次部署时 cron 可能先于 web 起来，不能让它因为
    # 「表还不存在」直接崩掉——那会在日志里留一条看不懂的 traceback。
    G.init_db()
    EXP.init_db()
    # 素材到期清理先做：和赛季内容配没配无关，配漏了内容也得照样清磁盘。
    if "--no-media" not in sys.argv:
        sweep_media(dry=dry, quiet=quiet)
    # 组员榜单兜底：服务端上有库的人，替他补一次日汇总（不补格子，见
    # `groups.push_members`）。App 不再上报、又不开网页的人靠这一步不掉榜。
    if "--no-members" not in sys.argv:
        try:
            r = G.push_members(USERS_DIR)
            if not quiet and r.get("homes"):
                print(f"组员榜单兜底：{r['homes']} 个账号，写 {r['saved']} 天")
        except Exception as e:      # noqa: BLE001 - 兜底失败不该拦住结算
            if not quiet:
                print(f"组员榜单兜底失败：{type(e).__name__}: {e}", file=sys.stderr)
    # 小米票据续期：和赛季结算完全无关，配没配内容都要做——它是「网页版同步
    # 体重还要不要重新登录」的唯一保命机制。放在结算之前：结算可能因为内容
    # 没配而提前 return，票据不该跟着没人管。
    if "--no-mi" not in sys.argv:
        try:
            _mn = mi_keepalive(quiet=quiet)
            if not quiet and _mn:
                print(f"小米票据续期：{_mn} 个账号换到新票")
        except Exception as e:      # noqa: BLE001 - 续期失败不能挡住结算
            if not quiet:
                print(f"小米票据续期失败：{type(e).__name__}: {e}", file=sys.stderr)

    # 佳明续签：同样与结算无关，而且**必须在结算之前**——结算可能因为内容
    # 没配提前 return，凭据不该跟着没人管。续的是网页版那份 session，
    # 手机端有自己的后台补传，两边互不影响。
    if "--no-garmin" not in sys.argv:
        try:
            _gn = garmin_keepalive(quiet=quiet)
            if not quiet and _gn:
                print(f"佳明票据续期：{_gn} 个账号换到新票")
        except Exception as e:      # noqa: BLE001
            if not quiet:
                print(f"佳明票据续期失败：{type(e).__name__}: {e}", file=sys.stderr)
    # 内容没配就别跑了，免得刷一屏 503 日志
    if not EXP.POOL_PATH.is_file():
        print(f"赛季内容未配置：{EXP.POOL_PATH}", file=sys.stderr)
        return 2
    r = run(dry=dry, quiet=quiet)
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
