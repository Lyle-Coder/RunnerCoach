"""爬楼降级解析原型：拿不到佳明按组分圈时，用序列高程自己切「上楼—下楼」往复。

背景：佳明对爬楼课是事后补分圈的，刚跑完只给 1 km 自动圈。补的时候如果
续签被拒（403 /userprofile-service/socialProfile），就永远停在自动圈。
这里验证：只靠 series.points 的 ele，能不能还原出组数、每趟爬升、组间恢复。
"""
import json
import sys

D = json.load(open('data/stair_samples.json', encoding='utf-8'))


def smooth(vals, w):
    n = len(vals)
    out = []
    for i in range(n):
        a, b = max(0, i - w), min(n, i + w + 1)
        out.append(sum(vals[a:b]) / (b - a))
    return out


def zigzag(points, min_gain=15.0, win=5, min_dur=10.0):
    pts = [(p.get('t'), p.get('ele'), p.get('dist'), p.get('spd'), p.get('hr'))
           for p in points
           if p.get('t') is not None and p.get('ele') is not None]
    if len(pts) < 30:
        return []
    t = [p[0] for p in pts]
    e = smooth([p[1] for p in pts], win)
    n = len(e)
    ext = []
    for i in range(2, n - 2):
        lo, hi = max(0, i - win), min(n, i + win + 1)
        seg = e[lo:hi]
        if e[i] >= max(seg) and e[i] > min(seg):
            ext.append((i, e[i], 'peak'))
        elif e[i] <= min(seg) and e[i] < max(seg):
            ext.append((i, e[i], 'valley'))
    merged = []
    for i, v, kind in ext:
        if merged and merged[-1][2] == kind:
            if ((kind == 'peak' and v >= merged[-1][1])
                    or (kind == 'valley' and v <= merged[-1][1])):
                merged[-1] = (i, v, kind)
        else:
            merged.append((i, v, kind))
    segs = []
    for (i0, v0, k0), (i1, v1, k1) in zip(merged, merged[1:]):
        if k0 == k1 or abs(v1 - v0) < min_gain:
            continue
        dur = t[i1] - t[i0]
        if dur < min_dur:
            continue
        d0 = pts[i0][2] or 0
        d1 = pts[i1][2] or 0
        hrs = [p[4] for p in pts[i0:i1] if p[4]]
        segs.append({
            'up': k0 == 'valley',
            'dur_s': dur,
            'dist_m': max(0.0, d1 - d0),
            'gain': v1 - v0,
            'hr': sum(hrs) / len(hrs) if hrs else None,
        })
    return segs


if __name__ == '__main__':
    for aid, label in [('668838449', '12层×3'), ('669904665', '楼梯4趟+跑步机'),
                       ('666304491', '12层×2'), ('663877405', '12层×3(11-19)')]:
        d = D.get(aid)
        if not d:
            print(aid, '无数据')
            continue
        segs = zigzag(d.get('points') or [])
        ups = [s for s in segs if s['up']]
        downs = [s for s in segs if not s['up']]
        laps = d.get('laps') or []
        print(f"== {aid} {label} pts={len(d.get('points') or [])} "
              f"上升={len(ups)} 下降={len(downs)}")
        print('   序列上升爬升', [round(s['gain']) for s in ups])
        print('   序列上升时长', [round(s['dur_s']) for s in ups])
        print('   序列上升距离', [round(s['dist_m']) for s in ups])
        if len(laps) > 3:
            print('   佳明分圈爬升', [round(l.get('ele_gain') or 0) for l in laps])
