package mm.runnercoach.app

import android.graphics.Bitmap
import android.graphics.BlurMaskFilter
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PorterDuff
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import org.json.JSONObject
import java.util.Locale
import kotlin.math.max
import kotlin.math.min

/**
 * 桌面小组件的「今日数据看板」：透明底 + 多张玻璃卡，每张一种图表。
 *
 * 为什么不用 WebView 截 HTML：桌面小组件没有 Activity 窗口，离屏 WebView
 * 必须挂进窗口才会真正渲染（`renderToPng` 里那段注释就是踩过的坑），
 * 所以只能用原生 Canvas 重画一遍。
 *
 * 版式按容器宽高比分四档，密度随尺寸调整：
 *   WIDE 4×2   3 列 × 2 行 + 底部建议条
 *   TALL 2×4   单列 3 张卡（恢复度 / 活动 / 今日安排，字放大）
 *   MID  3×4 / FULL 4×4   2 列 × 3 行 + 底部建议条
 *
 * 字号以画布绝对像素给：TALL 的实机宽度只有 ~142dp，卡一多正文就会掉到
 * 7sp 看不清；所以 TALL 只留 3 张卡、字号单独放大，其余尺寸仍保留 6~7 张。
 */
object WidgetRender {
    enum class Size(val pxW: Int, val pxH: Int, val sp: Float, val wide: Boolean = false) {
        TALL(420, 840, 38f),                  // 2×4 竖（只放 3 张卡，字号优先）
        MID(630, 840, 30f),                   // 3×4（2 列卡窄，字号要收一档）
        FULL(840, 840, 38f),                  // 4×4
        WIDE(840, 420, 36f, wide = true),     // 4×2 横
    }

    private enum class Type { READINESS, NUTRITION, PLAN, PLAN_AI, ACTIVITY, RACE, TREND, AI }

    private class B(val l: Float, val t: Float, val r: Float, val bot: Float) {
        val w: Float get() = r - l
        val h: Float get() = bot - t
    }

    private const val INK = 0xFFF2F6FA.toInt()
    private const val MUTED = 0xFF9AA7B4.toInt()
    private const val ACCENT = 0xFF1B8399.toInt()
    private const val CYAN = 0xFF22D3EE.toInt()
    private const val GREEN = 0xFF4FD6A6.toInt()
    private const val YELLOW = 0xFFD6A75A.toInt()
    private const val RED = 0xFFE4574D.toInt()
    private const val PROTEIN = 0xFF56D6A8.toInt()
    private const val CARB = 0xFF5FA8E0.toInt()
    private const val FAT = 0xFFE0B363.toInt()

    /**
     * 按**容器实际宽高比**选版式，而不是只看宽度。
     * 之前只看 minWidth，启动器给 4×2 横条时还在画 1:2 竖版，fitCenter
     * 一缩就变成中间一条窄图，两边全空。
     */
    fun pick(minWidthDp: Int, minHeightDp: Int): Size {
        val w = minWidthDp.coerceAtLeast(1).toFloat()
        val h = minHeightDp.coerceAtLeast(1).toFloat()
        val ratio = w / h
        return when {
            ratio >= 1.5f -> Size.WIDE
            ratio <= 0.58f -> Size.TALL
            ratio <= 0.88f -> Size.MID
            else -> Size.FULL
        }
    }

    fun render(data: JSONObject, size: Size): Bitmap =
        render(data, size, size.pxW, size.pxH)

    /** 按桌面实际给的宽高比画，避免固定 4:5 / 1:1 图片在容器里被 letterbox。 */
    fun render(data: JSONObject, size: Size, pxW: Int, pxH: Int): Bitmap =
        render(data, size, pxW, pxH, 1f)

    /**
     * 高分辨率重绘：`scale` 只放大画布，不改逻辑尺寸/字号。
     * 桌面 RemoteViews 直接传位图受 Binder 1MB 限制，只能传 560px 的图再
     * 被拉大两倍；现在由桌面里的 WidgetView 按真实格子大小调用，文字按
     * 真实像素重画，不再发虚。
     */
    fun render(
        data: JSONObject, size: Size, pxW: Int, pxH: Int, scale: Float,
    ): Bitmap {
        val outW = pxW.coerceAtLeast(1)
        val outH = pxH.coerceAtLeast(1)
        val k = scale.coerceAtLeast(0.01f)
        val w = outW / k
        val h = outH / k
        val bmp = Bitmap.createBitmap(outW, outH, Bitmap.Config.ARGB_8888)
        val c = Canvas(bmp)
        c.scale(k, k)
        c.drawColor(Color.TRANSPARENT, PorterDuff.Mode.CLEAR)
        // 壁纸不可控：先铺一层深色底，文字才不会被花壁纸吃掉。
        // 仍留一点透明，边缘看起来像压暗的玻璃，而不是纯黑矩形。
        val base = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(236, 9, 14, 21)
        }
        val radius = min(w, h) * 0.055f
        c.drawRoundRect(
            RectF(0f, 0f, w.toFloat(), h.toFloat()), radius, radius, base,
        )

        val rd = data.optJSONObject("readiness") ?: data.optJSONObject("main")
        val brand = parseColor(rd?.optString("color"), ACCENT)
        drawGlow(c, w, h, brand)

        // 按实际逻辑画布与版式基准的比例缩放基准字号，避免异常宽高比或小画布时字号越界。
        val effSp = size.sp * min(
            w / size.pxW.toFloat(),
            h / size.pxH.toFloat(),
        ).coerceIn(0.45f, 1.12f)

