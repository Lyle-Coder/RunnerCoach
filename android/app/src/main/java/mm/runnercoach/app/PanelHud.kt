package mm.runnercoach.app

import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * 面板 HUD 的**原生渲染**（和网页版 `overlay.py` 的 JS 版式一一对应）。
 *
 * 为什么不再让 WebView 画：HUD 是透明图层，唯一能带 alpha 的位图格式是 PNG，
 * 而 1080×1920 的 PNG 在手机 WebView 里 `toDataURL` 要几百毫秒 —— 一帧一次，
 * 37 秒的片子光编码图层就要两分钟。原生用 Canvas 画一层只要几毫秒，
 * 而且完全没有「图片 → HTTP → 解码」这一圈。
 *
 * 版式常量必须和 `overlay.py` 里的 `LY` 两套值保持一致，否则 App 出片和
 * 网页预览会长得不一样（同一个用户两种成片，比不统一更糟）。
 *
 * 信息层级（`docs/HUD叠加层设计.md` §2）：配速是**唯一主数字**，里程降二级；
 * 每个指标前面一枚线性 icon；右上角温度/湿度/风各带 icon；心率按 Z1–Z5 染色。
 */
class PanelHud(private val plan: JSONObject) {

    private val w = plan.optInt("w", 1080).coerceAtLeast(2)
    private val h = plan.optInt("h", 1920).coerceAtLeast(2)

    private val ts = arr(plan.optJSONObject("series"), "t")
    private val ds = arr(plan.optJSONObject("series"), "d")
    private val hrs = arr(plan.optJSONObject("series"), "hr")
    private val cads = arr(plan.optJSONObject("series"), "cad")

    private val track: List<FloatArray> = run {
        val a = plan.optJSONArray("track") ?: JSONArray()
        val out = ArrayList<FloatArray>(a.length())
        for (i in 0 until a.length()) {
            val p = a.optJSONArray(i) ?: continue
            out.add(floatArrayOf(p.optDouble(0, 0.0).toFloat(),
                                 p.optDouble(1, 0.0).toFloat()))
        }
        out
    }

    private val segA = plan.optDouble("segA", 0.0)
    private val clipDur = plan.optDouble("clipDur", 0.0).coerceAtLeast(0.1)
    private val totalDur = plan.optDouble("dur", 0.0).coerceAtLeast(0.1)
    private val startTs = plan.optLong("start", 0L)
    private val dateLabel = plan.optString("dateLabel", "")
    private val segWhy = plan.optString("segWhy", "")
    private val segGap = plan.optDouble("segGap", 0.0)
    private val wx = plan.optJSONObject("weather")
    /** 最大心率：没配就是 0，HUD 不上区间色（不猜、不写死红色）。 */
    private val hrMax = plan.optInt("hrMax", 0)

    /** 校准偏移（秒），由调用方设置。 */
    var offset = 0.0

    /**
     * 版式常量：和 `overlay.py` 里 `LY` 的两组值一一对应（横 1920 / 竖 1080）。
     * 画布方向已经跟着素材走，所以这里必须按 `w > h` 选组 —— 否则横版成片里
     * 数据会挤在左上角一小块（网页端就踩过：canvas 写死 1080x1920）。
     */
    private class LY(
        val pad: Float, val map: Float, val mapY: Float,
        val clockY: Float, val clockS: Float, val dateY: Float, val dateS: Float,
        val warnY: Float, val wxY: Float, val wxS: Float,
        val wxSubY: Float, val wxSubS: Float,
        val paceLabY: Float, val labS: Float, val iconS: Float,
        val paceY: Float, val paceS: Float, val unitS: Float,
        val cellLabY: Float, val cellValY: Float, val valS: Float, val cellW: Float,
        val distY: Float, val distS: Float, val distUnitS: Float,
        val barY: Float, val barH: Float, val barW: Float, val pctS: Float,
        val shadeH: Float, val shadeFrom: Float,
    )

