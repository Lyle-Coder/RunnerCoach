# -*- coding: utf-8 -*-
"""力量课的动作组：**唯一入口**，全部通道都不依赖网页登录。

2026-12-16 之前这里只有一条路：网页登录态的
`/activity-service/activity/{id}/exerciseSets`。JWT_WEB 几小时就过期，续签
失败人体图就断供——和分圈是同一个病根。现在按成本/可靠性排队：

0. **本地活动行的 `raw`**（`from_raw`）：同步时佳明活动列表就带
   `summarizedExerciseSets`，`parse_activity` 把整条存进了 `activities.raw`。
   零网络、零 key、零登录态——没配 key 的 App 用户靠这条出图。首页首屏也
   只读这里，不为了一行剪影去联网。由 `decorate_art` 直接调，不进下面的 fetch。
1. **官方 API key 的活动明细**：`summarizedExerciseSets`。佳明 Personal API
   的 detail/list 都带它，而且**含用户在 Connect 里改过的动作**（比 FIT 准）。
   只有按动作的汇总（sets/reps/volume），没有逐组明细，但底纹只需要这些。
2. **原始 FIT 的 set 消息**（global 225）：逐组 category/reps，key 通道的
   `/download-service/files/activity/{id}` 就能下。是手表当时的识别结果，
   Connect 里的更正不在里面；detail 没给汇总时兜底。
3. **网页登录态的 `/exerciseSets`**：逐组明细最全，但票会过期。只作为前两条
   都没数据时的兼容。

散在各处写 try/except 的后果已经见过了（天气那回）：请求 401 被吞掉，界面
少一块，用户以为数据丢了。所以也收成一个函数，失败一律返回 None——
少一行字而已，不该打断出图。

取不到不算错：没配 key、没网、佳明那次返回空 DTO，都是 None。
"""
from __future__ import annotations

