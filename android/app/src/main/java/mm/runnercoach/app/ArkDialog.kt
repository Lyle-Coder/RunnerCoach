package mm.runnercoach.app

import android.app.Dialog
import android.content.Context
import android.content.DialogInterface
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.Drawable
import android.graphics.drawable.StateListDrawable
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.Window
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/**
 * 弹窗调色板：跟随当前皮肤，由 MainActivity 应用主题时写入。
 *
 * 原来这里写死 arknights 的深墨/钢青，切到别的皮肤后弹窗还是那一套，
 * 和页面配色打架。所有颜色集中在这里，弹窗内部只引用字段。
 */
object ArkTheme {
    @Volatile var panel: Int = 0xFF0B1217.toInt()   // 面板底
    @Volatile var line: Int = 0xFF1B8399.toInt()    // 1dp 描边 / 顶部线
    @Volatile var accent: Int = 0xFF4EC4D6.toInt()  // 主按钮底、标题方块
    @Volatile var ink: Int = 0xFFEAF2F6.toInt()     // 正文
    @Volatile var ink2: Int = 0xFF9DB4C0.toInt()    // 次级文字

    private fun luma(c: Int): Int =
        (Color.red(c) * 299 + Color.green(c) * 587 + Color.blue(c) * 114) / 1000

    /** 压在 accent 上的字：亮底用深字，深底用白字。 */
    val onAccent: Int get() = if (luma(accent) > 150) 0xFF04141A.toInt() else 0xFFFFFFFF.toInt()
}

