package mm.runnercoach.app

import android.annotation.SuppressLint
import android.app.Activity
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.View
import android.webkit.CookieManager
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import org.json.JSONArray
import org.json.JSONObject

/**
 * 佳明静默续签：用一个 1×1 的隐藏 WebView 重放一次登录页。
 *
 * 为什么续签必须在 App 里做（2026-12-09 实测）
 * --------------------------------------------
 * 佳明把国区登录放到 Cloudflare 后面了，机房 IP + 非浏览器 TLS 指纹访问
 * `sso.garmin.cn` 的门户路径一律返回 `403 cf-mitigated: challenge`。服务器替
 * 用户换票这条路在结构上就走不通，只有**真浏览器**能过校验。
 *
 * 而 SSO 会话（CASTGC / SESSION）空闲约一小时就作废，一旦凉了就必须人输密码
 * ——所以要在它还活着的时候定期走一趟登录页：CAS 会自己 302 出 `?ticket=`，
 * 顺手把滑动窗口续上，票就一直是新的。用户看到的「过一阵子就拉不到天气、
 * 重新登录又好了」就是漏了这一步。
 *
 * 为什么不新开 Activity：这个动作必须**无感**。Activity 会抢焦点、闪一下、
 * 还会在最近任务里留痕。这里把 WebView 挂成 1×1 不可见子 View，跑完即销毁。
 *
 * 拿不到票也不报错：没有 SSO 会话时页面只会停在登录框，25 秒后静默收工，
 * 由 Python 那边的 keepalive 记一次失败、按退避再来。绝不弹窗打扰。
 */
object SilentGarmin {
    private const val TAG = "SilentGarmin"

    /** 两次静默续签的最小间隔。SSO 空闲窗口约 1 小时，20 分钟喂一次足够。 */
    private const val MIN_GAP_MS = 20 * 60 * 1000L

    /** 单次尝试的上限。换到票通常在 3 秒内，30 秒还没动静就是被挑战/卡住了。 */
    private const val TIMEOUT_MS = 30_000L

    /** 首轮没换到票再接一次。Cloudflare 挑战偶尔第一轮过不去，第二轮多半能过。 */
    private const val MAX_TRIES = 2
    private const val RETRY_AFTER_MS = 1_200L

    @Volatile private var running = false
    @Volatile private var lastAt = 0L
    @Volatile private var oldJwt = ""

    /**
     * 值不值得刷一次：先问 Python 本地还有没有会话（它读 session.json），
     * 有才开 WebView——没有会话时开页面只能看到登录框，白跑。
     *
     * [onRenewed] 只在真的换到新票并 adopt 成功后调（主线程）：让页面撤掉
     * 「需要登录」的提示并重新自动同步一次，免得用户看到旧提示去点网页登录。
     */
    fun maybeRenew(activity: Activity, onRenewed: (() -> Unit)? = null,
                   call: (String, String?) -> JSONObject) {
        val now = System.currentTimeMillis()
        if (running || now - lastAt < MIN_GAP_MS) return
        lastAt = now

        val prep = try {
            call("garmin_renew_prepare", null)
        } catch (t: Throwable) {
            Log.w(TAG, "prepare failed", t)
            return
        }
        if (!prep.optBoolean("ok", false) || !prep.optBoolean("need", false)) return
        val cookies = prep.optJSONArray("cookies") ?: JSONArray()
        if (cookies.length() == 0) return

        // WebView 的 CookieManager 和 session.json 是两套存储：先把本地那份灌进去，
        // 否则从浏览器导入过会话的用户，隐藏 WebView 里是空的。
        //
        // **必须顺手把旧的 JWT_WEB 摘掉**：旧票虽然已经过期，Cookie 还在 jar 里；
        // 如果带着它打开登录页，`onPageFinished` 第一帧就会看到 JWT_WEB 并
        // 立刻 adopt 旧票，CAS 根本没机会换票。用户看到的就是「每天都要重登」。
        try {
            val cm = CookieManager.getInstance()
            cm.setAcceptCookie(true)
            for (i in 0 until cookies.length()) {
                val c = cookies.optJSONObject(i) ?: continue
                val name = c.optString("name")
                val value = c.optString("value")
                val domain = c.optString("domain", "connect.garmin.cn")
                if (name.isEmpty() || value.isEmpty()) continue
                cm.setCookie("https://$domain", "$name=$value; domain=$domain; path=/; secure")
            }
            oldJwt = jwtValue()
            expireJwt(cm)
            cm.flush()
        } catch (t: Throwable) {
            Log.w(TAG, "seed cookies failed", t)
            return
        }

        running = true
        activity.runOnUiThread {
            try {
                start(activity, call, onRenewed, 1)
            } catch (t: Throwable) {
                Log.w(TAG, "start failed", t)
                running = false
            }
        }
    }

    /** 当前 jar 里的 JWT_WEB 值；没有就是空串。不写日志，避免把票打进 logcat。 */
    private fun jwtValue(): String = try {
        val raw = CookieManager.getInstance().getCookie("https://connect.garmin.cn") ?: ""
        raw.split(";").firstOrNull { it.trim().startsWith("JWT_WEB=") }
            ?.substringAfter("=")?.trim() ?: ""
    } catch (t: Throwable) {
        ""
    }

