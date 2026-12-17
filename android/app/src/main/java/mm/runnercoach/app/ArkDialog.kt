package mm.runnercoach.app

import android.app.Dialog
import android.content.Context
import android.content.DialogInterface
import android.content.res.ColorStateList
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.StateListDrawable
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.Window
import android.view.WindowManager
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import kotlin.math.abs

/**
 * 弹窗与原生壳调色板：跟随当前皮肤，由 MainActivity 应用主题时写入。
 *
 * 所有颜色集中在这里，弹窗、登录页顶栏和下拉刷新只引用字段，
 * 避免浅色皮肤下出现深色写死文字或青色硬描边。
 */
object ArkTheme {
    @Volatile var bg: Int = 0xFF070B12.toInt()      // 页面底
    @Volatile var panel: Int = 0xFF0E1624.toInt()   // 面板底
    @Volatile var surface2: Int = 0xFF141F32.toInt() // 输入框/次级底
    @Volatile var line: Int = 0xFF2563EB.toInt()    // 强调描边 / 顶部线
    @Volatile var accent: Int = 0xFF2563EB.toInt()  // 主按钮底、标题点缀
    @Volatile var ink: Int = 0xFFEDF3FA.toInt()     // 正文
    @Volatile var ink2: Int = 0xFF8296AE.toInt()    // 次级文字
    @Volatile var chamfered: Boolean = false        // 仅 arknights 皮肤使用切角几何

    fun luma(c: Int): Int =
        (Color.red(c) * 299 + Color.green(c) * 587 + Color.blue(c) * 114) / 1000

    val isLight: Boolean get() = luma(panel) > 150

    /** 压在 accent 上的字：亮底用深字，深底用白字。 */
    val onAccent: Int get() = if (luma(accent) > 150) 0xFF06161C.toInt() else 0xFFFFFFFF.toInt()

    fun alpha(c: Int, a: Float): Int =
        Color.argb((a * 255f).toInt().coerceIn(0, 255), Color.red(c), Color.green(c), Color.blue(c))
}

/**
 * 原生弹窗：随当前皮肤切换圆角/切角形态与深浅配色，并自动校正自定义子控件对比度。
 */
class ArkDialog(private val ctx: Context) {

    private var title: String = ""
    private var message: String = ""
    private var extra: View? = null
    private var positive: Pair<String, (() -> Unit)?>? = null
    private var negative: Pair<String, (() -> Unit)?>? = null
    private var neutral: Pair<String, (() -> Unit)?>? = null
    private var listItems: List<CharSequence>? = null
    private var listClick: DialogInterface.OnClickListener? = null
    private var checkedIndex: Int = -1
    private var singleChoice: Boolean = false
    private var cancelable: Boolean = true
    private var onCancel: DialogInterface.OnCancelListener? = null
    private var canceledOnTouch = true

    fun setTitle(t: CharSequence?): ArkDialog = apply { title = Lang.tr(t)?.toString() ?: "" }

    fun setMessage(m: CharSequence?): ArkDialog = apply { message = Lang.tr(m)?.toString() ?: "" }

    fun setView(v: View?): ArkDialog = apply { extra = v }

    fun setPositiveButton(t: CharSequence?, f: DialogInterface.OnClickListener?): ArkDialog = apply {
        positive = (Lang.tr(t)?.toString() ?: "") to { f?.onClick(null, DialogInterface.BUTTON_POSITIVE) }
    }

    fun setNegativeButton(t: CharSequence?, f: DialogInterface.OnClickListener?): ArkDialog = apply {
        negative = (Lang.tr(t)?.toString() ?: "") to { f?.onClick(null, DialogInterface.BUTTON_NEGATIVE) }
    }

    fun setNeutralButton(t: CharSequence?, f: DialogInterface.OnClickListener?): ArkDialog = apply {
        neutral = (Lang.tr(t)?.toString() ?: "") to { f?.onClick(null, DialogInterface.BUTTON_NEUTRAL) }
    }