# 佳明的动作类别是英文大写枚举（SQUAT / LUNGE / ...）。这里翻成人话，
# 只覆盖力量与核心常见的那批；认不出的返回空串，界面上直接不写——
# 与其显示「PLATE_TWIST」还不如什么都不说。
CAT_LABEL = {
    "SQUAT": "深蹲", "LUNGE": "弓步", "DEADLIFT": "硬拉",
    "CALF_RAISE": "提踵", "LEG_PRESS": "腿举", "LEG_CURL": "腿弯举",
    "LEG_EXTENSION": "腿屈伸", "LEG_RAISE": "举腿", "HIP_RAISE": "臀桥",
    "HIP_SWING": "摆髋", "HIP_STABILITY": "髋稳定", "GLUTE_BRIDGE": "臀桥",
    "CURL": "弯举", "BENCH_PRESS": "卧推", "CHEST_PRESS": "推胸",
    "FLYE": "飞鸟", "PUSH_UP": "俯卧撑", "DIP": "臂屈伸",
    "ROW": "划船", "PULL_UP": "引体向上", "PULL_DOWN": "下拉",
    "SHOULDER_PRESS": "肩推", "LATERAL_RAISE": "侧平举",
    "FRONT_RAISE": "前平举", "SHOULDER_STABILITY": "肩稳定",
    "TRICEPS_EXTENSION": "臂屈伸", "TRICEPS_PRESS": "窄推",
    "CORE": "核心", "PLANK": "平板支撑", "SIT_UP": "仰卧起坐",
    "CRUNCH": "卷腹", "RUSSIAN_TWIST": "俄罗斯转体",
    "BANDED_EXERCISES": "弹力带", "CARRY": "负重走", "FARMERS_WALK": "农夫走",
    "OLYMPIC_LIFT": "举重", "CLEAN": "翻站", "SNATCH": "抓举",
    "THROW": "投掷", "SLED": "推雪橇", "BATTLE_ROPE": "战绳",
    "KETTLEBELL_SWING": "壶铃摆", "BOX_JUMP": "跳箱", "JUMP_ROPE": "跳绳",
    "RUN": "跑", "WALK": "走", "BIKE": "骑", "SWIM": "游",
    "YOGA": "瑜伽", "STRETCH": "拉伸", "MOBILITY": "灵活性",
    "BREATHWORK": "呼吸", "MEDITATION": "冥想",
    # FIT ExerciseCategory 里常见、但原先只在网页端点见过的几个
    "HYPEREXTENSION": "下背伸展", "SHRUG": "耸肩", "CHOP": "砍劈",
    "PLYO": "爆发跳", "TOTAL_BODY": "全身",
}
# 动作 → 练到的肌肉分区。key 与 `card._body_svg()` 里的 data-m 一一对应：
# chest 胸 / abs 腹 / shoulders 三角 / biceps 二头 / triceps 三头 /
# lats 背阔 / lower_back 下背 / glutes 臀 / quads 股四头 / hams 腘绳 / calves 小腿。
# 只写**主要发力**的那块，不追求解剖学完整——底纹要的是「这节课练了哪儿」，
# 把协同肌全标上等于全亮，反而看不出重点。
CAT_MUSCLES = {
    "SQUAT": ("quads", "glutes"),
    "LUNGE": ("quads", "glutes"),
    "DEADLIFT": ("hams", "glutes", "lower_back"),
    "CALF_RAISE": ("calves",),
    "LEG_PRESS": ("quads", "glutes"),
    "LEG_CURL": ("hams",),
    "LEG_EXTENSION": ("quads",),
    "LEG_RAISE": ("abs",),
    "HIP_RAISE": ("glutes", "hams"),
    "GLUTE_BRIDGE": ("glutes", "hams"),
    "HIP_SWING": ("glutes",),
    "HIP_STABILITY": ("glutes",),
    "CORE": ("abs", "lower_back"),
    "PLANK": ("abs",),
    "SIT_UP": ("abs",),
    "CRUNCH": ("abs",),
    "RUSSIAN_TWIST": ("abs",),
    "CURL": ("biceps",),
    "BENCH_PRESS": ("chest", "triceps"),
    "CHEST_PRESS": ("chest", "triceps"),
    "PUSH_UP": ("chest", "triceps"),
    "FLYE": ("chest",),
    "DIP": ("triceps", "chest"),
    "TRICEPS_EXTENSION": ("triceps",),
    "TRICEPS_PRESS": ("triceps",),
    "ROW": ("lats", "biceps"),
    "PULL_UP": ("lats", "biceps"),
    "PULL_DOWN": ("lats",),
    "SHOULDER_PRESS": ("shoulders", "triceps"),
    "LATERAL_RAISE": ("shoulders",),
    "FRONT_RAISE": ("shoulders",),
    "SHOULDER_STABILITY": ("shoulders",),
    "CARRY": ("abs", "shoulders"),
    "FARMERS_WALK": ("abs", "shoulders"),
    # FIT summary 会直接给这些类别：不补肌肉映射，人体图还是画不出来
    "HYPEREXTENSION": ("lower_back", "glutes"),
    "SHRUG": ("shoulders",), "CHOP": ("abs", "shoulders"),
    "PLYO": ("quads", "calves"), "TOTAL_BODY": ("chest", "abs", "quads"),
    "BANDED_EXERCISES": ("glutes", "shoulders"),
    "BATTLE_ROPE": ("shoulders", "abs"),
    "BOX_JUMP": ("quads", "glutes"), "JUMP_ROPE": ("calves", "quads"),
    "SLED": ("quads", "glutes"), "KETTLEBELL_SWING": ("glutes", "hams"),
}

# 这些不算「动作」：佳明没识别出来（UNKNOWN），或只是过渡
_SKIP = {"", "UNKNOWN", "NONE", "OTHER", "TOTAL", "REST"}

# 一图流方块里最多写几个动作：半栏宽约 170 px，12 px 字大概装 3 个两字词。
TOP_N = 3