    /** 摘掉旧 JWT，让 `hasJwt` 只认 CAS 这次新发的票。 */
    private fun expireJwt(cm: CookieManager) {
        for ((url, domain) in listOf(
            "https://connect.garmin.cn" to "connect.garmin.cn",
            "https://connect.garmin.cn" to ".garmin.cn",
            "https://sso.garmin.cn" to "sso.garmin.cn"
        )) {
            cm.setCookie(url, "JWT_WEB=; Max-Age=0; path=/; domain=$domain; secure")
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun start(activity: Activity, call: (String, String?) -> JSONObject,
                      onRenewed: (() -> Unit)? = null, attempt: Int = 1) {
        val web = WebView(activity)
        val box = FrameLayout(activity).apply {
            addView(web, FrameLayout.LayoutParams(1, 1))
            visibility = View.INVISIBLE
        }
        // 挂到 decorView 而不是 R.id.content：主界面根节点是自定义的
        // PullRefreshLayout，强转 FrameLayout 会失败，WebView 就变成没爹的孤儿。
        val host = activity.window?.decorView as? android.view.ViewGroup
        host?.addView(box, android.view.ViewGroup.LayoutParams(1, 1))

        var done = false
        val handler = Handler(Looper.getMainLooper())

        fun destroy() {
            try {
                (box.parent as? android.view.ViewGroup)?.removeView(box)
                web.stopLoading()
                web.loadUrl("about:blank")
                web.removeAllViews()
                web.destroy()
            } catch (t: Throwable) {
                Log.w(TAG, "destroy failed", t)
            }
        }

        fun finish(ok: Boolean) {
            if (done) return
            done = true
            handler.removeCallbacksAndMessages(null)
            var adopted = false
            try {
                if (ok) {
                    val json = cookiesJson()
                    val r = call("garmin_adopt", json)
                    adopted = r.optBoolean("ok", false)
                    Log.i(TAG, "adopt ok=$adopted ${r.optString("error")}")
                }
            } catch (t: Throwable) {
                Log.w(TAG, "adopt failed", t)
            }
            running = false
            destroy()
            // 只有真的换到票才通知页面：换不到时让 Python 的 need_login 提示照常走
            if (adopted && onRenewed != null) {
                try {
                    onRenewed.invoke()
                } catch (t: Throwable) {
                    Log.w(TAG, "onRenewed failed", t)
                }
            }
        }

        fun retryOrGiveUp() {
            if (done) return
            done = true
            handler.removeCallbacksAndMessages(null)
            destroy()
            if (attempt < MAX_TRIES) {
                // 首轮没等到新票（挑战/网络抖动）：隔一会儿用一个干净的 WebView 再来一次。
                // CookieManager 里已有 SSO 会话，不需要重新灌 Cookie；旧 JWT 已被摘掉。
                Handler(Looper.getMainLooper()).postDelayed({
                    try {
                        start(activity, call, onRenewed, attempt + 1)
                    } catch (t: Throwable) {
                        Log.w(TAG, "retry start failed", t)
                        running = false
                    }
                }, RETRY_AFTER_MS)
                return
            }
            running = false
            Log.i(TAG, "silent renew gave up after $attempt tries")
        }

        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            databaseEnabled = true
            userAgentString = GarminLoginActivity.DESKTOP_UA
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            cacheMode = WebSettings.LOAD_NO_CACHE
        }
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, true)
        web.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView, url: String) {
                // 换票成功那一刻 JWT_WEB 就已经在 CookieManager 里了，
                // 不必等某个具体页面渲染完。必须和旧票比较：旧票已经在
                // maybeRenew 里摘掉，但 CookieManager 偶尔会保留同名旧值。
                if (!done && hasJwt()) finish(true)
            }
        }
        handler.postDelayed({ retryOrGiveUp() }, TIMEOUT_MS)
        web.loadUrl(GarminLoginActivity.SIGNIN)
    }

    private fun hasJwt(): Boolean = try {
        val v = jwtValue()
        v.isNotEmpty() && v != oldJwt
    } catch (t: Throwable) {
        false
    }

    /** 和 GarminLoginActivity.cookiesJson() 同一份格式，`auth.adopt_cookies` 吃这个。 */
    private fun cookiesJson(): String {
        val cm = CookieManager.getInstance()
        val out = JSONArray()
        val seen = HashSet<String>()
        for (url in listOf("https://connect.garmin.cn", "https://sso.garmin.cn")) {
            val raw = cm.getCookie(url) ?: continue
            for (part in raw.split(";")) {
                val kv = part.trim()
                if (!kv.contains("=")) continue
                val name = kv.substringBefore("=").trim()
                val value = kv.substringAfter("=")
                if (name.isEmpty() || value.isEmpty()) continue
                if (!seen.add(name)) continue      // 同名只留第一次（connect 优先）
                out.put(
                    JSONObject().put("name", name).put("value", value)
                        .put("domain", "connect.garmin.cn")
                )
            }
        }
        return out.toString()
    }
}
