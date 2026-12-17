package mm.runnercoach.app

import android.app.Activity
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.StateListDrawable
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.webkit.WebChromeClient
import android.webkit.WebView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView

/**
 * 第三方登录页（佳明 / 高驰 / 华为）共用的顶栏与加载条：
 * - 不透明主题底色（盖住 windowBackground 的 splash_bg，不再透出启动大图标）
 * - 48dp 顶部导航栏：左侧关闭按钮 + 中间安全提示/域名 + 可选右侧主动作胶囊
 * - 3dp 加载进度条，随 WebChromeClient.onProgressChanged 实时推进
 */
object OAuthHeaderBar {
    class Shell(
        val root: LinearLayout,
        val address: TextView,
        private val progress: ProgressBar,
    ) {
        fun bindProgress(web: WebView) {
            web.setBackgroundColor(ArkTheme.bg)
            web.webChromeClient = object : WebChromeClient() {
                override fun onProgressChanged(view: WebView?, newProgress: Int) {
                    if (newProgress in 1..99) {
                        progress.visibility = View.VISIBLE
                        progress.progress = newProgress
                    } else {
                        progress.visibility = View.GONE
                    }
                }
            }
        }
    }

    fun build(
        act: Activity,
        initialText: String,
        actionLabel: String? = null,
        onAction: (() -> Unit)? = null,
    ): Shell {
        val dm = act.resources.displayMetrics
        val dp = { v: Int ->
            TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), dm).toInt()
        }

        val bg = ArkTheme.bg
        val panel = ArkTheme.panel
        val ink = ArkTheme.ink
        val ink2 = ArkTheme.ink2
        val accent = ArkTheme.accent
        val onAccent = ArkTheme.onAccent

        val lightPanel = ArkTheme.luma(panel) > 150
        act.window?.apply {
            statusBarColor = panel
            navigationBarColor = bg
            var flags = decorView.systemUiVisibility
            flags = if (lightPanel) flags or View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
            else flags and View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR.inv()
            val lightBg = ArkTheme.luma(bg) > 150
            flags = if (lightBg) flags or View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
            else flags and View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR.inv()
            decorView.systemUiVisibility = flags
        }

        val root = LinearLayout(act).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(bg)
        }

        val bar = LinearLayout(act).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(panel)
            setPadding(dp(8), dp(6), dp(12), dp(6))
        }

        val closeBg = StateListDrawable().apply {
            val p = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(ArkTheme.alpha(ink, 0.12f))
            }
            addState(intArrayOf(android.R.attr.state_pressed), p)
            addState(intArrayOf(), ColorDrawable(Color.TRANSPARENT))
        }
        val closeBtn = TextView(act).apply {
            text = "✕"
            textSize = 17f
            gravity = Gravity.CENTER
            setTextColor(ink)
            background = closeBg
            contentDescription = Lang.t("取消", "Cancel")
            isClickable = true
            isFocusable = true
            setOnClickListener { act.finish() }
        }
        bar.addView(closeBtn, LinearLayout.LayoutParams(dp(40), dp(40)))

        val address = TextView(act).apply {
            text = initialText
            textSize = 13f
            setTextColor(ink2)
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            setPadding(dp(6), 0, dp(8), 0)
        }
        bar.addView(address, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))

        if (!actionLabel.isNullOrBlank() && onAction != null) {
            val pillNormal = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = if (ArkTheme.chamfered) 0f else dp(18).toFloat()
                setColor(accent)
            }
            val pillPress = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = if (ArkTheme.chamfered) 0f else dp(18).toFloat()
                setColor(ArkTheme.alpha(accent, 0.80f))
            }
            val actBtn = TextView(act).apply {
                text = Lang.tr(actionLabel)
                textSize = 13f
                gravity = Gravity.CENTER
                setTextColor(onAccent)
                setTypeface(null, android.graphics.Typeface.BOLD)
                setPadding(dp(14), 0, dp(14), 0)
                background = StateListDrawable().apply {
                    addState(intArrayOf(android.R.attr.state_pressed), pillPress)
                    addState(intArrayOf(), pillNormal)
                }
                isClickable = true
                isFocusable = true
                setOnClickListener { onAction() }
            }
            bar.addView(actBtn, LinearLayout.LayoutParams(WRAP_CONTENT, dp(36)))
        }

        root.addView(bar, LinearLayout.LayoutParams(MATCH_PARENT, dp(52)))
        root.addView(
            View(act).apply { setBackgroundColor(ArkTheme.alpha(ink, 0.12f)) },
            LinearLayout.LayoutParams(MATCH_PARENT, 1),
        )

        val progress = ProgressBar(act, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            progress = 10
            progressTintList = ColorStateList.valueOf(accent)
            progressBackgroundTintList = ColorStateList.valueOf(ArkTheme.alpha(ink, 0.10f))
        }
        root.addView(progress, LinearLayout.LayoutParams(MATCH_PARENT, dp(3)))

        return Shell(root, address, progress)
    }
}
