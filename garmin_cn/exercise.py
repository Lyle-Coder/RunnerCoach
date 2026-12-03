# -*- coding: utf-8 -*-
"""力量课的动作组：**唯一入口**。

为什么单独一个模块：动作组不在活动明细里，是另一个端点
(`/activity-service/activity/{id}/exerciseSets`)，而且只有**登录态**通道有
——官方 API key 档位是 404（见 `activity.fetch_api` 的注释）。所以只取明细
的路径（fetch_api、早先缓存下来的 payload）天然没有动作，而一图流里力量课
的方块恰恰只有它有意义：距离恒为 0，说「0.00 km」等于什么都没说。

散在各处写 try/except 的后果已经见过了（天气那回）：请求 401 被吞掉，界面
少一块，用户以为数据丢了。所以也收成一个函数，失败一律返回 None——
少一行字而已，不该打断出图。

取不到不算错：没登录、没网、佳明那次返回空 DTO，都是 None。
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
}

# 这些不算「动作」：佳明没识别出来（UNKNOWN），或只是过渡
_SKIP = {"", "UNKNOWN", "NONE", "OTHER", "TOTAL", "REST"}

# 一图流方块里最多写几个动作：半栏宽约 170 px，12 px 字大概装 3 个两字词。
TOP_N = 3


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
    """取一次动作组摘要。票死了就续签重试（和天气、同步同一套口径）。

    **必须兜 `_renew_client()`**：`JWT_WEB` 只有几小时有效，票过期但 SSO 还
    在时 `_client()` 照样返回一个能发请求的 client，只是每个请求都 401。
    """
    from . import appapi

    aid = str(activity_id)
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
