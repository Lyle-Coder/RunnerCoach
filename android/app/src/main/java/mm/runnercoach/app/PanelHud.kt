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
 * 版式常量必须和 `overlay.py` 里的 `PAD` / `CARD_W` / 字号保持一致，
 * 否则 App 出片和网页预览会长得不一样。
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
    private val totalKm = plan.optDouble("dist", 0.0)
    private val startTs = plan.optLong("start", 0L)
    private val dateLabel = plan.optString("dateLabel", "")
    private val segWhy = plan.optString("segWhy", "")
    private val segGap = plan.optDouble("segGap", 0.0)
    private val wx = plan.optJSONObject("weather")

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
        val distY: Float, val distS: Float, val kmS: Float,
        val elY: Float, val elS: Float,
        val labY: Float, val labS: Float, val valY: Float, val valS: Float,
        val cellW: Float, val barY: Float, val barW: Float, val pctS: Float,
        val shadeH: Float, val shadeFrom: Float,
    )

    private val land = w > h
    private val ly = if (land) LY(
        64f, 300f, 676f,
        116f, 58f, 158f, 23f,
        196f, 116f, 50f, 160f, 21f,
        812f, 104f, 30f,
        866f, 24f,
        916f, 23f, 960f, 46f,
        236f, 1012f, 96f, 22f,
        260f, .62f,
    ) else LY(
        44f, 280f, 1490f,
        104f, 46f, 140f, 21f,
        176f, 104f, 40f, 140f, 19f,
        1516f, 92f, 26f,
        1554f, 20f,
        1608f, 20f, 1650f, 40f,
        182f, 1800f, 96f, 19f,
        300f, .70f,
    )
    private val pad get() = ly.pad
    private val cardW get() = ly.map
    private val cardH get() = ly.map
    private val accent = 0xFF34D399.toInt()
    private val segDark = 0xFF1E8C63.toInt()

    private val bold = Typeface.create("sans-serif", Typeface.BOLD)
    private val medium = Typeface.create("sans-serif", Typeface.NORMAL)
    private val regular = Typeface.create("sans-serif", Typeface.NORMAL)

    private val p = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeJoin = Paint.Join.ROUND
        strokeCap = Paint.Cap.ROUND
    }
    private val rect = RectF()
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
            intArrayOf(0x8503080E.toInt(), 0x2903080E, 0x0003080E),
            floatArrayOf(0f, .6f, 1f), Shader.TileMode.CLAMP)
        c.drawRect(0f, 0f, w.toFloat(), ly.shadeH, p)
        val y0 = h * ly.shadeFrom
        p.shader = LinearGradient(0f, y0, 0f, h.toFloat(),
            intArrayOf(0x0003080E, 0x6603080E, 0xC203080E.toInt()),
            floatArrayOf(0f, .45f, 1f), Shader.TileMode.CLAMP)
        c.drawRect(0f, y0, w.toFloat(), h.toFloat(), p)
        p.shader = null
    }

    private fun top(c: Canvas, tAct: Double) {
        text(c, wallClock(startTs + tAct.toLong()), pad, ly.clockY, ly.clockS, bold,
            0xFFF2F7FB.toInt(), shadow = true)
        if (dateLabel.isNotEmpty()) {
            text(c, dateLabel, pad, ly.dateY, ly.dateS, regular, 0xD9CEDCE9.toInt(), shadow = true)
        }
        val wj = wx ?: return
        val temp = wj.opt("temp")
        if (temp == null || temp == JSONObject.NULL) return
        val tt = Math.round(wj.optDouble("temp", 0.0)).toString() + "℃"
        val tw = width(tt, ly.wxS, bold)
        text(c, tt, w - pad, ly.wxY, ly.wxS, bold, 0xFFF2F7FB.toInt(),
            shadow = true, align = Paint.Align.RIGHT)
        val wxText = wj.optString("text", "")
        if (wxText.isNotEmpty()) {
            text(c, wxText, w - pad - tw - 10f, ly.wxY, ly.wxSubS, medium,
                0xE6E2ECF6.toInt(), shadow = true, align = Paint.Align.RIGHT)
        }
        val bits = ArrayList<String>(2)
        if (wj.has("wind") && wj.opt("wind") != JSONObject.NULL) {
            bits.add(Math.round(wj.optDouble("wind", 0.0)).toString() + " m/s")
        }
        if (wj.has("hum") && wj.opt("hum") != JSONObject.NULL) {
            bits.add(Math.round(wj.optDouble("hum", 0.0)).toString() + "%")
        }
        if (bits.isNotEmpty()) {
            text(c, bits.joinToString(" · "), w - pad, ly.wxSubY, ly.wxSubS - 2f, regular,
                0xD9BECCDA.toInt(), shadow = true, align = Paint.Align.RIGHT)
        }
    }

    private fun bottom(c: Canvas, tAct: Double) {
        val s = sample(tAct)
        val km = String.format(Locale.US, "%.2f", s[0] / 1000.0)
        text(c, km, pad, ly.distY, ly.distS, bold, Color.WHITE, shadow = true)
        val kw = width(km, ly.distS, bold)
        text(c, "km", pad + kw + 8f, ly.distY, ly.kmS, medium, 0xE6C6D4E2.toInt(), shadow = true)
        text(c, "用时 " + hhmmss(tAct.toLong()) + " / " + hhmmss(totalDur.toLong()),
            pad, ly.elY, ly.elS, regular, 0xEBCEDCE9.toInt(), shadow = true)

        val cells = arrayOf(
            arrayOf("配速", paceTxt(s[2]), "/km"),
            arrayOf("心率", if (s[1] > 0) s[1].toInt().toString() else "—", "bpm"),
            arrayOf("步频", if (s[3] > 0) s[3].toInt().toString() else "—", "spm"),
        )
        val colors = intArrayOf(0xFFE9EFF6.toInt(), 0xFFFF7A6B.toInt(), 0xFFE9EFF6.toInt())
        for (i in cells.indices) {
            val x = pad + ly.cellW * i
            text(c, cells[i][0], x, ly.labY, ly.labS, medium, 0xEBCEDCE9.toInt(), shadow = true)
            text(c, cells[i][1], x, ly.valY, ly.valS, bold, colors[i], shadow = true)
            val vw = width(cells[i][1], ly.valS, bold)
            text(c, cells[i][2], x + vw + 7f, ly.valY, ly.labS - 2f, medium,
                0xEBBAC8D6.toInt(), shadow = true)
        }
    }

    private fun card(c: Canvas, tAct: Double) {
        val bx = w - pad - cardW
        val by = ly.mapY
        c.save()
        c.clipRect(bx, by, bx + cardW, by + cardH)
        c.translate(bx, by)

        // ① 整场轨迹
        line.strokeWidth = 2.4f
        line.color = 0x57FFFFFF
        c.drawPath(trackPath(0, track.size), line)

        // ② 已播放：起点→播放头
        val doneT = min(tAct, segA + clipDur)
        var n = 0
        while (n < ts.size && ts[n] <= doneT) n++
        if (n > 1) {
            line.strokeWidth = 3.2f
            line.color = accent
            c.drawPath(trackPath(0, n), line)
        }
        // ③ 本段起止
        val a0 = idxAt(segA)
        val a1 = idxAt(segA + clipDur)
        p.style = Paint.Style.FILL
        p.color = 0xD9060C14.toInt()
        for (k in intArrayOf(a0, a1)) {
            val pt = track.getOrNull(k) ?: continue
            c.drawCircle(pt[0], pt[1], 3.2f, p)
        }
        // ④ 播放头
        val cur = track.getOrNull((n - 1).coerceAtLeast(0))
        if (cur != null) {
            p.color = Color.WHITE
            c.drawCircle(cur[0], cur[1], 5.5f, p)
            line.strokeWidth = 1.8f
            line.color = accent
            c.drawCircle(cur[0], cur[1], 5.5f, line)
        }
        c.restore()

        // 进度尺：右侧留 `ly.barW` 给百分比，否则文字会顶到画面边缘
        val ry = ly.barY
        val rw = w - pad * 2 - ly.barW
        val ph = ((tAct / totalDur).coerceIn(0.0, 1.0)).toFloat()
        p.style = Paint.Style.FILL
        p.shader = null
        p.color = 0x29FFFFFF
        rect.set(pad, ry, pad + rw, ry + 4f)
        c.drawRoundRect(rect, 2f, 2f, p)
        p.color = accent
        rect.set(pad, ry, pad + max(3f, rw * ph), ry + 4f)
        c.drawRoundRect(rect, 2f, 2f, p)
        val p0 = ((segA / totalDur).coerceIn(0.0, 1.0)).toFloat()
        val p1 = (((segA + clipDur) / totalDur).coerceIn(0.0, 1.0)).toFloat()
        p.color = 0xE61E8C63.toInt()
        rect.set(pad + rw * p0, ry + 7f, pad + rw * p0 + max(2f, rw * (p1 - p0)), ry + 9f)
        c.drawRoundRect(rect, 1f, 1f, p)

        // 百分比：右端、和尺子垂直居中
        text(c, Math.round(ph * 100).toString() + "%", w - pad, ry + 2f + ly.pctS * .36f,
            ly.pctS, medium, 0xF58EE7C4.toInt(), shadow = true, align = Paint.Align.RIGHT)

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

    // ---- 小工具 ---------------------------------------------------------
    private fun text(c: Canvas, s: String, x: Float, baseline: Float, size: Float,
                     tf: Typeface, color: Int, shadow: Boolean = false,
                     align: Paint.Align = Paint.Align.LEFT) {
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
    }

    private fun width(s: String, size: Float, tf: Typeface): Float {
        p.typeface = tf
        p.textSize = size
        return p.measureText(s)
    }

    private fun px(v: Float) = v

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