# summarizedExerciseSets 的 category 通常是 FIT 类别（BENCH_PRESS），但 Connect
# 也会回具体动作名（BARBELL_BENCH_PRESS / LAT_PULLDOWN）。剥掉器械/体位前缀
# 再认一次，认不出就跳过这个动作——组数仍然计入，只是不写动作名。
_PREFIX = ("BARBELL_", "DUMBBELL_", "CABLE_", "SMITH_", "PLATE_", "KB_",
           "WEIGHTED_", "ASSISTED_", "BODYWEIGHT_", "MACHINE_", "LEVERAGE_",
           "INCLINE_", "DECLINE_", "SEATED_", "STANDING_", "LYING_",
           "SINGLE_ARM_", "ALTERNATING_", "TWO_ARM_")
_ALIAS = {
    "LATPULLDOWN": "PULL_DOWN", "LAT_PULLDOWN": "PULL_DOWN",
    "PULLDOWN": "PULL_DOWN", "PUSHUP": "PUSH_UP", "PULLUP": "PULL_UP",
    "OVERHEAD_PRESS": "SHOULDER_PRESS", "SHOULDER_PRESS": "SHOULDER_PRESS",
    "FACE_PULL": "ROW", "ROMANIAN_DEADLIFT": "DEADLIFT",
    "GOOD_MORNING": "DEADLIFT", "GLUTE_BRIDGE": "GLUTE_BRIDGE",
    "BACK_EXTENSION": "HYPEREXTENSION", "LOWER_BACK_EXTENSION": "HYPEREXTENSION",
    "LEG_PRESS": "LEG_PRESS", "LEG_EXTENSION": "LEG_EXTENSION",
}


def norm_cat(cat, sub=None) -> str:
    """动作类别/具体动作名 → 我们枚举里的 key；认不出返回空串。"""
    import re

    def canon(x):
        return re.sub(r"[^A-Z0-9]+", "_", str(x or "").upper()).strip("_")

    for raw in (canon(cat), canon(sub)):
        if not raw:
            continue
        if raw in CAT_LABEL:
            return raw
        if raw in _ALIAS:
            return _ALIAS[raw]
        t = raw
        while True:                      # 可能叠着前缀：INCLINE_DUMBBELL_BENCH_PRESS
            nxt = t
            for p in _PREFIX:
                if nxt.startswith(p):
                    nxt = nxt[len(p):]
                    break
            if nxt == t:
                break
            t = nxt
        if t in CAT_LABEL:
            return t
        if t in _ALIAS:
            return _ALIAS[t]
    return ""


def from_summary(items) -> dict | None:
    """`summarizedExerciseSets` / FIT set 聚合 → 界面用的动作摘要。

    每项是「一个动作的总计」而不是逐组，所以 `sets` 直接相加；认不出的动作
    只贡献组数/次数，不进 `cats`（底纹上宁可少亮一块，也不要写错动作）。
    """
    sets = reps = 0
    cats: dict[str, int] = {}
    for it in items or []:
        if not isinstance(it, dict):
            continue
        try:
            n = max(0, int(it.get("sets") or 0))
            r = max(0, int(it.get("reps") or it.get("repetitions") or 0))
        except (TypeError, ValueError):
            continue
        if n <= 0 and r <= 0:
            continue
        sets += n
        reps += r
        cat = norm_cat(it.get("category") or it.get("exerciseCategory"),
                       it.get("subCategory") or it.get("exerciseName"))
        if cat:
            cats[cat] = cats.get(cat, 0) + n
    if sets <= 0:
        return None
    top = sorted(cats.items(), key=lambda kv: -kv[1])[:TOP_N]
    return {"sets": sets, "reps": reps, "cats": [[k, v] for k, v in top]}


