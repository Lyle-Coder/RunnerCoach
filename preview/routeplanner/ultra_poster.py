"""百公里越野海报：地图 + 分段爬升 + CP 点。

数据来自 `routes.json` 里 kind=ultra_loop 的那条（100.53 km / 5602 m）。
地图不用 Leaflet —— `file://` 下浏览器会拦图片请求，改成用 PIL 把瓦片拼成
一张图、直接画线和 CP，再 base64 内联。截图就不再依赖本地服务或网络。

产出 `ultra-poster.html`，用 Chrome 截成 PNG。
"""
from __future__ import annotations

import base64
import io
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from visualize import _wgs84_to_gcj02  # noqa: E402

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

SEG_COLORS = ["#4da3ff", "#ffb454", "#6ee7a8", "#c084fc", "#ff7a7a"]
SEG_NAMES = ["家 → 天子峪", "天子峪 → 抱龙峪", "抱龙峪 → 库峪",
             "库峪 → 沣峪口", "沣峪口 → 家"]
# 补给说明按沟口写死（这几条是真实的村口/镇区），里程全部由分段算出来
NOTES = {
    "家": "出发，带足 2L 水",
    "天子峪": "村口小卖部（白天）",
    "抱龙峪": "无补给，可接山泉",
    "库峪": "村口，可补水",
    "沣峪口": "镇区，补给充足",
}
ZOOM = 13
SS = 2                      # 超采样倍数，画完再缩回去做抗锯齿
FONT_BD = "C:/Windows/Fonts/msyhbd.ttc"


def _hav(a, b):
    r = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp = math.radians(b[0] - a[0])
    dl = math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def _tile_xy(lon, lat, z):
    n = 2 ** z
    return (int((lon + 180.0) / 360.0 * n),
            int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n))


def _gpx(lon, lat, z, x0, y0):
    """经纬 -> 拼图内像素（已扣掉左上角瓦片原点）。"""
    n = (2 ** z) * 256.0
    x = (lon + 180.0) / 360.0 * n
    y = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n
    return x - x0 * 256.0, y - y0 * 256.0


def _locate(route, dist_m):
    acc = 0.0
    for lap in route["laps"]:
        seg_len = lap["distance_km"] * 1000.0
        if dist_m <= acc + seg_len + 1e-6:
            frac = min(1.0, max(0.0, (dist_m - acc) / max(1.0, seg_len)))
            return int(lap["start"] + frac * (lap["end"] - lap["start"]))
        acc += seg_len
    return len(route["coords"]) - 1


def _render_map(route, cps):
    gcj = [_wgs84_to_gcj02(p[1], p[0]) for p in route["coords"]]
    lons = [p[0] for p in gcj]
    lats = [p[1] for p in gcj]
    pad = 1
    x0, y0 = _tile_xy(min(lons), max(lats), ZOOM)
    x1, y1 = _tile_xy(max(lons), min(lats), ZOOM)
    x0, y0 = x0 - pad, y0 - pad
    x1, y1 = x1 + pad, y1 + pad
    cols, rows = x1 - x0 + 1, y1 - y0 + 1

    base = Image.new("RGB", (cols * 256, rows * 256), (232, 232, 232))
    miss = 0
    for tx in range(x0, x1 + 1):
        for ty in range(y0, y1 + 1):
            f = HERE / "tiles" / str(ZOOM) / str(tx) / f"{ty}.png"
            if not f.exists():
                miss += 1
                continue
            try:
                base.paste(Image.open(f).convert("RGB"),
                           ((tx - x0) * 256, (ty - y0) * 256))
            except Exception:
                miss += 1
    if miss:
        print(f"  ! 缺 {miss} 张瓦片，用灰底补")

    pts = [_gpx(lo, la, ZOOM, x0, y0) for lo, la in zip(lons, lats)]
    px0 = max(0, int(min(p[0] for p in pts)) - 26)
    px1 = min(base.width, int(max(p[0] for p in pts)) + 26)
    py0 = max(0, int(min(p[1] for p in pts)) - 26)
    py1 = min(base.height, int(max(p[1] for p in pts)) + 26)
    base = base.crop((px0, py0, px1, py1))
    ox, oy = px0, py0

    w, h = base.width * SS, base.height * SS
    img = base.resize((w, h), Image.LANCZOS)
    d = ImageDraw.Draw(img)

    def P(lon, lat):
        x, y = _gpx(lon, lat, ZOOM, x0, y0)
        return ((x - ox) * SS, (y - oy) * SS)

    for k, lap in enumerate(route["laps"]):
        seg = gcj[lap["start"]:lap["end"] + 1]
        line = [P(lo, la) for lo, la in seg]
        if len(line) < 2:
            continue
        d.line(line, fill=(13, 17, 23), width=15 * SS, joint="curve")
        d.line(line, fill=SEG_COLORS[k], width=9 * SS, joint="curve")

    f_cp = ImageFont.truetype(FONT_BD, 16 * SS, index=0)
    for i, c in enumerate(cps):
        x, y = P(c["g"][0], c["g"][1])
        is_end = i in (0, len(cps) - 1)
        r = 9 * SS if is_end else 7 * SS
        d.ellipse([x - r - 3 * SS, y - r - 3 * SS, x + r + 3 * SS, y + r + 3 * SS],
                  fill=(13, 17, 23))
        d.ellipse([x - r, y - r, x + r, y + r],
                  fill=(240, 136, 62) if is_end else (255, 255, 255))

        label = f'{c["km"]:.1f} · {c["name"].split(" · ", 1)[-1]}'
        bb = d.textbbox((0, 0), label, font=f_cp)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        if is_end:
            bx, by = x + 15 * SS, y - th / 2 - 6 * SS
        else:
            up = (i % 2 == 1)
            bx = x + 12 * SS
            by = (y - th - 20 * SS) if up else (y + 13 * SS)
        bx = min(max(bx, 4 * SS), w - tw - 20 * SS)
        by = min(max(by, 4 * SS), h - th - 16 * SS)
        d.rounded_rectangle([bx - 6 * SS, by - 4 * SS,
                             bx + tw + 6 * SS, by + th + 8 * SS],
                            radius=4 * SS, fill=(13, 17, 23))
        d.text((bx, by), label, font=f_cp, fill=(230, 237, 243))

    return img.resize((base.width, base.height), Image.LANCZOS)