    private val land = w > h
    private val ly = if (land) LY(
        72f, 320f, 630f,
        112f, 44f, 150f, 19f,
        184f, 108f, 36f, 146f, 18f,
        646f, 20f, 19f,
        730f, 84f, 22f,
        800f, 848f, 40f, 216f,
        936f, 38f, 19f,
        1006f, 4f, 82f, 19f,
        230f, .58f,
    ) else LY(
        56f, 300f, 1444f,
        118f, 46f, 158f, 19f,
        194f, 116f, 40f, 156f, 19f,
        1466f, 21f, 20f,
        1556f, 92f, 22f,
        1632f, 1684f, 44f, 220f,
        1774f, 42f, 20f,
        1834f, 4f, 86f, 20f,
        320f, .70f,
    )
    private val pad get() = ly.pad
    private val cardW get() = ly.map
    private val cardH get() = ly.map

    // 设计语言 token（garmin_cn/design.py），不另起一套绿 / 红
    private val ink = 0xFFE9F0F8.toInt()
    private val ink2 = 0xFFA6B8CD.toInt()
    private val ink3 = 0xFF7A8DA4.toInt()
    private val ok = 0xFF3FD39A.toInt()
    private val brand = 0xFF3B82F6.toInt()
    private val cyan = 0xFF22D3EE.toInt()
    private val violet = 0xFFA78BFA.toInt()
    private val warnC = 0xFFF5A524.toInt()
    private val badC = 0xFFF2555A.toInt()

    private val bold = Typeface.create("sans-serif", Typeface.BOLD)
    private val medium = Typeface.create("sans-serif", Typeface.NORMAL)