        val pad = min(w, h) * 0.042f
        val area = B(pad, pad, w - pad, h - pad)
        // 库里没数据 / Python 还没起来时，别摆一屏空卡片
        if (!data.optBoolean("ok", true)) {
            drawEmpty(c, area, effSp, data.optString("error"))
            return bmp
        }
        // 单张卡出错不能让整个小组件留白：其余卡片照常出；每张卡强制按圆角矩形裁切，
        // 兜底杜绝任何长文本或系统粗体字「呲出」卡片边界。
        val compact = size == Size.TALL
        for ((type, box) in layout(size, area)) {
            val clip = Path().apply {
                val rad = min(box.w, box.h) * 0.10f
                addRoundRect(RectF(box.l, box.t, box.r, box.bot), rad, rad, Path.Direction.CW)
            }
            val saved = c.save()
            c.clipPath(clip)
            try {
                drawCard(c, data, type, box, effSp, brand, compact)
            } catch (t: Throwable) {
                // 忽略这一张，继续画下一张
            } finally {
                c.restoreToCount(saved)
            }
        }
        return bmp
    }

    private fun drawCard(
        c: Canvas, data: JSONObject, type: Type, b: B,
        sp: Float, brand: Int, compact: Boolean,
    ) {
        when (type) {
            Type.READINESS -> drawReadiness(c, data, b, sp, brand, compact)
            Type.NUTRITION -> drawNutrition(c, data, b, sp)
            Type.PLAN -> drawPlan(c, data, b, sp)
            Type.PLAN_AI -> drawPlanAI(c, data, b, sp)
            Type.ACTIVITY -> drawActivity(c, data, b, sp, compact)
            Type.RACE -> drawRace(c, data, b, sp)
            Type.TREND -> drawTrend(c, data, b, sp, brand)
            Type.AI -> drawAI(c, data, b, sp)
        }
    }

    /** 卡片背景 + 标题行，返回内容区。 */
    private fun panel(
        c: Canvas, b: B, sp: Float, title: String, tint: Int,
        note: String, noteTint: Int = MUTED,
    ): B {
        val rr = RectF(b.l, b.t, b.r, b.bot)
        val rad = min(b.w, b.h) * 0.10f
        val bg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            this.color = Color.argb(128, 28, 38, 52)
        }
        c.drawRoundRect(rr, rad, rad, bg)
        val edge = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = max(1f, sp * 0.045f)
            this.color = alpha(INK, 0.16f)
        }
        c.drawRoundRect(rr, rad, rad, edge)

        val ins = min(b.w, b.h) * 0.09f
        val tf = min(sp * 0.72f, min(b.h * 0.24f, b.w * 0.14f)).coerceAtLeast(10f)
        val base = b.t + ins + tf * 0.92f
        val dot = Paint(Paint.ANTI_ALIAS_FLAG).apply { this.color = tint }
        c.drawCircle(b.l + ins + tf * 0.14f, base - tf * 0.32f, tf * 0.15f, dot)
        val titleP = tp(tf, INK, true)
        val noteP = tp(tf * 0.86f, noteTint)
        val tx = b.l + ins + tf * 0.48f
        val availTitle = (b.r - ins - tx).coerceAtLeast(0f)
        // 标题最多占可用宽度 60%（无角标时吃满），剩下的宽度留给右侧角标，绝不重叠。
        val titleCap = if (note.isBlank()) availTitle else availTitle * 0.60f
        val titleW = min(titleP.measureText(title), titleCap)
        val noteMax = (b.r - ins - tx - titleW - tf * 0.32f).coerceAtLeast(0f)
        val noteS = if (note.isBlank()) "" else ellip(noteP, note, noteMax)
        txt(c, ellip(titleP, title, titleW), tx, base, titleP)
        if (noteS.isNotEmpty()) {
            txt(c, noteS, b.r - ins, base, noteP, Paint.Align.RIGHT)
        }
        // 标题下缘约在 base + 0.22*tf，内容区再让出呼吸间距
        return B(b.l + ins, base + ins * 0.28f + tf * 0.30f,
            b.r - ins, b.bot - ins * 0.72f)
    }

    // ---------------------------------------------------------------- 恢复度：环形仪表 + 分项条
    private fun drawReadiness(
        c: Canvas, data: JSONObject, b: B, sp: Float, brand: Int, compact: Boolean,
    ) {
        val rd = data.optJSONObject("readiness") ?: data.optJSONObject("main")
        val tint = parseColor(rd?.optString("color"), brand)
        val sc = rd?.optDouble("score", Double.NaN) ?: Double.NaN
        val level = rd?.optString("level")?.takeIf { it.isNotBlank() } ?: "待同步"
        val body = panel(c, b, sp, "今日恢复度", tint, "")
        val narrow = b.w < sp * 8f

        val parts = rd?.optJSONArray("parts")
        // 横版卡矮，四条分项会挤成一根线：少画一条换可读性
        val n = if (parts != null) min(
            parts.length(),
            if (compact) 2 else if (body.h < sp * 5.2f) 3 else 4,
        ) else 0
        val ringR = min(
            body.h * (if (compact) 0.44f else 0.40f),
            if (n > 0) body.w * (if (compact) 0.23f else 0.21f) else body.w * 0.33f,
        ).coerceAtLeast(sp * 0.8f)
        val cx = body.l + ringR + if (n > 0) sp * 0.10f else (body.w - 2f * ringR) / 2f
        val cy = (body.t + body.bot) / 2f
        ring(c, cx, cy, ringR, if (sc.isNaN()) 0f else (sc / 100.0).toFloat().coerceIn(0f, 1f), tint)

        val big = tp(ringR * 0.72f, INK, true)
        big.setShadowLayer(sp * 0.20f, 0f, sp * 0.08f, 0x66000000)
        // 分数与等级都收在圆环内径（0.80*ringR）里，避免等级字压住底弧或撞出左边界
        val scoreStr = if (sc.isNaN()) "—" else sc.toInt().toString()
        txt(c, ellip(big, scoreStr, ringR * 1.48f), cx,
            cy + big.textSize * 0.08f, big, Paint.Align.CENTER)
        val lv = tp(
            min(if (compact) sp * 0.48f else sp * 0.44f, ringR * 0.32f).coerceAtLeast(9f),
            alpha(tint, 0.98f), true,
        )
        txt(c, ellip(lv, level, ringR * 1.46f), cx,
            cy + ringR * 0.48f, lv, Paint.Align.CENTER)

        if (n == 0 || parts == null) return
        val px = body.l + 2f * ringR + sp * 0.45f
        if (px >= body.r - sp * 2f) return
        val rowH = body.h / n
        val fs = if (compact) min(sp * 0.60f, rowH * 0.44f)
        else min(sp * 0.56f, rowH * 0.38f)
        val lp = tp(fs, MUTED)
        val vp = tp(fs, INK, true)
        val barH = min(sp * 0.18f, rowH * 0.18f).coerceAtLeast(3f)
        for (i in 0 until n) {
            val p = parts.optJSONObject(i) ?: continue
            val v = p.optDouble("score", 0.0).toFloat()
            val raw = p.optString("name")
            val name = if (narrow) when (raw) {
                "静息心率" -> "静息"
                "身体电量" -> "电量"
                else -> raw
            } else raw
            val top = body.t + i * rowH + rowH * 0.04f
            pair(c, name, v.toInt().toString(),
                px, body.r, top + fs * 0.95f, lp, vp, fs * 0.36f)
            val barTop = min(top + fs * 1.26f, top + rowH - barH - 2f)
            bar(c, px, barTop, body.r - px, barH, v / 100f, scoreColor(v))
        }
    }

    // ---------------------------------------------------------------- 营养：三条完成度进度条
    private fun drawNutrition(c: Canvas, data: JSONObject, b: B, sp: Float) {
        val m = data.optJSONObject("macro")
        val goal = m?.optString("goal")?.takeIf { it.isNotBlank() } ?: ""
        val body = panel(c, b, sp, "三大营养素", PROTEIN, goal)
        if (m == null) {
            val ep = tp(min(sp * 0.74f, body.h * 0.32f), MUTED)
            txt(c, ellip(ep, "还没有体重数据", body.w), body.l,
                min(body.t + ep.textSize * 1.15f, body.bot - ep.descent()), ep)
            return
        }
        val kcal = m.optInt("kcal", 0)
        val kt = m.optInt("kcal_target", 0)
        val fs = min(sp * 0.76f, body.h * 0.17f)
        val kcalP = tp(fs, INK, true)
        val stateP = tp(fs * 0.80f, MUTED)
        pair(c, "$kcal / $kt kcal",
            if (m.optBoolean("logged", false)) "已记饮食" else "未记录",
            body.l, body.r, body.t + fs * 0.96f, kcalP, stateP, fs * 0.32f)

        val top = body.t + fs * 1.38f
        val rowH = ((body.bot - top) / 3f).coerceAtLeast(1f)
        val lab = min(sp * 0.62f, rowH * 0.42f)
        val lp = tp(lab, MUTED)
        val vp = tp(lab, INK, true)
        val barH = min(sp * 0.22f, rowH * 0.26f).coerceAtLeast(3f)
        val rows = arrayOf(
            Triple("蛋白质", m.optJSONArray("protein"), PROTEIN),
            Triple("碳水", m.optJSONArray("carb"), CARB),
            Triple("脂肪", m.optJSONArray("fat"), FAT),
        )
        rows.forEachIndexed { i, row ->
            val (label, arr, _) = row
            val v = arr?.optDouble(0, 0.0)?.toFloat() ?: 0f
            val tgt = arr?.optDouble(1, 0.0)?.toFloat() ?: 0f
            val ratio = if (tgt > 0f) v / tgt else 0f
            // 与网页看板同口径：蛋白/碳水是下限（超 10% 才红），脂肪是上限（超了就红）
            val col = when {
                tgt <= 0f -> MUTED
                i == 2 && ratio > 1.001f -> RED
                ratio > 1.10f -> RED
                ratio >= 1f -> GREEN
                else -> YELLOW
            }
            val y = top + i * rowH
            pair(c, label, "${f0(v.toDouble())}/${f0(tgt.toDouble())}g",
                body.l, body.r, y + lab * 0.95f, lp, vp, lab * 0.36f)
            val barTop = min(y + lab * 1.24f, y + rowH - barH - 2f)
            bar(c, body.l, barTop, body.w, barH, ratio, col)
        }
    }

    // ---------------------------------------------------------------- 训练计划：7 格周历 + 课名
    private fun drawPlan(c: Canvas, data: JSONObject, b: B, sp: Float) {
        val p = data.optJSONObject("plan")
        val done = p?.optBoolean("done", false) ?: false
        val rest = p?.optBoolean("rest", false) ?: false
        val note = when {
            done -> "已完成"
            rest -> "休息"
            else -> "待完成"
        }
        val noteTint = if (done) GREEN else if (rest) MUTED else YELLOW
        val narrow = b.w < sp * 8f
        val head = if (narrow) "今日训练" else "今日训练计划"
        val body = panel(c, b, sp, head, CARB, note, noteTint)

        val full = p?.optString("title")?.takeIf { it.isNotBlank() } ?: "自主训练"
        // "今日已训练 · 放松恢复" 的前半截是状态，卡片头已有「已完成」，
        // 正文只留动作名；否则窄卡上一定会被 ellipsize。
        val title = full.split(" · ").lastOrNull()?.takeIf { it.isNotBlank() } ?: full
        val mins = p?.optInt("minutes", 0) ?: 0
        // 7 格周历在方形/窄卡上日标签会贴边，而且用户已明确不要每周小结；
        // 只留课名 + 本次时长，不画周历。
        val sub = when {
            mins > 0 -> "预计 $mins 分钟"
            rest -> "今天休息"
            else -> ""
        }

        val big = tp(min(sp * 0.88f, body.h * 0.38f), INK, true)
        val sp0 = tp(min(sp * 0.58f, body.h * 0.24f), MUTED)
        val hasSub = sub.isNotBlank()
        val lineGap = if (hasSub) sp0.textSize * 1.32f else 0f
        val t1 = (body.t + (body.h - big.textSize - lineGap) / 2f + big.textSize * 0.85f)
            .coerceIn(body.t + big.textSize * 0.90f, body.bot - big.descent())
        txt(c, ellip(big, title, body.w), body.l, t1, big)
        if (hasSub) {
            val t2 = t1 + sp0.textSize * 1.32f
            if (t2 + sp0.descent() <= body.bot + 1f) {
                txt(c, ellip(sp0, sub, body.w), body.l, t2, sp0)
            }
        }
    }

    // ---------------------------------------------------------------- 今日安排：训练计划 + 教练提醒
    private fun drawPlanAI(c: Canvas, data: JSONObject, b: B, sp: Float) {
        val p = data.optJSONObject("plan")
        val done = p?.optBoolean("done", false) ?: false
        val rest = p?.optBoolean("rest", false) ?: false
        val note = when {
            done -> "已完成"
            rest -> "休息"
            else -> "待完成"
        }
        val noteTint = if (done) GREEN else if (rest) MUTED else YELLOW
        val body = panel(c, b, sp, "今日安排", CARB, note, noteTint)

        val full = p?.optString("title")?.takeIf { it.isNotBlank() } ?: "自主训练"
        // "今日已训练 · 放松恢复" 的前半截是状态，卡片头已经写了「已完成」，
        // 正文只留动作名，才放得下大字。
        val action = full.split(" · ").lastOrNull()?.takeIf { it.isNotBlank() } ?: full
        val big = tp(min(sp * 0.76f, body.h * 0.28f), INK, true)
        val titleBase = body.t + big.textSize * 0.95f
        txt(c, ellip(big, action, body.w), body.l, titleBase, big)

        val ai = data.optJSONObject("ai")
        val text = (ai?.optString("text") ?: "").trim()
        if (text.isBlank()) {
            val mins = p?.optInt("minutes", 0) ?: 0
            val sub = if (mins > 0) "预计 $mins 分钟" else ""
            if (sub.isNotBlank()) {
                val sp0 = tp(min(sp * 0.54f, body.h * 0.20f), MUTED)
                val subY = titleBase + sp0.textSize * 1.45f
                if (subY + sp0.descent() <= body.bot + 1f) {
                    txt(c, ellip(sp0, sub, body.w), body.l, subY, sp0)
                }
            }
            return
        }

        val fs = min(sp * 0.54f, body.h * 0.20f).coerceAtLeast(10f)
        val p2 = tp(fs, alpha(INK, 0.92f))
        val prefix = if (ai?.optString("kind") == "ai") "✦ " else ""
        val plain = text.replace(Regex("\\s+"), " ")
        val lineH = fs * 1.30f
        val startMin = titleBase + big.descent() + fs * 1.10f
        val avail = (body.bot - p2.descent() - startMin + fs).coerceAtLeast(0f)
        val maxLines = (avail / lineH).toInt().coerceIn(0, 2)
        if (maxLines <= 0) return
        val lines = wrap(p2, prefix + plain, body.w, maxLines)
        val first = max(
            startMin,
            body.bot - p2.descent() - (lines.size - 1) * lineH,
        )
        for (i in lines.indices) {
            val y = first + i * lineH
            if (y + p2.descent() > body.bot + 1f) break
            txt(c, lines[i], body.l, y, p2)
        }
    }

    // ---------------------------------------------------------------- 今日活动：横条 + 步数进度
    private fun drawActivity(c: Canvas, data: JSONObject, b: B, sp: Float, compact: Boolean) {
        val steps = data.optDouble("steps", 0.0).toFloat()
        val goal = data.optDouble("step_goal", 0.0).toFloat()
        val pct = if (goal > 0f) (steps / goal * 100f).coerceAtMost(100f) else 0f
        val narrow = b.w < sp * 8f
        val note = if (narrow) "${pct.toInt()}%" else "步数 ${pct.toInt()}%"
        val body = panel(c, b, sp, "今日活动", CYAN, note)

        val acts = data.optJSONArray("acts")
        val n = min(acts?.length() ?: 0, 3)

        if (compact) {
            // 2×4 只留一条活动：步数按宽高自适应缩放，绝不超出右缘或底边。
            var bigSize = min(sp * 0.96f, body.h * 0.36f)
            val stepsText = String.format(Locale.US, "%,d", steps.toInt())
            var big = tp(bigSize, INK, true)
            var unit = tp(bigSize * 0.58f, MUTED, true)
            val needW = big.measureText(stepsText) + sp * 0.10f + unit.measureText("步")
            if (needW > body.w && needW > 0f) {
                bigSize *= (body.w / needW)
                big = tp(bigSize, INK, true)
                unit = tp(bigSize * 0.58f, MUTED, true)
            }
            val numBase = body.t + bigSize * 0.96f
            txt(c, stepsText, body.l, numBase, big)
            txt(c, "步", body.l + big.measureText(stepsText) + sp * 0.10f, numBase, unit)
            val barH = min(sp * 0.20f, body.h * 0.09f).coerceAtLeast(4f)
            val barY = numBase + bigSize * 0.24f
            bar(c, body.l, barY, body.w, barH, pct / 100f, ACCENT)

            val fs = min(sp * 0.58f, (body.bot - barY - barH) * 0.50f).coerceAtLeast(10f)
            val lp = tp(fs, MUTED)
            val vp = tp(fs, INK, true)
            val y = min(barY + barH + fs * 1.25f, body.bot - lp.descent())
            if (y >= barY + barH + fs * 0.70f) {
                if (n > 0 && acts != null) {
                    val a = acts.optJSONObject(0)
                    val km = f1(a.optDouble("km", 0.0))
                    val time = a.optInt("min", 0)
                    val value = if (narrow) "${km}km·${time}′" else "$km km · ${time}′"
                    pair(c, a.optString("name").trim(), value,
                        body.l, body.r, y, lp, vp, fs * 0.36f)
                } else {
                    txt(c, ellip(lp, "今天还没有训练记录", body.w), body.l, y, lp)
                }
            }
            return
        }

        val footH = min(sp * 1.28f, body.h * 0.34f)
        val areaBot = body.bot - footH
        if (n == 0 || acts == null) {
            val ep = tp(min(sp * 0.72f, (areaBot - body.t) * 0.42f).coerceAtLeast(10f), alpha(INK, 0.68f))
            txt(c, ellip(ep, "今天还没有训练记录", body.w), body.l,
                (body.t + areaBot) / 2f + ep.textSize * 0.30f, ep)
        } else {
            var maxKm = 0.01f
            for (i in 0 until n) {
                maxKm = max(maxKm, acts.optJSONObject(i)?.optDouble("km", 0.0)?.toFloat() ?: 0f)
            }
            val rowH = ((areaBot - body.t) / n).coerceAtLeast(1f)
            val fs = min(sp * 0.64f, rowH * 0.42f)
            val lp = tp(fs, MUTED)
            val vp = tp(fs, INK, true)
            val barH = min(sp * 0.20f, rowH * 0.24f).coerceAtLeast(3f)
            for (i in 0 until n) {
                val a = acts.optJSONObject(i) ?: continue
                val km = a.optDouble("km", 0.0).toFloat()
                val y = body.t + i * rowH
                val value = if (narrow) {
                    "${f1(km.toDouble())}km·${a.optInt("min", 0)}′"
                } else {
                    "${f1(km.toDouble())} km · ${a.optInt("min", 0)}′"
                }
                pair(c, a.optString("name").trim(), value,
                    body.l, body.r, y + fs * 0.95f, lp, vp, fs * 0.36f)
                val barTop = min(y + fs * 1.24f, y + rowH - barH - 2f)
                bar(c, body.l, barTop, body.w, barH, km / maxKm, CYAN)
            }
        }
        val fs2 = min(sp * 0.56f, footH * 0.42f).coerceAtLeast(9f)
        val lp2 = tp(fs2, MUTED)
        val base = areaBot + fs2 * 0.96f
        txt(c, ellip(lp2, "步数 ${steps.toInt()} / ${goal.toInt()}", body.w), body.l, base, lp2)
        val fBarH = min(sp * 0.18f, footH * 0.18f).coerceAtLeast(3f)
        bar(c, body.l, min(base + fs2 * 0.42f, body.bot - fBarH), body.w,
            fBarH, pct / 100f, ACCENT)
    }

    // ---------------------------------------------------------------- 备赛：倒计时大数 + 周量进度
    private fun drawRace(c: Canvas, data: JSONObject, b: B, sp: Float) {
        val r = data.optJSONObject("race")
        val days = r?.optInt("days", -1) ?: -1
        val phase = r?.optString("phase")?.takeIf { it.isNotBlank() } ?: ""
        val note = if (phase.isNotBlank()) "W${r?.optInt("week_no", 0) ?: 0} · $phase" else ""
        val body = panel(c, b, sp, "备赛", FAT, note)

        val leftW = body.w * 0.46f
        val num = if (days > 0) days.toString() else if (days == 0) "今日" else "—"
        var bigFs = min(sp * 1.85f, body.h * 0.52f)
        var big = tp(bigFs, INK, true)
        var unitP = tp(min(sp * 0.68f, bigFs * 0.42f), FAT)
        val needLeft = big.measureText(num) + if (days > 0) sp * 0.10f + unitP.measureText("天") else 0f
        if (needLeft > leftW && needLeft > 0f) {
            bigFs *= (leftW / needLeft)
            big = tp(bigFs, INK, true)
            unitP = tp(min(sp * 0.68f, bigFs * 0.42f), FAT)
        }
        big.setShadowLayer(sp * 0.22f, 0f, sp * 0.08f, 0x66000000)
        val numBase = body.t + bigFs * 0.90f
        txt(c, num, body.l, numBase, big)
        if (days > 0) {
            txt(c, "天", body.l + big.measureText(num) + sp * 0.10f, numBase, unitP)
        }
        val sub = if (days >= 0) "距 ${r?.optString("name") ?: ""}" else "未设置赛事"
        val sp0 = tp(min(sp * 0.58f, body.h * 0.22f), MUTED)
        val subY = min(numBase + sp0.textSize * 1.35f, body.bot - sp0.descent())
        txt(c, ellip(sp0, sub, leftW), body.l, subY, sp0)

        val x = body.l + leftW + sp * 0.24f
        val rw = body.r - x
        if (rw < sp * 2f) return
        val wk = r?.optDouble("week_km", 0.0)?.toFloat() ?: 0f
        val tgt = r?.optDouble("week_target", 0.0)?.toFloat() ?: 0f
        val fs = min(sp * 0.58f, body.h * 0.22f)
        val head = if (tgt > 0f) "本周 ${f1(wk.toDouble())}/${f0(tgt.toDouble())}km"
        else "本周 ${f1(wk.toDouble())}km"
        val lp = tp(fs, MUTED)
        val headY = body.t + fs * 1.05f
        txt(c, ellip(lp, head, rw), x, headY, lp)
        val ratio = if (tgt > 0f) wk / tgt else 0f
        val barH = min(sp * 0.24f, body.h * 0.14f).coerceAtLeast(3f)
        val barY = headY + fs * 0.55f
        bar(c, x, barY, rw, barH, ratio, if (ratio >= 1f) GREEN else ACCENT)
        val foot = if (tgt > 0f) "完成 ${(ratio * 100f).toInt()}%" else "按计划推进"
        val fp = tp(fs * 0.90f, alpha(INK, 0.82f))
        val footY = min(barY + barH + fp.textSize * 1.25f, body.bot - fp.descent())
        txt(c, ellip(fp, foot, rw), x, footY, fp)
    }

    // ---------------------------------------------------------------- 近 7 天柱状图
    private fun drawTrend(c: Canvas, data: JSONObject, b: B, sp: Float, brand: Int) {
        var vals = series(data, "km")
        var label = "近 7 天里程"
        if (vals.none { it > 0.05f }) {
            vals = series(data, "sleep")
            label = "近 7 天睡眠"
        }
        val avg = if (vals.isEmpty()) 0f else vals.average().toFloat()
        val body = panel(c, b, sp, label, ACCENT,
            if (avg > 0f) "平均 ${f1(avg.toDouble())}" else "")
        if (vals.isEmpty() || vals.none { it > 0.05f }) {
            val ep = tp(min(sp * 0.74f, body.h * 0.34f), MUTED)
            txt(c, ellip(ep, "暂无数据", body.w), body.l,
                min(body.t + ep.textSize * 1.15f, body.bot - ep.descent()), ep)
            return
        }
        val labelH = min(sp * 0.68f, body.h * 0.24f)
        drawBars(c, vals, body.l, body.t, body.r, body.bot - labelH, brand)
        val arr = data.optJSONArray("days")
        if (arr != null && arr.length() > 0) {
            val dp = tp(min(sp * 0.52f, labelH * 0.78f).coerceAtLeast(9f), MUTED)
            val db = body.bot - dp.descent()
            val d0 = arr.optJSONObject(0)?.optString("d") ?: ""
            val d1 = arr.optJSONObject(arr.length() - 1)?.optString("d") ?: ""
            if (dp.measureText(d0) + dp.measureText(d1) + 6f <= body.w) {
                txt(c, d0, body.l, db, dp)
                txt(c, d1, body.r, db, dp, Paint.Align.RIGHT)
            } else {
                txt(c, ellip(dp, d1, body.w), body.r, db, dp, Paint.Align.RIGHT)
            }
        }
    }

    private fun drawBars(
        c: Canvas, vals: List<Float>, left: Float, top: Float,
        right: Float, bottom: Float, tint: Int,
    ) {
        if (vals.isEmpty() || bottom <= top) return
        val n = vals.size
        val slot = (right - left) / n
        val bw = slot * 0.56f
        val maxV = maxOf(0.05f, vals.maxOrNull() ?: 1f)
        val mean = vals.average().toFloat()
        // 均值虚线：一眼看出哪天在平均水平之上
        if (mean > 0f) {
            val y = bottom - (bottom - top) * (mean / maxV).coerceIn(0f, 1f)
            val dp = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                style = Paint.Style.STROKE
                strokeWidth = 2f
                this.color = alpha(INK, 0.22f)
                pathEffect = android.graphics.DashPathEffect(floatArrayOf(8f, 8f), 0f)
            }
            c.drawLine(left, y, right, y, dp)
        }
        vals.forEachIndexed { i, v ->
            val x = left + i * slot + (slot - bw) / 2f
            // 零值留一个 3% 矮块，让「那天没动」看得见，而不是一片空白
            val hh = (bottom - top) * (v / maxV).coerceIn(0.03f, 1f)
            val rr = RectF(x, bottom - hh, x + bw, bottom)
            val p = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                shader = LinearGradient(
                    0f, bottom - hh, 0f, bottom,
                    alpha(tint, 0.94f), alpha(tint, 0.24f), Shader.TileMode.CLAMP,
                )
            }
            c.drawRoundRect(rr, bw * 0.32f, bw * 0.32f, p)
        }
    }

    private fun series(data: JSONObject, key: String): List<Float> {
        val arr = data.optJSONArray("days") ?: return emptyList()
        val out = ArrayList<Float>(arr.length())
        for (i in 0 until arr.length()) {
            out.add(arr.optJSONObject(i)?.optDouble(key, 0.0)?.toFloat() ?: 0f)
        }
        return out
    }

    // ---------------------------------------------------------------- AI 建议 / 今日提醒
    private fun drawAI(c: Canvas, data: JSONObject, b: B, sp: Float) {
        val ai = data.optJSONObject("ai")
        val kind = ai?.optString("kind") ?: "none"
        val text = (ai?.optString("text") ?: "").trim()
        val title = if (kind == "ai") "✦ AI 教练" else "今日提醒"
        val stale = data.optInt("stale", 0)
        val body = panel(c, b, sp, title, CYAN,
            if (stale > 0) "数据 $stale 天前" else "", if (stale > 3) YELLOW else MUTED)
        // 按内容区实际高度决定字号与行数：矮通栏优先 1 行且不强行顶大字号，避免压底裁切。
        val avail = (body.bot - body.t).coerceAtLeast(1f)
        val twoLineFs = min(sp * 0.72f, avail / 2.68f)
        val singleLine = avail < sp * 1.45f
        val fs = (if (singleLine) min(sp * 0.72f, avail * 0.62f) else twoLineFs).coerceAtLeast(10f)
        val p = tp(fs, alpha(INK, 0.94f))
        val lineH = fs * 1.30f
        val maxLines = if (singleLine) 1 else (avail / lineH).toInt().coerceIn(1, 2)
        val plain = text.replace(Regex("\\s+"), " ")
        val rawText = if (plain.isBlank()) "打开 App 同步后，这里会有当天建议" else plain
        val lines = wrap(p, rawText, body.w, maxLines)
        val totalH = fs + (lines.size - 1) * lineH + p.descent()
        val first = (body.t + max(0f, (avail - totalH) / 2f) + fs * 0.88f)
            .coerceAtMost(body.bot - p.descent())
        for (i in lines.indices) {
            val y = first + i * lineH
            if (y + p.descent() > body.bot + 1f) break
            txt(c, lines[i], body.l, y, p)
        }
    }

    /** 还没同步过：一块提示卡，不摆一屏「待同步」的空图表。 */
    private fun drawEmpty(c: Canvas, b: B, sp: Float, msg: String) {
        val rr = RectF(b.l, b.t, b.r, b.bot)
        val p = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            this.color = Color.argb(128, 28, 38, 52)
        }
        c.drawRoundRect(rr, min(b.w, b.h) * 0.09f, min(b.w, b.h) * 0.09f, p)
        val cx = (b.l + b.r) / 2f
        val cy = (b.t + b.bot) / 2f
        val t1 = tp(min(sp * 1.10f, b.w * 0.14f), INK, true)
        txt(c, ellip(t1, "今日数据看板", b.w * 0.88f), cx, cy - t1.textSize * 0.25f, t1, Paint.Align.CENTER)
        val line = msg.takeIf { it.isNotBlank() } ?: "打开 App 同步一次就有数据了"
        val t2 = tp(min(sp * 0.74f, b.w * 0.09f), MUTED)
        txt(c, ellip(t2, line, b.w * 0.86f), cx,
            cy + t2.textSize * 1.35f, t2, Paint.Align.CENTER)
    }

    // ---------------------------------------------------------------- 版式
    private fun layout(size: Size, area: B): List<Pair<Type, B>> {
        val gap = min(area.w, area.h) * if (size == Size.TALL) 0.035f else 0.020f
        fun cell(x0: Float, y0: Float, x1: Float, y1: Float): B = B(
            area.l + area.w * x0 + gap / 2f,
            area.t + area.h * y0 + gap / 2f,
            area.l + area.w * x1 - gap / 2f,
            area.t + area.h * y1 - gap / 2f,
        )
        return when (size) {
            // 底部通栏要留 20% 给建议文字，否则标题和正文会挤成一行
            Size.WIDE -> listOf(
                Type.READINESS to cell(0f, 0f, 1f / 3f, 0.40f),
                Type.NUTRITION to cell(1f / 3f, 0f, 2f / 3f, 0.40f),
                Type.PLAN to cell(2f / 3f, 0f, 1f, 0.40f),
                Type.ACTIVITY to cell(0f, 0.40f, 1f / 3f, 0.80f),
                Type.RACE to cell(1f / 3f, 0.40f, 2f / 3f, 0.80f),
                Type.TREND to cell(2f / 3f, 0.40f, 1f, 0.80f),
                Type.AI to cell(0f, 0.80f, 1f, 1f),
            )
            Size.TALL -> listOf(
                // 2×4 只有 ~142dp 宽：4 张卡仍然紧，改成 3 张，
                // 训练计划和教练提醒合并成「今日安排」，留出呼吸空间。
                Type.READINESS to cell(0f, 0f, 1f, 0.360f),
                Type.ACTIVITY to cell(0f, 0.360f, 1f, 0.670f),
                Type.PLAN_AI to cell(0f, 0.670f, 1f, 1f),
            )
            else -> listOf(
                // MID / FULL 也砍到 4 张卡 + 建议：3×4 / 4×4 上 6 张卡
                // 仍然挤，备赛和趋势图交给 App 内看。
                Type.READINESS to cell(0f, 0f, 0.5f, 0.37f),
                Type.NUTRITION to cell(0.5f, 0f, 1f, 0.37f),
                Type.ACTIVITY to cell(0f, 0.37f, 0.5f, 0.72f),
                Type.PLAN to cell(0.5f, 0.37f, 1f, 0.72f),
                Type.AI to cell(0f, 0.72f, 1f, 1f),
            )
        }
    }

    /** 右下角一团品牌色光晕：看板那道「辉光」的小组件版，压得很淡不糊文字。 */
    private fun drawGlow(c: Canvas, w: Float, h: Float, color: Int) {
        val r = min(w, h) * 0.62f
        val p = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(
                w * 0.82f, h * 0.06f, r,
                intArrayOf(alpha(color, 0.22f), alpha(color, 0.07f), Color.TRANSPARENT),
                floatArrayOf(0f, 0.45f, 1f), Shader.TileMode.CLAMP,
            )
            maskFilter = BlurMaskFilter(r * 0.10f, BlurMaskFilter.Blur.NORMAL)
        }
        c.drawCircle(w * 0.82f, h * 0.06f, r, p)
        val r2 = min(w, h) * 0.42f
        val p2 = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(
                w * 0.10f, h * 0.98f, r2,
                intArrayOf(alpha(CYAN, 0.14f), Color.TRANSPARENT),
                floatArrayOf(0f, 1f), Shader.TileMode.CLAMP,
            )
            maskFilter = BlurMaskFilter(r2 * 0.20f, BlurMaskFilter.Blur.NORMAL)
        }
        c.drawCircle(w * 0.10f, h * 0.98f, r2, p2)
    }

    // ---------------------------------------------------------------- 绘图小工具
    private fun tp(size: Float, color: Int, bold: Boolean = false): Paint =
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            // 必须写 this.color：函数参数也叫 color，直接写会被当成给参数赋值
            this.color = color
            textSize = size
            if (bold) typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }

    private fun txt(
        c: Canvas, s: String, x: Float, y: Float, p: Paint,
        align: Paint.Align = Paint.Align.LEFT,
    ) {
        p.textAlign = align
        c.drawText(s, x, y, p)
    }

    /**
     * 同一行「左标签 + 右数值」，左右双向限宽，绝不互撞或超出卡片边界。
     */
    private fun pair(
        c: Canvas, left: String, right: String,
        x0: Float, x1: Float, baseline: Float,
        lp: Paint, rp: Paint, gap: Float,
    ) {
        val totalW = (x1 - x0).coerceAtLeast(0f)
        if (totalW <= 0f) return
        lp.textAlign = Paint.Align.LEFT
        val rCap = if (left.isBlank()) totalW else totalW * 0.66f
        val rStr = if (right.isEmpty()) "" else ellip(rp, right, rCap)
        val rw = if (rStr.isEmpty()) 0f else rp.measureText(rStr)
        val lw = (totalW - rw - if (rStr.isEmpty()) 0f else gap).coerceAtLeast(0f)
        val lStr = ellip(lp, left, lw)
        if (lStr.isNotEmpty()) txt(c, lStr, x0, baseline, lp)
        if (rStr.isNotEmpty()) txt(c, rStr, x1, baseline, rp, Paint.Align.RIGHT)
    }

    private fun ellip(p: Paint, s: String, maxW: Float): String {
        if (maxW <= 0f || s.isEmpty()) return ""
        if (p.measureText(s) <= maxW) return s
        if (p.measureText("…") > maxW) return ""
        var end = s.length
        while (end > 0 && p.measureText(s.substring(0, end) + "…") > maxW) end--
        return if (end == 0) "" else s.substring(0, end) + "…"
    }

    private fun wrap(p: Paint, s: String, maxW: Float, maxLines: Int): List<String> {
        val out = ArrayList<String>(maxLines)
        var rest = s
        while (rest.isNotEmpty() && out.size < maxLines) {
            val n = p.breakText(rest, true, maxW, null)
            if (n <= 0) break
            if (n >= rest.length) {
                out.add(rest)
                break
            }
            if (out.size == maxLines - 1) {
                var k = n
                while (k > 0 && p.measureText(rest.substring(0, k) + "…") > maxW) k--
                out.add(rest.substring(0, k) + "…")
                break
            }
            out.add(rest.substring(0, n))
            rest = rest.substring(n)
        }
        return out
    }

    private fun bar(c: Canvas, x: Float, y: Float, w: Float, h: Float, ratio: Float, tint: Int) {
        if (w <= 0f || h <= 0f) return
        val rad = h / 2f
        val bg = Paint(Paint.ANTI_ALIAS_FLAG).apply { this.color = alpha(INK, 0.13f) }
        c.drawRoundRect(RectF(x, y, x + w, y + h), rad, rad, bg)
        val fw = (w * ratio.coerceIn(0f, 1f)).coerceAtLeast(if (ratio > 0f) h * 0.8f else 0f)
        if (fw <= 0f) return
        val fg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(x, y, x + fw, y,
                alpha(tint, 0.55f), tint, Shader.TileMode.CLAMP)
        }
        c.drawRoundRect(RectF(x, y, x + fw, y + h), rad, rad, fg)
    }

    private fun ring(c: Canvas, cx: Float, cy: Float, r: Float, ratio: Float, tint: Int) {
        val sw = r * 0.20f
        val oval = RectF(cx - r, cy - r, cx + r, cy + r)
        val bg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = sw
            this.color = alpha(INK, 0.13f)
        }
        c.drawArc(oval, 0f, 360f, false, bg)
        val fg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = sw
            strokeCap = Paint.Cap.ROUND
            this.color = tint
            setShadowLayer(r * 0.14f, 0f, 0f, alpha(tint, 0.60f))
        }
        c.drawArc(oval, -90f, 360f * ratio.coerceIn(0f, 1f), false, fg)
    }

    private fun scoreColor(v: Float): Int = when {
        v >= 75f -> GREEN
        v >= 55f -> YELLOW
        else -> RED
    }

    private fun f0(v: Double): String = String.format(Locale.US, "%.0f", v)
    private fun f1(v: Double): String = String.format(Locale.US, "%.1f", v)

    private fun alpha(color: Int, a: Float): Int =
        Color.argb((a * 255).toInt().coerceIn(0, 255),
            Color.red(color), Color.green(color), Color.blue(color))

    private fun parseColor(s: String?, fallback: Int): Int = try {
        if (s.isNullOrBlank()) fallback else Color.parseColor(s)
    } catch (t: Throwable) {
        fallback
    }
}