    fun setItems(items: Array<out CharSequence>?, f: DialogInterface.OnClickListener?): ArkDialog = apply {
        listItems = items?.map { Lang.tr(it) ?: it }
        listClick = f
        singleChoice = false
    }

    fun setSingleChoiceItems(
        items: Array<out CharSequence>?, checked: Int, f: DialogInterface.OnClickListener?
    ): ArkDialog = apply {
        listItems = items?.map { Lang.tr(it) ?: it }
        checkedIndex = checked
        listClick = f
        singleChoice = true
    }

    fun setCancelable(b: Boolean): ArkDialog = apply { cancelable = b }

    fun setOnCancelListener(l: DialogInterface.OnCancelListener?): ArkDialog = apply { onCancel = l }

    fun create(): ArkDialog = this

    fun setCanceledOnTouchOutside(b: Boolean): ArkDialog = apply { canceledOnTouch = b }

    fun show() {
        val d = Dialog(ctx, android.R.style.Theme_Translucent_NoTitleBar)
        d.requestWindowFeature(Window.FEATURE_NO_TITLE)
        val dens = ctx.resources.displayMetrics.density
        val dp = { v: Int -> TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), ctx.resources.displayMetrics).toInt() }
        val chamfer = ArkTheme.chamfered

        val panel = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(22), dp(24), dp(20))
            background = ArkPanel(dens, chamfer)
        }

        if (title.isNotEmpty()) {
            val row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            if (chamfer) {
                row.addView(View(ctx).apply {
                    setBackgroundColor(ArkTheme.accent)
                    layoutParams = LinearLayout.LayoutParams(dp(6), dp(6)).apply { marginEnd = dp(10) }
                })
            } else {
                val pill = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE
                    cornerRadius = dp(2).toFloat()
                    setColor(ArkTheme.accent)
                }
                row.addView(View(ctx).apply {
                    background = pill
                    layoutParams = LinearLayout.LayoutParams(dp(4), dp(16)).apply { marginEnd = dp(10) }
                })
            }
            row.addView(TextView(ctx).apply {
                text = title
                setTextColor(ArkTheme.ink)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 17f)
                setTypeface(null, android.graphics.Typeface.BOLD)
                setPadding(0, 0, 0, 0)
            })
            panel.addView(row, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        }

        if (message.isNotEmpty()) {
            panel.addView(TextView(ctx).apply {
                text = message
                setTextColor(ArkTheme.ink2)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
                setLineSpacing(dp(5).toFloat(), 1f)
                setPadding(0, dp(12), 0, 0)
            })
        }

        extra?.let {
            (it.parent as? ViewGroup)?.removeView(it)
            tintExtraView(it, dp, chamfer)
            panel.addView(it, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                topMargin = dp(14)
            })
        }

        listItems?.let { items ->
            val box = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
            val marks = ArrayList<View>(items.size)
            val labels = ArrayList<TextView>(items.size)

            fun refresh() {
                items.indices.forEach { i ->
                    val on = singleChoice && i == checkedIndex
                    (marks[i].background as? ArkMark)?.let { it.checked = on; it.invalidateSelf() }
                    labels[i].setTextColor(
                        if (!singleChoice) ArkTheme.ink else if (on) ArkTheme.ink else ArkTheme.ink2)
                    labels[i].setTypeface(
                        null, if (on) android.graphics.Typeface.BOLD
                        else android.graphics.Typeface.NORMAL)
                }
            }

            items.forEachIndexed { i, it ->
                val row = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    setPadding(dp(8), dp(13), dp(8), dp(13))
                    background = rowFeedback(dens, chamfer)
                    isClickable = true
                    isFocusable = true
                }
                val mark = View(ctx).apply {
                    background = ArkMark(dens, chamfer)
                    visibility = if (singleChoice) View.VISIBLE else View.GONE
                    layoutParams = LinearLayout.LayoutParams(dp(16), dp(16)).apply { marginEnd = dp(12) }
                }
                val label = TextView(ctx).apply {
                    text = it
                    setTextColor(ArkTheme.ink)
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
                }
                row.addView(mark)
                row.addView(label, LinearLayout.LayoutParams(
                    0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
                row.setOnClickListener {
                    if (singleChoice) {
                        checkedIndex = i
                        refresh()
                        listClick?.onClick(null, i)
                    } else {
                        d.dismiss()
                        listClick?.onClick(null, i)
                    }
                }
                marks.add(mark)
                labels.add(label)
                box.addView(row, LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
            }
            refresh()
            panel.addView(box, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                topMargin = dp(10)
            })
        }

        val hasBtn = positive != null || negative != null || neutral != null
        if (hasBtn) {
            val row = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.END
            }
            neutral?.let { (txt, f) ->
                row.addView(button(txt, ghost = true, dens = dens, chamfer = chamfer).apply {
                    setOnClickListener { d.dismiss(); f?.invoke() }
                }, LinearLayout.LayoutParams(0, dp(44), 1f).apply { marginEnd = dp(10) })
            }
            negative?.let { (txt, f) ->
                row.addView(button(txt, ghost = true, dens = dens, chamfer = chamfer).apply {
                    setOnClickListener { d.dismiss(); f?.invoke() }
                }, LinearLayout.LayoutParams(0, dp(44), 1f).apply { marginEnd = dp(10) })
            }
            positive?.let { (txt, f) ->
                row.addView(button(txt, ghost = false, dens = dens, chamfer = chamfer).apply {
                    setOnClickListener { d.dismiss(); f?.invoke() }
                }, LinearLayout.LayoutParams(0, dp(44), 1f))
            }
            panel.addView(row, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                topMargin = dp(20)
            })
        }

        val root = ScrollView(ctx).apply {
            isFillViewport = true
            addView(panel, android.widget.FrameLayout.LayoutParams(
                android.widget.FrameLayout.LayoutParams.MATCH_PARENT,
                android.widget.FrameLayout.LayoutParams.WRAP_CONTENT))
        }
        d.setContentView(root)
        d.window?.apply {
            setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
            val w = (ctx.resources.displayMetrics.widthPixels * 0.86f).toInt()
            setLayout(w, WindowManager.LayoutParams.WRAP_CONTENT)
            addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND)
            attributes = attributes.apply { dimAmount = if (ArkTheme.isLight) 0.48f else 0.66f }
        }
        d.setCancelable(cancelable)
        d.setOnCancelListener(onCancel)
        d.setCanceledOnTouchOutside(canceledOnTouch)
        d.show()
    }

    /**
     * 递归校正自定义内容视图在深浅主题下的可读性：
     * - EditText / CheckBox 默认继承深色 AppTheme 的浅字，在白底弹窗里会隐形；
     * - 旧代码写死在子视图里的 0xFFE8F0FB 等浅字在浅色面板上对比度不足时自动翻回主题字色。
     */
    private fun tintExtraView(v: View, dp: (Int) -> Int, chamfer: Boolean) {
        when (v) {
            is EditText -> {
                v.setTextColor(ArkTheme.ink)
                v.setHintTextColor(ArkTheme.ink2)
                v.setPadding(dp(12), dp(10), dp(12), dp(10))
                v.background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE
                    cornerRadius = if (chamfer) 0f else dp(10).toFloat()
                    setColor(ArkTheme.surface2)
                    setStroke(dp(1).coerceAtLeast(1), ArkTheme.alpha(ArkTheme.ink, 0.22f))
                }
            }
            is CheckBox -> {
                v.setTextColor(ArkTheme.ink)
                v.buttonTintList = ColorStateList.valueOf(ArkTheme.accent)
            }
            is TextView -> {
                val cur = v.currentTextColor
                val diff = abs(ArkTheme.luma(cur) - ArkTheme.luma(ArkTheme.panel))
                if (diff < 65) {
                    val isPrimary = v.typeface?.isBold == true || v.textSize >= dp(14)
                    v.setTextColor(if (isPrimary) ArkTheme.ink else ArkTheme.ink2)
                }
            }
            is ViewGroup -> {
                for (i in 0 until v.childCount) {
                    tintExtraView(v.getChildAt(i), dp, chamfer)
                }
            }
        }
    }

    private fun rowFeedback(dens: Float, chamfer: Boolean): Drawable {
        val press = GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = if (chamfer) 0f else 10f * dens
            setColor(ArkTheme.alpha(ArkTheme.accent, 0.14f))
        }
        return StateListDrawable().apply {
            addState(intArrayOf(android.R.attr.state_pressed), press)
            addState(intArrayOf(), ColorDrawable(Color.TRANSPARENT))
        }
    }

    private fun button(text: String, ghost: Boolean, dens: Float, chamfer: Boolean): TextView =
        TextView(ctx).apply {
            this.text = text
            gravity = Gravity.CENTER
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            setTypeface(null, if (ghost) android.graphics.Typeface.NORMAL else android.graphics.Typeface.BOLD)
            setTextColor(if (ghost) ArkTheme.ink else ArkTheme.onAccent)
            background = StateListDrawable().apply {
                addState(intArrayOf(android.R.attr.state_pressed), ArkButton(ghost, true, dens, chamfer))
                addState(intArrayOf(), ArkButton(ghost, false, dens, chamfer))
            }
            isClickable = true
            isFocusable = true
        }

    /** 面板：arknights 走右下切角 + 顶部线；其余皮肤走 18dp 圆角卡片。 */
    private class ArkPanel(private val dens: Float, private val chamfer: Boolean) : Drawable() {
        private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = ArkTheme.panel }
        private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = if (chamfer) ArkTheme.alpha(ArkTheme.line, 0.42f)
            else ArkTheme.alpha(ArkTheme.ink, if (ArkTheme.isLight) 0.12f else 0.16f)
            style = Paint.Style.STROKE
            strokeWidth = 1f * dens
        }
        private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = ArkTheme.line }

        override fun draw(c: Canvas) {
            val r = bounds
            val inset = stroke.strokeWidth / 2f
            if (chamfer) {
                val cut = 14f * dens
                val p = Path().apply {
                    moveTo(r.left + inset, r.top + inset)
                    lineTo(r.right - inset, r.top + inset)
                    lineTo(r.right - inset, r.bottom - cut)
                    lineTo(r.right - cut, r.bottom - inset)
                    lineTo(r.left + inset, r.bottom - inset)
                    close()
                }
                c.drawPath(p, fill)
                c.drawPath(p, stroke)
                c.drawRect(r.left.toFloat(), r.top.toFloat(), r.right.toFloat(), r.top + 2f * dens, line)
            } else {
                val rf = RectF(r.left + inset, r.top + inset, r.right - inset, r.bottom - inset)
                val rad = 18f * dens
                c.drawRoundRect(rf, rad, rad, fill)
                c.drawRoundRect(rf, rad, rad, stroke)
            }
        }

        override fun setAlpha(alpha: Int) { fill.alpha = alpha }
        override fun setColorFilter(cf: android.graphics.ColorFilter?) { fill.colorFilter = cf }
        @Deprecated("Deprecated in Java")
        override fun getOpacity(): Int = android.graphics.PixelFormat.TRANSLUCENT
    }

    /** 单选指示块：arknights 为切角方框，其余皮肤为圆形单选框。 */
    private class ArkMark(private val dens: Float, private val chamfer: Boolean) : Drawable() {
        var checked: Boolean = false

        private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = ArkTheme.accent }
        private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = ArkTheme.alpha(ArkTheme.ink2, 0.65f)
            style = Paint.Style.STROKE
            strokeWidth = 1.5f * dens
        }
        private val dot = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = ArkTheme.onAccent }

        private fun path(r: android.graphics.Rect): Path {
            val cut = r.width() * 0.26f
            return Path().apply {
                moveTo(r.left.toFloat(), r.top.toFloat())
                lineTo(r.right.toFloat(), r.top.toFloat())
                lineTo(r.right.toFloat(), r.bottom - cut)
                lineTo(r.right - cut, r.bottom.toFloat())
                lineTo(r.left.toFloat(), r.bottom.toFloat())
                close()
            }
        }

        override fun draw(c: Canvas) {
            val r = bounds
            if (chamfer) {
                val p = path(r)
                if (checked) {
                    c.drawPath(p, fill)
                    val inset = r.width() * 0.33f
                    c.drawRect(r.left + inset, r.top + inset, r.right - inset, r.bottom - inset, dot)
                } else {
                    c.drawPath(p, stroke)
                }
            } else {
                val cx = r.exactCenterX()
                val cy = r.exactCenterY()
                val rad = minOf(r.width(), r.height()) / 2f - stroke.strokeWidth / 2f
                if (checked) {
                    c.drawCircle(cx, cy, rad, fill)
                    c.drawCircle(cx, cy, rad * 0.42f, dot)
                } else {
                    c.drawCircle(cx, cy, rad, stroke)
                }
            }
        }

        override fun setAlpha(alpha: Int) {
            fill.alpha = alpha
            stroke.alpha = alpha
            dot.alpha = alpha
        }

        override fun setColorFilter(cf: android.graphics.ColorFilter?) {
            fill.colorFilter = cf
            stroke.colorFilter = cf
            dot.colorFilter = cf
        }

        @Deprecated("Deprecated in Java")
        override fun getOpacity(): Int = android.graphics.PixelFormat.TRANSLUCENT
    }

    /** 按钮：arknights 左下切角，其余皮肤胶囊圆角；带按压态反馈。 */
    private class ArkButton(
        private val ghost: Boolean,
        private val pressed: Boolean,
        private val dens: Float,
        private val chamfer: Boolean,
    ) : Drawable() {
        private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = when {
                ghost && pressed -> ArkTheme.alpha(ArkTheme.ink, 0.10f)
                ghost -> Color.TRANSPARENT
                pressed -> ArkTheme.alpha(ArkTheme.accent, 0.80f)
                else -> ArkTheme.accent
            }
        }
        private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = if (ghost) {
                if (chamfer) ArkTheme.alpha(ArkTheme.accent, 0.55f)
                else ArkTheme.alpha(ArkTheme.ink, 0.22f)
            } else Color.TRANSPARENT
            style = Paint.Style.STROKE
            strokeWidth = 1f * dens
        }

        override fun draw(c: Canvas) {
            val r = bounds
            val inset = stroke.strokeWidth / 2f
            if (chamfer) {
                val cut = 8f * dens
                val p = Path().apply {
                    moveTo(r.left + inset, r.top + inset)
                    lineTo(r.right - inset, r.top + inset)
                    lineTo(r.right - inset, r.bottom - inset)
                    lineTo(r.left + cut, r.bottom - inset)
                    lineTo(r.left + inset, r.bottom - cut)
                    close()
                }
                c.drawPath(p, fill)
                if (ghost) c.drawPath(p, stroke)
            } else {
                val rf = RectF(r.left + inset, r.top + inset, r.right - inset, r.bottom - inset)
                val rad = r.height() / 2f
                c.drawRoundRect(rf, rad, rad, fill)
                if (ghost) c.drawRoundRect(rf, rad, rad, stroke)
            }
        }

        override fun setAlpha(alpha: Int) { fill.alpha = alpha }
        override fun setColorFilter(cf: android.graphics.ColorFilter?) { fill.colorFilter = cf }
        @Deprecated("Deprecated in Java")
        override fun getOpacity(): Int = android.graphics.PixelFormat.TRANSLUCENT
    }
}