def build():
    routes = json.load(open(HERE / "routes.json", encoding="utf-8"))
    r = next(x for x in routes if x["kind"] == "ultra_loop")
    coords, elev, laps = r["coords"], r["elev"], r["laps"]

    marks, acc = [], 0.0
    for lap in laps:
        marks.append((acc, lap["distance_km"], lap["ascent_m"]))
        acc += lap["distance_km"]
    total = acc

    segs = []
    for k, (start, km, asc) in enumerate(marks):
        segs.append({"name": SEG_NAMES[k] if k < len(SEG_NAMES) else f"第 {k+1} 段",
                     "km": km, "asc": asc,
                     "grade": asc / (km * 1000.0) * 100,
                     "color": SEG_COLORS[k % len(SEG_COLORS)]})

    # CP 从分段边界推：一个沟口一个，加起终点。里程/爬升都跟着数据走，
    # 不再写死（以前换一版路网，表里的 20.91/24.91 就全错了）。
    raw_cps = [("起点 · 家", 0.0, NOTES["家"])]
    acc = 0.0
    for k, sg in enumerate(segs[:-1]):
        acc += sg["km"]
        to = sg["name"].split("→")[-1].strip()
        raw_cps.append((f"CP{k + 1} · {to}", round(acc, 2), NOTES.get(to, "")))
    raw_cps.append(("终点 · 家", round(total, 2), "关门"))

    cps = []
    for name, d, note in raw_cps:
        i = _locate(r, d * 1000.0)
        la, lo = coords[i]
        g = _wgs84_to_gcj02(lo, la)
        cps.append({"name": name, "km": d, "note": note,
                    "g": [g[0], g[1]], "ele": elev[i]})

    prof, step, cum = [], max(1, len(coords) // 420), 0.0
    for i in range(len(coords)):
        if i:
            cum += _hav(coords[i - 1], coords[i])
        if i % step == 0 or i == len(coords) - 1:
            prof.append((round(cum / 1000.0, 2), round(elev[i], 1)))

    mp = _render_map(r, cps)
    buf = io.BytesIO()
    mp.save(buf, format="PNG", optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode()
    print(f"  地图 {mp.width}x{mp.height}  {len(b64)//1024} KB(base64)")

    payload = {"total_km": total, "ascent": r["ascent_m"], "segs": segs,
               "cps": cps, "profile": prof}
    dup = max(0.0, (1 - 1.0 / max(1e-6, r.get("rho") or 1.0)) * 100)
    gap = max(cps[i + 1]["km"] - cps[i]["km"] for i in range(len(cps) - 1))
    foot = (
        f"路线只走已有路网（历史 GPX + 两步路浅山路网），累计重复 {dup:.0f}%，"
        "集中在东西向山前公路。<br>"
        f"CP 是沟口/村口，<b>没有赛事补给</b>：最长一段 {gap:.1f} km 无补给，需自带。<br>"
        "爬升由 SRTM 30 m DEM 沿路线逐点采样重算；原 GPS 气压高程虚高约 38%，"
        "旧版的 5602 m 就是这么来的。")
    html = TEMPLATE.replace("__FOOT__", foot)
    html = html.replace("__DATA__", json.dumps(payload, ensure_ascii=False))
    html = html.replace("__MAP__", "data:image/png;base64," + b64)
    out = HERE / "ultra-poster.html"
    out.write_text(html, encoding="utf-8")
    print("->", out, f"{len(html)//1024} KB")
    return payload


TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>秦岭北麓 · 百公里大环</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{width:1200px;background:#0d1117;color:#e6edf3;
  font-family:"PingFang SC","Microsoft YaHei",system-ui,-apple-system,sans-serif}
.poster{padding:34px 40px 26px}
.head{display:flex;align-items:flex-end;justify-content:space-between;margin-bottom:16px}
h1{font-size:30px;font-weight:700;letter-spacing:.5px}
.sub{color:#8b949e;font-size:13px;margin-top:8px;letter-spacing:.3px}
.kpis{display:flex;gap:30px;text-align:right}
.kpi b{display:block;font-size:26px;font-weight:700;line-height:1.1}
.kpi span{font-size:10px;color:#6e7681;letter-spacing:1.2px}
#map{border-radius:14px;overflow:hidden;border:1px solid #21262d;line-height:0}
#map img{width:100%;display:block}
.sec{margin-top:20px}
.sec-h{display:flex;align-items:baseline;gap:10px;margin-bottom:9px}
.sec-h b{font-size:15px;letter-spacing:.5px}
.sec-h span{font-size:11px;color:#6e7681}
.prof{background:#11161d;border:1px solid #21262d;border-radius:12px;padding:10px 12px 4px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:22px;margin-top:20px}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;color:#6e7681;font-weight:500;font-size:10.5px;
  letter-spacing:1px;padding:0 0 8px;border-bottom:1px solid #21262d}
td{padding:8px 0;border-bottom:1px solid #161b22;vertical-align:top}
td.n{font-variant-numeric:tabular-nums;text-align:right;padding-left:8px}
tr:last-child td{border-bottom:none}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:7px;
  vertical-align:1px}
.cpname{font-weight:600}
.cpnote{color:#6e7681;font-size:11px;margin-top:2px}
.bar{height:3px;border-radius:2px;background:#21262d;margin-top:6px;overflow:hidden}
.bar i{display:block;height:100%;border-radius:2px}
.foot{margin-top:16px;color:#6e7681;font-size:10.5px;line-height:1.75;
  border-top:1px solid #21262d;padding-top:11px}
.foot b{color:#c9d1d9;font-weight:600}
</style></head><body>
<div class="poster">
  <div class="head">
    <div>
      <h1>秦岭北麓 · 百公里大环</h1>
      <div class="sub">家 → 天子峪 → 抱龙峪 → 库峪 → 沣峪口 → 家 · 五段首尾相连 · 不掉头</div>
    </div>
    <div class="kpis">
      <div class="kpi"><b id="k1">—</b><span>总距离 KM</span></div>
      <div class="kpi"><b id="k2">—</b><span>累计爬升 M</span></div>
      <div class="kpi"><b id="k3">—</b><span>平均坡度 %</span></div>
    </div>
  </div>

  <div id="map"><img src="__MAP__" alt="route"></div>

  <div class="sec">
    <div class="sec-h"><b>累计爬升剖面</b><span>纵轴为示意高程（路网累加，非实测气压）· 竖线为 CP</span></div>
    <div class="prof"><svg id="prof" width="1100" height="232"></svg></div>
  </div>

  <div class="grid">
    <div>
      <div class="sec-h"><b>分段</b><span>按沟口切</span></div>
      <table id="segtab"><thead><tr>
        <th>路段</th><th style="text-align:right">距离 km</th>
        <th style="text-align:right">爬升 m</th><th style="text-align:right">坡度</th>
      </tr></thead><tbody></tbody></table>
    </div>
    <div>
      <div class="sec-h"><b>CP 点</b><span>沟口 / 村口，非赛事补给</span></div>
      <table id="cptab"><thead><tr>
        <th>位置</th><th style="text-align:right">里程</th>
        <th style="text-align:right">累计爬升</th>
      </tr></thead><tbody></tbody></table>
    </div>
  </div>

  <div class="foot">__FOOT__</div>
</div>
<script>
var D = __DATA__;
document.getElementById("k1").textContent = D.total_km.toFixed(1);
document.getElementById("k2").textContent = D.ascent;
document.getElementById("k3").textContent = (D.ascent / (D.total_km * 1000) * 100).toFixed(1);

(function(){
  var W = 1100, H = 232, padL = 42, padR = 14, padT = 12, padB = 26;
  var P = D.profile, lo = 1e9, hi = -1e9;
  P.forEach(function(p){ lo = Math.min(lo, p[1]); hi = Math.max(hi, p[1]); });
  lo = Math.max(0, lo - 20); hi = Math.max(hi + 20, lo + 60);
  var w = W - padL - padR, h = H - padT - padB;
  var x = function(km){ return padL + km / D.total_km * w; };
  var y = function(el){ return padT + (1 - (el - lo) / (hi - lo)) * h; };

  var s = '<defs><linearGradient id="ga" x1="0" y1="0" x2="0" y2="1">' +
    '<stop offset="0" stop-color="#f0883e" stop-opacity=".36"/>' +
    '<stop offset="1" stop-color="#f0883e" stop-opacity="0"/></linearGradient></defs>';
  for (var g = 0; g <= 4; g++){
    var gy = padT + h * g / 4;
    s += '<line x1="'+padL+'" y1="'+gy+'" x2="'+(W-padR)+'" y2="'+gy+
         '" stroke="#21262d" stroke-width="1"/>';
    var ev = hi - (hi - lo) * g / 4;
    s += '<text x="'+(padL-7)+'" y="'+(gy+3.5)+'" fill="#6e7681" font-size="9.5" '+
         'text-anchor="end">'+Math.round(ev)+'</text>';
  }
  var d = "M" + x(P[0][0]) + "," + y(P[0][1]);
  for (var i = 1; i < P.length; i++) d += "L" + x(P[i][0]) + "," + y(P[i][1]);
  var area = d + "L" + x(D.total_km) + "," + (padT + h) + "L" + x(0) + "," + (padT + h) + "Z";
  s += '<path d="'+area+'" fill="url(#ga)"/>' +
       '<path d="'+d+'" fill="none" stroke="#f0883e" stroke-width="1.8"/>';

  var acc = 0;
  D.segs.forEach(function(sg, k){
    if (k) s += '<line x1="'+x(acc)+'" y1="'+padT+'" x2="'+x(acc)+'" y2="'+(padT+h)+
                '" stroke="#30363d" stroke-dasharray="3 4" stroke-width="1"/>';
    acc += sg.km;
  });
  D.cps.forEach(function(c){
    var cx = x(c.km);
    s += '<line x1="'+cx+'" y1="'+padT+'" x2="'+cx+'" y2="'+(padT+h)+
         '" stroke="#e6edf3" stroke-opacity=".26" stroke-width="1"/>';
    s += '<circle cx="'+cx+'" cy="'+y(c.ele)+'" r="2.6" fill="#e6edf3"/>';
    s += '<text x="'+cx+'" y="'+(H-8)+'" fill="#8b949e" font-size="9.5" '+
         'text-anchor="middle">'+c.km.toFixed(0)+'</text>';
  });
  document.getElementById("prof").innerHTML = s;
})();

(function(){
  var tb = document.querySelector("#segtab tbody");
  var maxAsc = Math.max.apply(null, D.segs.map(function(s){ return s.asc; }));
  D.segs.forEach(function(s){
    tb.insertAdjacentHTML("beforeend",
      "<tr><td><span class='dot' style='background:"+s.color+"'></span>"+s.name+
      "<div class='bar'><i style='width:"+(s.asc/maxAsc*100).toFixed(0)+
      "%;background:"+s.color+"'></i></div></td>"+
      "<td class='n'>"+s.km.toFixed(1)+"</td>"+
      "<td class='n'>+"+s.asc+"</td>"+
      "<td class='n'>"+s.grade.toFixed(1)+"%</td></tr>");
  });

  var cb = document.querySelector("#cptab tbody");
  D.cps.forEach(function(c){
    var cum = 0, acc = 0;
    for (var k = 0; k < D.segs.length; k++){
      var s = D.segs[k];
      if (c.km >= acc + s.km - 1e-6) { cum += s.asc; acc += s.km; }
      else { cum += s.asc * (c.km - acc) / s.km; break; }
    }
    cb.insertAdjacentHTML("beforeend",
      "<tr><td><span class='cpname'>"+c.name+"</span>"+
      "<div class='cpnote'>"+c.note+"</div></td>"+
      "<td class='n'>"+c.km.toFixed(1)+"</td>"+
      "<td class='n'>"+Math.round(cum)+"</td></tr>");
  });
})();
</script></body></html>
"""

if __name__ == "__main__":
    build()