def _summary_items(payload) -> list | None:
    """活动明细里翻 `summarizedExerciseSets`，兼容套了一层 activity 的返回。"""
    if isinstance(payload, list):
        for x in payload[:3]:
            got = _summary_items(x)
            if got:
                return got
        return None
    if not isinstance(payload, dict):
        return None
    for key in ("summarizedExerciseSets", "exerciseSetsSummary"):
        v = payload.get(key)
        if isinstance(v, list) and v:
            return v
    for key in ("activity", "activityDetail", "activitySummary"):
        got = _summary_items(payload.get(key))
        if got:
            return got
    return None


def from_raw(raw) -> dict | None:
    """从本地缓存的活动行 `raw` 里解析动作组——**第一通道，零网络**。

    佳明活动列表接口 `search/activities` 每条就带 `summarizedExerciseSets`，
    同步时 `parse_activity` 把整条原始对象存进了 `activities.raw`。所以动作组
    早在本地库里了，只是以前没人去读。这一条不依赖 API key、不依赖登录态，
    App（没配 key 的普通用户）也能用——正是「摆脱会话依赖」要的那条路。

    配合 `decorate_art`：它拿不到 detail 时先看这里，拿到的组数标进 detail
    缓存，下次首页首屏只读缓存就能画出人体图。
    """
    items = _summary_items(raw)
    return from_summary(items) if items else None


def fetch_api_key(activity_id) -> dict | None:
    """官方 API key 通道：活动明细里的 `summarizedExerciseSets`（含 Connect 更正）。"""
    from . import garmin_api as GA

    try:
        detail = GA.get(f"/activity-service/activity/{activity_id}")
    except Exception:      # noqa: BLE001 - 没配 key / 404 / 断网都走下一条
        return None
    items = _summary_items(detail)
    return from_summary(items) if items else None


def fetch_fit(activity_id) -> dict | None:
    """官方 API key 通道兜底：原始 FIT 的 set 消息（global 225）。"""
    try:
        from . import fitlaps as F
        fit = F.fetch_fit(activity_id)
    except Exception:      # noqa: BLE001
        return None
    if not fit:
        return None
    try:
        return F.build_sets(fit)
    except Exception:      # noqa: BLE001 - 解析失败不该打断出图
        return None


def label(cat) -> str:
    """类别 → 中文。认不出返回空串（宁可不说，也不摆英文枚举）。"""
    return CAT_LABEL.get(str(cat or "").upper().strip(), "")


def ok(ex) -> bool:
    """有没有可用的动作摘要。只看组数：空 DTO 会返回一整个全 None 的 dict。"""
    return isinstance(ex, dict) and int(ex.get("sets") or 0) > 0


def summarize(sets: list | None) -> dict | None:
    """把 exerciseSets 压成界面能直接画的小字典。

    只留三样：**有效组数**、**总次数**、**动作类别 top N**。
    完整的 33 组里每个都带四十来个速度/功率字段（几乎全是 null），
    整包塞进 payload 只是让 sqlite 变大。

    `setType` 只认 ACTIVE：佳明把组间休息也当成一条 set（setType=REST），
    数进去「32 组」会变成「33 组」，而休息不算训练量。
    """
    if not isinstance(sets, list):
        return None
    act = [s for s in sets
           if isinstance(s, dict)
           and str(s.get("setType") or "ACTIVE").upper() == "ACTIVE"]
    if not act:
        return None
    reps = 0
    cats: dict[str, int] = {}
    first: dict[str, int] = {}
    for idx, s in enumerate(act):
        try:
            reps += int(s.get("repetitionCount") or 0)
        except (TypeError, ValueError):
            pass
        # exercises[0] 是佳明判定的「最可能」那个；后面几项是候选，
        # 带 probability，但基本是 0，拿来凑数只会写错动作。
        ex = (s.get("exercises") or [{}])[0]
        cat = str((ex or {}).get("category") or "").upper().strip()
        if cat in _SKIP or not label(cat):
            continue
        cats[cat] = cats.get(cat, 0) + 1
        first.setdefault(cat, idx)
    # 组数多的先写；一样多就按**先练的**排——按字母序会让「硬拉」跑到
    # 「深蹲」前面，读起来跟训练顺序对不上。
    top = sorted(cats.items(), key=lambda kv: (-kv[1], first.get(kv[0], 0)))[:TOP_N]
    return {"sets": len(act), "reps": reps, "cats": [[k, v] for k, v in top]}


