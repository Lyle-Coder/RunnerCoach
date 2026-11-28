# -*- coding: utf-8 -*-
"""接口子进程：一个进程只服务一个用户，输出一行 JSON。

    GARMIN_HOME=/opt/runnercoach/users/7 python3 api_worker.py today '{}'

为什么是子进程
--------------
`garmin_cn.appapi` 的 `HOME` / `DB` 是模块级常量，一个进程只能指一个
`GARMIN_HOME`。网页版是多用户的，父进程直接 import 会串号——和
`web_render.py` 完全同一个理由，所以也是同一个解法。

出错时往 stderr 写一行原因、退出码非 0，父进程把它变成 503 的 error 字段。
"""
from __future__ import annotations

import datetime as dt
import json
import sys


def main() -> int:
    kind = sys.argv[1] if len(sys.argv) > 1 else "today"
    try:
        payload = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    except ValueError:
        payload = {}

    if kind not in ("today", "sync_pull", "sync_push", "share_meta",
                    "plan_check", "sports_get", "sports_save", "native",
                    "posture_assess", "posture_clear", "event", "training",
                    "meal_estimate", "clips"):
        print(f"unknown view: {kind}", file=sys.stderr)
        return 2

    from garmin_cn import appapi as A
    from garmin_cn import store as ST
    from garmin_cn import todayapi as T

    if kind in ("sports_get", "sports_save"):
        # 运动设置：读/写用户目录下的 config.json。校验在 sports.save_settings
        # 一处，App 里的表单（/__sports）和这里调的是同一个函数。
        from garmin_cn import sports as S

        if kind == "sports_get":
            out = {"ok": True, "values": S.settings_payload()}
        else:
            vals = payload.get("values") or {}
            try:
                S.save_settings({str(k): ("" if v is None else str(v))
                                 for k, v in vals.items()})
            except (ValueError, OSError) as e:
                out = {"ok": False, "error": str(e)}
            else:
                out = {"ok": True, "values": S.settings_payload()}
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        return 0

    if kind == "plan_check":
        # 只校验不落盘：编辑页保存前问一句「这样填行不行」。
        from garmin_cn import planedit as PE

        try:
            day = PE.check_day(str(payload.get("date") or ""),
                               payload.get("items") or [],
                               rest=bool(payload.get("rest")),
                               note=str(payload.get("note") or ""))
        except (ValueError, TypeError) as e:
            out = {"ok": False, "error": str(e) or "这一天的安排不合法"}
        else:
            out = {"ok": True, "day": day}
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        return 0

    if kind == "share_meta":
        # 分享页要显示「标题 / 公里 / 配速」，这些只在用户自己的库里。
        # 建链接时取一次存进 shares 表，之后每次打开分享页都不用再算。
        aid = str(payload.get("aid") or "")
        s2 = ST.Store(A.DB)
        try:
            row = None
            for call in (lambda: s2.get_activity(activity_id=aid),
                         lambda: s2.get_activity(aid)):
                try:
                    row = call()
                    break
                except TypeError:
                    continue
            if not row:
                out = {"ok": False, "error": "库里没有这条活动"}
            else:
                try:
                    km = float(row.get("distance_m") or 0) / 1000.0
                except (TypeError, ValueError):
                    km = None

                def _num(key: str):
                    try:
                        v = float(row.get(key) or 0)
                    except (TypeError, ValueError):
                        return None
                    return v or None

                # 分享页除了「公里 / 配速」还要「时间 / 心率 / 爬升」——图没加载
                # 出来时（微信里常见）这几行是别人唯一能看到的东西。
                _ex = {}
                if _num("duration_s"):
                    _ex["dur_s"] = int(_num("duration_s"))
                if _num("avg_hr"):
                    _ex["hr"] = int(_num("avg_hr"))
                if _num("ascent"):
                    _ex["ascent"] = int(_num("ascent"))
                if row.get("date"):
                    _ex["date"] = str(row["date"])[:10]
                out = {"ok": True, "title": str(row.get("name") or "")[:80],
                       "km": round(km, 2) if km else None,
                       "pace_s": row.get("pace_s_km"), "extra": _ex}
        finally:
            try:
                s2.conn.close()
            except Exception:      # noqa: BLE001
                pass
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        return 0

    if kind in ("posture_assess", "posture_clear"):
        # 力量页（体态评估）：照片**不落盘**——父进程写进临时文件、这里读完
        # 立刻删，base64 只在内存里过一遍发给模型。照片走 argv 会超长度限制
        # （12 MB 的图 base64 之后 16 MB），所以传的是临时文件路径。
        from garmin_cn import posture as P

        if kind == "posture_clear":
            from garmin_cn import posturestore as PS

            PS.clear()
            out = {"ok": True}
        else:
            import base64
            from pathlib import Path as _P

            fp = _P(str(payload.get("path") or ""))
            move = str(payload.get("move") or "")
            mime = str(payload.get("mime") or "image/jpeg")
            try:
                raw = fp.read_bytes() if fp.is_file() else b""
            finally:
                try:
                    fp.unlink()
                except OSError:
                    pass
            if not raw:
                out = {"ok": False, "error": "没收到照片"}
            elif move not in P.MOVES:
                out = {"ok": False, "error": "未知动作"}
            else:
                try:
                    res = P.assess(base64.b64encode(raw).decode(), move, mime=mime)
                except Exception as e:      # noqa: BLE001 - 模型/解析都可能炸
                    out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
                else:
                    try:
                        from garmin_cn import posturestore as PS

                        PS.save_result(move, res)
                    except Exception:       # noqa: BLE001
                        pass
                    out = {"ok": True, "result": res}
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        return 0

    if kind == "meal_estimate":
        # 网页版「拍照 / 描述」记一餐。和 posture 完全同一套：父进程写临时
        # 文件、这里读完立刻删，base64 只在内存里过一次。识别本体是
        # `appapi.meal_estimate`——App 的 `meal_estimate` 也是它，口径只有一份。
        import base64
        from pathlib import Path as _P

        raw = b""
        _path = str(payload.get("path") or "")
        if _path:
            fp2 = _P(_path)
            try:
                raw = fp2.read_bytes() if fp2.is_file() else b""
            finally:
                try:
                    fp2.unlink()
                except OSError:
                    pass
        note = str(payload.get("note") or "").strip()[:400]
        mime = str(payload.get("mime") or "image/jpeg")
        if not raw and not note:
            out = {"ok": False, "error": "没有图片，也没有描述"}
        else:
            out = A.meal_estimate(base64.b64encode(raw).decode() if raw else "",
                                  mime, note)
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        return 0

    if kind == "training":
        # 训练导入的写动作。和 App 的 `/__training/*` 调同一组 appapi 函数，
        # 差别只在「谁读 JSON 谁读 HTTP 体」。
        from garmin_cn import appapi as AA

        act = str(payload.get("act") or "")
        if act == "auth":
            out = AA.coros_mcp_login_url()
        elif act == "finish":
            out = AA.coros_mcp_finish(str(payload.get("callback") or ""))
        elif act == "status":
            out = {**AA.coros_mcp_status(), **AA.coros_mcp_pending_info()}
        elif act == "submit":
            out = AA.coros_workout_submit(str(payload.get("preview_id") or ""))
        elif act == "check":
            out = AA.coros_workout_submit(str(payload.get("preview_id") or ""),
                                          check_only=True)
        elif act == "recheck":
            out = AA.coros_workout_check(str(payload.get("import_key") or ""))
        else:
            out = {"ok": False, "error": f"不认识的动作：{act}"}
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        return 0

    if kind == "event":
        # 赛事写动作：和 App 的 `__event/*` 调**同一个** `eventact.act`，
        # 两边只有「结果怎么变成跳转」不同（App 是 303 Handler，这边回 JSON）。
        from garmin_cn import eventact

        # `attach` 要文件字节：父进程把 raw body 写进临时文件，这里读完就删
        # （20 MB 的 PDF 走 argv 会超长度限制，只能走文件）。
        blob = None
        _tmp = str(payload.get("path") or "")
        if _tmp:
            from pathlib import Path as _P

            try:
                _p = _P(_tmp)
                blob = _p.read_bytes() if _p.is_file() else None
            finally:
                try:
                    _P(_tmp).unlink()
                except OSError:
                    pass
        out = eventact.act(str(payload.get("act") or ""),
                           payload.get("form") or {}, blob=blob)
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        return 0

    if kind == "clips":
        # 回放素材（照片 / 视频）。App 是相册选完原生拷进 data/media 再登记；
        # 网页版把上传字节落到 tmp/ 之后走这里，落盘 + 登记 + 探测同一套。
        from garmin_cn import appapi as AA

        # 先清一遍过期副本：网页上传的素材只留 8 小时（`mediaclean.HOURS`）。
        # 放在动作之前，打开素材库看到的就是清完的列表；清理失败绝不能
        # 连累列表/上传本身——那等于「为了打扫卫生把灯关了」。
        try:
            import mediaclean as MC

            MC.purge(AA.HOME)
        except Exception:        # noqa: BLE001
            pass

        act = str(payload.get("act") or "")
        if act == "upload":
            out = AA.clips_upload(str(payload.get("path") or ""),
                                  str(payload.get("name") or ""),
                                  float(payload.get("taken_ms") or 0))
        elif act == "list":
            out = AA.clips_list()
        elif act == "remove":
            out = AA.clips_remove_many(payload.get("ids") or [])
        else:
            out = {"ok": False, "error": f"不认识的动作：{act}"}
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        return 0

    if kind == "native":
        # 通用转发：{fn, kwargs} → garmin_cn.native 里同名函数。
        # 这样「App 上的 /api/v1/ai*」可以 1:1 映射到网页版，不用每加一个
        # 接口就改一遍 if 链（原来那种写法漏一个就是 404）。
        from garmin_cn import appapi as AA
        from garmin_cn import native as N

        _name = str(payload.get("fn") or "")
        # 先找 native（页面聚合层），再退到 appapi（业务层）：
        # `mi_status` / `body_sources` / `mi_pending_info` 这类只在 appapi 上，
        # 只认 native 的话会静默回「没有这个接口」，页面就永远显示「未连接」。
        fn = getattr(N, _name, None)
        if not callable(fn):
            fn = getattr(AA, _name, None)
        if not callable(fn):
            out = {"ok": False, "error": f"没有这个接口：{_name}"}
        else:
            _args = payload.get("args")
            try:
                # 有些接口只收一个 payload dict（`ai_meal_add` / `ai_quick_edit`），
                # 用 kwargs 传 body 会变成 `items=`、`action=` 这种「参数不对」。
                # 所以允许 {fn, args:[payload]} 这种按位置传的形状。
                if isinstance(_args, list):
                    out = fn(*_args)
                else:
                    out = fn(**(payload.get("kwargs") or {}))
            except TypeError as e:
                out = {"ok": False, "error": f"参数不对：{e}"}
            except Exception as e:      # noqa: BLE001 - 模型/网络都可能炸
                out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        return 0

    if kind in ("sync_pull", "sync_push"):
        from pathlib import Path

        from api import sync as SY

        s = ST.Store(A.DB)
        try:
            plan = {}
            try:
                plan = A.plan(False, fetch_missing=False) or {}
            except Exception:      # noqa: BLE001 - 计划坏了不该让同步整体失败
                plan = {}
            if kind == "sync_pull":
                out = SY.pull(s, Path(A.HOME), int(payload.get("cursor") or 0),
                              int(payload.get("window") or 35), plan=plan)
            else:
                out = SY.push(s, Path(A.HOME), payload.get("ops") or [],
                              int(payload.get("cursor") or 0))
                # 推完顺手把最新状态带回去：客户端少一次往返，弱网下差别明显。
                out["pull"] = SY.pull(s, Path(A.HOME),
                                      int(payload.get("cursor") or 0),
                                      int(payload.get("window") or 35),
                                      plan=A.plan(False, fetch_missing=False) or plan)
        finally:
            try:
                s.conn.close()
            except Exception:      # noqa: BLE001
                pass
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        return 0

    today = dt.date.today().isoformat()
    want = str(payload.get("date") or "")[:10]
    # 指定日期＝回看：那天如果有数据就用那天，没有就退回「最后一天」，
    # 但 data_date 会如实告诉前端「这是哪天的数」。
    day = want or today
    s = ST.Store(A.DB)
    try:
        row = s.conn.execute(
            "SELECT MAX(date) FROM activities WHERE date<=?", (day,)).fetchone()
        have = s.conn.execute(
            "SELECT MAX(date) FROM daily WHERE date<=?", (day,)).fetchone()
        last = max([x[0] for x in (row, have) if x and x[0]] or [""]) or ""
        if last:
            day = last
        try:
            plan = A.plan(False, fetch_missing=False) or {}
        except Exception:      # noqa: BLE001 - 计划坏了不该让整页空着
            plan = {}
        dto = T.build(s, day, today=today if not want else day, plan=plan)
    finally:
        try:
            s.conn.close()
        except Exception:      # noqa: BLE001
            pass

    sys.stdout.write(json.dumps(dto, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