/**
 * arknights 原生弹窗：直角切角面板 + 顶部青线 + 双按钮。
 *
 * 为什么不继续用 AlertDialog：系统对话框的窗口、按钮、圆角都由系统绘制，
 * 只能改颜色，做不出设计稿那种「右下切角 + 青底按钮」。这里用 Dialog +
 * 代码绘制的背景，保持原生（不是 WebView），架构上只有一个新类。
 *
 * 用法与 LangDialog 对齐，逐处替换即可：
 *   ArkDialog(this).setTitle("…").setMessage("…")
 *       .setPositiveButton("确认") { … }.setNegativeButton("取消", null).show()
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
    // 单选：点一行只改选中态、不关窗（外面还有「生成并分享」要按）。
    // 普通菜单（setItems）才保持「点一下就关」。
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
        val dp = { v: Int -> TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), ctx.resources.displayMetrics).toInt() }

        val panel = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(26), dp(22), dp(26), dp(20))
            background = ArkPanel()
        }

        if (title.isNotEmpty()) {
            val row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            row.addView(View(ctx).apply {
                setBackgroundColor(ArkTheme.accent)
                layoutParams = LinearLayout.LayoutParams(dp(6), dp(6)).apply { marginEnd = dp(10) }
            })
            row.addView(TextView(ctx).apply {
                text = title
                setTextColor(ArkTheme.ink)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 17f)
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
                setPadding(0, dp(14), 0, 0)
            })
        }

        extra?.let {
            (it.parent as? android.view.ViewGroup)?.removeView(it)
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
                    setPadding(dp(4), dp(13), dp(4), dp(13))
                    isClickable = true
                    isFocusable = true
                }
                val mark = View(ctx).apply {
                    background = ArkMark()
                    // 普通菜单没有选中概念，指示块直接不显示
                    visibility = if (singleChoice) View.VISIBLE else View.GONE
                    layoutParams = LinearLayout.LayoutParams(dp(14), dp(14)).apply { marginEnd = dp(12) }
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
                        // 关键：只改选中态，不关窗。之前这里抄了「菜单」的写法
                        // （dismiss + 回调），结果点一下弹窗就没了、选中态也没变，
                        // 用户看到的就是"这三行是死的"。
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
                row.addView(button(txt, ghost = true, dp = dp).apply {
                    setOnClickListener { d.dismiss(); f?.invoke() }
                }, LinearLayout.LayoutParams(0, dp(44), 1f).apply { marginEnd = dp(10) })
            }
            negative?.let { (txt, f) ->
                row.addView(button(txt, ghost = true, dp = dp).apply {
                    setOnClickListener { d.dismiss(); f?.invoke() }
                }, LinearLayout.LayoutParams(0, dp(44), 1f).apply { marginEnd = dp(10) })
            }
            positive?.let { (txt, f) ->
                row.addView(button(txt, ghost = false, dp = dp).apply {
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
            attributes = attributes.apply { dimAmount = 0.66f }
        }
        d.setCancelable(cancelable)
        d.setOnCancelListener(onCancel)
        d.setCanceledOnTouchOutside(canceledOnTouch)
        d.show()
    }

    private fun button(text: String, ghost: Boolean, dp: (Int) -> Int): TextView =
        TextView(ctx).apply {
            this.text = text
            gravity = Gravity.CENTER
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            setTextColor(if (ghost) ArkTheme.ink else ArkTheme.onAccent)
            background = ArkButton(ghost)
            isClickable = true
            isFocusable = true
        }

    /** 面板：右下切角 + 1dp 青描边 + 顶部 2dp 青线。 */
    private class ArkPanel : Drawable() {
        private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = ArkTheme.panel }
        private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0x477ECDE0; style = Paint.Style.STROKE; strokeWidth = 2f
        }
        private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = ArkTheme.line }

        override fun draw(c: Canvas) {
            val r = bounds
            val cut = 26f
            val p = Path().apply {
                moveTo(r.left.toFloat(), r.top.toFloat())
                lineTo(r.right.toFloat(), r.top.toFloat())
                lineTo(r.right.toFloat(), r.bottom - cut)
                lineTo(r.right - cut, r.bottom.toFloat())
                lineTo(r.left.toFloat(), r.bottom.toFloat())
                close()
            }
            c.drawPath(p, fill)
            c.drawPath(p, stroke)
            c.drawRect(r.left.toFloat(), r.top.toFloat(), r.right.toFloat(), r.top + 4f, line)
        }

        override fun setAlpha(alpha: Int) { fill.alpha = alpha }
        override fun setColorFilter(cf: android.graphics.ColorFilter?) { fill.colorFilter = cf }
        @Deprecated("Deprecated in Java")
        override fun getOpacity(): Int = android.graphics.PixelFormat.TRANSLUCENT
    }

    /**
     * 单选的指示块：右下小切角的方框（和面板/按钮同一套语言，不用圆形）。
     * 未选中是描边，选中是实心青 + 内嵌一个小方块。
     */
    private class ArkMark : Drawable() {
        var checked: Boolean = false

        private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = ArkTheme.accent }
        private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0x8C7ECDE0.toInt()
            style = Paint.Style.STROKE
            strokeWidth = 2.6f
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
            val p = path(r)
            if (checked) {
                c.drawPath(p, fill)
                // 内嵌小方块：留 34% 边距，视觉上像「已勾选」
                val inset = r.width() * 0.33f
                c.drawRect(r.left + inset, r.top + inset,
                    r.right - inset, r.bottom - inset, dot)
            } else {
                c.drawPath(p, stroke)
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

    /** 按钮：左下 8dp 切角，实心青底或描边幽灵。 */
    private class ArkButton(private val ghost: Boolean) : Drawable() {
        private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = if (ghost) Color.TRANSPARENT else ArkTheme.accent
        }
        private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = if (ghost) 0x8C4EC4D6.toInt() else Color.TRANSPARENT
            style = Paint.Style.STROKE; strokeWidth = 2f
        }

        override fun draw(c: Canvas) {
            val r = bounds
            val cut = 8f
            val p = Path().apply {
                moveTo(r.left.toFloat(), r.top.toFloat())
                lineTo(r.right.toFloat(), r.top.toFloat())
                lineTo(r.right.toFloat(), r.bottom.toFloat())
                lineTo(r.left + cut, r.bottom.toFloat())
                lineTo(r.left.toFloat(), r.bottom - cut)
                close()
            }
            c.drawPath(p, fill)
            if (ghost) c.drawPath(p, stroke)
        }

        override fun setAlpha(alpha: Int) { fill.alpha = alpha }
        override fun setColorFilter(cf: android.graphics.ColorFilter?) { fill.colorFilter = cf }
        @Deprecated("Deprecated in Java")
        override fun getOpacity(): Int = android.graphics.PixelFormat.TRANSLUCENT
    }
}