def fetch(activity_id) -> dict | None:
    """取一次动作组摘要：API key 明细 → FIT set → 网页登录态。

    前两条只要配了长期 key 就永远可用；登录态那条留作没配 key 的老用户兼容。
    票死了它还会续签重试一次（`JWT_WEB` 过期但 SSO 还在时 `_client()` 照样
    返回能发请求的 client，只是每个请求都 401）。
    """
    aid = str(activity_id)
    for getter in (fetch_api_key, fetch_fit, _fetch_web):
        try:
            got = getter(aid)
        except Exception:      # noqa: BLE001 - 一条断了换下一条
            continue
        if got is not None:
            return got
    return None


def _fetch_web(aid) -> dict | None:
    """网页登录态的逐组明细（最后一条兼容通道）。"""
    from . import appapi

    for getter in (appapi._client, appapi._renew_client):
        try:
            client = getter()
        except Exception:      # noqa: BLE001 - 没登录/没网：换下一条路
            continue
        if client is None:
            continue
        try:
            got = client.get(f"/activity-service/activity/{aid}/exerciseSets",
                             timeout=8, retries=1)
        except Exception:      # noqa: BLE001 - 401/超时都算这条没成
            continue
        out = summarize((got or {}).get("exerciseSets"))
        if out:
            return out
        # 200 但没有可用的组：这节课确实没记动作（瑜伽、室内操常见）。
        # 返回一个「空结果」而不是 None —— 两者的区别是能不能落库：
        # 空结果可以缓存（下次不用再问），None 是「这次没拿到」（可能是没网），
        # 不落库，下次还得试。混成一样会让瑜伽课每次出图都白跑一次请求。
        return {"sets": 0, "reps": 0, "cats": []}
    return None


def ensure(activity_id, detail: dict | None, save=None) -> dict | None:
    """缺动作摘要就补一次，补到写回 `detail`（并调 `save` 落库）。

    `save` 传一个无参函数（调用方知道该往哪儿写），写失败不影响本次渲染。
    """
    detail = detail if isinstance(detail, dict) else {}
    if "exercise" in detail:
        # 已经有结论：要么有动作，要么明确「这节课没记动作」。都不必再问。
        return detail["exercise"] if ok(detail["exercise"]) else None
    fresh = fetch(activity_id)
    if fresh is None:
        # 没登录/没网：不落库，下次出图再试
        return None
    detail["exercise"] = fresh if ok(fresh) else None
    if save is not None:
        try:
            save()
        except Exception:      # noqa: BLE001 - 写不进库也不该让这一页挂掉
            pass
    return detail["exercise"]


def muscles(cats) -> dict[str, int]:
    """动作类别 → 各肌肉分区的**组数**。用于底纹上分主练/次练两档。

    按组数累加而不是只做并集：深蹲 4 组、提踵 3 组时，股四头该比小腿亮。
    底纹要能看出「这节课主要练什么」，全标成一样亮就等于没说。
    """
    out: dict[str, int] = {}
    for cat, n in (cats or []):
        for m in CAT_MUSCLES.get(str(cat or "").upper(), ()):
            out[m] = out.get(m, 0) + int(n or 0)
    return out


def text(ex: dict | None) -> str:
    """方块副行那句「弓步 · 深蹲 · 硬拉」。没有可认的动作就返回空串。"""
    if not isinstance(ex, dict):
        return ""
    names = [label(k) for k, _ in (ex.get("cats") or []) if label(k)]
    return " · ".join([n for n in names if n][:TOP_N])