    private val p = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeJoin = Paint.Join.ROUND
        strokeCap = Paint.Cap.ROUND
    }
    private val rect = RectF()
    private val arcRect = RectF()
    private val iconCache = HashMap<String, Path>()
    /** 墙上时间（出发时刻 + 视频内秒数）要按**本地时区**显示，不能用 epoch 直接格式化。 */
    private val clock = SimpleDateFormat("HH:mm:ss", Locale.US)

    // ---- 数据插值（和 overlay.py 的 sample() 同一套口径）-------------------
    private fun idxAt(t: Double): Int {
        if (ts.isEmpty()) return 0
        if (t <= ts[0]) return 0
        val last = ts.size - 1
        if (t >= ts[last]) return last
        var lo = 0
        var hi = last
        while (hi - lo > 1) {
            val m = (lo + hi) / 2
            if (ts[m] <= t) lo = m else hi = m
        }
        return lo
    }

    /** 返回 [距离(米), 心率, 配速(秒/公里, -1=无), 步频]。 */
    private fun sample(t: Double): DoubleArray {
        if (ts.isEmpty()) return doubleArrayOf(0.0, 0.0, -1.0, 0.0)
        val i = idxAt(t)
        val j = if (i > 0) i - 1 else 0
        val span = (ts[i] - ts[j]).let { if (it == 0.0) 1.0 else it }
        val f = ((t - ts[j]) / span).coerceIn(0.0, 1.0)
        val d0 = ds.getOrElse(j) { 0.0 }
        val d1 = ds.getOrElse(i) { 0.0 }
        val dist = d0 + (d1 - d0) * f
        val hr = mix(hrs, j, i, f)
        val cad = mix(cads, j, i, f)
        val ia = idxAt((t - 15).coerceAtLeast(0.0))
        val ib = idxAt((t + 15).coerceAtMost(ts.last()))
        val dd = ds.getOrElse(ib) { 0.0 } - ds.getOrElse(ia) { 0.0 }
        val dt = ts.getOrElse(ib) { 0.0 } - ts.getOrElse(ia) { 0.0 }
        val pace = if (dd > 20 && dt > 0) dt / (dd / 1000.0) else -1.0
        return doubleArrayOf(dist, hr.toDouble(), pace, cad.toDouble())
    }

    private fun mix(a: DoubleArray, j: Int, i: Int, f: Double): Int {
        val x = a.getOrElse(j) { 0.0 }.toInt()
        val y = a.getOrElse(i) { 0.0 }.toInt()
        return when {
            x > 0 && y > 0 -> Math.round(x + (y - x) * f).toInt()
            y > 0 -> y
            else -> x
        }
    }

    // ---- 心率区间 -------------------------------------------------------
    /** 区间色：<60% 恢复(中性)、60–70 有氧(绿)、70–80 节奏(蓝)、80–90 阈值(琥珀)、≥90 极限(红)。 */
    private fun zoneColor(hr: Int): Int = when {
        hr <= 0 || hrMax <= 0 -> 0
        hr < hrMax * .60 -> ink2
        hr < hrMax * .70 -> ok
        hr < hrMax * .80 -> brand
        hr < hrMax * .90 -> warnC
        else -> badC
    }

    private fun zoneTag(hr: Int): String = when {
        hr <= 0 || hrMax <= 0 -> ""
        hr < hrMax * .60 -> "Z1"
        hr < hrMax * .70 -> "Z2"
        hr < hrMax * .80 -> "Z3"
        hr < hrMax * .90 -> "Z4"
        else -> "Z5"
    }

    // ---- 绘制 -----------------------------------------------------------
    fun draw(c: Canvas, tVideo: Double) {
        val tAct = segA + offset + tVideo
        shade(c)
        top(c, tAct)
        bottom(c, tAct)
        card(c, tAct)
    }

    private fun shade(c: Canvas) {
        p.shader = LinearGradient(0f, 0f, 0f, ly.shadeH,
            intArrayOf(0x8F03080E.toInt(), 0x2E03080E, 0x0003080E),
            floatArrayOf(0f, .6f, 1f), Shader.TileMode.CLAMP)
        c.drawRect(0f, 0f, w.toFloat(), ly.shadeH, p)
        val y0 = h * ly.shadeFrom
        p.shader = LinearGradient(0f, y0, 0f, h.toFloat(),
            intArrayOf(0x0003080E, 0x6B03080E, 0xCC03080E.toInt()),
            floatArrayOf(0f, .45f, 1f), Shader.TileMode.CLAMP)
        c.drawRect(0f, y0, w.toFloat(), h.toFloat(), p)
        p.shader = null
    }

    private fun top(c: Canvas, tAct: Double) {
        text(c, wallClock(startTs + tAct.toLong()), pad, ly.clockY, ly.clockS, bold,
            0xFFF4F8FC.toInt(), shadow = true)
        if (dateLabel.isNotEmpty()) {
            text(c, dateLabel, pad, ly.dateY, ly.dateS, medium, 0xD9CEDCE9.toInt(), shadow = true)
        }
        val wj = wx ?: return
        val temp = wj.opt("temp")
        if (temp == null || temp == JSONObject.NULL) return

        // 第一行：icon + 状况 + 温度（从右往左摆，右缘永远贴 pad）
        var x = w - pad
        val tt = Math.round(wj.optDouble("temp", 0.0)).toString() + "℃"
        val tw = width(tt, ly.wxS, bold)
        text(c, tt, x, ly.wxY, ly.wxS, bold, 0xFFF4F8FC.toInt(), shadow = true, align = Paint.Align.RIGHT)
        x -= tw + 10f
        val wxText = wj.optString("text", "")
        if (wxText.isNotEmpty()) {
            val cw = width(wxText, ly.wxSubS + 2f, medium)
            text(c, wxText, x, ly.wxY, ly.wxSubS + 2f, medium, 0xEBE2EEF6.toInt(),
                shadow = true, align = Paint.Align.RIGHT)
            x -= cw + 9f
        }
        icon(c, wxIcon(wxText), x - 26f, ly.wxY - ly.wxS * .32f, 26f, warnC, 2f)

        // 第二行：湿度 + 风，各自带一枚 icon
        var x2 = w - pad
        val y2 = ly.wxSubY
        if (wj.has("wind") && wj.opt("wind") != JSONObject.NULL) {
            val ws = Math.round(wj.optDouble("wind", 0.0)).toString() + " m/s"
            val ww = width(ws, ly.wxSubS, medium)
            text(c, ws, x2, y2, ly.wxSubS, medium, 0xE6C6D4E2.toInt(),
                shadow = true, align = Paint.Align.RIGHT)
            x2 -= ww + 7f
            icon(c, "wind", x2 - 18f, y2 - 6f, 18f, 0xE6C6D4E2.toInt(), 2f)
            x2 -= 18f + 16f
        }
        if (wj.has("hum") && wj.opt("hum") != JSONObject.NULL) {
            val hs = Math.round(wj.optDouble("hum", 0.0)).toString() + "%"
            val hw = width(hs, ly.wxSubS, medium)
            text(c, hs, x2, y2, ly.wxSubS, medium, 0xE6C6D4E2.toInt(),
                shadow = true, align = Paint.Align.RIGHT)
            x2 -= hw + 7f
            icon(c, "drop", x2 - 18f, y2 - 6f, 18f, cyan, 2f)
        }
    }

    private fun bottom(c: Canvas, tAct: Double) {
        val s = sample(tAct)
        val hr = s[1].toInt()
        val zc = zoneColor(hr)
        val zt = zoneTag(hr)

        // 配速：一屏唯一的主数字
        icon(c, "gauge", pad, ly.paceLabY - 7f, ly.iconS + 1f, cyan, 2f)
        text(c, "配速", pad + ly.iconS + 12f, ly.paceLabY, ly.labS, medium, cyan, shadow = true)
        val pace = paceTxt(s[2])
        text(c, pace, pad, ly.paceY, ly.paceS, bold, ink, shadow = true)
        text(c, "/km", pad + width(pace, ly.paceS, bold) + 10f, ly.paceY, ly.unitS,
            medium, ink3, shadow = true)

        // 心率 / 步频：icon 与标签同一支色，数字只有心率随区间走
        val xs = floatArrayOf(pad, pad + ly.cellW)
        val labColors = intArrayOf(if (zc != 0) zc else ink2, violet)
        val numColors = intArrayOf(if (zc != 0) zc else ink2, ink)
        val names = arrayOf("心率", "步频")
        val vals = arrayOf(if (hr > 0) hr.toString() else "—",
                           if (s[3] > 0) s[3].toInt().toString() else "—")
        val units = arrayOf("bpm", "spm")
        val icons = arrayOf("heart", "pulse")
        for (i in 0..1) {
            val x = xs[i]
            icon(c, icons[i], x, ly.cellLabY - 7f, ly.iconS, labColors[i], 2f)
            val lw = text(c, names[i], x + ly.iconS + 10f, ly.cellLabY, ly.labS, medium,
                labColors[i], shadow = true)
            if (i == 0 && zt.isNotEmpty()) {
                // 区间小签：描边不填底，只做「低强度 / 阈值」这类一眼判断
                val tx = x + ly.iconS + 10f + lw + 9f
                val ty = ly.cellLabY - ly.labS + 1f
                val tagSize = ly.labS - 6f
                val tw = width(zt, tagSize, bold) + 12f
                line.color = labColors[i]
                line.strokeWidth = 1f
                line.alpha = 140
                rect.set(tx, ty, tx + tw, ty + ly.labS + 1f)
                c.drawRoundRect(rect, (ly.labS + 1f) / 2f, (ly.labS + 1f) / 2f, line)
                line.alpha = 255
                text(c, zt, tx + 6f, ly.cellLabY - 1f, tagSize, bold, labColors[i], shadow = true)
            }
            text(c, vals[i], x, ly.cellValY, ly.valS, bold, numColors[i], shadow = true)
            text(c, units[i], x + width(vals[i], ly.valS, bold) + 8f, ly.cellValY,
                ly.labS - 3f, medium, ink3, shadow = true)
        }

        // 距离 + 用时：同一行，各自带一枚 icon
        icon(c, "pin", pad, ly.distY - 13f, ly.iconS + 1f, brand, 2f)
        val km = String.format(Locale.US, "%.2f", s[0] / 1000.0)
        val dw = text(c, km, pad + ly.iconS + 13f, ly.distY, ly.distS, bold, ink, shadow = true)
        var dx = pad + ly.iconS + 13f + dw + 7f
        text(c, "km", dx, ly.distY, ly.distUnitS, medium, ink3, shadow = true)
        dx += width("km", ly.distUnitS, medium) + 34f
        icon(c, "clock", dx, ly.distY - 12f, ly.iconS, 0xE6C6D4E2.toInt(), 2f)
        var elx = dx + ly.iconS + 10f
        elx += text(c, "用时", elx, ly.distY, ly.labS - 3f, medium, ink3, shadow = true) + 8f
        text(c, hhmmss(tAct.toLong()) + " / " + hhmmss(totalDur.toLong()),
            elx, ly.distY, ly.labS, medium, 0xD9D6E2EE.toInt(), shadow = true)
    }

    private fun card(c: Canvas, tAct: Double) {
        val bx = w - pad - cardW
        val by = ly.mapY
        // 极浅托底 + 1px 发丝线：亮部路面（湿沥青反光）上纯透明会让白轨迹消失
        p.style = Paint.Style.FILL
        p.shader = null
        p.color = 0x2E060A10
        rect.set(bx, by, bx + cardW, by + cardH)
        c.drawRoundRect(rect, 18f, 18f, p)
        p.style = Paint.Style.STROKE
        p.strokeWidth = 1f
        p.color = 0x1AFFFFFF
        c.drawRoundRect(rect, 18f, 18f, p)
        p.style = Paint.Style.FILL

        c.save()
        c.clipRect(bx, by, bx + cardW, by + cardH)
        c.translate(bx, by)

        // ① 整场轨迹：34% 白。更低在夜景里几乎看不见（用户说「像一条黑线」）
        line.strokeWidth = 2.6f
        line.color = 0x57FFFFFF
        c.drawPath(trackPath(0, track.size), line)

        // ② 已播放：起点→播放头
        val doneT = min(tAct, segA + clipDur)
        var n = 0
        while (n < ts.size && ts[n] <= doneT) n++
        if (n > 1) {
            line.strokeWidth = 4.4f
            line.color = ok
            c.drawPath(trackPath(0, n), line)
        }
        // ③ 本段起止
        val a0 = idxAt(segA)
        val a1 = idxAt(segA + clipDur)
        // 起止点原来是**深色填充**：夜景里就是两个黑点，用户报「路过的位置是黑色」。
        val p0 = track.getOrNull(a0)
        val pN = track.getOrNull(a1)
        if (p0 != null) c.drawCircle(p0[0], p0[1], 4.6f, line.apply {
            strokeWidth = 1.8f; color = 0xCC3FD39A.toInt()
        })
        if (pN != null) c.drawCircle(pN[0], pN[1], 2.6f, p.apply { color = 0xEB3FD39A.toInt() })
        // ④ 播放头
        val cur = track.getOrNull((n - 1).coerceAtLeast(0))
        if (cur != null) {
            p.color = Color.WHITE
            c.drawCircle(cur[0], cur[1], 5.4f, p)
            line.strokeWidth = 1.8f
            line.color = ok
            c.drawCircle(cur[0], cur[1], 5.4f, line)
        }
        c.restore()

        // 整场进度尺：旗子 icon + 绿→青渐变 + 白色播放头
        val rw = w - pad * 2 - ly.barW - 26f
        val x0 = pad + 26f
        val ry = ly.barY
        val ph = ((tAct / totalDur).coerceIn(0.0, 1.0)).toFloat()
        icon(c, "flag", pad, ry + 2f, 19f, ok, 2f)

        p.style = Paint.Style.FILL
        p.shader = null
        p.color = 0x24FFFFFF
        rect.set(x0, ry, x0 + rw, ry + ly.barH)
        c.drawRoundRect(rect, ly.barH / 2f, ly.barH / 2f, p)
        // 本段覆盖：这段视频拍的是整场里的哪一截（比整场进度浅一档，压在下面）
        val s0 = (segA / totalDur).coerceIn(0.0, 1.0).toFloat()
        val s1 = ((segA + clipDur) / totalDur).coerceIn(0.0, 1.0).toFloat()
        if (s1 > s0) {
            p.color = 0x523FD39A
            rect.set(x0 + rw * s0, ry - 1.5f,
                     x0 + rw * s0 + max(3f, rw * (s1 - s0)), ry + ly.barH + 1.5f)
            c.drawRoundRect(rect, (ly.barH + 3f) / 2f, (ly.barH + 3f) / 2f, p)
        }
        p.shader = LinearGradient(x0, 0f, x0 + rw, 0f, ok, cyan, Shader.TileMode.CLAMP)
        rect.set(x0, ry, x0 + max(4f, rw * ph), ry + ly.barH)
        c.drawRoundRect(rect, ly.barH / 2f, ly.barH / 2f, p)
        p.shader = null
        p.color = Color.WHITE
        rect.set(x0 + rw * ph - 1.6f, ry - 4f, x0 + rw * ph + 1.6f, ry + ly.barH + 4f)
        c.drawRoundRect(rect, 1.6f, 1.6f, p)
        text(c, Math.round(ph * 100).toString() + "%", w - pad, ry + ly.pctS * .38f,
            ly.pctS, bold, ok, shadow = true, align = Paint.Align.RIGHT)

        // 只有「位置是估的」才提示：正常片子一个字都不加
        val warn = when (segWhy) {
            "before", "after" ->
                "⚠ 拍摄时间不在本次活动的时段内（差 " + gapTxt(segGap) + "）· 位置为估算"
            "no_time" -> "⚠ 素材没有拍摄时间 · 位置为估算"
            else -> ""
        }
        if (warn.isNotEmpty()) {
            // 顶部日期下一行：底部每个像素都被数据占着，压上去必然打架
            text(c, warn, pad, ly.warnY, ly.dateS - 4f, medium, 0xF2FFC478.toInt(), shadow = true)
        }
    }

    private fun trackPath(from: Int, to: Int): Path {
        val path = Path()
        var started = false
        for (i in from until min(to, track.size)) {
            val pt = track[i]
            if (!started) { path.moveTo(pt[0], pt[1]); started = true }
            else path.lineTo(pt[0], pt[1])
        }
        return path
    }

    // ---- 图标（24×24 线性，stroke 2，圆头；和 overlay.py 的 ICONS 同一组）----
    private fun icon(c: Canvas, name: String, x: Float, y: Float, size: Float,
                     color: Int, lw: Float) {
        val path = iconCache.getOrPut(name) { iconPath(name) }
        if (path.isEmpty) return
        c.save()
        val k = size / 24f
        c.translate(x, y - size / 2f)
        c.scale(k, k)
        line.style = Paint.Style.STROKE
        line.shader = null
        line.alpha = 255
        line.color = color
        line.strokeWidth = lw / k          // 线宽按 css px 算，别被 scale 放大
        c.drawPath(path, line)
        c.restore()
    }

    private fun iconPath(name: String): Path {
        val q = Path()
        when (name) {
            "gauge" -> {
                arcRect.set(4f, 8.4f, 20f, 24.4f)
                q.addArc(arcRect, 180f, -180f)
                q.moveTo(12f, 16.2f); q.lineTo(15.8f, 10.8f)
            }
            "pin" -> {
                q.moveTo(12f, 21f)
                q.cubicTo(7.6f, 16.4f, 5f, 13.6f, 5f, 10f)
                q.cubicTo(5f, 6.1f, 8.1f, 3f, 12f, 3f)
                q.cubicTo(15.9f, 3f, 19f, 6.1f, 19f, 10f)
                q.cubicTo(19f, 13.6f, 16.4f, 16.4f, 12f, 21f)
                q.close()
                q.addCircle(12f, 10f, 2.6f, Path.Direction.CW)
            }
            "clock" -> {
                q.addCircle(12f, 12f, 9f, Path.Direction.CW)
                q.moveTo(12f, 7.4f); q.lineTo(12f, 12f); q.lineTo(15.2f, 14.1f)
            }
            "heart" -> {
                q.moveTo(12f, 20f)
                q.cubicTo(6.5f, 16.4f, 5f, 13.4f, 5f, 11f)
                q.cubicTo(5f, 8.6f, 6.6f, 7f, 8.8f, 7f)
                q.cubicTo(10.3f, 7f, 11.4f, 7.8f, 12f, 8.8f)
                q.cubicTo(12.6f, 7.8f, 13.7f, 7f, 15.2f, 7f)
                q.cubicTo(17.4f, 7f, 19f, 8.6f, 19f, 11f)
                q.cubicTo(19f, 13.4f, 17.5f, 16.4f, 12f, 20f)
                q.close()
            }
            "pulse" -> {
                val xs = floatArrayOf(3f, 7f, 9.2f, 12.8f, 15f, 21f)
                val ys = floatArrayOf(12f, 12f, 6f, 18f, 12f, 12f)
                q.moveTo(xs[0], ys[0])
                for (i in 1 until xs.size) q.lineTo(xs[i], ys[i])
            }
            "sun" -> {
                q.addCircle(12f, 12f, 4.6f, Path.Direction.CW)
                val cx = floatArrayOf(12f, 12f, 2.4f, 19.2f, 5.1f, 17.2f, 18.9f, 6.8f)
                val cy = floatArrayOf(2.4f, 19.2f, 12f, 12f, 5.1f, 17.2f, 5.1f, 17.2f)
                val ex = floatArrayOf(12f, 12f, 4.8f, 21.6f, 6.8f, 18.9f, 17.2f, 5.1f)
                val ey = floatArrayOf(4.8f, 21.6f, 12f, 12f, 6.8f, 18.9f, 6.8f, 18.9f)
                for (i in 0 until 8) { q.moveTo(cx[i], cy[i]); q.lineTo(ex[i], ey[i]) }
            }
            "cloud", "rain", "snow" -> {
                q.moveTo(7.6f, 18.2f)
                q.cubicTo(4.6f, 18.2f, 2.6f, 16.2f, 2.6f, 13.7f)
                q.cubicTo(2.6f, 11.3f, 4.4f, 9.4f, 6.8f, 9.2f)
                q.cubicTo(7.4f, 6f, 10f, 3.6f, 13.2f, 3.6f)
                q.cubicTo(17f, 3.6f, 20f, 6.5f, 20f, 10.2f)
                q.cubicTo(21.4f, 10.8f, 22f, 12f, 22f, 13.3f)
                q.cubicTo(22f, 15.9f, 20f, 18.2f, 17.6f, 18.2f)
                q.close()
                if (name == "rain") {
                    q.moveTo(8.6f, 18.2f); q.lineTo(7.6f, 20.6f)
                    q.moveTo(13f, 18.2f); q.lineTo(12f, 20.6f)
                    q.moveTo(17.4f, 18.2f); q.lineTo(16.4f, 20.6f)
                } else if (name == "snow") {
                    q.moveTo(9f, 18.6f); q.lineTo(9f, 21.2f)
                    q.moveTo(7.8f, 19.9f); q.lineTo(10.2f, 19.9f)
                    q.moveTo(15f, 18.6f); q.lineTo(15f, 21.2f)
                    q.moveTo(13.8f, 19.9f); q.lineTo(16.2f, 19.9f)
                }
            }
            "drop" -> {
                q.moveTo(12f, 3.2f)
                q.cubicTo(16f, 7.6f, 18f, 10.4f, 18f, 13.8f)
                q.cubicTo(18f, 17.1f, 15.3f, 19.6f, 12f, 19.6f)
                q.cubicTo(8.7f, 19.6f, 6f, 17.1f, 6f, 13.8f)
                q.cubicTo(6f, 10.4f, 8f, 7.6f, 12f, 3.2f)
                q.close()
            }
            "wind" -> {
                q.moveTo(3f, 8.4f); q.lineTo(13.4f, 8.4f)
                q.cubicTo(15.6f, 8.4f, 16.3f, 6.8f, 16.3f, 5.5f)
                q.cubicTo(16.3f, 3.8f, 15f, 2.5f, 13.3f, 2.5f)
                q.cubicTo(12f, 2.5f, 11f, 3.2f, 10.5f, 4.2f)
                q.moveTo(3f, 12f); q.lineTo(18.4f, 12f)
                q.moveTo(3f, 15.6f); q.lineTo(11.6f, 15.6f)
                q.cubicTo(13.8f, 15.6f, 14.5f, 17.2f, 14.5f, 18.5f)
                q.cubicTo(14.5f, 20.2f, 13.2f, 21.5f, 11.5f, 21.5f)
                q.cubicTo(10.2f, 21.5f, 9.2f, 20.8f, 8.7f, 19.8f)
            }
            "flag" -> {
                q.moveTo(6.6f, 21f); q.lineTo(6.6f, 3.6f)
                q.moveTo(6.6f, 4.2f)
                q.lineTo(17.6f, 4.2f); q.lineTo(14f, 8.2f); q.lineTo(17.6f, 12.2f)
                q.lineTo(6.6f, 12.2f)
            }
        }
        return q
    }

    private fun wxIcon(text: String): String = when {
        text.contains("雨") -> "rain"
        text.contains("雪") -> "snow"
        text.contains("晴") -> "sun"
        else -> "cloud"
    }

    // ---- 小工具 ---------------------------------------------------------
    private fun text(c: Canvas, s: String, x: Float, baseline: Float, size: Float,
                     tf: Typeface, color: Int, shadow: Boolean = false,
                     align: Paint.Align = Paint.Align.LEFT): Float {
        p.shader = null
        p.style = Paint.Style.FILL
        p.typeface = tf
        p.textSize = size
        p.textAlign = align
        p.color = color
        if (shadow) {
            p.setShadowLayer(size * .28f, 0f, 0f, 0x8C000000.toInt())
        } else {
            p.clearShadowLayer()
        }
        c.drawText(s, x, baseline, p)
        if (shadow) p.clearShadowLayer()
        return p.measureText(s)
    }

    private fun width(s: String, size: Float, tf: Typeface): Float {
        p.typeface = tf
        p.textSize = size
        return p.measureText(s)
    }

    private fun wallClock(epochSec: Long): String =
        if (epochSec <= 0) "--:--:--" else clock.format(Date(epochSec * 1000))

    private fun hhmmss(sec: Long): String {
        val t = if (sec < 0) 0 else sec
        return String.format(Locale.US, "%02d:%02d:%02d", t / 3600, (t / 60) % 60, t % 60)
    }

    private fun paceTxt(secPerKm: Double): String {
        if (secPerKm <= 0 || !secPerKm.isFinite()) return "—"
        val m = (secPerKm / 60).toInt()
        val s = Math.round(secPerKm - m * 60).toInt()
        return String.format(Locale.US, "%d'%02d\"", m, s)
    }

    private fun gapTxt(sec: Double): String {
        val v = abs(sec)
        return if (v < 3600) Math.round(v / 60).toString() + " 分钟"
               else String.format(Locale.US, "%.1f 小时", v / 3600)
    }

    private fun arr(o: JSONObject?, key: String): DoubleArray {
        val a = o?.optJSONArray(key) ?: return DoubleArray(0)
        return DoubleArray(a.length()) { a.optDouble(it, 0.0) }
    }
}