def check() -> None:
    """正反例自检（`cli.py selftest` 会调）。"""
    assert label("SQUAT") == "深蹲" and label("unknown") == ""
    assert label("PLATE_TWIST") == "", "英文枚举不该直接透给界面"

    sets = [
        {"setType": "ACTIVE", "repetitionCount": 12,
         "exercises": [{"category": "SQUAT"}]},
        {"setType": "REST", "repetitionCount": None,
         "exercises": [{"category": "UNKNOWN"}]},
        {"setType": "ACTIVE", "repetitionCount": 10,
         "exercises": [{"category": "SQUAT"}]},
        {"setType": "ACTIVE", "repetitionCount": 8,
         "exercises": [{"category": "LUNGE"}]},
        {"setType": "ACTIVE", "repetitionCount": 15,
         "exercises": [{"category": "UNKNOWN"}]},
        {"setType": "ACTIVE", "repetitionCount": 9,
         "exercises": [{"category": "DEADLIFT"}]},
        {"setType": "ACTIVE", "repetitionCount": 9,
         "exercises": [{"category": "DEADLIFT"}]},
        {"setType": "ACTIVE", "repetitionCount": 9,
         "exercises": [{"category": "HIP_RAISE"}]},
    ]
    got = summarize(sets)
    assert got["sets"] == 7, got            # 休息那组不算
    assert got["reps"] == 72, got           # 12+10+8+15+9+9+9
    cats = dict(got["cats"])
    assert cats == {"SQUAT": 2, "DEADLIFT": 2, "LUNGE": 1}, got
    assert len(got["cats"]) == TOP_N, "方块里最多写三个动作"
    assert text(got) == "深蹲 · 硬拉 · 弓步", text(got)

    assert summarize([]) is None and summarize(None) is None
    assert summarize([{"setType": "REST"}]) is None, "只有休息组不算练过"
    assert not ok({"sets": 0}) and ok({"sets": 3})
    # 全是没识别的动作：摘要还在（组数/次数有用），但动作行是空的
    blind = summarize([{"setType": "ACTIVE", "repetitionCount": 10,
                        "exercises": [{"category": "UNKNOWN"}]}])
    assert blind and blind["sets"] == 1 and text(blind) == ""

    # ---- 无会话通道：API key 明细的 summarizedExerciseSets ----
    assert norm_cat("BARBELL_BENCH_PRESS") == "BENCH_PRESS", norm_cat("BARBELL_BENCH_PRESS")
    assert norm_cat("LAT_PULLDOWN") == "PULL_DOWN"
    assert norm_cat("INCLINE_DUMBBELL_BENCH_PRESS") == "BENCH_PRESS"
    assert norm_cat("UNKNOWN") == "" and norm_cat("") == ""
    summary = [
        {"category": "BENCH_PRESS", "sets": 4, "reps": 32},
        {"category": "BARBELL_BENCH_PRESS", "subCategory": "BARBELL_BENCH_PRESS",
         "sets": 2, "reps": 16},
        {"category": "SQUAT", "sets": 2, "reps": 16},
        {"category": "UNKNOWN", "sets": 1, "reps": 0},
    ]
    got2 = from_summary(summary)
    assert got2["sets"] == 9 and got2["reps"] == 64, got2
    assert dict(got2["cats"]) == {"BENCH_PRESS": 6, "SQUAT": 2}, got2
    assert text(got2) == "卧推 · 深蹲", text(got2)
    assert from_summary([]) is None
    assert _summary_items({"activity": {"summarizedExerciseSets": summary}}) == summary
    assert _summary_items({"summarizedExerciseSets": summary}) == summary
    # 认不出的动作仍算组数，只是不写名字
    assert from_summary([{"category": "POSE", "sets": 3, "reps": 0}])["sets"] == 3

    # 通道顺序钉死：key 明细 → FIT set → 登录态，前两条坏了也不影响第三条
    _src = (__import__("pathlib").Path(__file__).with_name("exercise.py")
            .read_text(encoding="utf-8"))
    assert "for getter in (fetch_api_key, fetch_fit, _fetch_web):" in _src, \
        "动作组通道顺序被改了，可能重新依赖登录态"
    from . import fitlaps as _F
    _F.check()
