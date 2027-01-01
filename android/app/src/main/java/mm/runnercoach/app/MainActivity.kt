package mm.runnercoach.app

import android.Manifest
import android.animation.ObjectAnimator
import android.animation.ValueAnimator
import android.app.Activity
import android.app.AlertDialog
import android.appwidget.AppWidgetManager
import android.app.Dialog
import android.app.DownloadManager
import android.content.ContentUris
import android.content.ContentValues
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Bundle
import android.os.Environment
import android.os.SystemClock
import android.provider.CalendarContract
import android.provider.MediaStore
import android.provider.DocumentsContract
import android.system.Os
import android.util.Base64
import android.text.InputType
import android.util.Log
import android.view.Gravity
import android.view.ViewGroup
import android.view.Window
import android.view.View
import android.view.animation.OvershootInterpolator
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceError
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.CheckBox
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.TextView
import android.widget.Toast
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import kotlin.concurrent.thread
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * 界面：顶部一条不遮挡内容的工具栏 + 一整块 WebView（指向本机 Python 起的只读服务）。
 * 同步/刷新没有按钮：页面到顶后下拉即可，反馈由 PullRefreshLayout 给。
 *
 * 为什么不原生画界面：看板、一图流、活动图本来就是 HTML，重画一遍等于
 * 维护两套版式，而且版式改动最频繁。WebView 直接吃现有产物。
 *
 * 为什么不要右上角 ⋮：六个动作（一图流 / 历史 / AI / 设置 / 体重 / 登录）
 * 全塞在一个弹出菜单里，既找不到也没法体现层级。现在改成
 * **顶部工具栏 + 底部 4 个 tab（今日 / 历史 / 教练 / 我的）+ 中间 WebView**：
 * 高频浏览走 tab，低频动作放进「我的」页的卡片，页面里的 data-act 通过
 * JS 桥调回原生对话框（登录、补拉历史、出图仍然用原生最可靠）。
 * 每个 tab 对应本机服务的一个同源网页，外壳、色板、卡片统一由
 * `garmin_cn/ui.py` 生成；看板与 AI 页只补一段适配 CSS，不动各自 DOM。
 *
 * 两个原生的地方：
 *   1) 登录 / 验证码要用系统键盘，原生对话框比 HTML 表单可靠；
 *   2) 出 PNG 用 WebView 自己画——这条路绕开了 Termux 没有 Chromium 的死结。
 *
 * 与 Python 的通信全部走 appapi.call(name, jsonArgs) -> JSON 字符串。
 * 不要改成 callAttr(...).toJava(Map::class.java)：Chaquopy 不支持把 dict
 * 转成 java.util.Map 接口，会抛 "Cannot convert dict Object to java.util.Map"。
 */
class MainActivity : Activity() {

    private lateinit var web: WebView
    private lateinit var bar: ProgressBar
    private lateinit var pull: PullRefreshLayout
    private lateinit var secrets: Secrets

    // 原生壳颜色：跟随 WebView 里的皮肤（深空蓝 / 白橙 / ...）
    private var shell: LinearLayout? = null
    private var tabActiveColor = 0xFF6FE0EF.toInt()
    private var tabInactiveColor = 0xFF6E8C9A.toInt()
    private var tabActiveBg = 0x331B8399.toInt()

    private var port = 0
    private var activeTab = 0
    // 桌面小组件最近一次主动刷新（elapsedRealtime）。国产 ROM 会掐 30 分钟
    // 的系统周期，回到 App 时补一次，5 分钟内不重复。
    private var widgetRefreshAt = 0L
    // 佳明官方 API key 现在能不能用。只配 key、没存密码的机器靠它算
    // 「有没有数据源」——以前下拉同步与首启登录框只认账密，结果配了 key
    // 也照样弹登录框。
    private var garminApiOk = false
    private val tabRoots = mutableListOf<FrameLayout>()
    private val tabIcons = mutableListOf<ImageView>()
    // 简洁模式要藏掉「小组」tab，得留着 nav 本体按索引取子 view
    private var navBar: LinearLayout? = null
    /** 每个 tab 顶部 3dp 的选中指示线（设计稿是「亮青细线」，不是浅青底块）。 */
    private val tabLines = ArrayList<View>()
    private var simpleMode = false
    private var simpleLoaded = false
    private val tabLabels = mutableListOf<TextView>()

    // 横屏全屏时要收起来的「外壳」：底部 1px 分割线 + tab 栏。
    // manifest 声明了 configChanges="orientation|screenSize"，转屏时 Activity
    // 不重建，只能靠 onConfigurationChanged 手动切；否则横屏下 WebView 仍被
    // 62dp 底栏夹着，紧凑大屏会被压扁。
    // 6dp 进度条不收：同步时还得看得见进度，占高可以忽略。
    private val chromeBars = mutableListOf<View>()

    private var tabBar: View? = null
    private var bottomDivider: View? = null

    // 开屏：windowBackground 先给静态品牌底，这一层负责渐进辉光的呼吸动画。
    // 首屏 onPageFinished 后淡出；9 秒兜底，服务起不来也不会把界面糊住。
    private var splash: FrameLayout? = null
    private var splashStack: View? = null
    private var splashGlow: View? = null
    private var splashText: TextView? = null
    private var pageCommitted = false
    private var splashAnim: ObjectAnimator? = null
    private var splashAt = 0L
    private var splashGone = false

    /** 正在为哪一场识别 CP 表：选图是异步的，回来时得知道贴给谁。 */
    private var pendingCpSlug = ""

    /** 系统「用 RunnerCoach 打开 GPX」传进来的文件；等服务起来后再导入。 */
    private var pendingGpx: Uri? = null

    /** 点通知进来时要跳的组；服务没起来时先存着（0 = 没有）。 */
    private var pendingGid = 0
    // 从「刚跑完」通知进来时带着日期，等服务起来再打开那天的看板
    private var pendingView: String? = null
    // 带目的地的通知（年报送达）：点开直接进 /year；服务没起来先存着
    private var pendingPath: String? = null

    /** 附件要落到哪一场：按钮上带着 slug，不回落到「下一场」 */
    private var pendingAttachSlug: String? = null
    // 页面里 <input type=file> 的回调，选完照片要把 Uri 交回去，否则 WebView 一直等
    /** 网页 geolocation 的挂起回调：系统授权框回来之后再答复它。 */
    private var geoCallback: android.webkit.GeolocationPermissions.Callback? = null
    private var geoOrigin: String? = null

    private var pendingFileCallback: android.webkit.ValueCallback<Array<Uri>>? = null

    private val api: PyObject by lazy { Python.getInstance().getModule("garmin_cn.appapi") }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        secrets = Secrets(this)
        // tab 栏在下面马上创建；语言必须先读好，否则英文用户启动会先看到
        // 一闪而过的中文，再等页面 reload 才变。
        Lang.load(this)
        // 从文件管理器 / 微信「其他应用打开」进来时，intent 已经带着 GPX 了；
        // 本地服务还没起，先记下来，bootServer 完成后再导入。
        pendingGpx = gpxFrom(intent)
        // 点「小组通知」进来时带着组 id，同样等服务起来再跳
        pendingGid = intent.getIntExtra("gid", 0)
        // 点「刚跑完」进来时带着日期：直接开那天的看板，别让用户再找一遍
        pendingView = intent.getStringExtra("rc_view")
        // 年报送达通知带 /year：服务起来后直接打开年报，不再只落首页
        pendingPath = intent.getStringExtra("rc_path")?.takeIf { it.startsWith("/") }

        // Python 侧的数据目录：APK 里的代码在只读 assets，必须指到 filesDir。
        // 一定要在 Python.start() 之前设好，所以放在最前面。
        try {
            Os.setenv("GARMIN_HOME", filesDir.absolutePath, true)
        } catch (t: Throwable) {
            fatal("数据目录设置失败", t)
        }

        // 刻意不用 PyApplication：它在 Application.onCreate 就启动解释器，
        // 那时 GARMIN_HOME 还没设。这里自己控制顺序。
        try {
            if (!Python.isStarted()) Python.start(AndroidPlatform(this))
        } catch (t: Throwable) {
            fatal("Python 启动失败", t)
        }

        // 代码包：把已下载的覆盖包挂到 garmin_cn.__path__ 最前面，然后后台
        // 检查有没有更新的。**顺序不能反**——必须在任何业务模块被 import
        // 之前挂上，否则一部分模块来自旧代码，比不更新更糟。
        // 这一步整体用 try 包住：没有代码包、模块挂了、或者老包没有这个文件，
        // 都只该退回「用包里那份」，绝不能拦住启动。
        try {
            val pack = Python.getInstance().getModule("garmin_cn.codepack")
            pack.callAttr("apply")
            pack.callAttr("refresh_async")
        } catch (t: Throwable) {
            Log.w(TAG, "代码包挂载失败，继续用包内代码：" + t.message)
        }

        // 通知权限只有 Kotlin 这边知道，而「我的」页是 Python 渲染的。
        // 启动时回写一次，用户点「发一条测试通知」时再回写一次。
        thread {
            try {
                api.callAttr("call", "note_notify",
                    org.json.JSONArray()
                        .put(if (Notify.allowed(this)) "1" else "0").toString())
            } catch (t: Throwable) {
                Log.w(TAG, "回写通知状态失败", t)
            }
        }

        // 内容根必须不透明：windowBackground 是带图标的开屏底，Activity 画出来
        // 之后若不盖住，1px 分割线和留白处会漏出那枚图标。
        val shell = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(0xFF070B12.toInt())
        }
        this.shell = shell

        pull = PullRefreshLayout(this)
        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.textZoom = 100
            // 路线页要用 navigator.geolocation 取起点。WebView 默认关着它，
            // 而且真正弹系统授权框的是下面 onGeolocationPermissionsShowPrompt。
            settings.setGeolocationEnabled(true)
            // 关掉 WebView 自己的越界发光，否则到顶继续下拉会先弹一下再被接管
            overScrollMode = View.OVER_SCROLL_NEVER
            // 页面里的 data-aid 行点一下就出该活动的图；桥只挂在本机页面上
            addJavascriptInterface(Bridge(), "GC")
            // 页面里的 <input type=file> 需要这个回调，否则点了毫无反应。
            // 姿态评估要拍照上传，走的是标准 file input（浏览器和 WebView 同一套代码）。
            webChromeClient = object : android.webkit.WebChromeClient() {
                override fun onShowFileChooser(
                    v: WebView?,
                    cb: android.webkit.ValueCallback<Array<Uri>>?,
                    p: FileChooserParams?
                ): Boolean {
                    pendingFileCallback?.onReceiveValue(null)
                    pendingFileCallback = cb
                    val i = Intent(Intent.ACTION_GET_CONTENT).apply {
                        addCategory(Intent.CATEGORY_OPENABLE)
                        type = "image/*"
                    }
                    return try {
                        startActivityForResult(
                            Intent.createChooser(i, "选择照片"), REQ_FILE_CHOOSER)
                        true
                    } catch (t: Throwable) {
                        pendingFileCallback = null
                        toast("打不开相册：" + (t.message ?: t.javaClass.simpleName))
                        false
                    }
                }

                // 路线页的「定位」按钮：网页里的 geolocation 最终由这里决定给不给。
                // 以前没这个回调，WebView 一律拒，页面只能显示「拿不到定位」。
                override fun onGeolocationPermissionsShowPrompt(
                    origin: String?,
                    cb: android.webkit.GeolocationPermissions.Callback?
                ) {
                    if (cb == null) return
                    val fine = android.Manifest.permission.ACCESS_FINE_LOCATION
                    if (checkSelfPermission(fine) == PackageManager.PERMISSION_GRANTED) {
                        cb.invoke(origin, true, false)
                        return
                    }
                    geoCallback = cb
                    geoOrigin = origin
                    try {
                        requestPermissions(
                            arrayOf(fine,
                                android.Manifest.permission.ACCESS_COARSE_LOCATION),
                            REQ_GEO)
                    } catch (t: Throwable) {
                        geoCallback = null
                        cb.invoke(origin, false, false)
                    }
                }
            }
            webViewClient = object : WebViewClient() {
                // 首屏「真的画出来了」才算加载完成。onPageFinished 在 500 页
                // 和空响应上也会来一发，用它撤开屏会出现「撤了但黑着」。
                override fun onPageCommitVisible(v: WebView, u: String) {
                    if (u.startsWith("http://127.0.0.1:$port/")) {
                        pageCommitted = true
                        refreshNativeTheme()
                        hideSplash()
                    }
                }

                // 本机服务连不上时 WebView 只会留一片黑（没有任何提示）。
                // 真机上「进去是黑屏」就是这么来的：撤了开屏、页面没来。
                override fun onReceivedError(
                    v: WebView, req: WebResourceRequest, err: WebResourceError
                ) {
                    if (!req.isForMainFrame) return
                    // 兜底页已经画出来了：这次错误是「被顶掉的那次导航」报的，
                    // 不能拿错误卡盖住已经能看到的内容。
                    if (pageCommitted) return
                    hideSplash()
                    showLoadError(
                        "错误 ${err.errorCode}：${err.description}", req.url.toString())
                }

                override fun onPageFinished(v: WebView, u: String) {
                    if (u.startsWith("http://127.0.0.1:$port/")) {
                        pageCommitted = true
                        v.evaluateJavascript(BIND_JS, null)
                        refreshNativeTheme()
                        // 页面内的链接也会切分区（如首页点「历史活动」），
                        // 底部导航的高亮要跟着 URL 走，不能只认点击。
                        syncTabByUrl(u)
                        // 首页模块页要拖动排序，下拉刷新会抢走向下的拖拽手势。
                        pull.pullEnabled = !_pathOf(u).startsWith("/home-layout")
                        // 一级 tab 根页面落地后清空历史栈：否则「今日→历史→今日」
                        // 会在栈里堆三层，返回键就在 tab 之间来回跳。
                        if (isTabRoot(u)) v.clearHistory()
                        // 简洁模式状态只读一次：Python 这时候一定起来了，
                        // 再早调用会拿到异常，结果就是 tab 白显示。
                        if (!simpleLoaded) {
                            simpleLoaded = true
                            loadSimpleMode()
                        }
                        hideSplash()          // 首屏出来了，开屏可以退场
                        // 日历提醒开过后静默跟上：改期 / 标已订 / 删行程都会
                        // 重载页面，趁这一次把系统日历同步掉。两分钟节流，
                        // 免得来回切 tab 反复读写 CalendarProvider。
                        if (calAutoSyncDue()) startCalendarSync(true)
                    }
                }

                override fun shouldOverrideUrlLoading(v: WebView, req: WebResourceRequest): Boolean {
                    val host = req.url.host
                    if (host == "127.0.0.1" || host == "localhost") return false
                    // 外链不留在 WebView 里：JS 桥绝不能暴露给外部页面
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, req.url))
                    } catch (t: Throwable) {
                        Log.w(TAG, "打不开外链 ${req.url}", t)
                    }
                    return true
                }
            }
            setBackgroundColor(0xFF070B12.toInt())
        }
        pull.addView(web, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
        pull.attach(web)
        // 同步不再有按钮：页面到顶后继续下拉就是「同步 + 重出看板」
        pull.onRefresh = { onSync() }

        // 内容顶部一条 2dp 的进度线，不再用居中大圆圈盖住内容 ——
        // 出视频要跑几分钟，中间那圈转着，页面看得见却点不动，像卡死了。
        // 有真实进度就 determinate（busy(true, pct)），没有就跑马灯。
        // 2dp 太细，出片要跑几分钟，用户根本没注意到它在动 —— 眼睛看到的是
        // 「点了没反应」。加粗到 6dp 并给圆角，锁屏回来也能一眼看出进度。
        bar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            isIndeterminate = true
            progressTintList = android.content.res.ColorStateList.valueOf(0xFF34D399.toInt())
            backgroundTintList = android.content.res.ColorStateList.valueOf(0x334A5563)
        }
        shell.addView(bar, LinearLayout.LayoutParams(MATCH_PARENT, dp(6)))
        bar.visibility = View.GONE

        shell.addView(pull, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        val bottomDivider = View(this).apply { setBackgroundColor(0xFF16202F.toInt()) }
        val tabBar = buildTabBar()
        // 存一份引用：横屏切栏时要一起收（`chromeBars` 已经包含它们）
        this.tabBar = tabBar
        this.bottomDivider = bottomDivider
        chromeBars.add(bottomDivider)
        chromeBars.add(tabBar)
        shell.addView(bottomDivider, LinearLayout.LayoutParams(MATCH_PARENT, 1))
        shell.addView(tabBar, LinearLayout.LayoutParams(MATCH_PARENT, dp(62)))

        // 根改成 FrameLayout：开屏是盖在整个界面之上的一层，不能占 LinearLayout
        // 的一行，也不能让底下的 Python 启动/首屏加载露出空白。
        val root = FrameLayout(this)
        root.addView(shell, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
        val sp = buildSplash()
        splash = sp
        root.addView(sp, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
        setContentView(root)
        applyCachedNativeTheme()
        refreshNativeTheme()
        // 冷启动就可能已经是横屏（平板、折叠屏、上锁定的设备），先按当前方向收一次。
        applyChromeForOrientation()
        splashAt = SystemClock.elapsedRealtime()
        startSplashAnim()
        // 开屏**不再**到点盲撤：以前 9 秒一到就撤，页面还没画完就是一片黑。
        // 现在只有「首屏真的可见」才撤（onPageCommitVisible / onPageFinished），
        // 6 秒没动静就换一句提示，20 秒还没动静就给一张能点重试的错误卡。
        sp.postDelayed({ splashSlowHint() }, 6000L)
        sp.postDelayed({ splashGiveUp() }, 20000L)

        // 签名校验放在 UI 挂好之后、服务启动之前：不阻塞冷启动，
        // 也不会因为弹窗盖在开屏上而看不见。
        warnIfRepackaged()

        thread { bootServer() }
    }

    /**
     * 官方签名指纹（SHA-256，release 证书）。
     *
     * 重新打包必然换签名，所以这个值对不上就说明包被人动过——软件园的
     * 二次打包、加广告的魔改版都会露馅。不阻断使用（真盗版的人会删掉
     * 这段代码），但要让用户知道手里的包不是官方的。
     */
    private fun warnIfRepackaged() {
        // debug 包不校验：debug 证书和 release 不是同一张，自己开发时会误报
        if (applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE != 0) return
        val want = "B4:9A:77:4A:C8:14:26:B9:9A:21:32:EB:CA:7E:53:3F:F8:39:CE:6F:6B:EA:6B:8E:C4:E1:1E:77:5A:51:72:D4"
        val ok = try {
            val info = packageManager.getPackageInfo(
                packageName, android.content.pm.PackageManager.GET_SIGNING_CERTIFICATES)
            val md = java.security.MessageDigest.getInstance("SHA-256")
            info.signingInfo?.apkContentsSigners?.any { sig ->
                md.reset()
                md.digest(sig.toByteArray()).joinToString(":") { "%02X".format(it) } == want
            } ?: false
        } catch (t: Throwable) {
            true          // 取不到签名就放行：校验本身不该拦住正常启动
        }
        if (ok) return
        ArkDialog(this)
            .setTitle("这不是官方安装包")
            .setMessage("签名和官方版本对不上，说明这个包被人重新打包过。\n\n" +
                "可能被加了广告、改过代码，你的训练数据不一定安全。\n\n" +
                "建议从 gitee.com/liyufei-lyle/RunnerCoach/releases 重新下载。")
            .setPositiveButton("我已知晓，继续使用", null)
            .show()
    }

    override fun onNewIntent(intent: Intent?) {
        super.onNewIntent(intent)
        setIntent(intent)
        // 点小组通知进来时带着组 id。与 GPX 不会同时出现，先判 gid。
        val g = intent?.getIntExtra("gid", 0) ?: 0
        if (g > 0) {
            openGroup(g)
            return
        }
        val day = intent?.getStringExtra("rc_view")
        if (!day.isNullOrBlank()) {
            if (port > 0) ui { web.loadUrl("http://127.0.0.1:" + port + "/view?date=" + day) }
            else pendingView = day
            return
        }
        val rcPath = intent?.getStringExtra("rc_path")
        if (!rcPath.isNullOrBlank() && rcPath.startsWith("/")) {
            if (port > 0) ui { web.loadUrl("http://127.0.0.1:" + port + rcPath) }
            else pendingPath = rcPath
            return
        }
        val u = gpxFrom(intent) ?: return
        if (port > 0) importGpx(u) else pendingGpx = u
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        applyChromeForOrientation()
    }

    /**
     * 横屏把底部 tab 栏收起来，WebView 吃满整屏；竖屏原样恢复。
     * Activity 不重建，这里只改 visibility：WebView 会跟着 LinearLayout 的 weight
     * 重新测量，CSS 的 100dvh / orientation 断点自动重新求值，不必 reload。
     * 横屏是纯看板态：要切分区把手机转回竖屏，系统旋转按钮本身就是入口。
     */
    private fun applyChromeForOrientation() {
        val land = resources.configuration.orientation ==
            Configuration.ORIENTATION_LANDSCAPE
        for (v in chromeBars) v.visibility = if (land) View.GONE else View.VISIBLE
    }

    /** 开屏动画层：渐进底 + 呼吸辉光 + 品牌图块放大浮现 + 跑动进度线。 */
    private fun buildSplash(): FrameLayout {
        val f = FrameLayout(this).apply {
            // 只用渐变+辉光底：splash_bg 自带一枚居中图标，再叠 stack 里
            // 那枚放大的 tile 会在文字上方露出半截圆环（两个标志重叠）。
            background = resources.getDrawable(R.drawable.splash_surface, theme)
            isClickable = true              // 淡出前别把点击漏给下面的 WebView
        }
        val glow = View(this).apply {
            background = resources.getDrawable(R.drawable.splash_glow, theme)
            alpha = 0.32f
        }
        splashGlow = glow
        f.addView(glow, FrameLayout.LayoutParams(dp(360), dp(360), Gravity.CENTER))

        val stack = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            alpha = 0f
            scaleX = 0.9f
            scaleY = 0.9f
        }
        splashStack = stack
        val tile = FrameLayout(this).apply {
            background = GradientDrawable(
                GradientDrawable.Orientation.TL_BR,
                intArrayOf(0xFF1B3352.toInt(), 0xFF091320.toInt())).apply {
                cornerRadius = dp(32).toFloat()
                setStroke(1, 0x666FE0EF.toInt())
            }
        }
        tile.addView(ImageView(this).apply {
            setImageResource(R.drawable.ic_brand_mark)
            scaleType = ImageView.ScaleType.FIT_CENTER
            setPadding(dp(6), dp(6), dp(6), dp(6))
        }, FrameLayout.LayoutParams(dp(116), dp(116), Gravity.CENTER))
        stack.addView(tile, LinearLayout.LayoutParams(dp(132), dp(132)))
        stack.addView(TextView(this).apply {
            text = "RunnerCoach"
            textSize = 25f
            setTextColor(0xFFE8F0FB.toInt())
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            letterSpacing = 0.09f
            gravity = Gravity.CENTER
            setShadowLayer(20f, 0f, 0f, 0x991B8399.toInt())
        }, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { topMargin = dp(24) })
        splashText = TextView(this).apply {
            text = "正在准备今日数据…"
            textSize = 12.5f
            setTextColor(0xFF8FA4BF.toInt())
            letterSpacing = 0.06f
        }
        stack.addView(splashText, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { topMargin = dp(8) })
        stack.addView(ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            isIndeterminate = true
            progressTintList = android.content.res.ColorStateList.valueOf(0xFF1B8399.toInt())
            backgroundTintList = android.content.res.ColorStateList.valueOf(0x1A4EC4D6)
        }, LinearLayout.LayoutParams(dp(186), dp(3)).apply { topMargin = dp(28) })
        f.addView(stack, FrameLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT, Gravity.CENTER))
        return f
    }

    private fun startSplashAnim() {
        splashStack?.animate()?.alpha(1f)?.scaleX(1f)?.scaleY(1f)
            ?.setDuration(640)?.setInterpolator(OvershootInterpolator(0.7f))?.start()
        val g = splashGlow ?: return
        splashAnim = ObjectAnimator.ofFloat(g, "alpha", 0.28f, 0.82f).apply {
            duration = 1900
            repeatCount = ValueAnimator.INFINITE
            repeatMode = ValueAnimator.REVERSE
            start()
        }
    }

    /** 6 秒还没出来：换一句提示，并用「Kotlin 自己取 HTML」这条兜底。
     *
     * 真机上出现过 WebView 请求本机服务一直挂着（服务对 curl/HttpURLConnection
     * 都是 200），页面上什么也没有。可能是 WebView 的本地网络栈卡住——那就绕过
     * 它：自己 GET 一次，把 HTML 直接塞进 WebView。比让人对着黑屏等有用。 */
    private fun splashSlowHint() {
        if (splashGone) return
        splashText?.text = "首屏还在加载，正在换一种方式打开…"
        fallbackLoad()
    }

    private fun fallbackLoad() {
        val p = port
        if (p == 0) return
        thread {
            var body: String? = null
            var why = ""
            try {
                body = httpGet("http://127.0.0.1:" + p + "/", 6000)
            } catch (t: Throwable) {
                why = (t.message ?: t.javaClass.simpleName)
            }
            ui {
                if (pageCommitted || splashGone) return@ui
                if (body != null && body.isNotEmpty()) {
                    web.loadDataWithBaseURL(
                        "http://127.0.0.1:" + p + "/", body, "text/html", "utf-8", null)
                    pageCommitted = true
                    hideSplash()
                } else {
                    hideSplash()
                    showLoadError(
                        "服务在跑，但页面取不到：$why",
                        "http://127.0.0.1:" + p + "/")
                }
            }
        }
    }

    private fun httpGet(url: String, ms: Int): String {
        val c = (URL(url).openConnection() as HttpURLConnection)
        try {
            c.connectTimeout = ms
            c.readTimeout = ms
            c.instanceFollowRedirects = true
            if (c.responseCode != 200) throw IllegalStateException("HTTP " + c.responseCode)
            return c.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
        } finally {
            c.disconnect()
        }
    }

    /** 20 秒还没出来：给一张能点重试的卡。以前这里直接撤开屏，结果是黑屏。 */
    private fun splashGiveUp() {
        if (splashGone) return
        hideSplash()
        showLoadError("本地服务 20 秒没有响应", "http://127.0.0.1:$port/")
    }

    private fun showLoadError(detail: String, url: String) {
        val retry = "http://127.0.0.1:$port/"
        val safe = detail.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        fun hex(c: Int): String = String.format("#%06X", c and 0xFFFFFF)
        val bgH = hex(ArkTheme.bg)
        val panelH = hex(ArkTheme.panel)
        val inkH = hex(ArkTheme.ink)
        val ink2H = hex(ArkTheme.ink2)
        val accH = hex(ArkTheme.accent)
        val onAccH = hex(ArkTheme.onAccent)
        val bdH = if (ArkTheme.isLight) "rgba(0,0,0,.10)" else "rgba(255,255,255,.10)"
        val html = """<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<body style="margin:0;background:$bgH;color:$inkH;font:15px/1.7 system-ui,-apple-system,'PingFang SC',sans-serif">
<div style="padding:48px 20px"><div style="padding:20px;border-radius:18px;background:$panelH;border:1px solid $bdH">
<div style="font-size:18px;font-weight:600;margin-bottom:8px">页面暂时无法打开</div>
<p style="color:$ink2H;font-size:12px;margin:0 0 20px;word-break:break-all">
服务响应异常：$safe<br>$url</p>
<a href="$retry" style="display:inline-flex;align-items:center;min-height:44px;padding:0 18px;border-radius:999px;
background:$accH;color:$onAccH;font-size:14px;font-weight:600;text-decoration:none">重试</a>
</div></div></body>"""
        web.loadUrl("data:text/html;charset=utf-8," + android.net.Uri.encode(html))
    }

    /** 最短展示 0.95 秒，避免首屏秒开时一闪而过；淡出后把整层摘掉。 */
    private fun hideSplash() {
        if (splashGone) return
        splashGone = true
        val s = splash ?: return
        val wait = (950L - (SystemClock.elapsedRealtime() - splashAt)).coerceAtLeast(0L)
        s.postDelayed({
            splashAnim?.cancel()
            s.animate().alpha(0f).setDuration(260).withEndAction {
                (s.parent as? ViewGroup)?.removeView(s)
                splash = null
                splashStack = null
                splashGlow = null
                splashAnim = null
            }.start()
        }, wait)
    }

    override fun onDestroy() {
        if (this::web.isInitialized) web.destroy()
        super.onDestroy()
    }

    /**
     * 点「小组通知」进来：直接进那个组，而不是停在今日页让用户自己找。
     *
     * 服务还没起来就把 gid 存着（`pendingGid`），bootServer 完成后补跳。
     */
    private fun openGroup(gid: Int) {
        if (port <= 0) {
            pendingGid = gid
            return
        }
        ui { web.loadUrl("http://127.0.0.1:" + port + "/groups/" + gid) }
    }

    /**
     * 每次回到前台排一次后台补传（30 秒后跑）。
     *
     * 为什么需要它：用户跑完步把 App 切到后台，很可能再也没点开过组页，
     * 于是队友一直看不到他今天的里程。周期任务最晚要等 6 小时，这里
     * 把这个窗口收到半分钟。首次 onCreate 后也会走到这里，排任务本身幂等。
     */
    override fun onResume() {
        super.onResume()
        BgSync.nudge(this)
        // 佳明 SSO 只有真浏览器能换票（Cloudflare 挑战挡掉机房和非浏览器指纹），
        // 所以续签交给隐藏 WebView：进来一次就走一趟登录页，把滑动窗口喂住。
        // 内部有 20 分钟节流、首轮失败重试一次与超时；失败静默，不弹任何东西。
        // 真换到票后让页面撤掉「需要登录」的旧提示并重新自动同步一次。
        SilentGarmin.maybeRenew(this, onRenewed = {
            ui {
                if (this@MainActivity::web.isInitialized) web.evaluateJavascript(
                    "(window.__gcOnRenew&&window.__gcOnRenew())", null)
            }
        }) { name, arg ->
            if (arg == null) apiCall(name) else apiCall(name, arg)
        }
        val now = SystemClock.elapsedRealtime()
        if (now - widgetRefreshAt > 5 * 60 * 1000L) {
            widgetRefreshAt = now
            TodayWidget.refreshAll(this)
        }
    }

    @Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
    override fun onBackPressed() {
        if (!this::web.isInitialized) {
            super.onBackPressed()
            return
        }
        // 先问页面自己：设置抽屉开着就关掉（返回 true 表示已消费）。
        // 页面级导航交给下面统一判断，不用 canGoBack()，避免历史栈来回跳。
        web.evaluateJavascript("(window.__gcBack && window.__gcBack()) ? '1' : '0'") { res ->
            if (res != null && res.contains("1")) return@evaluateJavascript
            ui { nativeBack() }
        }
    }

    /** 返回优先级：二级页 → 所属 tab → 今日 → 退出。见 docs/交互树.md 第三节。 */
    private fun nativeBack() {
        val uri = try {
            android.net.Uri.parse(web.url ?: "")
        } catch (t: Throwable) {
            null
        }
        val path = uri?.path ?: "/"
        when {
            // 看板默认回历史；从今日页进来的（from=today）回今日
            path.startsWith("/view") -> goTab(
                if (uri?.getQueryParameter("from") == "today") TAB_TODAY else TAB_HISTORY)
            path.startsWith("/plan") -> goTab(TAB_TODAY)   // 训练计划属于今日
            path.startsWith("/training") -> web.loadUrl("http://127.0.0.1:$port/plan")
            // 赛事：有 slug 是详情，回列表；列表页再回教练。以前一律回教练，
            // 和页面里那个「← 返回赛事」的按钮对不上
            path.startsWith("/event") -> {
                if (!uri?.getQueryParameter("slug").isNullOrEmpty())
                    web.loadUrl("http://127.0.0.1:$port/event")
                else
                    goTab(TAB_COACH)
            }
            path.startsWith("/posture") -> goTab(TAB_COACH) // 姿态评估也在教练下
            path.startsWith("/files") -> goTab(TAB_ME)     // 产物属于我的
            // 照片海报编辑器：从活动列表的分享菜单进，返回回历史
            path.startsWith("/photo-share") -> goTab(TAB_HISTORY)
            path.startsWith("/privacy") -> goTab(TAB_ME)   // 隐私说明也挂在我的下面
            path.startsWith("/sports") -> goTab(TAB_ME)    // 运动设置属于我的
            path.startsWith("/home-layout") -> goTab(TAB_ME) // 首页模块属于我的
            path.startsWith("/theme") -> goTab(TAB_ME)       // 皮肤属于我的
            // 小组的二级页要逐级上退，不能一步跳回「今日」：
            // 足迹/六件衫/Bingo 在 /groups/{id}/xxx，上一级是组详情；
            // 组详情上一级是组列表；动态详情上一级是动态列表。
            // 以前这里没有 /groups 分支，落到最后那句 goTab(TAB_TODAY)，
            // 用户在足迹页按返回直接飞回首页，等于丢了当前小组。
            path.startsWith("/year") -> goTab(TAB_ME)   // 年报挂在「我的」下面
            path.startsWith("/groups/") -> {
                val seg = path.trim('/').split('/')
                if (seg.size >= 3) {
                    val back = if (seg[2] == "feed" && !uri?.getQueryParameter("act").isNullOrEmpty())
                        "/groups/${seg[1]}/feed"      // 动态详情 → 动态列表
                    else
                        "/groups/${seg[1]}"           // 其它二级页 → 组详情
                    web.loadUrl("http://127.0.0.1:$port$back")
                } else {
                    // 组详情的上一级是**组列表**，不是今日——只有组列表才是
                    // 小组 tab 的根，从它再返回才该回今日。
                    // 一定要带 list=1：不带的话只有一个组的人会被「单组直达」
                    // 又弹回同一个组，按完返回看着像没反应（要按两次才回今日）。
                    web.loadUrl("http://127.0.0.1:$port/groups?list=1")
                }
            }
            path == "/groups" -> goTab(TAB_TODAY)  // 小组列表是小组 tab 根
            // 远征：回到发起它的那个小组
            path.startsWith("/run") -> {
                val gid = uri?.getQueryParameter("gid")
                web.loadUrl("http://127.0.0.1:$port" +
                    if (!gid.isNullOrEmpty()) "/groups/$gid" else "/groups")
            }
            // 账号页两个入口：我的 → 账号、小组 → 账号。回哪个取决于从哪来，
            // 一律回「我的」会让从小组进来的用户莫名跳 tab
            path.startsWith("/account") -> {
                if (activeTab == TAB_GROUP)
                    web.loadUrl("http://127.0.0.1:$port/groups")
                else
                    goTab(TAB_ME)
            }
            activeTab != TAB_TODAY -> goTab(TAB_TODAY)     // 其它 tab 先回今日
            else -> finish()                         // 已在今日根页面，退出
        }
    }

    /** 一级 tab 的根路径；onPageFinished 用它决定要不要清历史栈。 */
    private fun isTabRoot(u: String): Boolean {
        val path = try {
            android.net.Uri.parse(u).path ?: "/"
        } catch (t: Throwable) {
            return false
        }
        // tab 根：落到这些地址就把 WebView 的历史栈清掉，免得「今日→历史→今日」
        // 堆成三层、返回键在 tab 之间来回跳。
        return path == "/" || path == "/history" || path == "/ai" || path == "/me"
    }

    /** 本机页面只有两个入口：点活动行出图、点卡片触发原生动作。
     *  动作名由 `garmin_cn/ui.py` 的 data-act 统一下发，加动作不用改 JS。 */
    private inner class Bridge {
        @JavascriptInterface
        fun activity(id: String) {
            if (id.isBlank()) return
            ui { askPrivacy(id) }
        }

        @JavascriptInterface
        fun action(name: String) {
            ui {
                when (name) {
                    "export" -> exportCard()
                    "abilityExport" -> exportAbilityCard()
                    // 旧页面缓存里可能还有这两个按钮：都转成后台补全，
                    // 不再弹那个「选区间」的框（选了也没有任何可见效果）。
                    "historySync", "historySyncAll" -> runBackfill()
                    // 数据源行直接进对应登录，不再先弹「佳明还是高驰」的二层选择器
                    "login:garmin" -> openAccount("garmin")
                    "login:coros" -> openAccount("coros")
                    "login:keep" -> openAccount("keep")
                    "mealShot" -> askMealPhoto()
                    "aiSettings" -> openAiSettings()
                    "aiToggle" -> toggleAi()
                    "simpleToggle" -> toggleSimple()
                    "langPicker" -> showLangPicker()
                    "widgetPin" -> pinWidget()
                    "corosSleep" -> askCorosSleep()
                    "corosTrainingAuth" -> startCorosMcpAuth(forTraining = true)
                    "login" -> showLoginPicker()
                    "mi" -> showMiPanel()
                    "hw" -> showHwPanel()
                    "bodySource" -> showBodySourcePicker()
                    "planRefresh" -> refreshPlan()
                    // 「发一条测试通知」：验证通知权限 + 渠道通不通。
                    // 后台每一轮都要等 15 分钟，用户没法自己判断「是没跑完还是
                    // 通知被关了」，这个按钮就是那个判据。
                    "notifyTest" -> testNotify()
                    "gpx" -> pickGpx()
                    "attach" -> pickAttachment(null)
                    "amap" -> showAmapDialog()
                    "clips" -> showClips()
                    "update" -> checkUpdate(silent = false)
                    "runShare" -> exportRunCard()
                    "dbExport" -> doExportData()
                    "dbImport" -> doImportData()
                    "diag" -> showDiag()
                    "calendarSync" -> showCalendarDialog()
                    // 带参数的动作放最后：`else` 必须是 when 的最后一个分支
                    else -> if (name.startsWith("attach:")) {
                        pickAttachment(name.removePrefix("attach:"))
                    } else if (name.startsWith("cpocr:")) {
                        askCpImage(name.removePrefix("cpocr:"))
                    } else if (name.startsWith("openUrl:")) {
                        openLocalFile(name.removePrefix("openUrl:"))
                    } else if (name.startsWith("amapNav:")) {
                        openAmap(name.removePrefix("amapNav:"), nav = true)
                    } else if (name.startsWith("amapView:")) {
                        openAmap(name.removePrefix("amapView:"), nav = false)
                    } else if (name.startsWith("monthly:")) {
                        askMonthly(name.removePrefix("monthly:"))
                    } else if (name.startsWith("weekly:")) {
                        exportWeekly(name.removePrefix("weekly:"))
                    } else if (name.startsWith("yearPoster:")) {
                        // 年报一图流：yearPoster:<年>（尾屏「保存一图流」/ 底部「生成一图流」）
                        exportYearPoster(name.removePrefix("yearPoster:"))
                    } else if (name.startsWith("yearCard:")) {
                        // 年报单屏：yearCard:<屏序号>:<年>
                        val p = name.removePrefix("yearCard:").split(":")
                        val idx = p.getOrNull(0)?.toIntOrNull() ?: 11
                        exportYearCard(idx, p.getOrNull(1) ?: "")
                    } else if (name.startsWith("racePoster:")) {
                        // 赛事分析一图流：racePoster:<赛事slug>（赛事页赛后复盘区按钮）
                        exportRacePoster(name.removePrefix("racePoster:"))
                    } else if (name.startsWith("photoPoster:")) {
                        // 照片海报编辑器「完成」：photoPoster:<aid>:<privacy>
                        val p = name.split(":")
                        if (p.size >= 2) {
                            exportPhotoPoster(p[1], if (p.size > 2 && p[2].isNotEmpty()) p[2] else "trim")
                        }
                    } else {
                        toast("未知操作：$name")
                    }
                }
            }
        }
    }

    // ------------------------------------------------------------ 底部导航
    // 顺序：今日 / 教练 / 小组 / 历史 / 我的。
    // 小组插在教练后面：它是主打功能，而底部是「一天里会主动点进去」的地方；
    // 之前塞在顶栏右上角做成一枚胶囊，位置既不像入口也不像按钮，用户找不到。
    private val TAB_NAMES = arrayOf("今日", "教练", "小组", "历史", "我的")
    // 原生 tab 的英文。只给显示用，内部索引/URL 仍按 TAB_NAMES。
    private val TAB_NAMES_EN = arrayOf("Today", "Coach", "Groups", "History", "Me")
    // 2.1.2 起默认仍是旧页面：新版还在补功能（教练设置抽屉、组内上传审核、
    // 远征、活动详情），真机上「功能少了、返回不好使」，所以先退回去。
    // 新版从「我的 → 试用新版界面」进，进去之后底部换 SPA 那一套。
    // 「我的」走 `?legacy=1`：`/me` 现在 303 到 SPA 的我的页，而 2.1.6 起
    // 旧页面才是本体——底部五格都该落在旧页上。
    private val TAB_URLS =
        arrayOf("/", "/ai", "/groups", "/history", "/me")

    private val TAB_ICONS = intArrayOf(
        R.drawable.ic_tab_today, R.drawable.ic_tab_coach,
        R.drawable.ic_tab_group, R.drawable.ic_tab_history, R.drawable.ic_tab_me)

    // 语义化索引：顺序调过两次（教练 3→2，小组插到 2），别再往逻辑里写裸数字
    private val TAB_TODAY = 0
    private val TAB_COACH = 1
    private val TAB_GROUP = 2
    private val TAB_HISTORY = 3
    private val TAB_ME = 4

    private fun buildTabBar(): LinearLayout {
        val nav = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(0xFF0E1624.toInt())
            setPadding(dp(4), dp(6), dp(4), dp(6))
        }
        navBar = nav
        for (i in TAB_NAMES.indices) {
            // 每格用 FrameLayout：内容居中，选中的 3dp 亮青线要**贴底栏顶边**，
            // LinearLayout 里塞一条线只能跟着内容居中，浮在图标上方而不是压在边上。
            val cell = FrameLayout(this).apply {
                isClickable = true
                isFocusable = true
                setOnClickListener { goTab(i) }
            }
            val inner = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER
            }
            val icon = ImageView(this).apply {
                setImageResource(TAB_ICONS[i])
                adjustViewBounds = true
            }
            val label = TextView(this).apply {
                text = Lang.t(TAB_NAMES[i], TAB_NAMES_EN[i])
                textSize = 11f
                gravity = Gravity.CENTER
            }
            inner.addView(icon, LinearLayout.LayoutParams(dp(22), dp(22)))
            inner.addView(label, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT))
            cell.addView(inner, FrameLayout.LayoutParams(
                MATCH_PARENT, MATCH_PARENT))
            val line = View(this).apply { setBackgroundColor(Color.TRANSPARENT) }
            cell.addView(line, FrameLayout.LayoutParams(
                MATCH_PARENT, dp(3), Gravity.TOP))
            nav.addView(cell, LinearLayout.LayoutParams(0, MATCH_PARENT, 1f))
            tabRoots.add(cell)
            tabIcons.add(icon)
            tabLabels.add(label)
            tabLines.add(line)
        }
        applySimpleTabs()
        updateTabs()
        return nav
    }

    /**
     * 简洁模式连「小组」这个 tab 一起藏：那个模式留的就是「今日 / 教练 / 历史 /
     * 我的」四个，再挂一个主打功能反而名不副实。用 GONE 而不是移除 view ——
     * tabRoots / tabIcons / tabLabels 是按 TAB_* 索引取的，删了会全线错位。
     * GONE 之后 LinearLayout 的 weight 均分，剩下四个自动铺满。
     */
    private fun applySimpleTabs() {
        navBar?.getChildAt(TAB_GROUP)?.visibility =
            if (simpleMode) View.GONE else View.VISIBLE
    }

    /**
     * 读一次简洁模式状态。启动完成后首次 onPageFinished 时调——那时 Python
     * 一定起来了；再早会拿到异常，tab 就白显示了。
     */
    private fun loadSimpleMode() {
        thread {
            val r = apiCall("simple_state")
            ui {
                simpleMode = r.optBoolean("simple_mode")
                applySimpleTabs()
            }
        }
    }

    private fun updateTabs() {
        for (i in tabRoots.indices) {
            val on = i == activeTab
            val c = if (on) tabActiveColor else tabInactiveColor
            tabIcons[i].setColorFilter(c)
            tabLabels[i].text = Lang.t(TAB_NAMES[i], TAB_NAMES_EN[i])
            tabLabels[i].setTextColor(c)
            tabLabels[i].setTypeface(
                android.graphics.Typeface.DEFAULT,
                if (on) android.graphics.Typeface.BOLD else android.graphics.Typeface.NORMAL)
            // 设计稿：选中 = 顶部 3dp 亮青线 + 亮色图标文字，按压时给柔和底色反馈。
            tabLines.getOrNull(i)?.setBackgroundColor(if (on) c else Color.TRANSPARENT)
            val press = android.graphics.drawable.ColorDrawable(tabActiveBg)
            tabRoots[i].background = android.graphics.drawable.StateListDrawable().apply {
                addState(intArrayOf(android.R.attr.state_pressed), press)
                addState(intArrayOf(), android.graphics.drawable.ColorDrawable(Color.TRANSPARENT))
            }
        }
    }

    /** 冷启动先套用上次缓存的主题色，避免浅色皮肤切进界面前闪一下深黑底。 */
    private fun applyCachedNativeTheme() {
        try {
            val raw = getSharedPreferences("rc_native_theme", MODE_PRIVATE)
                .getString("json", null)
            if (!raw.isNullOrBlank()) applyNativeTheme(JSONObject(raw), persist = false)
        } catch (_: Throwable) {
        }
    }

    /**
     * 原生壳（底栏 / 状态栏 / 分割线）跟随 WebView 里的皮肤。
     *
     * 颜色不在这里再维护一份主题表：直接读页面 `:root` 上的 CSS token。
     * 这样新增皮肤只要改 `theme.py`，Kotlin 不用跟着改，也不会出现
     * 「页面是白色、系统栏还是黑色」的半套皮肤。
     */
    private fun refreshNativeTheme() {
        if (!::web.isInitialized) return
        web.evaluateJavascript(NATIVE_THEME_JS) { res ->
            val text = res?.takeIf { it.isNotBlank() && it != "null" }
                ?: return@evaluateJavascript
            try {
                // evaluateJavascript 对字符串结果会再包一层 JSON 引号。
                val raw = if (text.startsWith("\"")) {
                    JSONTokener(text).nextValue() as String
                } else {
                    text
                }
                applyNativeTheme(JSONObject(raw))
            } catch (t: Throwable) {
                Log.w(TAG, "读取皮肤颜色失败", t)
            }
        }
    }

    private fun applyNativeTheme(c: JSONObject, persist: Boolean = true) {
        if (persist) {
            try {
                getSharedPreferences("rc_native_theme", MODE_PRIVATE)
                    .edit().putString("json", c.toString()).apply()
            } catch (_: Throwable) {
            }
        }
        fun col(k: String, fallback: Int): Int = try {
            Color.parseColor(c.optString(k))
        } catch (_: Throwable) {
            fallback
        }

        val bg = col("bg", 0xFF070B12.toInt())
        val surface = col("surface", 0xFF0D141F.toInt())
        val surface2 = col("surface2", surface)
        val ink = col("ink", 0xFFE9F0F8.toInt())
        val ink3 = col("ink3", 0xFF7A8DA4.toInt())
        val brand = col("brand", 0xFF1B8399.toInt())
        val brandInk = col("brandInk", 0xFF6FE0EF.toInt())
        val nativeTop = col("nativeTop", bg)
        val nativeBottom = col("nativeBottom", surface)
        val nativeStatus = col("nativeStatus", nativeTop)
        val nativeNav = col("nativeNav", nativeBottom)
        // 底栏上的强调色（tab 选中项）。浅色皮肤里 brandInk 是「压白底的深青」，
        // 直接画到深墨底栏上等于看不见，所以单独一个 token。
        val nativeAccent = col("nativeAccent", brandInk)

        fun isLight(color: Int): Boolean =
            (Color.red(color) * 299 + Color.green(color) * 587 +
                Color.blue(color) * 114) / 1000 > 150

        fun mix(a: Int, b: Int, t: Float): Int = Color.rgb(
            (Color.red(a) * (1 - t) + Color.red(b) * t).toInt(),
            (Color.green(a) * (1 - t) + Color.green(b) * t).toInt(),
            (Color.blue(a) * (1 - t) + Color.blue(b) * t).toInt())

        /**
         * 保证前景色在给定底色上看得清。
         *
         * 皮肤表里的强调色是按**页面底色**挑的（浅色页给深青、深色页给亮青），
         * 但原生底栏可能和页面明度相反（arknights：浅色页面 + 深墨底栏）。
         * 直接照搬会把「深青」贴到「近黑」上，字就消失了。这里按亮度差兜底，
         * 不够就往白/黑推几档，够用就原样保留（不动设计稿指定的颜色）。
         */
        fun readableOn(bgColor: Int, fgColor: Int): Int {
            val darkBg = Color.luminance(bgColor) < 0.35f
            var c = fgColor
            repeat(10) {
                val l = Color.luminance(c)
                if (darkBg && l > 0.42f) return c
                if (!darkBg && l < 0.34f) return c
                c = mix(c, if (darkBg) Color.WHITE else Color.BLACK, 0.14f)
            }
            return c
        }

        // 壳、WebView 底色、下拉刷新与底栏全部跟皮肤走，切页不再闪黑。
        shell?.setBackgroundColor(bg)
        if (this::web.isInitialized) web.setBackgroundColor(bg)
        navBar?.setBackgroundColor(nativeBottom)

        // 分割线用正文色压到很低的不透明度：跟着主题走，深色/浅色都自然。
        val line = Color.argb(38, Color.red(ink), Color.green(ink), Color.blue(ink))
        bottomDivider?.setBackgroundColor(line)

        // 原生弹窗与登录顶栏也跟皮肤走：晚于这里创建的 ArkDialog 立刻用新色
        ArkTheme.bg = bg
        ArkTheme.panel = surface
        ArkTheme.surface2 = surface2
        ArkTheme.line = brand
        ArkTheme.accent = brand
        ArkTheme.ink = ink
        ArkTheme.ink2 = ink3
        ArkTheme.chamfered = c.optString("chamfered") == "1"

        val tabOn = readableOn(nativeBottom, nativeAccent)
        if (this::pull.isInitialized) {
            pull.applyTheme(bg, surface, readableOn(surface, brandInk))
        }
        tabActiveColor = tabOn
        tabInactiveColor = ink3
        tabActiveBg = Color.argb(30, Color.red(tabOn),
            Color.green(tabOn), Color.blue(tabOn))
        updateTabs()
        if (this::bar.isInitialized) {
            bar.progressTintList = android.content.res.ColorStateList.valueOf(readableOn(bg, brandInk))
            bar.backgroundTintList = android.content.res.ColorStateList.valueOf(
                Color.argb(46, Color.red(ink), Color.green(ink), Color.blue(ink)))
        }

        val statusLight = isLight(nativeStatus)
        val navLight = isLight(nativeNav)
        window?.apply {
            statusBarColor = nativeStatus
            navigationBarColor = nativeNav
            var flags = decorView.systemUiVisibility
            flags = if (statusLight) flags or View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
                    else flags and View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR.inv()
            flags = if (navLight) flags or View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
                    else flags and View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR.inv()
            decorView.systemUiVisibility = flags
        }
    }

    private fun goTab(i: Int) {
        if (i !in TAB_NAMES.indices) return
        activeTab = i
        updateTabs()
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        val urls = TAB_URLS
        val to = urls[i]
        // 已经在那一页就别整页重载：旧页面上点同一个 tab 是最常见的误触。
        //
        // ⚠️ 这里踩过一次大坑：`to` 是 "/" 时 `trimEnd('/')` 得到**空串**，
        // 而冷启动的 `web.url` 也是空/`about:blank` —— 两边都是空串被判成
        // 「已经在那一页」，于是**首屏根本没加载**：开屏 9 秒后撤掉，一片黑。
        // 所以先确认当前 URL 真的是本机页，再做比较；比较时把空路径归一成 "/"。
        val cur = web.url ?: ""
        if (cur.startsWith("http://127.0.0.1:$port") && _pathOf(cur) == _pathOf(to)) {
            return
        }
        web.loadUrl("http://127.0.0.1:$port$to")
    }

    /** 路径归一：去掉查询串与结尾斜杠，空路径按 "/" 算。 */
    private fun _pathOf(u: String): String {
        val p = u.substringAfter(":$port", u).substringBefore("?").trimEnd('/')
        return if (p.isEmpty()) "/" else p
    }

    /** 页面内链接也会切分区，底部高亮跟着 URL 走，不能只认 tab 点击。 */
    private fun syncTabByUrl(url: String) {
        val path = url.substringAfter(":$port", url)
        val t = when {
            // 小组这条线包括列表、组详情、远征（/run）——从组详情点进远征时
            // 底部应该停在「小组」，否则用户会以为自己掉出来了。
            path.startsWith("/groups") || path.startsWith("/run") -> TAB_GROUP
            path.startsWith("/ai") -> TAB_COACH
            path.startsWith("/me") || path.startsWith("/files") || path.startsWith("/year") ||
                path.startsWith("/privacy") || path.startsWith("/sports") ||
                path.startsWith("/home-layout") || path.startsWith("/theme") -> TAB_ME
            path.startsWith("/history") || path.startsWith("/view") -> TAB_HISTORY
            else -> TAB_TODAY
        }
        if (t != activeTab) {
            activeTab = t
            updateTabs()
        }
    }

    // DatePicker 的月份是 0-based；统一转成 YYYY-MM-DD 再传给 Python 侧校验。
    /**
     * 后台由近到远补齐历史，补完用 toast 汇总结果。
     *
     * 以前这是「我的」里的一个按钮：点开一个弹窗、选区间，跑完只回一句
     * 「跳过 90 天缓存」—— 用户的实际感受是「点了没有任何效果」。既然它本质是
     * 必须跑完才有意义的事，就干脆不让人点：**每次刷新顺手往前挪一段**。
     *
     * Python 侧用游标 `backfill_cursor` 记住「下次从哪天往前补」，默认今天，
     * 一段一年；终点是**数据源里最早的那条活动**（平台会告诉我们），而不是
     * 硬退 8 年——账号才注册两年时，退到 2018 只会白拉两年的空数据。
     *
     * 每次刷新最多推 3 段：这本来就该是后台慢慢补的事，一次把八年全拉完，
     * 用户看到的就是「一直在拉」。没补完的，下次刷新接着补。
     */
    private fun runBackfill() {
        if (backfilling) return
        backfilling = true
        thread {
            var seg = 0
            var fetched = 0
            var lastErr = ""
            var needLogin = false
            var done = false
            var earliest = ""
            while (!done && seg < 3) {             // 每次刷新最多 3 段，剩下的下次接着补
                val r = apiCall("backfill_next")
                if (!r.optBoolean("ok")) {
                    lastErr = r.optString("error")
                    needLogin = r.optBoolean("need_login") || r.optBoolean("need_mfa")
                    break
                }
                done = r.optBoolean("done")
                fetched += r.optInt("fetched")
                if (r.optString("earliest").isNotEmpty()) earliest = r.optString("earliest")
                if (!done) {
                    seg++
                    val a = r.optString("start")
                    val b = r.optString("end")
                    Log.i(TAG, "backfill seg=$seg $a~$b fetched=${r.optInt("fetched")} " +
                        "skipped=${r.optInt("skipped")}")
                    ui {
                        // 一段要跑一分多钟：停在「历史」页时每补完一段就刷一次，
                        // 否则用户盯着的是几分钟前的列表，以为没拉到东西。
                        if (activeTab == TAB_HISTORY) web.reload()
                    }
                }
            }
            backfilling = false
            Log.i(TAG, "backfill done seg=$seg fetched=$fetched err=$lastErr")

            ui {
                // 后台任务遇到会话失效不弹登录：用户可能正在看别的页面，
                // 下一次主动刷新时自然会提示。
                if (needLogin) return@ui
                if (seg > 0 && fetched > 0) {
                    val tail = if (done && earliest.isNotEmpty())
                        "，已到最早记录 $earliest" else "，下次刷新继续补齐"
                    toast("已同步 $fetched 天的历史数据$tail")
                }
                thread {
                    setStatus(apiCall("status"))
                    ui { reload() }
                }
            }
        }
    }

    private fun isoOf(y: Int, m: Int, d: Int): String =
        String.format(Locale.US, "%04d-%02d-%02d", y, m + 1, d)

    private fun todayISO(): String {
        val c = Calendar.getInstance()
        return isoOf(c.get(Calendar.YEAR), c.get(Calendar.MONTH),
            c.get(Calendar.DAY_OF_MONTH))
    }

    private fun shiftISO(iso: String, days: Int): String = try {
        val p = iso.split("-")
        val c = Calendar.getInstance()
        c.set(p[0].toInt(), p[1].toInt() - 1, p[2].toInt())
        c.add(Calendar.DAY_OF_MONTH, days)
        isoOf(c.get(Calendar.YEAR), c.get(Calendar.MONTH),
            c.get(Calendar.DAY_OF_MONTH))
    } catch (t: Throwable) {
        todayISO()
    }

    // ------------------------------------------------------------ 启动
    /** 等服务真的能应答：HTTP 200 才算。最多等 ms 毫秒。 */
    private fun waitForServer(p: Int, ms: Int): Boolean {
        val end = SystemClock.elapsedRealtime() + ms
        while (SystemClock.elapsedRealtime() < end) {
            var c: HttpURLConnection? = null
            try {
                c = (URL("http://127.0.0.1:" + p + "/__ping").openConnection()
                        as HttpURLConnection)
                c.connectTimeout = 400
                c.readTimeout = 400
                if (c.responseCode == 200) return true
            } catch (_: Throwable) {
                // 还没起来，继续等
            } finally {
                c?.disconnect()
            }
            try {
                Thread.sleep(120)
            } catch (_: InterruptedException) {
                return false
            }
        }
        return false
    }

    private fun bootServer() {
        val r = apiCall("start_server", 0)
        if (!r.optBoolean("ok")) {
            fatal("本地服务没起来", r.optString("error"))
            return
        }
        port = r.optInt("port")
        // 服务返回 ok 只代表 bind 成功，不代表已经能 accept。真机上偶发
        // 「先 loadUrl 再起来」，浏览器拿到 ERR_CONNECTION_REFUSED，留一片黑。
        // 这里先真发一次 HTTP，通了再交给 WebView。
        if (!waitForServer(port, 4000)) {
            ui {
                hideSplash()
                showLoadError("本地服务没有响应", "http://127.0.0.1:$port/")
            }
            return
        }
        ui { goTab(0) }
        // 冷启动阶段接到的 GPX：服务已就绪，这里补一次导入
        pendingGpx?.let { u ->
            pendingGpx = null
            importGpx(u)
        }
        // 点通知进来的：服务刚起来，直接送到那个组
        if (pendingGid > 0) {
            val g = pendingGid
            pendingGid = 0
            openGroup(g)
        }
        // 「刚跑完」通知：打开那一天的看板
        pendingView?.let { d ->
            pendingView = null
            if (d.isNotBlank()) ui { web.loadUrl("http://127.0.0.1:" + port + "/view?date=" + d) }
        }
        // 年报送达通知：服务就绪后直达 /year（和「我的」里点年报同一个本地页）
        pendingPath?.let { p ->
            pendingPath = null
            if (p.isNotBlank()) ui { web.loadUrl("http://127.0.0.1:" + port + p) }
        }

        // 首次装完是空库，直接把登录框弹出来，别让人对着一页「还没有东西」猜。
        // 但**配过 API key 的机器不算空**：它没有会话（logged_in=false），
        // 一启动就弹登录框，等于告诉用户「你配的 key 没用」。
        val s = apiCall("status")
        setStatus(s)
        val c = apiCall("coros_status")
        if (!s.optBoolean("logged_in") && !c.optBoolean("logged_in")
            && !s.optBoolean("api_key")) {
            ui { showLoginPicker() }
        }
        // 静默查一次新版本：延迟 6 秒，避开首屏渲染与登录框；24 小时节流
        ui { web.postDelayed({ checkUpdate(silent = true) }, 6000) }
        // 后台补传：周期任务兜底（6 小时一次）。已排过就什么都不做，
        // 所以每次启动都调是安全的——它同时负责「job 被系统清掉后重排」。
        BgSync.schedule(this)
        // 小组通知要 Android 13 的通知权限。延迟 8 秒避开首屏和登录框，
        // 只问一次：反复弹窗比没有通知更烦人。
        ui { web.postDelayed({ askNotifyPermission() }, 8000) }
    }

    /**
     * 问一次通知权限。
     *
     * 只在第一次问（SharedPreferences 记一笔）：用户拒绝了就是不想收，
     * 再问第二次只会让人反感。没有权限时系统会静默丢弃通知，
     * 所以这里不处理「拒绝」也要有下文——Notification 那边会打一行 log。
     */
    private fun askNotifyPermission() {
        if (android.os.Build.VERSION.SDK_INT < 33) return
        if (Notify.allowed(this)) return
        val sp = getSharedPreferences("rc_notify", MODE_PRIVATE)
        if (sp.getBoolean("asked", false)) return
        sp.edit().putBoolean("asked", true).apply()
        try {
            requestPermissions(
                arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), REQ_NOTIFY)
        } catch (t: Throwable) {
            Log.w(TAG, "通知权限申请失败", t)
        }
    }

    private fun setStatus(s: JSONObject) {
        val apiOk = s.optBoolean("api_key") && !s.optBoolean("api_expired")
        ui {
            garminApiOk = apiOk
        }
    }

    /** 刷新当前页，不再无条件跳回首页；同步完停在用户原来所在的分区。 */
    private fun reload() {
        ui { web.reload() }
    }

    // ------------------------------------------------------------ 同步
    /**
     * 下拉刷新的唯一落点：同步 + 重出看板 + 回到页面顶部。
     * 两个数据源独立拉取（佳明 session / 高驰 token 各过各的），
     * 只要有一个成功就算成功；两边都没配就弹账号选择。
     */
    private fun onSync() {
        val gEmail = secrets.email()
        val gPwd = secrets.password()
        val cEmail = secrets.corosEmail()
        val kMobile = secrets.keepMobile()
        val hasG = !gEmail.isNullOrBlank() && !gPwd.isNullOrBlank()
        val hasC = !cEmail.isNullOrBlank()
        val hasK = !kMobile.isNullOrBlank()
        if (!hasG && !hasC && !hasK) {
            // 手势已经拉开，但这次可能只是要去登录，先把指示器收回去。
            // **只配了 key 的机器不走这条路**：它没有账密但有数据源，
            // 以前这里一律弹登录框（明明能同步）。key 是刚配的话内存里还是
            // 旧值，所以现查一次 status——一次桥接调用，比弹错框便宜。
            thread {
                val st = apiCall("status")
                val hasKey = st.optBoolean("api_key")
                val expired = st.optBoolean("api_expired")
                // 佳明不再存密码（登录走应用内浏览器），所以「配没配」要看
                // 登录态：只有 session、没有账号密码的机器同样能同步。
                val loggedIn = st.optBoolean("logged_in")
                ui {
                    setStatus(st)
                    when {
                        hasKey && !expired -> doSync()
                        loggedIn -> doSync()
                        // 配过但过期：这一步该换一张 key，不是去登录
                        hasKey && expired ->
                            toast("佳明 API 密钥过期了，去「我的 → 佳明」换一张")
                        else -> {
                            pull.cancel()
                            showLoginPicker()
                        }
                    }
                }
            }
            return
        }
        doSync()
    }

    private fun doSync() {
        val gEmail = secrets.email()
        val gPwd = secrets.password()
        val cEmail = secrets.corosEmail()
        val cPwd = secrets.corosPassword() ?: ""
        val kMobile = secrets.keepMobile() ?: ""
        val kPwd = secrets.keepPassword() ?: ""
        ui {
            pull.setRefreshing(true)
        }
        thread {
            val msgs = mutableListOf<String>()
            var okAny = false
            var garminDead = false
            var garminKeyDead = false
            var garminMfa = false
            var corosDead = false
            var keepDead = false
            var err = ""

            // 佳明不再存密码：有账号（老版本留下的）或有登录态都能同步，
            // 后者是现在唯一的登录方式（应用内浏览器 → 只收 Cookie）。
            val hasG = !gEmail.isNullOrBlank() || garminLoggedIn()
            // 没有账密但有可用 key：传 null 让 Python 走官方 API 通道。
            // 这条分支以前不存在，于是「只配了 key」的机器连同步都发不出去。
            if (hasG || garminApiOk) {
                val r = if (hasG) apiCall("sync", 30, gEmail, gPwd)
                else apiCall("sync", 30, null, null)
                when {
                    r.optBoolean("ok") -> {
                        // 增量同步：多数时候只拉今天/昨天，这里把「跳过」也报出来，
                        // 免得看到「30 天」以为是全量重拉了一遍
                        okAny = true
                        val fetched = r.optInt("fetched", r.optInt("days"))
                        val skipped = r.optInt("skipped")
                        var m = "佳明 $fetched 天"
                        if (skipped > 0) m += "（$skipped 已缓存）"
                        msgs.add(m)
                        val b = r.optJSONObject("body")
                        if (b != null && b.optInt("count") > 0) msgs.add("体重 ${b.optInt("count")} 条")
                    }
                    // 续期需要邮箱验证码 ≠ 密码错：弹验证码框，别让人以为登录失效
                    r.optBoolean("need_mfa") -> garminMfa = true
                    // key 失效走「换一张」，别把人引去重新登录（登了也过不了验证码）
                    r.optBoolean("need_key") -> garminKeyDead = true
                    r.optBoolean("need_login") -> garminDead = true
                    else -> err = "佳明：" + r.optString("error")
                }
            }
            if (!cEmail.isNullOrBlank()) {
                val r = apiCall("coros_sync", 30, cEmail, cPwd)
                when {
                    r.optBoolean("ok") -> {
                        okAny = true
                        msgs.add("高驰 ${r.optInt("daily")} 天 · ${r.optInt("activities")} 条活动")
                    }
                    r.optBoolean("need_login") -> corosDead = true
                    else -> err = (if (err.isEmpty()) "" else "$err · ") + "高驰：" + r.optString("error")
                }
            }
            if (kMobile.isNotBlank()) {
                // 账密从 Keystore 传过去：token 过期时 Python 侧会静默重登
                val r = apiCall("keep_sync", 30, kMobile, kPwd)
                when {
                    r.optBoolean("ok") -> {
                        okAny = true
                        msgs.add("Keep ${r.optInt("activities")} 条")
                    }
                    r.optBoolean("need_login") -> keepDead = true
                    else -> err = (if (err.isEmpty()) "" else "$err · ") + "Keep：" + r.optString("error")
                }
            }

            ui {
                pull.setRefreshing(false)
                if (okAny) {
                    toast("同步完成：" + msgs.joinToString(" · "))
                    // 同步只写库，不出页面。这里补一步看板，否则刷新后还是空列表。
                    thread {
                        apiCall("dashboard")
                        setStatus(apiCall("status"))
                        ui {
                            if (garminDead) toast("佳明登录已失效，请在「账号登录」里重登")
                            else if (corosDead) toast("高驰登录已过期，请在「账号登录」里重登")
                            if (keepDead) toast("Keep 登录已过期，请在「我的」里重登")
                            reload()
                            // 桌面看板不能等 30 分钟的系统周期：刚同步完就重画一次
                            TodayWidget.refreshAll(this@MainActivity)
                            // 每次刷新（含刚登录）都在后台往前补一段；
                            // 已经补完的库会在第一次调用时立即返回，不发请求。
                            runBackfill()
                        }
                    }
                } else {
                    setStatus(apiCall("status"))
                    when {
                        garminMfa -> {
                            // 会话续期要验证码，而现在登录只有浏览器这条路：
                            // 与其弹一个死掉的验证码框，不如直接让人重登一次。
                            toast("佳明会话过期了，重新登录一次")
                            askGarminLogin()
                        }
                        garminKeyDead -> {
                            // 只换 key 就能解决；不要弹登录框、也不要弹验证码
                            toast("佳明 API 密钥失效了，去「我的 → 佳明」换一张")
                        }
                        garminDead && corosDead -> {
                            toast("两个账号的登录都失效了，请重新登录")
                            showLoginPicker()
                        }
                        garminDead -> {
                            toast("会话续期要验证码或已失效，请重新登录")
                            askGarminLogin()
                        }
                        corosDead -> {
                            toast("高驰登录已过期，请重新登录")
                            askCorosLogin()
                        }
                        keepDead -> {
                            toast("Keep 登录已过期，请重新登录")
                            askKeepLogin()
                        }
                        else -> toast("同步失败：$err")
                    }
                }
            }
        }
    }

    // ------------------------------------------------------------ 登录
    /**
     * 账号选择：两行各带数据源图标，佳明 / 高驰各走各的登录接口。
     * 两个都能登（数据写进同一套库），按行下的小字提示当前登没登。
     */
    private fun showLoginPicker() {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(10), dp(16), 0)
        }

        fun row(icon: Int, title: String, sub: String, onClick: () -> Unit) {
            val r = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(8), dp(12), dp(8), dp(12))
                setOnClickListener { onClick() }
            }
            r.addView(ImageView(this).apply {
                setImageResource(icon)
                layoutParams = LinearLayout.LayoutParams(dp(46), dp(46))
            })
            r.addView(LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(14), 0, 0, 0)
                addView(TextView(this@MainActivity).apply {
                    text = title
                    textSize = 15f
                    setTextColor(ArkTheme.ink)
                    setTypeface(typeface, android.graphics.Typeface.BOLD)
                })
                addView(TextView(this@MainActivity).apply {
                    text = sub
                    textSize = 11.5f
                    setTextColor(ArkTheme.ink2)
                })
            }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            box.addView(r)
        }

        val g = secrets.email()
        val c = secrets.corosEmail()
        row(R.drawable.ic_logo_garmin, "Garmin 佳明国区",
            if (g.isNullOrBlank()) "浏览器登录或配置官方 API 密钥" else "已登录 $g · 查看或更换账号"
        ) { openAccount("garmin") }
        box.addView(View(this).apply { setBackgroundColor(ArkTheme.alpha(ArkTheme.ink, 0.12f)) },
            LinearLayout.LayoutParams(MATCH_PARENT, 1))
        row(R.drawable.ic_logo_coros, "COROS 高驰",
            if (c.isNullOrBlank()) "高驰账号登录 · 登录状态自动续期" else "已登录 $c · 查看或更换账号"
        ) { openAccount("coros") }

        ArkDialog(this)
            .setTitle("账号登录")
            .setMessage("选择手表数据来源；两个账号可以都登，数据写进同一套看板。凭据只加密存在本机。")
            .setView(box)
            .setNegativeButton("关闭", null)
            .show()
    }

    // ------------------------------------------------------------ 账号卡片
    /**
     * 已登录时点账号行：先看账号卡片，**不再弹登录框**。
     *
     * 以前这里一律弹「输入邮箱密码」，已经登录的人被要求再输一遍，纯属添堵。
     * 现在卡片只读展示账号、设备、会话状态与本地覆盖，换账号/退出各给一个按钮；
     * 只有确实没登录（或会话失效）才回到登录框。
     */
    private fun openAccount(source: String) {
        busy(true)
        thread {
            val r = apiCall("account_info", source)
            // 高驰账号卡片要显示睡眠授权状态，并留一个补授权/同步的入口
            val mcp = if (source == "coros") apiCall("coros_mcp_status") else null
            ui {
                busy(false)
                if (!r.optBoolean("ok") || !r.optBoolean("logged_in")) {
                    when (source) {
                        "coros" -> askCorosLogin()
                        "keep" -> askKeepLogin()
                        else -> askGarminLogin()
                    }
                    return@ui
                }
                showAccountCard(source, r, mcp)
            }
        }
    }

    private fun showAccountCard(source: String, r: JSONObject, mcp: JSONObject? = null) {
        val lines = mutableListOf<String>()
        r.optString("account").takeIf { it.isNotBlank() }?.let { lines.add("账号    $it") }
        r.optString("device").takeIf { it.isNotBlank() }?.let { lines.add("设备    $it") }
        r.optString("region").takeIf { it.isNotBlank() }?.let { lines.add("区域    $it") }
        r.optString("session").takeIf { it.isNotBlank() }?.let { lines.add("会话    $it") }
        val acts = r.optInt("activities")
        val first = r.optString("first")
        val last = r.optString("last")
        if (acts > 0) lines.add("数据    $acts 条活动 · $first ~ $last")
        if (r.optInt("days") > 0) lines.add("日汇总  ${r.optInt("days")} 天")
        r.optString("last_sync").takeIf { it.isNotBlank() }?.let { lines.add("同步    $it") }
        val sleepAuthed = mcp?.optBoolean("authorized") == true
        if (source == "coros" && mcp != null)
            lines.add("睡眠    " + if (sleepAuthed) "已授权（官方 MCP）" else "未授权（可选）")
        val builder = ArkDialog(this)
            .setTitle(r.optString("label", "账号"))
            .setMessage(lines.joinToString("\n"))
            .setPositiveButton("更换其他账号") { _, _ ->
                when (source) {
                    "coros" -> askCorosLogin()
                    "keep" -> askKeepLogin()
                    else -> askGarminLogin()
                }
            }
        if (source == "coros" && mcp != null) {
            // 高驰多一个睡眠入口：登录时点过「暂不」的人在这里补授权
            builder.setNeutralButton(if (sleepAuthed) "同步睡眠" else "授权睡眠") { _, _ ->
                if (sleepAuthed) doCorosMcpSync() else askCorosSleep()
            }
            builder.setNegativeButton("退出登录") { _, _ -> confirmLogout(source) }
        } else {
            builder.setNeutralButton("退出登录") { _, _ -> confirmLogout(source) }
            builder.setNegativeButton("关闭", null)
        }
        builder.show()
    }

    private fun confirmLogout(source: String) {
        val who = when (source) {
            "coros" -> "高驰"
            "keep" -> "Keep"
            else -> "佳明"
        }
        ArkDialog(this)
            .setTitle("退出$who 账号")
            .setMessage("只清除登录状态，本机历史数据不会被删除。退出后可以换一个${who}账号登录。")
            .setPositiveButton("退出") { _, _ ->
                busy(true)
                thread {
                    val r = apiCall(when (source) {
                        "coros" -> "coros_logout"
                        "keep" -> "keep_logout"
                        else -> "garmin_logout"
                    })
                    ui {
                        busy(false)
                        if (!r.optBoolean("ok")) {
                            toast("退出失败：${r.optString("error")}")
                            return@ui
                        }
                        when (source) {
                            "coros" -> secrets.clearCoros()
                            "keep" -> secrets.clearKeep()
                            else -> secrets.clear()
                        }
                        toast("已退出${who}账号")
                        thread {
                            setStatus(apiCall("status"))
                            ui { reload() }
                        }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /**
     * 密码框下面的「显示密码」开关。
     *
     * 密码输错一次就要整栏重打，而「怕被旁人看到」在这个场景基本不成立
     * （登录时旁边通常没人，而且密码框默认仍是掩码）。默认不勾，勾上立刻
     * 明文并保持光标在末尾——用户刚输入完就能核对是哪一个字符错了。
     */
    private fun addShowPassword(box: LinearLayout, field: EditText) {
        val cb = CheckBox(this).apply {
            text = "显示密码"
            textSize = 13f
            setPadding(0, dp(2), 0, dp(6))
        }
        cb.setOnCheckedChangeListener { _, on ->
            field.inputType = if (on)
                InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
            else
                InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            field.setSelection(field.text.length)
        }
        box.addView(cb)
    }

    /**
     * 登录中的小卡片：一张窄卡片 + 转圈 + 正在登录哪个账号。
     *
     * 为什么不复用顶部那条 2dp 进度线：登录要走一次 SSO 往返，手机上 3~15 秒
     * 很常见；细线在深色页面里几乎看不见，用户以为没点中就会再点一次，于是
     * 并发两次登录。卡片明确写着「正在登录」和账号，还允许取消（请求本身
     * 不能中断，但至少能把卡片收掉）。
     */
    private fun showLoginCard(title: String, account: String): AlertDialog {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(24), dp(20), dp(24), dp(4))
        }
        box.addView(ProgressBar(this).apply { isIndeterminate = true })
        box.addView(TextView(this).apply {
            text = account
            textSize = 13f
            gravity = Gravity.CENTER
            setTextColor(0xFF939FAD.toInt())
            setPadding(0, dp(10), 0, 0)
        })
        val d = LangDialog(this)
            .setTitle(title)
            .setView(box)
            .setNegativeButton("取消") { _, _ -> }
            .setCancelable(false)
            .create()
        d.show()
        return d
    }

    /**
     * 佳明登录：**只有浏览器登录一条路**。
     *
     * 佳明登录页强制 reCAPTCHA 复选框，程序化的密码登录（`apiCall("login")`）
     * 永远过不去：用户填完邮箱密码、点「登录」，只会卡在那个复选框上，再被
     * 弹回来重填一遍。所以这里不再给输入框，直接进 `GarminLoginActivity`，
     * 登录完成由 `finishGarminWebLogin` 把 Cookie 交回来做校验。
     */
    private fun askGarminLogin(err: String? = null) {
        if (!err.isNullOrBlank()) toast("上次登录没成功：$err")
        openGarminWebLogin()
    }

    /** 佳明是否已登录。登录态在 Python 侧的文件里，Kotlin 只能问一次。 */
    private fun garminLoggedIn(): Boolean {
        return try {
            apiCall("status").optBoolean("logged_in")
        } catch (e: Exception) {
            false
        }
    }

    private fun openGarminWebLogin() {
        startActivityForResult(
            Intent(this, GarminLoginActivity::class.java), 7303
        )
    }

    /**
     * 浏览器登录做完了、但数据接口仍拒绝。
     *
     * 不自动重开登录页——那会变成死循环。先把「可能是佳明侧」这条信息
     * 摆出来，让用户自己决定要不要再登一次。
     */
    private fun showLoginFailed(why: String) {
        ArkDialog(this)
            .setTitle("佳明登录没生效")
            .setMessage("$why\n\n" +
                "先用手机浏览器打开 connect.garmin.cn：\n" +
                "· 浏览器能正常进 → 再登一次多半就好了\n" +
                "· 浏览器也报错 → 是佳明侧的问题，过一会儿再试")
            .setPositiveButton("再试一次") { _, _ -> openGarminWebLogin() }
            .setNegativeButton("知道了", null)
            .show()
    }

    private fun finishGarminWebLogin(cookies: String) {
        val card = showLoginCard("正在校验佳明登录", "来自应用内浏览器")
        thread {
            val r = apiCall("garmin_adopt", cookies)
            ui {
                card.dismiss()
                if (r.optBoolean("ok")) {
                    toast("登录成功")
                    doSync()
                } else {
                    // 失败后**不能**自动再开登录页：adopt 已经拿数据接口验过一遍，
                    // 这次失败说明这张票佳明侧不认（风控 / SSO 会话被清）。
                    // 以前这里直接 askGarminLogin()，于是「登录→403→登录」自己
                    // 转起来，用户看到的就是一直报 403 加循环登录。
                    showLoginFailed(r.optString("error").ifBlank { "登录态没通过校验" })
                }
            }
        }
    }

    /**
     * 高驰登录：账号密码直登训练平台（Training Hub）。
     * token 约 24 小时过期，密码存 Keystore 后每次同步可静默重登；
     * 区域要和注册账号时选的一致（国内账号走 asia），选错会被拒。
     */
    private fun askCorosLogin(email: String? = null, pwd: String? = null,
                              region: String = "asia", err: String? = null) {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(56, 24, 56, 0)
        }
        val eEmail = EditText(this).apply {
            hint = "高驰账号（邮箱或手机号）"
            inputType = InputType.TYPE_CLASS_TEXT
            setText(email ?: secrets.corosEmail() ?: "")
        }
        val ePwd = EditText(this).apply {
            hint = "密码"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setText(pwd ?: "")
        }
        // 区域：默认国内；用单选对话框选，避免 Spinner 样式各机型不一致
        val regions = arrayOf("国内", "欧洲", "美国")
        val regionKeys = arrayOf("asia", "eu", "us")
        // 失败重开时保留上次选的区域，别让人重新选一遍
        var regionIdx = regionKeys.indexOf(region).coerceAtLeast(0)
        val vRegion = TextView(this).apply {
            text = "账号区域：" + regions[regionIdx]
            textSize = 14f
            setTextColor(0xFFB7C7DD.toInt())
            setPadding(0, dp(14), 0, dp(6))
            setOnClickListener {
                ArkDialog(this@MainActivity)
                    .setTitle("账号区域")
                    .setSingleChoiceItems(regions, regionIdx) { _, which ->
                        regionIdx = which
                        text = "账号区域：" + regions[which]
                    }
                    .setPositiveButton("确定", null)
                    .show()
            }
        }
        box.addView(eEmail)
        box.addView(ePwd)
        addShowPassword(box, ePwd)
        box.addView(vRegion)
        val tip = if (err.isNullOrBlank())
            "与高驰手表 App 同一个账号，可用邮箱或手机号。凭据只加密存在本机；token 过期后自动续登。\n区域要与注册时一致，国内账号用「国内」。"
        else "上次登录失败：$err\n\n区域要与注册时一致，国内账号用「国内」。"
        ArkDialog(this)
            .setTitle(if (err.isNullOrBlank()) "登录 COROS 高驰" else "重新登录 COROS 高驰")
            .setMessage(tip)
            .setView(box)
            .setNegativeButton("取消", null)
            .setPositiveButton("登录") { _, _ ->
                val e = eEmail.text.toString().trim()
                val p = ePwd.text.toString()
                if (e.isBlank() || p.isBlank()) toast("账号和密码都要填")
                else doCorosLogin(e, p, regionKeys[regionIdx])
            }
            .show()
    }

    // ------------------------------------------------------------ Keep
    /**
     * Keep 的登录框。Keep 没有长效票据，token 过期必须账密重登，
     * 所以密码交给 Keystore 保管，Python 侧每次同步时收参数。
     */
    private fun askKeepLogin(mobile: String = "", pwd: String = "", err: String? = null) {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(56, 24, 56, 0)
        }
        val eMobile = EditText(this).apply {
            hint = "Keep 手机号"
            inputType = InputType.TYPE_CLASS_PHONE
            setText(mobile.ifBlank { secrets.keepMobile() ?: "" })
        }
        val ePwd = EditText(this).apply {
            hint = "密码"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setText(pwd)
        }
        box.addView(eMobile)
        box.addView(ePwd)
        addShowPassword(box, ePwd)
        val tip = if (err.isNullOrBlank())
            "与 Keep App 同一个手机号。只同步运动记录摘要（时间、距离、时长、心率），" +
                "没有轨迹和分圈；凭据用系统 Keystore 加密，只存本机。"
        else "上次登录失败：$err"
        ArkDialog(this)
            .setTitle(if (err.isNullOrBlank()) "登录 Keep" else "重新登录 Keep")
            .setMessage(tip)
            .setView(box)
            .setNegativeButton("取消", null)
            .setPositiveButton("登录") { _, _ ->
                val m = eMobile.text.toString().trim()
                val p = ePwd.text.toString()
                if (m.isBlank() || p.isBlank()) toast("手机号和密码都要填")
                else doKeepLogin(m, p)
            }
            .show()
    }

    private fun doKeepLogin(mobile: String, pwd: String) {
        val card = showLoginCard("正在登录 Keep", mobile)
        thread {
            val r = apiCall("keep_login", mobile, pwd)
            ui {
                card.dismiss()
                if (r.optBoolean("ok")) {
                    secrets.saveKeep(mobile, pwd)
                    toast("Keep 登录成功")
                    doSync()
                } else {
                    askKeepLogin(mobile, pwd, r.optString("error").ifBlank { "未知错误" })
                }
            }
        }
    }

    // ------------------------------------------------------------ 拍照记饮食
    /** 拍照识热量：图片在原生侧压缩后交给 Python，识别结果确认后才落库。 */
    private var mealPhotoUri: Uri? = null

    /** 「我的 → AI 模型服务」：复用教练页右上角那个设置抽屉（/ai#settings）。 */
    private fun openAiSettings() {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        web.loadUrl("http://127.0.0.1:$port/ai#settings")
    }

    /** 「我的 → 简洁模式」：先把不用的模块藏起来，随时可以关回来。 */
    private fun toggleSimple() {
        thread {
            val r = apiCall("simple_toggle")
            ui {
                if (!r.optBoolean("ok")) {
                    toast("切换失败：${r.optString("error")}")
                    return@ui
                }
                toast(if (r.optBoolean("simple_mode")) "已切到简洁模式" else "已恢复完整模式")
                simpleMode = r.optBoolean("simple_mode")
                applySimpleTabs()
                reload()
            }
        }
    }

    /**
     * 「我的 → 桌面小组件」：直接请求桌面添加。
     *
     * OPPO ColorOS 的国内版桌面上，长按 → 插件 打开的是「卡片中心」，
     * 不一定列出普通 AppWidget；requestPinAppWidget 会绕过这个入口，
     * 由桌面弹出确认框。桌面不支持时再给手动路径。
     */
    private fun pinWidget() {
        try {
            val mgr = AppWidgetManager.getInstance(this)
            val provider = ComponentName(this, TodayWidget::class.java)
            if (!mgr.isRequestPinAppWidgetSupported) {
                toast("这个桌面不支持直接添加，请长按桌面 → 插件/小部件 → RunnerCoach")
                return
            }
            if (mgr.requestPinAppWidget(provider, null, null)) {
                toast("请在桌面确认添加")
            } else {
                toast("没有添加上，请到桌面插件里找 RunnerCoach")
            }
        } catch (t: Throwable) {
            Log.w("TodayWidget", "pinWidget", t)
            toast("添加失败：" + (t.message ?: t.javaClass.simpleName))
        }
    }

    /** 「我的 → Language / 语言」：中文 / English，写完配置后刷新页面和 tab。 */
    private fun showLangPicker() {
        val labels = arrayOf("中文", "English")
        ArkDialog(this)
            .setTitle(Lang.t("界面语言", "Interface language"))
            .setSingleChoiceItems(labels, if (Lang.en) 1 else 0) { dlg, which ->
                val target = if (which == 1) "en" else "zh"
                dlg.dismiss()
                if (target == Lang.code) return@setSingleChoiceItems
                thread {
                    val r = apiCall("set_lang", target)
                    ui {
                        if (!r.optBoolean("ok")) {
                            toast(Lang.t("切换失败：", "Could not change language: ") +
                                r.optString("error"))
                            return@ui
                        }
                        Lang.set(target)
                        updateTabs()
                        reload()
                        toast(if (Lang.en) "Language set to English" else "已切换到中文")
                    }
                }
            }
            .setNegativeButton(Lang.t("取消", "Cancel"), null)
            .show()
    }

    /** 行尾开关：只翻 AI 总开关，不动 provider / key，改完刷新当前页。 */
    private fun toggleAi() {
        thread {
            val r = apiCall("ai_toggle")
            ui {
                if (!r.optBoolean("ok")) {
                    toast("切换失败：${r.optString("error")}")
                    return@ui
                }
                toast(if (r.optBoolean("ai_enabled")) "AI 已开启" else "AI 已关闭")
                reload()
            }
        }
    }

    private fun askMealPhoto() {
        ArkDialog(this)
            .setTitle("记录一餐")
            .setItems(arrayOf("拍摄食物照片", "从相册选择", "用文字描述")) { _, which ->
                when (which) {
                    0 -> takeMealPhoto()
                    1 -> pickMealPhoto()
                    else -> askMealText()
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 吃完了才想起来没拍照：用文字描述同一套估算，字段和拍照完全一致。 */
    private fun askMealText() {
        val input = android.widget.EditText(this).apply {
            hint = "例如：一碗牛肉面，两个鸡蛋，一杯无糖豆浆"
            setTextSize(14f)
            minLines = 3
            gravity = android.view.Gravity.TOP
        }
        val pad = dp(16)
        val wrap = FrameLayout(this).apply {
            setPadding(pad, dp(8), pad, 0)
            addView(input, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, dp(120)))
        }
        ArkDialog(this)
            .setTitle("直接描述这一餐")
            .setMessage("写清吃了什么、大概多少；份量说得越具体，估得越准。")
            .setView(wrap)
            .setPositiveButton("估算") { _, _ ->
                val desc = input.text.toString().trim()
                if (desc.isBlank()) {
                    toast("先写一句吃了什么")
                } else {
                    doMealEstimateText(desc)
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun doMealEstimateText(desc: String) {
        val card = showLoginCard("正在估算", "让模型按描述估一下热量…")
        thread {
            // 图片参数留空：后端看到「没图但有描述」就走纯文字估算
            val r = apiCall("meal_estimate", "", "image/jpeg", desc)
            ui {
                card.dismiss()
                if (!r.optBoolean("ok")) {
                    toast("估算失败：${r.optString("error")}")
                    return@ui
                }
                showMealResult(r, desc)
            }
        }
    }

    private fun takeMealPhoto() {
        try {
            val values = ContentValues().apply {
                put(MediaStore.Images.Media.DISPLAY_NAME,
                    "meal_${System.currentTimeMillis()}.jpg")
                put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg")
            }
            val uri = contentResolver.insert(
                MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
            if (uri == null) {
                toast("无法创建照片文件")
                return
            }
            mealPhotoUri = uri
            startActivityForResult(
                Intent(MediaStore.ACTION_IMAGE_CAPTURE)
                    .putExtra(MediaStore.EXTRA_OUTPUT, uri),
                REQ_MEAL_SHOT,
            )
        } catch (t: Throwable) {
            toast("打不开相机：${t.message}")
        }
    }

    private fun pickMealPhoto() {
        try {
            startActivityForResult(
                Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                    addCategory(Intent.CATEGORY_OPENABLE)
                    type = "image/*"
                },
                REQ_MEAL_PICK,
            )
        } catch (t: Throwable) {
            toast("打不开相册：${t.message}")
        }
    }

    /** 先问一句描述再识别：照片看不清份量时，一句话比让模型瞎猜准得多。 */
    private fun doMealEstimate(uri: Uri) {
        val input = android.widget.EditText(this).apply {
            hint = "可留空。例如：一碗牛肉面，汤没喝完；两块炸鸡"
            setTextSize(14f)
            minLines = 2
            gravity = android.view.Gravity.TOP
        }
        val pad = dp(16)
        val wrap = FrameLayout(this).apply {
            setPadding(pad, dp(8), pad, 0)
            addView(input, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, dp(96)))
        }
        ArkDialog(this)
            .setTitle("补充一句（可选）")
            .setMessage("照片看不清份量时写一句更准：主食多少、有没有喝汤、几个鸡蛋。留空就直接按照片估。")
            .setView(wrap)
            // 只留一个识别按钮：输入框留空时，「识别」和原来的「直接识别」
            // 走的是同一条路径，两个按钮只是让人犹豫点哪个。
            .setPositiveButton("识别") { _, _ ->
                doMealEstimate(uri, input.text.toString().trim())
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun doMealEstimate(uri: Uri, note: String) {
        val card = showLoginCard("正在识别", "让模型看看这餐有多少热量…")
        thread {
            val pair = mealImageBase64(uri)
            if (pair == null) {
                ui { card.dismiss(); toast("读不出这张照片") }
                return@thread
            }
            val r = apiCall("meal_estimate", pair.first, pair.second, note)
            ui {
                card.dismiss()
                if (!r.optBoolean("ok")) {
                    toast("识别失败：${r.optString("error")}")
                    return@ui
                }
                showMealResult(r, note)
            }
        }
    }

    private fun showMealResult(j: JSONObject, note: String = "") {
        val items = j.optJSONArray("items") ?: JSONArray()
        if (items.length() == 0) {
            toast(if (note.isBlank())
                "未能识别出食物，点「拍照 / 描述」并补充份量说明会更准确"
            else "未能识别出食物，可换个角度再拍一张")
            return
        }
        val total = j.optJSONObject("total") ?: JSONObject()
        val sb = StringBuilder()
        for (i in 0 until items.length()) {
            val it = items.optJSONObject(i) ?: continue
            sb.append("· ").append(it.optString("name"))
                .append("  ").append(it.optInt("kcal")).append(" kcal")
            val p = it.optDouble("protein_g", 0.0)
            if (p > 0) sb.append("（蛋白 ").append(p).append(" g）")
            sb.append("\n")
        }
        val note = j.optString("note")
        if (note.isNotBlank()) sb.append("\n").append(note)
        ArkDialog(this)
            .setTitle("识别结果 · ${total.optInt("kcal")} kcal")
            .setMessage(sb.toString().trim())
            .setPositiveButton("保存饮食记录") { _, _ -> saveMeal(items) }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun saveMeal(items: JSONArray) {
        thread {
            val r = apiCall("meal_add", items.toString())
            ui {
                if (!r.optBoolean("ok")) {
                    toast("保存失败：${r.optString("error")}")
                    return@ui
                }
                val kcal = r.optJSONObject("total")?.optInt("kcal") ?: 0
                toast("已记下 $kcal kcal，一图流和看板已更新")
                reload()
                // 营养三元素进度条要立刻跟着变，别等 30 分钟的系统刷新
                TodayWidget.refreshAll(this@MainActivity)
            }
        }
    }

    /** 压缩到 1280 px / JPEG 80：够模型看，又不会把几 MB 原图塞进桥。 */
    private fun mealImageBase64(uri: Uri, maxSide: Int = 1280): Pair<String, String>? {
        return try {
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            contentResolver.openInputStream(uri)?.use {
                BitmapFactory.decodeStream(it, null, bounds)
            }
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
            var sample = 1
            while (maxOf(bounds.outWidth, bounds.outHeight) / sample > maxSide * 2) {
                sample *= 2
            }
            val src = contentResolver.openInputStream(uri)?.use {
                BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply {
                    inSampleSize = sample
                })
            } ?: return null
            val scale = maxSide.toFloat() / maxOf(src.width, src.height)
            val out = if (scale < 1f)
                Bitmap.createScaledBitmap(src, (src.width * scale).toInt(),
                    (src.height * scale).toInt(), true)
            else src
            val bos = ByteArrayOutputStream()
            out.compress(Bitmap.CompressFormat.JPEG, 80, bos)
            if (out !== src) out.recycle()
            src.recycle()
            Base64.encodeToString(bos.toByteArray(), Base64.NO_WRAP) to "image/jpeg"
        } catch (t: Throwable) {
            Log.w(TAG, "meal image", t)
            null
        }
    }

    private fun doCorosLogin(email: String, pwd: String, region: String) {
        val card = showLoginCard("正在登录高驰", email)
        thread {
            val r = apiCall("coros_login", email, pwd, region)
            ui {
                card.dismiss()
                if (r.optBoolean("ok")) {
                    secrets.saveCoros(email, pwd)
                    toast("高驰登录成功（${r.optString("user_id")}）")
                    // 活动/HRV/静息心率已经能同步；睡眠还差一次官方 MCP 的 OAuth。
                    // 直接在这里问意向，省掉「我的」里单独那个睡眠按钮。
                    askSleepAfterLogin()
                } else {
                    // 失败直接带着错误重开登录框：区域、账号、密码都还在，改一处再试
                    askCorosLogin(email, pwd, region,
                                  r.optString("error").ifBlank { "未知错误" })
                }
            }
        }
    }

    /**
     * 登录成功后的睡眠授权意向。
     *
     * 活动、HRV、静息心率用账号密码就能同步；睡眠不在 Training Hub 的 REST 里，
     * 必须再走一次官方 MCP 的 OAuth。以前这件事占「我的」里单独一行，用户登录
     * 完还得再找一次按钮——现在登录时就问清楚：同意直接跳授权页，不同意先同步
     * 活动，之后账号卡片里还能补。
     */
    private fun askSleepAfterLogin() {
        thread {
            val st = apiCall("coros_mcp_status")
            ui {
                if (st.optBoolean("authorized")) {
                    doSync()
                    return@ui
                }
                ArkDialog(this)
                    .setTitle("同步高驰睡眠数据？")
                    .setMessage(
                        "活动、HRV、静息心率已经能同步了；睡眠不在高驰的网页接口里，" +
                            "要再用官方 MCP 授权一次才能读到睡眠评分和深/浅/REM。\n\n" +
                            "点「去授权」会打开高驰登录页，登录并同意即可；" +
                            "不会把手机上的高驰 App 挤下线，数据也不经过我们的服务器。"
                    )
                    .setPositiveButton("去授权") { _, _ -> startCorosMcpAuth() }
                    .setNegativeButton("暂不授权") { _, _ -> doSync() }
                    .setOnCancelListener { doSync() }
                    .show()
            }
        }
    }

    // --------------------------------------------------- 高驰睡眠（官方 MCP）
    /**
     * 睡眠不在 Training Hub 的 REST 里（那里只有 HRV / 静息心率 / 负荷），
     * 只能走官方 MCP 网关。授权是 OAuth：打开高驰登录页、用户点同意，
     * 回调地址由 CorosLoginActivity 拦下来，code 交给 Python 换 token。
     *
     * 和移动端 API 那条路的最大区别：**不会把用户手机上的高驰 App 挤下线**。
     */
    private fun askCorosSleep() {
        busy(true)
        thread {
            val st = apiCall("coros_mcp_status")
            ui {
                busy(false)
                val authed = st.optBoolean("authorized")
                val left = st.optInt("expires_in_min")
                ArkDialog(this)
                    .setTitle("高驰睡眠")
                    .setMessage(
                        if (authed)
                            "已授权（${st.optString("region_cn")}，access token 还剩 $left 分钟，" +
                                "到期自动续期）。\n\n睡眠评分、主睡眠时长与深/浅/REM 会并进日汇总，" +
                                "一图流和恢复度都会用上。"
                        else
                            "高驰的睡眠不在网页接口里，要用官方 MCP 授权才能读。\n\n" +
                                "点「去授权」会打开高驰登录页，登录并同意即可。" +
                                "不会把你手机上的高驰 App 挤下线，数据也不经过我们的服务器。"
                    )
                    .setPositiveButton(if (authed) "同步睡眠" else "去授权") { _, _ ->
                        if (authed) doCorosMcpSync() else startCorosMcpAuth()
                    }
                    .apply {
                        if (authed) setNeutralButton("重新授权") { _, _ -> startCorosMcpAuth() }
                        setNegativeButton("关闭", null)
                    }
                    .show()
            }
        }
    }

    private var mcpTrainingAuth = false

    private fun startCorosMcpAuth(forTraining: Boolean = false) {
        mcpTrainingAuth = forTraining
        busy(true)
        thread {
            // 区域跟随高驰账号（国内/欧洲/美国），不再在这里写死
            val r = apiCall("coros_mcp_login_url")
            ui {
                busy(false)
                if (r.optBoolean("ok"))
                    startActivityForResult(
                        Intent(this, CorosLoginActivity::class.java)
                            .putExtra("url", r.optString("url")),
                        7302
                    )
                else toast("打不开高驰授权页：${r.optString("error")}")
            }
        }
    }

    private fun finishCorosMcpAuth(callback: String) {
        val forTraining = mcpTrainingAuth
        mcpTrainingAuth = false
        busy(true)
        thread {
            val r = apiCall("coros_mcp_finish", callback)
            ui {
                if (!r.optBoolean("ok")) {
                    busy(false)
                    toast("授权失败：${r.optString("error")}")
                } else if (forTraining) {
                    busy(false)
                    toast("高驰授权成功，请核对预览后导入训练")
                    web.reload()
                } else {
                    toast("高驰授权成功，正在同步睡眠…")
                    // 从登录流程过来时活动还没同步过，睡眠收尾后补一次
                    doCorosMcpSync(thenSync = true)
                }
            }
        }
    }

    private fun doCorosMcpSync(thenSync: Boolean = false) {
        busy(true)
        thread {
            val r = apiCall("coros_mcp_sleep", 30)
            ui {
                busy(false)
                if (r.optBoolean("ok")) {
                    val n = r.optInt("sleep_days")
                    if (n > 0) {
                        toast("已同步 $n 天睡眠")
                    } else {
                        // 授权没问题却没数据时，把接口原样返回给用户看：
                        // 可能账号确实没有睡眠，也可能是字段格式又变了
                        val raw = r.optString("raw")
                        ArkDialog(this)
                            .setTitle("授权正常，但没有睡眠数据")
                            .setMessage(
                                "高驰返回的内容里没有可识别的睡眠记录。\n\n" +
                                    "常见原因：手表没戴过夜 / 没开睡眠监测 / 账号里这段日期确实为空。\n\n" +
                                    (if (raw.isBlank()) "（未返回额外数据）"
                                     else "原始返回内容（反馈时可附上截图）：\n$raw")
                            )
                            .setPositiveButton("知道了", null)
                            .show()
                    }
                    reload()
                } else {
                    toast("同步睡眠失败：${r.optString("error")}")
                }
                if (thenSync) doSync()
            }
        }
    }

    // ------------------------------------------------------------ 小米体重
    /**
     * 小米秤不走佳明云：秤只做蓝牙广播，「小米运动健康」App 把算好的体重/
     * 体成分传到小米自己的云。小米没有给第三方任何授权接口，所以不存在
     * 「唤醒小米运动健康做授权」这条路——这里直连小米健康云：
     * 账号密码登录一次（新设备会要求图形验证码 + 短信验证），passToken
     * 半年量级长效，之后每次同步/出图 Python 侧自动补拉体重，无需再进面板。
     */
    /** 地图底图 Key：只存本机，配了之后活动图才铺高德底图。 */
    private fun showAmapDialog() {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(10), dp(20), 0)
        }
        box.addView(TextView(this).apply {
            text = "填写高德地图的 Web 服务密钥后，活动图会显示地图底图。\n\n" +
                   "换取底图时会把这次跑步的轨迹中心点发给高德；不填则只画矢量轨迹。\n" +
                   "Key 只保存在本机，不会上传。"
            textSize = 13f
            setTextColor(0xFFB7C7DD.toInt())
            setLineSpacing(dp(3).toFloat(), 1f)
        })
        val input = EditText(this).apply {
            hint = "高德 Web 服务 Key"
            setSingleLine()
        }
        box.addView(input)
        ArkDialog(this)
            .setTitle("地图底图")
            .setView(box)
            .setPositiveButton("保存") { _, _ -> saveAmapKey(input.text.toString().trim()) }
            .setNeutralButton("清除") { _, _ -> saveAmapKey("") }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun saveAmapKey(k: String) {
        busy(true)
        thread {
            val r = apiCall("set_amap_key", k)
            ui {
                busy(false)
                if (r.optBoolean("ok")) {
                    toast(r.optString("message",
                        if (r.optBoolean("configured")) "已保存" else "已清除"))
                    reload()
                } else {
                    toast(r.optString("error", "保存失败"))
                }
            }
        }
    }

    /** 发一条测试通知：顺手把「通知到底开没开」回写给 Python，「我的」页要显示。 */
    private fun testNotify() {
        val ok = Notify.test(this)
        if (ok) {
            toast("已发出，看通知栏")
        } else {
            toast("通知被系统关掉了：设置 → 通知 → RunnerCoach")
        }
        // 状态回写给「我的」页（页面下一次渲染就读到真实值）
        thread {
            try {
                api.callAttr("call", "note_notify",
                    org.json.JSONArray().put(if (ok) "1" else "0").toString())
            } catch (t: Throwable) {
                Log.w(TAG, "回写通知状态失败", t)
            }
        }
    }

    /** 训练计划刷新：联网拉一次佳明教练计划（2 个请求），成功后重载页面。 */
    private fun refreshPlan() {
        busy(true)
        thread {
            val r = apiCall("plan", true)
            ui {
                busy(false)
                if (r.optBoolean("ok")) {
                    toast("训练计划已更新")
                    reload()
                    TodayWidget.refreshAll(this@MainActivity)
                } else {
                    toast(r.optString("error", "暂时读不到佳明训练计划"))
                }
            }
        }
    }

    // ------------------------------------------------------------ 素材
    /**
     * 素材管理：每条显示缩略图 + 名称 + 类型/时长 + 拍摄时间，点一条问删除。
     *
     * 为什么不复用 `setItems(文字数组)`：只有文字时根本分不清哪条是哪条——
     * 一堆 `vid-1730...` 的名字，选错了才发现删错。缩略图 + 时间才认得出来。
     */
    private fun showClips() {
        thread {
            val r = apiCall("clips_list")
            ui {
                if (!r.optBoolean("ok")) {
                    toast("读取素材失败")
                    return@ui
                }
                clipArray = r.optJSONArray("items") ?: JSONArray()
                renderClipList()
            }
        }
    }

    /** 当前列表数据；缩略图线程回来时要用，所以挂在类上而不是闭包里。 */
    private var clipArray: JSONArray = JSONArray()
    /** 后台补全历史是否正在跑：下拉刷新连续触发时避免并发两轮。 */
    private var backfilling = false

    /** 当前素材对话框。重建前必须先关掉它，否则会一层层叠起来。 */
    private var clipDialog: Dialog? = null
    /** 标题在列表里要动态改成「已选 N 个」，所以单独留个引用。 */
    private var clipTitle: TextView? = null
    private var clipSelecting = false
    private val clipChecked = linkedSetOf<String>()

    private fun renderClipList() {
        // 每次重建都先关掉上一版：不关就会一层层叠上去，
        // 删完素材还能看见旧列表 —— 用户说的「多保留历史界面」就是这个。
        clipDialog?.dismiss()
        clipDialog = null
        clipTitle = null
        val arr = clipArray
        if (arr.length() == 0) {
            clipSelecting = false
            clipChecked.clear()
            ArkDialog(this)
                .setTitle("回放素材")
                .setMessage("还没有素材。\n\n" +
                    "可以加图片或视频：\n" +
                    "· 图片直接插到回放对应位置；\n" +
                    "· 视频能裁出想要的几秒（只搬样本不重编码，几秒就完成）。\n\n" +
                    "插入位置取文件里的拍摄时间；没有时间信息时按数量均匀铺在整段活动里。")
                .setPositiveButton("添加素材") { _, _ -> pickMedia() }
                .setNegativeButton("关闭", null)
                .show()
            return
        }

        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(4), dp(8), dp(8))
        }
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: JSONObject()
            box.addView(clipRow(o))
            if (i < arr.length() - 1) {
                box.addView(View(this).apply { setBackgroundColor(0xFF16202F.toInt()) },
                    LinearLayout.LayoutParams(MATCH_PARENT, 1).apply {
                        leftMargin = dp(66); topMargin = dp(2); bottomMargin = dp(2)
                    })
            }
        }

        // 固定高度的 Dialog + 自己的 ScrollView。
        // 旧版走 AlertDialog.setView()，customPanel 在不少机型上会被压到只剩
        // 七八行 —— 列表看着像「只显示最新的 8 个」，其实是滚不动。
        // 这里把中间那块做成明确可滚（weight=1），标题写总数，一眼能确认条数。
        val title = TextView(this).apply {
            text = if (clipSelecting) "已选 ${clipChecked.size} 个" else "素材（${arr.length()}）"
            textSize = 17f
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            setTextColor(0xFFE8F0FB.toInt())
            setPadding(dp(18), dp(14), dp(18), dp(10))
        }
        clipTitle = title

        val sv = ScrollView(this).apply {
            isFillViewport = false
            addView(box, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        }

        val btnRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.END
            setPadding(dp(8), dp(4), dp(8), dp(6))
        }
        fun btn(txt: String, color: Int, cb: () -> Unit): TextView =
            TextView(this).apply {
                text = txt
                textSize = 14f
                setTextColor(color)
                setPadding(dp(14), dp(10), dp(14), dp(10))
                isClickable = true
                setOnClickListener { cb() }
            }
        btnRow.addView(btn("关闭", 0xFFB7C7DD.toInt()) { clipDialog?.dismiss() })
        btnRow.addView(btn(if (clipSelecting) "退出选择" else "批量管理",
            0xFF2E5A8A.toInt()) {
            clipSelecting = !clipSelecting
            if (!clipSelecting) clipChecked.clear()
            renderClipList()
        })
        // 选择模式下给「全选」：几十个素材一个个点太费劲
        if (clipSelecting) {
            btnRow.addView(btn(if (clipChecked.size >= arr.length()) "取消全选" else "全选",
                0xFF4DA3FF.toInt()) {
                if (clipChecked.size >= arr.length()) {
                    clipChecked.clear()
                } else {
                    for (i in 0 until arr.length()) {
                        arr.optJSONObject(i)?.optString("id", "")
                            ?.takeIf { it.isNotBlank() }?.let { clipChecked.add(it) }
                    }
                }
                clipTitle?.text = if (clipChecked.isEmpty())
                    "素材（${arr.length()}）" else "已选 ${clipChecked.size} 个"
                renderClipList()
            })
        }
        // 批量出面板：勾几段视频一次排队生成（串行跑，编码器同时只能吃一个）
        if (clipSelecting) {
            btnRow.addView(btn("生成面板", 0xFF34D399.toInt()) { startBatchPanel() })
        }
        btnRow.addView(btn(if (clipSelecting) "删除选中" else "添加",
            0xFF4DA3FF.toInt()) {
            if (clipSelecting) {
                deleteCheckedClips()
            } else {
                clipDialog?.dismiss()
                pickMedia()
            }
        })

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = android.graphics.drawable.GradientDrawable().apply {
                cornerRadius = dp(16).toFloat()
                setColor(0xFF0F1622.toInt())
            }
        }
        val line = { View(this).apply { setBackgroundColor(0xFF16202F.toInt()) } }
        root.addView(title, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        root.addView(line(), LinearLayout.LayoutParams(MATCH_PARENT, 1))
        root.addView(sv, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        root.addView(line(), LinearLayout.LayoutParams(MATCH_PARENT, 1))
        root.addView(btnRow, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))

        val dlg = Dialog(this)
        dlg.requestWindowFeature(Window.FEATURE_NO_TITLE)
        dlg.setContentView(root)
        val dm = resources.displayMetrics
        dlg.window?.setBackgroundDrawableResource(android.R.color.transparent)
        dlg.window?.setLayout((dm.widthPixels * 0.94f).toInt(),
            (dm.heightPixels * 0.8f).toInt())
        dlg.setOnDismissListener {
            if (clipDialog === dlg) {
                clipDialog = null
                clipTitle = null
            }
        }
        clipDialog = dlg
        dlg.show()
    }

    // ---- 批量出面板 ---------------------------------------------------
    // 勾选多段视频一次生成。必须**串行**：编码器（MediaCodec）同时只吃一个，
    // 并行会互相抢资源，反而更慢、还容易 OOM（每段要几百 MB 的帧目录）。
    private val panelQueue = ArrayList<String>()
    private var panelRunning = false
    private var panelTotal = 0

    private fun startBatchPanel() {
        if (panelQueue.isNotEmpty() || panelRunning) {
            toast("上一批还在生成，等它跑完")
            return
        }
        val ids = clipChecked.toSet()
        if (ids.isEmpty()) {
            toast("先勾选要生成面板的视频")
            return
        }
        val vids = ArrayList<String>()
        var skipped = 0
        for (i in 0 until clipArray.length()) {
            val o = clipArray.optJSONObject(i) ?: continue
            val id = o.optString("id", "")
            if (id.isEmpty() || id !in ids) continue
            val isImg = o.optString("kind", "").equals("image", ignoreCase = true)
            // 已经叠过面板的不再生成（否则 HUD 会叠两层）；文件没了的直接跳过
            if (isImg || o.optBoolean("hud", false) || !o.optBoolean("exists", true)) {
                skipped++
                continue
            }
            vids.add(id)
        }
        if (vids.isEmpty()) {
            toast(if (skipped > 0) "勾选的里没有可生成的视频（图片/已生成/文件丢失）"
                  else "勾选的里没有视频素材")
            return
        }
        clipSelecting = false
        clipChecked.clear()
        clipDialog?.dismiss()
        panelQueue.clear()
        panelQueue.addAll(vids)
        panelTotal = vids.size
        if (skipped > 0) toast("跳过 $skipped 个（图片 / 已生成 / 文件丢失）")
        pumpPanelQueue()
    }

    private fun pumpPanelQueue() {
        if (panelRunning) return
        val id = panelQueue.removeFirstOrNull()
        if (id == null) {
            if (panelTotal > 0) {
                toast("已生成 $panelTotal 段面板视频，可在素材列表里查看")
                panelTotal = 0
            }
            return
        }
        panelRunning = true
        // 批量走默认对齐（同一场活动的多段视频，拍摄时间本身就对得上）；
        // 单段想精细校准，退出批量单独点那段即可。
        startPanelExport(id, 0.0, null) {
            panelRunning = false
            // 队列推进要回主线程：编码收尾的 ui{} 里调过来，保险再包一层
            runOnUiThread { pumpPanelQueue() }
        }
    }

    private fun deleteCheckedClips() {
        val ids = clipChecked.toList()
        if (ids.isEmpty()) {
            toast("先勾选要删的素材")
            return
        }
        ArkDialog(this)
            .setTitle("删除 ${ids.size} 个素材")
            .setMessage("成品和「再次剪辑」用的原始片都会一起删掉，不能恢复。")
            .setPositiveButton("删除") { _, _ ->
                clipSelecting = false
                thread {
                    // 显式包成 JSONArray：直接把 Kotlin List 交给 apiCall，
                    // Android 的 JSONArray.put(Object) 不会展开它，
                    // toString() 会把整个列表变成一个字符串，后端逐字符匹配必然全失败。
                    val r = apiCall("clips_remove_many", JSONArray(ids))
                    ui {
                        clipChecked.clear()
                        val n = r.optInt("removed")
                        val fails = r.optJSONArray("failed")
                        val failN = fails?.length() ?: 0
                        when {
                            n > 0 && failN == 0 -> toast("已删除 $n 个")
                            n > 0 -> toast("已删除 $n 个；$failN 个文件没删掉，仍在列表里")
                            else -> toast(r.optString("error", "删除失败"))
                        }
                        // 删不掉的要说出原因：留在列表里还能重试，别让人反复猜
                        if (fails != null && failN > 0) {
                            val sb = StringBuilder()
                            for (i in 0 until failN) {
                                val o = fails.optJSONObject(i) ?: continue
                                sb.append("· ").append(o.optString("name", o.optString("id")))
                                    .append("：").append(o.optString("error")).append("\n")
                            }
                            ArkDialog(this@MainActivity)
                                .setTitle("有 $failN 项素材未能删除")
                                .setMessage(sb.toString().trim())
                                .setPositiveButton("知道了", null)
                                .show()
                        }
                        showClips()
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 一行：56dp 缩略图 + 两行文字。 */
    private fun clipRow(o: JSONObject): View {
        val id = o.optString("id", "")
        val path = o.optString("path", "")
        val name = o.optString("name", "素材")
        val kind = o.optString("kind", "video")
        val exists = o.optBoolean("exists", true)
        val dur = o.optDouble("dur", 0.0)

        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(2), dp(8), dp(2), dp(8))
            isClickable = true
            // 给点击一点反馈，否则按下去像是没反应
            setBackgroundResource(android.R.drawable.list_selector_background)
        }

        if (clipSelecting) {
            val cb = CheckBox(this).apply {
                isChecked = clipChecked.contains(id)
                setOnCheckedChangeListener { _, on ->
                    if (on) clipChecked.add(id) else clipChecked.remove(id)
                    clipTitle?.text = if (clipChecked.isEmpty())
                        "素材（${clipArray.length()}）" else "已选 ${clipChecked.size} 个"
                }
            }
            row.addView(cb, LinearLayout.LayoutParams(dp(40), dp(40)))
        }

        val thumb = ImageView(this).apply {
            scaleType = ImageView.ScaleType.CENTER_CROP
            // 圆角靠 outline 裁：给个圆角 drawable 当背景，再 clipToOutline
            background = android.graphics.drawable.GradientDrawable().apply {
                cornerRadius = dp(8).toFloat()
                setColor(0xFF1A2435.toInt())
            }
            clipToOutline = true
        }
        row.addView(thumb, LinearLayout.LayoutParams(dp(56), dp(56)))

        val texts = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), 0, 0, 0)
        }
        val isHud = o.optBoolean("hud", false)
        val replaced = o.optString("replaced_by", "").isNotEmpty()
        val title = TextView(this).apply {
            text = if (isHud) "$name  · 面板" else name
            textSize = 14f
            // 被面板版顶替的原片压暗：它还在，但已经不参与回放了
            setTextColor(if (replaced) 0xFF8A97A6.toInt() else 0xFFE8F0FB.toInt())
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.MIDDLE
        }
        val subTxt = clipSubtitle(o, kind, dur, exists) +
            (if (replaced) " · 已被面板版顶替" else "")
        val noTime = o.optLong("t_utc", 0L) <= 0L
        val sub = TextView(this).apply {
            text = subTxt
            textSize = 12f
            setTextColor(when {
                !exists -> 0xFFB3261E.toInt()
                replaced -> 0xFF7C8FA8.toInt()
                noTime -> 0xFFB26A00.toInt()      // 橙：不是坏了，但位置会不准
                isHud -> 0xFF34D399.toInt()       // 绿：这条是叠好 HUD 的成片
                else -> 0xFF7C8FA8.toInt()
            })
            setPadding(0, dp(3), 0, 0)
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
        }
        texts.addView(title)
        texts.addView(sub)
        row.addView(texts, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))

        // 右箭头暗示「点进去有动作」（这里是删除确认）
        val chev = TextView(this).apply {
            text = "›"
            textSize = 20f
            setTextColor(0xFFB6BDB2.toInt())
            setPadding(dp(6), 0, dp(2), 0)
        }
        row.addView(chev)

        // 点一条不直接删：先给动作菜单，否则手滑就没了。
        // 没有拍摄时间的那条额外给「重新读取」和「为什么」，别让人对着
        // 一行「加入 xx」猜到底有没有问题。
        row.setOnClickListener {
            if (clipSelecting) {
                val on = !clipChecked.contains(id)
                if (on) clipChecked.add(id) else clipChecked.remove(id)
                // 只同步这一行，不重建列表 —— 重建会把滚动位置打回顶部，
                // 勾到第 10 条时特别难受。
                (row.getChildAt(0) as? CheckBox)?.isChecked = on
                clipTitle?.text = if (clipChecked.isEmpty())
                    "素材（${clipArray.length()}）" else "已选 ${clipChecked.size} 个"
                return@setOnClickListener
            }
            showClipActions(o)
        }

        if (exists) loadClipThumb(path, kind, dp(56), o.optInt("rotate", 0),
            o.optInt("w", 0), o.optInt("h", 0)) { bmp ->
            if (bmp != null) {
                thumb.setImageBitmap(bmp)
                thumb.scaleType = ImageView.ScaleType.CENTER_CROP
            }
        }
        return row
    }

    /**
     * 点一条素材的动作菜单。
     *
     * 以前只有「预览 / 删除」；现在要能再次剪辑和旋转：视频会留一份原始片
     * （`src`），有它才能回到未裁的原片重新选起止点，而不是在已经裁过的
     * 成品上二次裁（首段永远找不回来）。
     */
    private fun showClipActions(o: JSONObject) {
        val id = o.optString("id", "")
        val name = o.optString("name", "素材")
        val kind = o.optString("kind", "video")
        val src = o.optString("src", "")
        val canReedit = kind == "video" && src.isNotBlank() && File(src).isFile()
        val noTime = o.optLong("t_utc", 0L) <= 0L
        val acts = mutableListOf<String>()
        acts.add("预览")
        // 视频素材直接在这里出片：不用先去活动页、也不用挑活动——`panel_html`
        // 会按拍摄时间自己找那次跑步，匹配不上才报错。
        // 已经是面板成片就别再叠一层（会双重 HUD）；被顶替的原片可以放回回放
        val isHud = o.optBoolean("hud", false)
        val replaced = o.optString("replaced_by", "").isNotEmpty()
        if (kind == "video" && o.optBoolean("exists", true) && !isHud) {
            acts.add("生成面板视频")
        }
        if (replaced) acts.add("恢复回放")
        if (canReedit) acts.add("重新剪辑")
        if (kind == "video") acts.add("旋转 90°（当前 ${o.optInt("rotate", 0)}°）")
        acts.add("重新读取时间")
        if (noTime) acts.add("为什么没有拍摄时间？")
        acts.add("删除")
        ArkDialog(this)
            .setTitle(name)
            .setItems(acts.toTypedArray()) { _, which ->
                val a = acts[which]
                when {
                    a == "预览" -> previewClip(o)
                    a == "生成面板视频" -> panelCalibrate(o)
                    a == "恢复回放" -> restoreClip(o)
                    a == "重新剪辑" -> reeditClip(o)
                    a.startsWith("旋转") -> rotateClip(o)
                    a == "重新读取时间" -> reprobeClip(o)
                    a == "为什么没有拍摄时间？" -> explainMissingTime(o)
                    else -> confirmDeleteClip(id, name)
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 把「已被面板版顶替」的原片放回回放（面板版还留在列表里，可以单独删）。 */
    private fun restoreClip(o: JSONObject) {
        val id = o.optString("id", "")
        thread {
            val r = apiCall("clips_restore", id)
            ui {
                toast(if (r.optBoolean("ok")) "已恢复：这段原片重新参与回放"
                else r.optString("error", "恢复失败"))
                showClips()
            }
        }
    }

    private fun reprobeClip(o: JSONObject) {
        toast("正在重新读取…")
        thread {
            val r = apiCall("clips_reprobe", o.optString("id"))
            val got = r.optLong("t_utc", 0L)
            ui {
                toast(if (got > 0) "已补到拍摄时间"
                else r.optString("error", "还是读不到拍摄时间"))
                showClips()
            }
        }
    }

    /** 每次 90° 循环。无损剪辑不转码，角度只记在素材上，绘制/抽帧时兑现。 */
    private fun rotateClip(o: JSONObject) {
        val id = o.optString("id", "")
        val next = (o.optInt("rotate", 0) + 90) % 360
        thread {
            val r = apiCall("clips_update", id, 0.0, 0, 0, next)
            ui {
                if (r.optBoolean("ok")) {
                    toast("已旋转到 $next°")
                    showClips()
                } else {
                    toast(r.optString("error", "旋转失败"))
                }
            }
        }
    }

    private fun reeditClip(o: JSONObject) {
        val src = File(o.optString("src", ""))
        if (!src.isFile) {
            toast("原始片已经不在了，没法重新剪辑；删掉这条重新从相册添加")
            return
        }
        val durMs = (o.optDouble("dur", 0.0) * 1000).toLong()
        if (durMs < 1500) {
            toast("这段视频太短，没法再剪")
            return
        }
        showTrimUi(src, durMs, o.optString("name", "素材"),
            o.optLong("t_utc", 0L), editId = o.optString("id"),
            userRotate = o.optInt("rotate", 0))
    }

    /** 视频自带的 tkhd 旋转（竖拍常见 90）。编码宽高要靠它换成显示宽高。 */
    private fun readRotation(f: File): Int {
        val mmr = android.media.MediaMetadataRetriever()
        return try {
            mmr.setDataSource(f.absolutePath)
            (mmr.extractMetadata(
                android.media.MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION)
                ?.toIntOrNull() ?: 0)
        } catch (t: Throwable) {
            0
        } finally {
            try { mmr.release() } catch (_: Throwable) {}
        }
    }

    private fun clipSubtitle(o: JSONObject, kind: String, dur: Double, exists: Boolean): String {
        if (!exists) return "文件已丢失，建议删除"
        val kindTxt = if (kind == "image") "图片" else "视频"
        val durTxt = if (kind == "image") "" else " · ${"%.1f".format(dur)} 秒"
        val tMs = o.optLong("t_utc", 0L)
        if (tMs > 0) {
            val whenTxt = SimpleDateFormat("MM-dd HH:mm", Locale.getDefault()).format(Date(tMs))
            return "$kindTxt$durTxt · 拍摄 $whenTxt"
        }
        return "$kindTxt$durTxt · ⚠ 无拍摄时间（加入 ${o.optString("added_at", "—")}）"
    }

    /** 没有拍摄时间不是「显示问题」：回放会退化成按数量均分，位置不准。说清怎么办。 */
    private fun explainMissingTime(o: JSONObject) {
        val why = o.optString("t_why", "").ifBlank { "文件里读不到拍摄时间" }
        ArkDialog(this)
            .setTitle("为什么没有拍摄时间")
            .setMessage(
                "$why\n\n" +
                    "影响：回放时这段素材只能按数量均匀分布，可能与实际路线位置略有偏差。\n\n" +
                    "常见原因：视频经过剪辑、转发或压缩后，原拍摄时间信息常会被清除。\n\n" +
                    "建议处理：\n" +
                    "· 新添加的视频会自动尝试从相册读取拍摄时间；\n" +
                    "· 已有素材可点击「重新读取时间」尝试恢复，若仍无法读取，可删除后重新从相册原图/原视频添加。")
            .setPositiveButton("知道了", null)
            .show()
    }

    /** 大图预览：图片看原图，视频看第一帧（要看动态得去生成回放）。 */
    /**
     * 素材预览。**按回放卡片的比例开框**，不只按原图比例 ——
     * 卡片的框是「旋转后的外接框」，预览要是用 FIT_CENTER 随便撑，
     * 同一段素材在列表里和在成片里看起来就是两个形状。
     */
    private fun previewClip(o: JSONObject) {
        val path = o.optString("path", "")
        val kind = o.optString("kind", "video")
        val name = o.optString("name", "素材")
        val rot = o.optInt("rotate", 0)
        val w = o.optInt("w", 0)
        val h = o.optInt("h", 0)
        // 视觉宽高以 ClipMeta 为准（它认得「容器旋转丢了」的老素材）；读不出来才退回登记值
        val meta = if (kind == "video") ClipMeta.of(path, w, h) else null
        val visW = meta?.w?.takeIf { it > 0 } ?: if (rot == 90 || rot == 270) h else w
        val visH = meta?.h?.takeIf { it > 0 } ?: if (rot == 90 || rot == 270) w else h

        val dm = resources.displayMetrics
        val maxW = (dm.widthPixels * 0.92f).toInt()
        val maxH = (dm.heightPixels * 0.62f).toInt()
        var fw = maxW
        var fh = if (visW > 0 && visH > 0) (maxW.toFloat() * visH / visW).toInt()
                 else (maxW * 9 / 16)
        if (fh > maxH) {
            fh = maxH
            fw = if (visW > 0 && visH > 0) (maxH.toFloat() * visW / visH).toInt() else maxH
        }

        val iv = ImageView(this).apply {
            // 框已经是正确的比例，CENTER_CROP 在这里等于「刚好铺满、不裁」
            scaleType = ImageView.ScaleType.CENTER_CROP
            // 跟卡片一样是圆角深色底板，预览与成片观感一致
            background = android.graphics.drawable.GradientDrawable().apply {
                cornerRadius = dp(14).toFloat()
                setColor(0xFF12161B.toInt())
            }
            clipToOutline = true
        }
        // 用 FrameLayout 兜住尺寸：直接把带 LinearLayout.LayoutParams 的 View
        // 塞进 AlertDialog 会在 measure 时因为父容器不是 LinearLayout 而崩。
        val box = FrameLayout(this).apply {
            addView(iv, FrameLayout.LayoutParams(fw, fh))
        }
        val dlg = LangDialog(this)
            .setTitle(name)
            .setView(box)
            .setNegativeButton("关闭", null)
            .create()
        dlg.show()
        dlg.window?.setLayout(fw + dp(32), WRAP_CONTENT)
        loadClipThumb(path, kind, maxOf(fw, fh), rot, w, h) { bmp ->
            if (bmp != null) iv.setImageBitmap(bmp)
        }
    }

    /** 取缩略图：图片降采样解码，视频抓第一帧；按素材的显示旋转摆正。绝不在主线程做。 */
    private fun loadClipThumb(path: String, kind: String, maxPx: Int,
                              rotate: Int = 0, expectW: Int = 0, expectH: Int = 0,
                              done: (Bitmap?) -> Unit) {
        thread {
            var bmp: Bitmap? = null
            try {
                val f = File(path)
                if (f.isFile) {
                    bmp = if (kind == "image") {
                        val b = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                        BitmapFactory.decodeFile(path, b)
                        var s = 1
                        while (b.outWidth / s > maxPx * 2 || b.outHeight / s > maxPx * 2) s *= 2
                        BitmapFactory.decodeFile(path, BitmapFactory.Options().apply {
                            inSampleSize = s
                        })
                    } else {
                        // 朝向走 ClipMeta：容器旋转、设备差异、老素材丢了
                        // orientation hint 这三种情况在那里统一处理完，回来就是摆正
                        // 且叠好用户旋转的位图 —— 列表/预览/出片不会再各歪一个角度。
                        ClipMeta.frame(path, 0, maxPx * 2, rotate, expectW, expectH)
                    }
                }
            } catch (t: Throwable) {
                Log.w(TAG, "clip thumb", t)
            }
            // 图片没有容器旋转，用户旋转还得自己叠
            val shown = if (kind == "image") bmp?.let { upright(it, rotate) } else bmp
            ui { done(shown) }
        }
    }

    /** 按角度把位图摆正（顺时针）。0° 原样返回，不做多余拷贝。 */
    private fun upright(src: Bitmap, rotate: Int): Bitmap {
        val d = ((rotate % 360) + 360) % 360
        if (d == 0) return src
        return try {
            val m = android.graphics.Matrix().apply { postRotate(d.toFloat()) }
            val out = Bitmap.createBitmap(src, 0, 0, src.width, src.height, m, true)
            if (out !== src) src.recycle()
            out
        } catch (t: Throwable) {
            Log.w(TAG, "upright bitmap", t)
            src
        }
    }

    /** 相册里图片和视频都能选：图片直接入库，视频走裁剪。支持批量选择。 */
    private fun pickMedia() {
        try {
            startActivityForResult(
                Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                    addCategory(Intent.CATEGORY_OPENABLE)
                    type = "*/*"
                    putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("video/*", "image/*"))
                    // 图片可以一次全入库；视频排队逐个裁剪（每段都要人确认起止点）
                    putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
                },
                REQ_VIDEO,
            )
        } catch (t: Throwable) {
            toast("打不开相册：${t.message}")
        }
    }

    /** 批量选中的视频队列：一段剪完自动弹下一段。 */
    private val pendingVideos = ArrayDeque<Uri>()

    /** 图片文件名序号：只带毫秒时，同一毫秒的多张会写到同一个文件。 */
    private val imgSeq = java.util.concurrent.atomic.AtomicInteger(0)

    private fun nextPendingVideo() {
        val u = pendingVideos.removeFirstOrNull()
        if (u == null) {
            showClips()
            return
        }
        trimDialog(u)
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == 7301) {
            val callback = data?.getStringExtra("callback")
            if (resultCode == RESULT_OK && !callback.isNullOrBlank()) {
                finishHwLogin(callback)
            } else {
                thread { apiCall("hw_login_cancel") }
                toast("已取消华为登录")
            }
            return
        }
        if (requestCode == 7303) {
            val cookies = data?.getStringExtra("cookies")
            if (resultCode == RESULT_OK && !cookies.isNullOrBlank()) {
                finishGarminWebLogin(cookies)
            } else {
                toast("已取消佳明登录")
            }
            return
        }
        if (requestCode == 7302) {
            val callback = data?.getStringExtra("callback")
            if (resultCode == RESULT_OK && !callback.isNullOrBlank()) {
                finishCorosMcpAuth(callback)
            } else {
                toast("已取消高驰授权")
                if (mcpTrainingAuth) {
                    mcpTrainingAuth = false
                    return
                }
                // 登录流程里跳过授权时，活动数据还没同步，不能一起丢掉
                doSync()
            }
            return
        }
        if (requestCode == REQ_MEAL_PICK || requestCode == REQ_MEAL_SHOT) {
            if (resultCode == RESULT_OK) {
                val uri = if (requestCode == REQ_MEAL_SHOT) mealPhotoUri else data?.data
                if (uri != null) doMealEstimate(uri) else toast("没拿到照片")
            }
            return
        }
        if (requestCode == REQ_BUNDLE && resultCode == android.app.Activity.RESULT_OK) {
            data?.data?.let { askImportBundle(it) }
            return
        }
        if (requestCode == REQ_CP_IMG) {
            if (resultCode == android.app.Activity.RESULT_OK) {
                data?.data?.let { importCpImage(it) } ?: toast("没拿到图片")
            }
            return
        }
        if (requestCode == REQ_GPX) {
            if (resultCode == android.app.Activity.RESULT_OK) {
                data?.data?.let { importGpx(it) }
            }
            return
        }
        if (requestCode == REQ_FILE_CHOOSER) {
            val cb = pendingFileCallback
            pendingFileCallback = null
            cb?.onReceiveValue(
                if (resultCode == RESULT_OK && data?.data != null) arrayOf(data.data!!)
                else null)
            return
        }
        if (requestCode == REQ_ATTACH) {
            if (resultCode == android.app.Activity.RESULT_OK) {
                data?.data?.let { uploadAttachment(it) }
            }
            return
        }
        if (requestCode == REQ_VIDEO && resultCode == android.app.Activity.RESULT_OK) {
            val got = data ?: return
            val uris = mutableListOf<Uri>()
            val cd = got.clipData
            if (cd != null && cd.itemCount > 0) {
                for (i in 0 until cd.itemCount) cd.getItemAt(i)?.uri?.let { uris.add(it) }
            } else {
                got.data?.let { uris.add(it) }
            }
            if (uris.isEmpty()) return
            val vids = mutableListOf<Uri>()
            val imgs = mutableListOf<Pair<Uri, String>>()
            for (u in uris) {
                val mime = try {
                    contentResolver.getType(u) ?: ""
                } catch (t: Throwable) {
                    ""
                }
                if (mime.startsWith("image/")) imgs.add(u to mime) else vids.add(u)
            }
            // 多张图片：**在同一个线程里顺序**处理。
            // 以前每张起一个线程、文件名只带毫秒，同一毫秒的几张会写同一个文件，
            // 后一张覆盖前一张 —— 列表里就成了「所有照片拼在一起」（同一份字节被反复重写）。
            if (imgs.isNotEmpty()) {
                busy(true)
                thread {
                    for ((u, m) in imgs) {
                        addImageNow(u, m)
                    }
                    ui { busy(false); showClips() }
                }
            }
            if (vids.isNotEmpty()) {
                pendingVideos.clear()
                pendingVideos.addAll(vids)
                nextPendingVideo()
            }
        }
    }

    /**
     * 图片素材：拷进 data/media 登记即可，不需要裁剪。
     *
     * 常见格式**原样**拷，保留 EXIF 的拍摄时间与坐标——回放靠它把素材放到正确位置。
     * HEIC 之类浏览器解不了的，解码重编成 JPEG（会丢 EXIF，位置由后端均匀铺开兜底）。
     */
    /**
     * 图片素材：拷进 data/media 登记即可，不需要裁剪。
     *
     * 常见格式**原样**拷，保留 EXIF 的拍摄时间与坐标——回放靠它把素材放到正确位置。
     * HEIC 之类浏览器解不了的，解码重编成 JPEG（会丢 EXIF，位置由后端均匀铺开兜底）。
     *
     * 文件名必须**唯一**：批量选图时几张会落在同一毫秒，只带时间戳会写到同一个
     * 文件、后一张覆盖前一张，最后列表里全是同一张。素材显示名仍取相册里的原始
     * 文件名，`IMG_20261103_180036` 这类还能兜出拍摄时间。
     */
    private fun addImage(src: Uri, mime: String) {
        busy(true)
        thread {
            val ok = addImageNow(src, mime)
            ui {
                busy(false)
                toast(if (ok) "已加入素材（图片）" else "这张图片读不出来")
                showClips()
            }
        }
    }

    /** 同步版：拷文件 + 登记。批量时在同一个线程里顺序调用，避免几十张大图一起解码。 */
    private fun addImageNow(src: Uri, mime: String): Boolean {
        // 扩展名跟着内容走：本机服务只放行 png/jpg，把 PNG 存成 .jpg 会让
        // Content-Type 和实际字节对不上；webp / heic 一律重编成 JPEG。
        val copyAsIs = mime == "image/jpeg" || mime == "image/jpg" || mime == "image/png"
        val ext = if (mime == "image/png") ".png" else ".jpg"
        val dst = File(File(filesDir, "data/media"),
            "img-" + System.currentTimeMillis() + "-" + imgSeq.incrementAndGet() + ext)
        dst.parentFile?.mkdirs()
        var ok = false
        if (copyAsIs) {
            try {
                contentResolver.openInputStream(src)?.use { i ->
                    dst.outputStream().use { o -> i.copyTo(o) }
                }
                ok = dst.length() > 0
            } catch (t: Throwable) {
                Log.w(TAG, "copy image", t)
            }
        }
        if (!ok) {
            try {
                val bmp = decodeDown(src, 1600)
                if (bmp != null) {
                    dst.outputStream().use { o ->
                        bmp.compress(Bitmap.CompressFormat.JPEG, 88, o)
                    }
                    bmp.recycle()
                    ok = dst.length() > 0
                }
            } catch (t: Throwable) {
                Log.w(TAG, "encode image", t)
            }
        }
        if (!ok) {
            dst.delete()
            return false
        }
        val opt = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(dst.absolutePath, opt)
        val name = displayNameOf(src).substringBeforeLast('.').ifBlank { "照片" }
        // 相册的 DATE_TAKEN 是最后一道兜底：HEIC 会被重编成 JPEG、EXIF 跟着丢，
        // 只靠文件本身就读不到拍摄时间，回放只能按数量估位置。
        val takenMs = try {
            contentResolver.query(src, null, null, null, null)?.use { c ->
                if (!c.moveToFirst()) 0L else {
                    val i = c.getColumnIndex("datetaken")
                    if (i >= 0 && !c.isNull(i)) c.getLong(i) else 0L
                }
            } ?: 0L
        } catch (t: Throwable) {
            0L
        }
        val add = apiCall("clips_add", dst.absolutePath, name,
            0.0, opt.outWidth, opt.outHeight, "image", "", takenMs.toDouble())
        if (!add.optBoolean("ok")) {
            // 登记失败别把文件留在 media 里，否则素材列表看不到、空间却一直涨
            dst.delete()
            return false
        }
        return true
    }

    /** 相册里的原始文件名：content:// 的末段是随机 id，拿来当显示名根本认不出。 */
    private fun displayNameOf(uri: Uri): String = try {
        contentResolver.query(uri, null, null, null, null)?.use { c ->
            val i = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
            if (i >= 0 && c.moveToFirst()) c.getString(i) else null
        }
    } catch (t: Throwable) {
        null
    } ?: ""

    /** 按最长边降采样解码，避免 4000 万像素的图把内存打爆。 */
    private fun decodeDown(uri: Uri, maxSide: Int): Bitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        try {
            contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }
        } catch (_: Throwable) {
        }
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
        var s = 1
        while (maxOf(bounds.outWidth, bounds.outHeight) / s > maxSide) s *= 2
        val opt = BitmapFactory.Options().apply { inSampleSize = s }
        return try {
            contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, opt) }
        } catch (t: Throwable) {
            Log.w(TAG, "decode image", t)
            null
        }
    }

    /** 视频自己写的拍摄日期：`20261107T185530.000Z` / `2026-11-07 18:55:30+0800`。 */
    private fun parseMediaDate(s: String?): Long {
        if (s.isNullOrBlank()) return 0L
        val m = Regex("(\\d{4})[-/]?(\\d{2})[-/]?(\\d{2})[T ]?(\\d{2}):?(\\d{2}):?(\\d{2})")
            .find(s) ?: return 0L
        val (y, mo, d, h, mi, se) = m.destructured
        val off = Regex("([+-])(\\d{2}):?(\\d{2})$").find(s.trim())
        val tz = when {
            s.trim().endsWith("Z", true) -> "UTC"
            off != null -> "GMT${off.groupValues[1]}${off.groupValues[2]}:${off.groupValues[3]}"
            else -> TimeZone.getDefault().id
        }
        return try {
            Calendar.getInstance(TimeZone.getTimeZone(tz)).apply {
                set(Calendar.YEAR, y.toInt())
                set(Calendar.MONTH, mo.toInt() - 1)
                set(Calendar.DAY_OF_MONTH, d.toInt())
                set(Calendar.HOUR_OF_DAY, h.toInt())
                set(Calendar.MINUTE, mi.toInt())
                set(Calendar.SECOND, se.toInt())
                set(Calendar.MILLISECOND, 0)
            }.timeInMillis
        } catch (t: Throwable) {
            0L
        }
    }

    /** 先把选中的视频拷进缓存（extractor 需要文件路径），再弹裁剪。 */
    private fun trimDialog(src: Uri) {
        busy(true)
        thread {
            // 原始文件名要留住：`clip-<时间戳>` 这种名字既看不出内容，
            // 也丢了相机写在名字里的拍摄时间（VID_20261103_180036）。
            // 同时把相册的 DATE_TAKEN / 文件修改时间取出来：真机上很多视频的
            // 拍摄时间只存在于 MediaStore，mp4 里的 mvhd 是 0，光探文件永远读不到。
            var storeTakenMs = 0L
            val displayName = try {
                contentResolver.query(src, null, null, null, null)?.use { c ->
                    if (!c.moveToFirst()) return@use null
                    fun col(name: String): Long = try {
                        val i = c.getColumnIndex(name)
                        if (i >= 0 && !c.isNull(i)) c.getLong(i) else 0L
                    } catch (t: Throwable) {
                        0L
                    }
                    val dt = col("datetaken")
                    val lm = col(DocumentsContract.Document.COLUMN_LAST_MODIFIED)
                    storeTakenMs = if (dt > 0) dt else lm
                    val ni = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
                    if (ni >= 0) c.getString(ni) else null
                }
            } catch (t: Throwable) {
                null
            } ?: "video.mp4"
            val tmp = File(cacheDir, "clip-src-${System.currentTimeMillis()}.mp4")
            try {
                contentResolver.openInputStream(src)?.use { i ->
                    tmp.outputStream().use { o -> i.copyTo(o) }
                }
            } catch (t: Throwable) {
                ui {
                    busy(false)
                    toast("读取视频失败：${t.message}")
                    if (pendingVideos.isNotEmpty()) nextPendingVideo() else showClips()
                }
                return@thread
            }
            var durMs = 0L
            var metaDateMs = 0L
            val mmr = android.media.MediaMetadataRetriever()
            try {
                mmr.setDataSource(tmp.absolutePath)
                durMs = mmr.extractMetadata(
                    android.media.MediaMetadataRetriever.METADATA_KEY_DURATION)
                    ?.toLongOrNull() ?: 0L
                metaDateMs = parseMediaDate(mmr.extractMetadata(
                    android.media.MediaMetadataRetriever.METADATA_KEY_DATE))
            } catch (t: Throwable) {
                Log.w(TAG, "read duration", t)
            } finally {
                try { mmr.release() } catch (_: Throwable) {}
            }
            // 视频自己的日期标签 > 相册 DATE_TAKEN > 文件修改时间。
            // DATE_ADDED 故意不用：那是「下载/加入媒体库」的时间，不是拍摄时间。
            val takenMs = if (metaDateMs > 0) metaDateMs else storeTakenMs
            ui {
                busy(false)
                if (durMs < 1500) {
                    tmp.delete()
                    toast("这段视频太短（不足 1.5 秒）")
                    if (pendingVideos.isNotEmpty()) nextPendingVideo() else showClips()
                } else {
                    showTrimUi(tmp, durMs, displayName, takenMs)
                }
            }
        }
    }

    private fun showTrimUi(src: File, durMs: Long, displayName: String, takenMs: Long,
                           editId: String? = null, userRotate: Int = 0) {
        // 预览 + 关键帧胶片条：光有两个滑块根本不知道第几秒拍的是什么，
        // 也没法知道落刀会不会被吸附到别处。见 ClipTrimDialog。
        ClipTrimDialog.show(this, src, durMs, userRotate,
            onPick = { s, e, rot ->
                saveClip(src, s, e, displayName, takenMs, editId, rot)
            },
            onCancel = {
                // 再次剪辑的 src 是长期保留的原始片，取消时绝不能删
                if (editId == null) src.delete()
                if (pendingVideos.isNotEmpty()) nextPendingVideo() else showClips()
            })
    }

    private fun saveClip(src: File, startMs: Long, endMs: Long,
                         displayName: String, takenMs: Long,
                         editId: String? = null, userRotate: Int = 0) {
        busy(true)
        thread {
            val outDir = File(filesDir, "data/media").apply { mkdirs() }
            val dst = File(outDir, "clip-" + System.currentTimeMillis() + ".mp4")
            // 容器旋转要一起搬过去：MediaMuxer 默认写成 0°，竖拍素材剪完就横了
            // （2.1.21 以前漏了这一步，预览/出片全是歪的）。
            val srcRot = readRotation(src)
            val r = ClipTrimmer.trim(src, dst, startMs, endMs, srcRot)
            if (!r.ok) {
                if (editId == null) src.delete()
                ui {
                    busy(false)
                    toast("剪辑失败：${r.message}")
                    if (pendingVideos.isNotEmpty()) nextPendingVideo() else showClips()
                }
                return@thread
            }
            // 编码宽高是「横向」的：竖拍视频 tkhd 带 rotation=90，播放器会自己转，
            // 但回放卡片是按登记尺寸布局的 —— 不换过来就会被压成横屏。
            // MediaMuxer 偶尔会丢掉 rotation，那就退回读源片。
            val rot = readRotation(dst).takeIf { it != 0 } ?: srcRot
            ClipMeta.forget(dst.absolutePath)
            val dw = if (rot == 90 || rot == 270) r.height else r.width
            val dh = if (rot == 90 || rot == 270) r.width else r.height

            val call: JSONObject
            if (editId != null) {
                // 覆盖原成品：先把新裁的挪到它现在的路径上，再回写记录
                val oldPath = (0 until clipArray.length())
                    .mapNotNull { clipArray.optJSONObject(it) }
                    .firstOrNull { it.optString("id") == editId }
                    ?.optString("path") ?: ""
                val target = if (oldPath.isNotBlank()) File(oldPath) else dst
                if (target.absolutePath != dst.absolutePath) {
                    try {
                        target.delete()
                        if (!dst.renameTo(target)) {
                            dst.copyTo(target, overwrite = true)
                            dst.delete()
                        }
                    } catch (t: Throwable) {
                        Log.w(TAG, "replace clip", t)
                    }
                }
                call = apiCall("clips_update", editId, r.durMs / 1000.0,
                    dw, dh, userRotate)
            } else {
                // 留一份原始片，供「重新剪辑」回到未裁的版本
                var keep = ""
                try {
                    val k = File(outDir, "src-" + System.currentTimeMillis() + ".mp4")
                    src.copyTo(k, overwrite = true)
                    if (k.length() > 0) keep = k.absolutePath
                } catch (t: Throwable) {
                    Log.w(TAG, "keep src", t)
                }
                // 关键：把**源文件**和**相册拍摄时间**都传过去。MediaMuxer 重封装会丢
                // creation_time；不少手机把拍摄时间只写在 MediaStore / 解码器日期标签里，
                // 裁完的成品和拷进 cache 的源片都读不出来，只能在选片这一刻取走。
                call = apiCall("clips_add", dst.absolutePath, displayName,
                    r.durMs / 1000.0, dw, dh, "video", src.absolutePath, takenMs,
                    userRotate, keep)
            }
            if (editId == null) src.delete()   // 临时 cache 可以删，长期保留片不能
            ui {
                busy(false)
                if (call.optBoolean("ok")) {
                    // 实际落刀点可能比选定的早（吸附到关键帧），说出来免得以为剪错了
                    val drift = startMs - r.startMs
                    val extra = if (drift > 200) "，实际从 ${r.startMs / 1000.0} 秒开始" else ""
                    val noTime = if (editId == null && call.optLong("t_utc", 0L) <= 0L)
                        "，⚠ 没读到拍摄时间" else ""
                    toast((if (editId != null) "已更新素材" else "已加入素材") +
                        "（${r.durMs / 1000} 秒$extra）$noTime")
                } else {
                    toast(call.optString("error", "登记失败"))
                }
                if (pendingVideos.isNotEmpty()) nextPendingVideo() else showClips()
            }
        }
    }

    private fun confirmDeleteClip(id: String, name: String) {
        ArkDialog(this)
            .setTitle("删除素材")
            .setMessage("删除「$name」？文件也会一起删掉。")
            .setPositiveButton("删除") { _, _ ->
                thread {
                    apiCall("clips_remove", id)
                    ui { toast("已删除"); showClips() }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun showBodySourcePicker() {
        thread {
            val s = apiCall("body_sources")
            ui {
                if (!s.optBoolean("ok")) {
                    toast("读取体重来源失败：${s.optString("error")}")
                    return@ui
                }
                val ids = listOf("mi", "huawei")
                val preferred = s.optString("preferred", "mi").let {
                    if (it in ids) it else "mi"
                }
                val names = arrayOf("小米", "华为")
                ArkDialog(this)
                    .setTitle("首选体重数据来源")
                    .setSingleChoiceItems(names, ids.indexOf(preferred)) { dialog, which ->
                        dialog.dismiss()
                        thread {
                            val r = apiCall("body_set_source", ids[which])
                            ui {
                                if (r.optBoolean("ok")) {
                                    toast("已更新体重来源；无记录的日期自动使用其他来源")
                                    web.reload()
                                } else toast("设置失败：${r.optString("error")}")
                            }
                        }
                    }
                    // 小米/华为的登录并进来了：三个体重行合成一行后，
                    // 「登录哪个秤」放进同一个选择器，不必再回列表找入口
                    .setNeutralButton("登录账号") { _, _ ->
                        ArkDialog(this)
                            .setTitle("登录体重秤账号")
                            .setItems(arrayOf("小米运动健康", "华为运动健康")) { _, w ->
                                if (w == 0) showMiPanel() else showHwPanel()
                            }
                            .setNegativeButton("取消", null)
                            .show()
                    }
                    .setNegativeButton("取消", null)
                    .show()
            }
        }
    }

    private fun showMiPanel() {
        thread {
            val s = apiCall("mi_status")
            ui {
                if (!s.optBoolean("ok")) {
                    toast("状态读取失败：${s.optString("error")}")
                    return@ui
                }
                val logged = s.optBoolean("logged_in")
                val uid = s.optString("user_id")
                val dlg = ArkDialog(this)
                    .setTitle("小米体重")
                    .setMessage(
                        if (logged)
                            "已登录小米账号（$uid）。\n\n" +
                                "「同步体重」拉取最近的称重记录并回填看板；\n" +
                                "选择小米为首选体重来源后，日常下拉刷新也会自动同步。"
                        else
                            "还没登录小米账号。\n\n" +
                                "秤的数据存在「小米运动健康」的云端，佳明云里没有；\n" +
                                "登录一次（可能需要短信验证），之后同步全自动。\n" +
                                "凭据只存本机（不含密码）。"
                    )
                    .setNegativeButton("关闭", null)
                if (logged) {
                    dlg.setPositiveButton("同步体重") { _, _ -> doMiSync() }
                    dlg.setNeutralButton("退出登录") { _, _ -> doMiLogout() }
                } else {
                    dlg.setPositiveButton("登录小米账号") { _, _ -> askMiLogin() }
                }
                dlg.show()
            }
        }
    }

    /** 华为网页登录授权后自动换健康会话，随后使用共用的体重同步流程。 */
    private fun showHwPanel() {
        thread {
            val s = apiCall("hw_status")
            ui {
                if (!s.optBoolean("ok")) {
                    toast("状态读取失败：${s.optString("error")}")
                    return@ui
                }
                val logged = s.optBoolean("logged_in")
                val uid = s.optString("open_id")
                val refresh = if (s.optBoolean("has_refresh")) "可自动续期" else "过期需重新登录"
                val dlg = ArkDialog(this)
                    .setTitle("华为体重")
                    .setMessage(
                        if (logged)
                            "已登录华为账号（$uid），$refresh。\n\n" +
                                "「同步体重」拉取运动健康的体成分记录并回填看板；\n" +
                                "选择华为为首选体重来源后，日常下拉刷新也会自动同步。"
                        else
                            "还没登录华为账号。\n\n" +
                                "登录绑定体重秤的华为账号，在华为页面完成验证和授权，" +
                                "之后自动同步运动健康云端的体重。\n\n" +
                                "当前借助运动健康的授权入口，页面可能显示「运动健康」。" +
                                "密码仅提交给华为；同步会话只存本机。"
                    )
                    .setNegativeButton("关闭", null)
                if (logged) {
                    dlg.setPositiveButton("同步体重") { _, _ -> doHwSync() }
                    dlg.setNeutralButton("检查连接") { _, _ -> doHwProbe() }
                    dlg.setNegativeButton("退出登录") { _, _ -> doHwLogout() }
                } else {
                    dlg.setPositiveButton("登录华为账号") { _, _ -> askHwLogin() }
                }
                dlg.show()
            }
        }
    }

    private fun askHwLogin() {
        busy(true)
        thread {
            val r = apiCall("hw_login_start")
            ui {
                busy(false)
                if (r.optBoolean("ok")) {
                    startActivityForResult(
                        Intent(this, HuaweiLoginActivity::class.java)
                            .putExtra("url", r.optString("url"))
                            .putExtra("redirect_uri", r.optString("redirect_uri")),
                        7301
                    )
                } else toast("打开华为登录失败：${r.optString("error")}")
            }
        }
    }

    private fun finishHwLogin(callback: String) {
        busy(true)
        thread {
            val r = apiCall("hw_login_finish", callback)
            ui {
                busy(false)
                if (r.optBoolean("ok")) {
                    toast("华为账号登录成功")
                    doHwSync()
                } else {
                    ArkDialog(this)
                        .setTitle("华为登录未完成")
                        .setMessage(r.optString("error"))
                        .setPositiveButton("重新登录") { _, _ -> askHwLogin() }
                        .setNegativeButton("关闭", null)
                        .show()
                }
            }
        }
    }

    private fun askHwImport() {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(56, 24, 56, 0)
        }
        val eJson = EditText(this).apply {
            hint = "粘贴会话 JSON：{\"accessToken\":\"…\",\"refreshToken\":\"…\",\"uid\":\"…\"}"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            minLines = 3
        }
        box.addView(eJson)
        ArkDialog(this)
            .setTitle("导入华为会话")
            .setMessage("会话 JSON 只存本机 data/huawei_auth.json；" +
                "带 refreshToken 的会话可自动续期。")
            .setView(box)
            .setNegativeButton("取消", null)
            .setPositiveButton("导入") { _, _ ->
                val raw = eJson.text.toString().trim()
                if (raw.isBlank()) toast("要先粘贴会话 JSON")
                else doHwImport(raw)
            }
            .show()
    }

    private fun doHwImport(payload: String) {
        busy(true)
        thread {
            val r = apiCall("hw_import", payload)
            ui {
                busy(false)
                if (r.optBoolean("ok")) {
                    toast("已导入华为会话（${r.optString("open_id")}）")
                    doHwSync()
                } else toast("导入失败：${r.optString("error")}")
            }
        }
    }

    private fun doHwSync() = doScaleSync("huawei")

    private fun doHwProbe() {
        busy(true)
        thread {
            val r = apiCall("hw_probe")
            ui {
                busy(false)
                if (!r.optBoolean("ok")) {
                    toast("连接检查失败：${r.optString("error")}")
                    return@ui
                }
                val gates = r.optJSONObject("gates")
                val names = mapOf("account" to "账号登录",
                                  "weight" to "体重读取", "renew" to "会话续期")
                val lines = names.mapNotNull { (k, label) ->
                    val g = gates?.optJSONObject(k) ?: return@mapNotNull null
                    "${if (g.optBoolean("ok")) "√" else "×"} $label　${g.optString("detail")}"
                }
                ArkDialog(this)
                    .setTitle(if (r.optBoolean("all_ok")) "连接检查通过" else "连接检查未通过")
                    .setMessage(lines.joinToString("\n").ifBlank { "没有收到连接检查结果" })
                    .setPositiveButton("关闭", null)
                    .show()
            }
        }
    }

    private fun doHwLogout() {
        thread {
            val r = apiCall("hw_logout")
            ui {
                toast(if (r.optBoolean("ok")) "已删除华为会话（云端数据不受影响）"
                      else "退出失败：${r.optString("error")}")
                web.reload()
            }
        }
    }

    private fun doMiLogout() {
        thread {
            val r = apiCall("mi_logout")
            ui {
                toast(if (r.optBoolean("ok")) "已退出小米账号"
                      else "退出失败：${r.optString("error")}")
            }
        }
    }

    private fun askMiLogin() {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(56, 24, 56, 0)
        }
        val eUser = EditText(this).apply {
            hint = "小米账号（手机号 / 邮箱 / 小米 ID）"
            inputType = InputType.TYPE_CLASS_TEXT
        }
        val ePwd = EditText(this).apply {
            hint = "密码"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        box.addView(eUser)
        box.addView(ePwd)
        addShowPassword(box, ePwd)
        ArkDialog(this)
            .setTitle("登录小米健康云")
            .setMessage("秤的数据在「小米运动健康」绑定的账号下；账号密码只用于这一次登录，不会保存。")
            .setView(box)
            .setNegativeButton("取消", null)
            .setPositiveButton("登录") { _, _ ->
                val u = eUser.text.toString().trim()
                val p = ePwd.text.toString()
                if (u.isBlank() || p.isBlank()) toast("账号和密码都要填")
                else doMiLogin(u, p)
            }
            .show()
    }

    private fun doMiLogin(user: String, pwd: String) {
        busy(true)
        thread {
            val r = apiCall("mi_login", user, pwd)
            ui {
                busy(false)
                when {
                    r.optBoolean("ok") && r.optBoolean("need_verify") ->
                        askMiCaptcha(r.optString("masked"))
                    r.optBoolean("ok") -> {
                        toast("小米账号登录成功")
                        doMiSync()
                    }
                    else -> toast("登录失败：${r.optString("error")}")
                }
            }
        }
    }

    /**
     * 图形验证码一关：先看图认字，交上去换短信。小米这里「发送短信」必须带
     * 图形码，而且码错一次就作废，所以发送失败时自动换一张图让用户重认，
     * 对话框不关——整条验证链路的状态都在 Python 侧同一个实例上，关了重开
     * 反而要重新输账号密码。
     */
    private fun askMiCaptcha(masked: String) {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(56, 24, 56, 0)
        }
        val iv = ImageView(this).apply {
            setAdjustViewBounds(true)
            setPadding(0, dp(8), 0, dp(8))
        }
        val eCode = EditText(this).apply {
            hint = "图里的字符（看不清点图片换一张）"
            inputType = InputType.TYPE_CLASS_TEXT
            setSingleLine()
        }
        box.addView(iv)
        box.addView(eCode)
        val dlg = LangDialog(this)
            .setTitle("安全验证 · 图形验证码")
            .setMessage("短信会发到 $masked")
            .setView(box)
            .setNegativeButton("取消", null)
            .setPositiveButton("发送短信", null)
            .create()
        iv.setOnClickListener { loadMiCaptcha(iv) }
        dlg.setOnShowListener {
            dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val code = eCode.text.toString().trim()
                if (code.isBlank()) {
                    toast("先填图里的字符")
                    return@setOnClickListener
                }
                busy(true)
                thread {
                    val r = apiCall("mi_send_code", code)
                    ui {
                        busy(false)
                        if (r.optBoolean("ok")) {
                            dlg.dismiss()
                            askMiSms()
                        } else {
                            val why = r.optString("desc").ifEmpty { r.optString("error") }
                            toast("短信没发出去：$why，已换一张图")
                            eCode.setText("")
                            loadMiCaptcha(iv)
                        }
                    }
                }
            }
        }
        dlg.show()
        loadMiCaptcha(iv)
    }

    private fun loadMiCaptcha(iv: ImageView) {
        iv.setImageDrawable(null)
        thread {
            val r = apiCall("mi_captcha")
            ui {
                if (!r.optBoolean("ok")) {
                    toast("验证码取不到：${r.optString("error")}")
                    return@ui
                }
                try {
                    val bytes = Base64.decode(r.optString("jpeg_b64"), Base64.DEFAULT)
                    iv.setImageBitmap(BitmapFactory.decodeByteArray(bytes, 0, bytes.size))
                } catch (t: Throwable) {
                    Log.w(TAG, "captcha decode", t)
                    toast("验证码解码失败：${t.message}")
                }
            }
        }
    }

    private fun askMiSms() {
        val input = EditText(this).apply {
            hint = "短信验证码"
            inputType = InputType.TYPE_CLASS_NUMBER
            setSingleLine()
        }
        val dlg = LangDialog(this)
            .setTitle("安全验证 · 短信验证码")
            .setMessage("验证码已发出，查一下手机短信（也翻一下拦截）")
            .setView(input)
            .setNegativeButton("取消", null)
            .setPositiveButton("确定", null)
            .create()
        dlg.setOnShowListener {
            dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val code = input.text.toString().trim()
                if (code.isBlank()) return@setOnClickListener
                busy(true)
                thread {
                    val r = apiCall("mi_verify_code", code)
                    ui {
                        busy(false)
                        if (r.optBoolean("ok")) {
                            dlg.dismiss()
                            toast(if (r.optBoolean("partial"))
                                      "验证没走完，但凭据已可用"
                                  else "验证通过（${r.optString("user_id")}）")
                            doMiSync()
                        } else if (r.optBoolean("retry")) {
                            // 码是一次性的，错了可以重输；别让用户再等一条短信
                            toast("验证码不对：${r.optString("error")}")
                            input.setText("")
                        } else {
                            toast("验证失败：${r.optString("error")}")
                            dlg.dismiss()
                        }
                    }
                }
            }
        }
        dlg.show()
    }

    /** 拉体重入库 + 回填 daily，然后重出看板让页面上能立刻看到数。 */
    private fun doMiSync() = doScaleSync("mi")

    private fun doScaleSync(source: String) {
        val huawei = source == "huawei"
        val brand = if (huawei) "华为" else "小米"
        val healthApp = if (huawei) "华为运动健康" else "小米运动健康"
        busy(true)
        thread {
            val r = apiCall(if (huawei) "hw_sync" else "mi_sync", 60)
            ui {
                busy(false)
                if (r.optBoolean("ok")) {
                    val n = r.optInt("count")
                    val msg = if (n > 0)
                        "体重同步完成：" +
                            String.format(Locale.US, "%.1f", r.optDouble("weight", 0.0)) +
                            " kg（最新 ${r.optString("latest")}，$n 条）"
                    else
                        "云端这段时间没有新称重记录——上秤称一次，打开「${healthApp}」让它上传后再试"
                    toast(msg)
                    thread {
                        apiCall("dashboard")
                        ui { reload() }
                    }
                } else if (r.optBoolean("need_login")) {
                    // 凭据过期时 Python 侧只返回 need_login，这里负责把人带回登录框
                    // （登录成功会自动再同步一次）。本地体重数据没被清空，说清楚。
                    toast("${brand}登录已失效，请重新授权（已有体重数据不受影响）")
                    if (huawei) askHwLogin() else askMiLogin()
                } else {
                    val rawErr = r.optString("error").trim()
                    // 网关偶尔直接甩一段 JSON（HTTP 401: {"code":3,...}），
                    // 别把这种原文塞进 toast——真实原因已在 Python 侧归类。
                    val msg = when {
                        rawErr.isEmpty() -> "原因未知，稍后再试"
                        rawErr.contains('{') || rawErr.startsWith("HTTP ") ->
                            "${brand}云端暂时不可用，稍后再试（已有体重数据不受影响）"
                        else -> rawErr.take(120)
                    }
                    toast("体重同步失败：$msg")
                }
            }
        }
    }

    // ------------------------------------------------------------ 诊断
    /** 当前 App 版本名（1.0.4）。不依赖 BuildConfig（AGP 8 默认不生成）。 */
    private fun appVersion(): String = try {
        packageManager.getPackageInfo(packageName, 0).versionName ?: ""
    } catch (e: Exception) {
        ""
    }

    // ------------------------------------------------------------ 检查更新
    /**
     * 查 Gitee 上的最新 Release。
     *
     * 分发只有 Gitee Release 一个渠道（没有应用商店），所以「有没有新版本」
     * 直接问 Gitee 的公开接口，不需要自建后端、不需要推送。
     * 静默检查每天最多一次（gc_prefs 里记时间戳），用户点「稍后」会把该版本
     * 记成已跳过，下次换版本才再提；手动检查不受节流。
     * APK 由系统下载管理器保存，明确覆盖 Gitee 的 application/zip 类型，
     * 下载完成后用户从系统下载通知打开安装。
     */
    private fun checkUpdate(silent: Boolean) {
        if (port == 0) return
        val prefs = getSharedPreferences("gc_prefs", MODE_PRIVATE)
        val ver = appVersion()
        if (silent) {
            val last = prefs.getLong("update_checked_at", 0L)
            val lastVer = prefs.getString("update_checked_ver", "") ?: ""
            // 升到新版本必须立刻查一次：否则「刚装的新包 + 昨天查过」会一直静默，
            // 用户就永远等不到提示（1.0.3 没弹窗正是这个原因）。
            val sameVer = lastVer == ver
            if (sameVer && last > 0
                && System.currentTimeMillis() - last < 24L * 3600 * 1000) {
                Log.i(TAG, "checkUpdate skip：24h 内已查过（$lastVer）")
                return
            }
        }
        thread {
            val r = apiCall("check_update")
            ui {
                if (!r.optBoolean("ok")) {
                    // 失败不记时间戳：网络抖一下不该把下次检查堵 24 小时
                    Log.i(TAG, "checkUpdate 失败：" + r.optString("error"))
                    if (!silent) toast("检查更新失败，稍后再试（不影响使用）")
                    return@ui
                }
                prefs.edit()
                    .putLong("update_checked_at", System.currentTimeMillis())
                    .putString("update_checked_ver", ver)
                    .apply()
                Log.i(TAG, "checkUpdate 结果：latest=" + r.optString("latest")
                    + " newer=" + r.optBoolean("newer") + " current=$ver")
                val tag = r.optString("latest", "")
                if (!r.optBoolean("newer")) {
                    if (!silent) toast("已是最新版本 " + (r.optString("current") ?: ""))
                    return@ui
                }
                // 用户点过「稍后」的版本不再打扰，等下一个版本
                if (silent && prefs.getString("update_skipped", "") == tag) return@ui
                val notes = r.optString("notes", "")
                val tv = TextView(this).apply {
                    text = notes.ifBlank { "本次更新未提供说明，下载完成后将自动打开安装器。" }
                    // 同诊断日志：面板随皮肤变白，正文必须跟着主题色走。
                    setTextColor(ArkTheme.ink)
                    textSize = 13f
                    setPadding(dp(20), dp(8), dp(20), dp(8))
                }
                val sv = ScrollView(this).apply { addView(tv) }
                ArkDialog(this)
                    .setTitle("发现新版本 " + tag)
                    .setView(sv)
                    .setPositiveButton(if (r.optString("apk").isBlank()) "查看发布页" else "下载安装包") { _, _ ->
                        downloadUpdate(r)
                    }
                    .setNeutralButton("手动下载") { _, _ ->
                        try {
                            startActivity(Intent(Intent.ACTION_VIEW,
                                Uri.parse(r.optString("url"))))
                        } catch (_: Exception) {
                            toast("打不开浏览器")
                        }
                    }
                    .setNegativeButton("稍后") { _, _ ->
                        prefs.edit().putString("update_skipped", tag).apply()
                    }
                    .show()
            }
        }
    }

    private fun downloadUpdate(release: JSONObject) {
        val name = release.optString("apk")
        if (name.isBlank()) {
            // No APK in this release: its URL is a webpage, never a download job.
            openUpdatePage(release.optString("page", release.optString("url")))
            return
        }
        // 走 Python 下载（8443 加密），不用系统下载管理器。原因写在
        // appapi.apk_fetch 的注释里：下载管理器只信系统根证书，认不了自签
        // 证书；退回明文 http 又会被 networkSecurityConfig 拦掉（targetSdk 34
        // 默认禁明文，DownloadManager 同样受约束），表现就是「下载失败 0.00 B」。
        val tls = release.optString("url_tls")
        if (tls.isBlank()) {
            // 老服务端没有 url_tls：给浏览器兜底，别再往下载管理器里塞明文地址
            tipsDownloadFailed(release, "这个版本的更新信息缺少加密下载地址")
            return
        }
        val sizeMb = release.optInt("size", 0) / 1048576.0
        val dlg = LangDialog(this)
            .setTitle("正在下载 " + release.optString("latest"))
            .setMessage(if (sizeMb > 0.5)
                String.format("安装包约 %.0f MB，请保持网络畅通，下载完成后将自动打开安装器。", sizeMb)
            else "正在下载安装包，完成后将自动打开安装器。")
            .setCancelable(false)
            .create()
        dlg.show()
        thread {
            // 走 Python 下载（8443 加密）：系统下载管理器只信系统根证书，
            // 认不了自签证书；明文又会被 networkSecurityConfig 拦掉。
            val r = apiCall("apk_fetch", tls, release.optString("sha256"), name)
            ui {
                dlg.dismiss()
                val path = r.optString("path")
                if (r.optBoolean("ok") && path.isNotBlank()) {
                    installApk(path)
                } else {
                    tipsDownloadFailed(release, r.optString("error", "未知原因"))
                }
            }
        }
    }

    /** 下载失败：说清原因，并给一条「用浏览器打开」的路（浏览器不拦明文）。 */
    private fun tipsDownloadFailed(release: JSONObject, why: String) {
        val http = release.optString("url")
        ArkDialog(this)
            .setTitle("下载失败")
            .setMessage(why + "\n\n可以改用浏览器下载：打开链接后点安装即可。")
            .setPositiveButton("用浏览器打开") { _, _ ->
                try {
                    startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(http)))
                } catch (_: Exception) {
                    toast("打不开浏览器，请手动复制链接")
                }
            }
            .setNeutralButton("复制链接") { _, _ ->
                copyText(http, "链接已复制")
            }
            .setNegativeButton("关闭", null)
            .show()
    }

    /**
     * 拉起系统安装器。
     *
     * 必须用 content://（ApkProvider），file:// 在 Android 7+ 会直接抛
     * FileUriExposedException。第一次装会弹「允许安装未知应用」，
     * 引导用户去设置授权是系统行为，这里不用自己处理。
     */
    private fun installApk(path: String) {
        val f = java.io.File(path)
        if (!f.isFile) {
            toast("安装包不在了，请重新下载")
            return
        }
        val uri = Uri.parse("content://$packageName.apk/" + f.name)
        val it = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        try {
            startActivity(it)
        } catch (e: Exception) {
            Log.w(TAG, "拉起安装器失败", e)
            toast("打不开安装器：" + (e.message ?: e.javaClass.simpleName))
        }
    }

    private fun openUpdatePage(url: String) {
        try {
            val uri = Uri.parse(url)
            require(uri.scheme == "https" && !uri.host.isNullOrBlank())
            startActivity(Intent(Intent.ACTION_VIEW, uri))
        } catch (_: Exception) {
            toast("打不开发布页，请稍后重试")
        }
    }

    private fun copyText(text: String, tip: String) {
        val cm = getSystemService(android.content.Context.CLIPBOARD_SERVICE)
            as android.content.ClipboardManager
        cm.setPrimaryClip(android.content.ClipData.newPlainText("diag", text))
        toast(tip)
    }

    /**
     * 清空诊断日志。先问一句——这个弹窗唯一的用途是「把这段发给你」，
     * 误触清空等于把证据删了。
     *
     * 中间那个键是「复制后清空」：一按就关掉原弹窗，文字看不着了，
     * 所以把「怕丢」的那条路直接做在按钮上，比写一句提示管用。
     */
    private fun clearDiag(shown: String) {
        fun doClear() {
            thread {
                val r = apiCall("diag_clear")
                ui {
                    if (r.optBoolean("ok")) {
                        toast(String.format("已清空 %.0f KB",
                            r.optInt("bytes", 0) / 1024.0))
                    } else {
                        toast("清不掉：" + r.optString("error", "未知原因"))
                    }
                }
            }
        }
        ArkDialog(this)
            .setTitle("清空诊断日志？")
            .setMessage("只删本机的日志文件，不影响任何数据。")
            .setPositiveButton("清空") { _, _ -> doClear() }
            .setNeutralButton("复制后清空") { _, _ ->
                copyText(shown, "已复制，然后清空")
                doClear()
            }
            .setNegativeButton("算了", null)
            .show()
    }

    /**
     * 最近几条异常。用可选中复制的 TextView 而不是 WebView 页面：
     * 用户要的是「把这段发给你」，多一次跳转就多一次放弃。
     */
    private fun showDiag() {
        busy(true)
        thread {
            val r = apiCall("diag_text", 300)
            // 补传状态放在最上面：用户点开这里，多半就是因为「队友看不到我的
            // 里程」这类问题，第一眼要能确认后台任务到底跑没跑、成了几个组，
            // 而不必再教他去连电脑看 logcat。
            val bg = apiCall("bg_status")
            val head = if (bg.optBoolean("ok") && bg.optString("at").isNotEmpty()) {
                "后台补传 · " + bg.optString("at").replace("T", " ").take(16) +
                    " · 成功 " + bg.optString("result", "—") + " 组\n\n"
            } else {
                "后台补传 · 还没跑过（等系统调度，或先手动切一次前后台）\n\n"
            }
            ui {
                busy(false)
                val txt = head + r.optString("text", "（读不出来）")
                val tv = TextView(this).apply {
                    text = txt
                    // ArkDialog 的面板跟着皮肤走：浅色皮肤下是白底。这里不显式
                    // 设色就会继承 App 主题的 textColorPrimary（近白），白字白底
                    // 整个正文区看不见——标题和按钮都用了 ArkTheme.ink，就这里漏了。
                    setTextColor(ArkTheme.ink)
                    setTextIsSelectable(true)
                    textSize = 11.5f
                    typeface = android.graphics.Typeface.MONOSPACE
                    setPadding(dp(16), dp(12), dp(16), dp(12))
                }
                val sv = ScrollView(this).apply { addView(tv) }
                ArkDialog(this)
                    .setTitle("诊断日志")
                    .setView(sv)
                    .setPositiveButton("关闭", null)
                    .setNeutralButton("复制") { _, _ ->
                        copyText(txt, "已复制，直接发给开发者即可")
                    }
                    // 清空放第三个键：日志是 append-only 的，老条目会一直留着，
                    // 有些噪音（比如几周前那批 motion clips）早在代码里删掉了，
                    // 却还挂在文件里，导致真正要看的那条被淹。
                    .setNegativeButton("清空") { _, _ -> clearDiag(txt) }
                    .show()
            }
        }
    }

    // ------------------------------------------------------------ 数据搬迁
    /**
     * 导出数据包。
     *
     * App 是 allowBackup=false，卸载/换机就等于历史清零，所以必须给用户一条
     * 自己把数据搬走的通路。zip 先由 Python 侧用 sqlite backup API 生成，
     * 这里再复制到公共「下载/RunnerCoach」，用户既能自己在文件管理器里找到，
     * 也能一口气分享出去。
     */
    private fun doExportData() {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        busy(true)
        thread {
            val r = apiCall("db_export")
            ui {
                busy(false)
                if (!r.optBoolean("ok")) {
                    toast("导出失败：${r.optString("error")}")
                    return@ui
                }
                val src = File(r.optString("path"))
                val name = r.optString("name", "runnercoach-data.zip")
                val uri = try {
                    publishToDownloads(src, name)
                } catch (t: Throwable) {
                    Log.e(TAG, "publish bundle failed", t)
                    null
                }
                if (uri == null) {
                    toast("导出失败：写不进下载目录")
                    return@ui
                }
                val c = r.optJSONObject("counts")
                val days = c?.optInt("daily", 0) ?: 0
                val acts = c?.optInt("activities", 0) ?: 0
                val mb = String.format(Locale.US, "%.1f", src.length() / 1048576.0)
                // 「没带什么」由 Python 侧给，避免两边各写一份、改一处漏一处
                val excl = r.optJSONArray("excluded")?.let { a ->
                    (0 until a.length()).joinToString("\n") { "· " + a.optString(it) }
                } ?: ""
                ArkDialog(this)
                    .setTitle("已导出")
                    .setMessage(
                        "$days 天日汇总 / $acts 条活动，共 $mb MB。\n\n" +
                            "已存到「下载/RunnerCoach/$name」，也可以直接分享出去。\n\n" +
                            (if (excl.isEmpty()) "" else
                                "为了安全，包里不含：\n$excl\n\n换机后重新登录 / 重填即可。")
                    )
                    .setPositiveButton("分享") { _, _ -> shareZip(uri) }
                    .setNegativeButton("知道了", null)
                    .show()
            }
        }
    }

    /** 写进公共下载目录，返回可分享的 content:// uri。 */
    private fun publishToDownloads(src: File, name: String): Uri? {
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, name)
            put(MediaStore.Downloads.MIME_TYPE, "application/zip")
            put(MediaStore.Downloads.RELATIVE_PATH,
                Environment.DIRECTORY_DOWNLOADS + "/RunnerCoach")
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
            ?: return null
        try {
            contentResolver.openOutputStream(uri)?.use { out ->
                src.inputStream().use { it.copyTo(out) }
            } ?: return null
        } catch (t: Throwable) {
            contentResolver.delete(uri, null, null)
            throw t
        }
        values.clear()
        values.put(MediaStore.Downloads.IS_PENDING, 0)
        contentResolver.update(uri, values, null, null)
        return uri
    }

    private fun shareZip(uri: Uri) {
        val i = Intent(Intent.ACTION_SEND).apply {
            type = "application/zip"
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        startActivity(Intent.createChooser(i, "分享数据包"))
    }

    private fun doImportData() {
        try {
            startActivityForResult(
                Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                    addCategory(Intent.CATEGORY_OPENABLE)
                    type = "*/*"
                    // 有的文件管理器把 zip 报成 octet-stream，两个都收；
                    // 真正的校验在 Python 侧（看 manifest.json），不靠后缀。
                    putExtra(Intent.EXTRA_MIME_TYPES,
                        arrayOf("application/zip", "application/octet-stream"))
                },
                REQ_BUNDLE,
            )
        } catch (t: Throwable) {
            toast("打不开文件选择器：${t.message}")
        }
    }

    private fun askImportBundle(uri: Uri) {
        ArkDialog(this)
            .setTitle("导入数据？")
            .setMessage(
                "会用数据包里的库覆盖当前数据。\n" +
                    "覆盖前会自动备份一份 garmin.db.bak-时间戳，导错了还能换回来。\n" +
                    "包里的赛事档案会一并恢复；只有赛事档案、没有库的包只更新赛事，不动训练数据。\n\n" +
                    "账号需要重新登录，照片素材需要重新添加（包里不含这些）。"
            )
            .setPositiveButton("导入") { _, _ -> doImportBundle(uri) }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun doImportBundle(uri: Uri) {
        busy(true)
        thread {
            val tmp = File(cacheDir, "import-bundle.zip")
            val copied = try {
                contentResolver.openInputStream(uri)?.use { input ->
                    tmp.outputStream().use { input.copyTo(it) }
                }
                tmp.isFile && tmp.length() > 0
            } catch (t: Throwable) {
                Log.e(TAG, "copy bundle failed", t)
                false
            }
            if (!copied) {
                ui { busy(false); toast("读不出这个文件") }
                return@thread
            }
            val r = apiCall("db_import", tmp.absolutePath)
            tmp.delete()
            ui {
                busy(false)
                if (!r.optBoolean("ok")) {
                    toast("导入失败：${r.optString("error")}")
                    return@ui
                }
                val c = r.optJSONObject("counts")
                val days = c?.optInt("daily", 0) ?: 0
                val acts = c?.optInt("activities", 0) ?: 0
                val bak = r.optString("backup")
                val ev = r.optInt("events", 0)
                val evOnly = r.optBoolean("events_only", false)
                val msg = if (evOnly) {
                    "已导入 $ev 场赛事档案（没有覆盖训练数据）。\n" +
                        "年报的赛事清单和赛事页会按新档案显示。"
                } else {
                    "$days 天日汇总 / $acts 条活动。\n" +
                        (if (ev > 0) "赛事档案：$ev 场。\n" else "") +
                        (if (bak.isEmpty()) "" else "\n原库已备份到：\n${File(bak).name}")
                }
                ArkDialog(this)
                    .setTitle(if (evOnly) "赛事档案已导入" else "导入完成")
                    .setMessage(msg)
                    .setPositiveButton("确定") { _, _ ->
                        goTab(0)
                        reload()
                    }
                    .show()
            }
        }
    }

    // ------------------------------------------------------------ 出图
    /** 生成一图流 HTML，再用一个离屏 WebView 画成 1080×1920 的 PNG。 */
    private fun exportCard() {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        busy(true)
        thread {
            val r = apiCall("card_html")
            ui {
                if (!r.optBoolean("ok")) {
                    busy(false)
                    toast("生成图片失败：${r.optString("error")}")
                    return@ui
                }
                renderToPng(
                    fileUrl(r.optString("html")),
                    r.optInt("width", 1080), r.optInt("height", 1920),
                    "garmin", "分享一图流",
                    r.optInt("export_width", 1080), r.optInt("export_height", 1920),
                    r.optString("export_bg", "#12161B"),
                    r.optBoolean("export_trim", false),
                )
            }
        }
    }

    /** 能力画像一屏分享图（1080×1920）：教练页「评估」tab 的「导出一图流」。 */
    private fun exportAbilityCard() {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        busy(true)
        thread {
            val r = apiCall("ability_card_html")
            ui {
                if (!r.optBoolean("ok")) {
                    busy(false)
                    toast("生成图片失败：${r.optString("error")}")
                    return@ui
                }
                renderToPng(
                    fileUrl(r.optString("html")),
                    r.optInt("width", 1080), r.optInt("height", 1920),
                    "ability", "分享能力画像",
                    r.optInt("export_width", 1080), r.optInt("export_height", 1920),
                    r.optString("export_bg", "#070C11"),
                    r.optBoolean("export_trim", false),
                    false,
                    r.optInt("render_scale", 2),
                )
            }
        }
    }

    /**
     * 月度回顾画报（1080×1350）。历史页每个月的「月报」按钮走这里。
     * 和一图流共用 renderToPng，只是画幅换成 4:5。
     */
    /** 周报：1080x1350，和月报同一套超采样（render_scale=2）。 */
    private fun exportWeekly(day: String) {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        busy(true)
        thread {
            val r = apiCall("week_html", day)
            ui {
                if (!r.optBoolean("ok")) {
                    busy(false)
                    toast("生成周报失败：${r.optString("error")}")
                    return@ui
                }
                renderToPng(
                    fileUrl(r.optString("html")),
                    r.optInt("width", 1080), r.optInt("height", 1350),
                    "weekly", "分享周报",
                    r.optInt("export_width", 1080), r.optInt("export_height", 1350),
                    r.optString("export_bg", "#12161B"),
                    r.optBoolean("export_trim", false),
                    false,
                    r.optInt("render_scale", 2),
                )
            }
        }
    }

    /**
     * 年报一图流（1080×1920，年度总成绩单）。
     *
     * 以前年报里的「保存一图流 / 生成一图流」是 `<a href="/year/poster.png" download>`：
     * WebView 不认 download（点了没反应），本机那条路由又要无头 Chrome 截图
     * （手机上不存在）。现在走这里：Python 出固定画幅 HTML → 离屏 WebView 截图存相册。
     */
    private fun exportYearPoster(year: String) {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        busy(true)
        thread {
            val r = apiCall("year_poster_html", year)
            ui {
                if (!r.optBoolean("ok")) {
                    busy(false)
                    toast(r.optString("error", "生成年度一图流失败"))
                    return@ui
                }
                renderToPng(
                    fileUrl(r.optString("html")),
                    r.optInt("width", 1080), r.optInt("height", 1920),
                    "year-poster", "分享年度总成绩单",
                    r.optInt("export_width", 1080), r.optInt("export_height", 1920),
                    r.optString("export_bg", "#070B12"),
                    r.optBoolean("export_trim", false),
                    false,
                    r.optInt("render_scale", 1),
                    r.optInt("export_max_height", 6000),
                    r.optBoolean("export_fill", true),
                )
            }
        }
    }

    /** 年报单屏分享图（1080×1350）：idx 0..11，第 12 屏是总成绩单。 */
    private fun exportYearCard(idx: Int, year: String) {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        busy(true)
        thread {
            val r = apiCall("year_card_html", idx, year)
            ui {
                if (!r.optBoolean("ok")) {
                    busy(false)
                    toast(r.optString("error", "生成这一屏失败"))
                    return@ui
                }
                renderToPng(
                    fileUrl(r.optString("html")),
                    r.optInt("width", 1080), r.optInt("height", 1350),
                    "year-card", "分享年报 · 第 ${idx + 1} 屏",
                    r.optInt("export_width", 1080), r.optInt("export_height", 1350),
                    r.optString("export_bg", "#070B12"),
                    r.optBoolean("export_trim", false),
                    false,
                    r.optInt("render_scale", 1),
                    r.optInt("export_max_height", 6000),
                    r.optBoolean("export_fill", true),
                )
            }
        }
    }

    /**
     * 赛事分析一图流（1080×1920）：已完成赛事的赛后报告。
     *
     * 和年报一图流同一条路：Python 出固定画幅 HTML（`racereport.html`）→
     * 离屏 WebView 截图存相册。赛事页赛后复盘区的按钮
     * `GC.action('racePoster:<slug>')` 触发这里。
     */
    private fun exportRacePoster(slug: String) {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        busy(true)
        thread {
            val r = apiCall("race_report_html", slug)
            ui {
                if (!r.optBoolean("ok")) {
                    busy(false)
                    toast(r.optString("error", "生成赛事一图流失败"))
                    return@ui
                }
                renderToPng(
                    fileUrl(r.optString("html")),
                    r.optInt("width", 1080), r.optInt("height", 1920),
                    "race-poster", "分享赛事一图流",
                    r.optInt("export_width", 1080), r.optInt("export_height", 1920),
                    r.optString("export_bg", "#060A10"),
                    r.optBoolean("export_trim", false),
                    false,
                    r.optInt("render_scale", 1),
                    r.optInt("export_max_height", 6000),
                    r.optBoolean("export_fill", true),
                )
            }
        }
    }

    /** 月度回顾有两个产物：一张长图、或九宫格。先问一句再生成。 */
    private fun askMonthly(month: String) {
        ArkDialog(this)
            .setTitle("月度回顾")
            .setItems(arrayOf("月报 · 一张长图", "九宫格 · 3×3 分享")) { _, w ->
                if (w == 0) exportMonthly(month) else exportGrid(month)
            }
            .show()
    }

    /** 九宫格：3240×3240，每格 1080（微信九宫格按 3×3 铺开）。 */
    private fun exportGrid(month: String) {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        busy(true)
        thread {
            val r = apiCall("grid_html", month)
            ui {
                if (!r.optBoolean("ok")) {
                    busy(false)
                    toast("生成九宫格失败：${r.optString("error")}")
                    return@ui
                }
                renderToPng(
                    fileUrl(r.optString("html")),
                    r.optInt("width", 3240), r.optInt("height", 3240),
                    "grid", "分享九宫格",
                    r.optInt("export_width", 3240), r.optInt("export_height", 3240),
                    r.optString("export_bg", "#0C1016"),
                    r.optBoolean("export_trim", false),
                )
            }
        }
    }

    private fun exportMonthly(month: String) {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        busy(true)
        thread {
            val r = apiCall("monthly_html", month)
            ui {
                if (!r.optBoolean("ok")) {
                    busy(false)
                    toast("生成月报失败：${r.optString("error")}")
                    return@ui
                }
                renderToPng(
                    fileUrl(r.optString("html")),
                    r.optInt("width", 1080), r.optInt("height", 1350),
                    "monthly", "分享月度回顾",
                    r.optInt("export_width", 1080), r.optInt("export_height", 1350),
                    r.optString("export_bg", "#12161B"),
                    r.optBoolean("export_trim", false),
                    false,
                    r.optInt("render_scale", 1),
                )
            }
        }
    }

    /**
     * 疼痛记录：跑完顺手三秒录完（1–5 分 + 部位）。
     *
     * 为什么挂在分享这个对话框后面：这是用户跑完唯一会主动点开的入口
     * （看图 / 分享），另开一个「记录疼痛」的页面等于要他自己想起来。
     * 滑杆默认 3 分、部位默认不选，绝大多数情况点两下就完事。
     */
    private fun showPainDialog(id: String) {
        val sites = arrayOf("膝", "胫骨", "跟腱", "足底", "髋", "腰", "肩背", "其他")
        val desc = arrayOf("1 隐痛", "2 轻微", "3 明显", "4 影响跑姿", "5 跑不动")
        var score = 3
        var site = ""

        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(14), dp(20), dp(2))
        }
        val valTxt = TextView(this).apply {
            text = desc[score - 1]
            textSize = 24f
            gravity = Gravity.CENTER
            setTextColor(0xFFFF9E62.toInt())
            setTypeface(typeface, android.graphics.Typeface.BOLD)
        }
        box.addView(valTxt)
        val sb = SeekBar(this).apply { max = 4; progress = score - 1 }
        sb.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(bar: SeekBar?, progress: Int, fromUser: Boolean) {
                score = progress + 1
                valTxt.text = desc[score - 1]
            }
            override fun onStartTrackingTouch(bar: SeekBar?) {}
            override fun onStopTrackingTouch(bar: SeekBar?) {}
        })
        box.addView(sb)
        box.addView(TextView(this).apply {
            text = "痛在哪儿（可不选）"
            textSize = 12f
            setTextColor(0xFF8FA4BF.toInt())
            setPadding(0, dp(10), 0, dp(6))
        })

        val chips = mutableListOf<TextView>()
        var row: LinearLayout? = null
        sites.forEachIndexed { i, name ->
            if (i % 4 == 0) {
                row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
                box.addView(row, LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(4) })
            }
            val chip = TextView(this).apply {
                text = name
                textSize = 14f
                gravity = Gravity.CENTER
                setPadding(0, dp(7), 0, dp(7))
                setTextColor(0xFFC8D6E5.toInt())
                background = painChip(false)
            }
            chip.setOnClickListener {
                site = if (site == name) "" else name
                chips.forEach { c ->
                    val on = c.text.toString() == site
                    c.setTextColor((if (on) 0xFFFFFFFF else 0xFFC8D6E5).toInt())
                    c.background = painChip(on)
                }
            }
            val lp = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            lp.marginEnd = dp(6)
            row?.addView(chip, lp)
            chips.add(chip)
        }

        ArkDialog(this)
            .setTitle("记录疼痛")
            .setView(box)
            .setNegativeButton("取消", null)
            .setPositiveButton("保存") { _, _ ->
                val r = apiCall("pain_save", id, "", score, site, null, "")
                if (r.optBoolean("ok")) toast("已记录 · " + r.optString("text"))
                else toast(r.optString("error", "记录失败"))
            }
            .show()
    }

    private fun painChip(on: Boolean) = android.graphics.drawable.GradientDrawable().apply {
        cornerRadius = dp(9).toFloat()
        setColor((if (on) 0xFFE8843A else 0xFF1B2431).toInt())
        if (!on) setStroke(1, 0xFF2A3646.toInt())
    }

    /** 分享对话框只有三个按钮位，「回放」和「记录疼痛」都塞不下，收进这里。 */
    private fun showMoreActions(id: String) {
        val prefs = getSharedPreferences("gc_prefs", MODE_PRIVATE)
        val mode = prefs.getString("share_privacy", "trim") ?: "trim"
        ArkDialog(this)
            .setTitle("这次活动")
            .setItems(arrayOf("照片海报", "记录疼痛", "生成回放视频")) { _, which ->
                when (which) {
                    0 -> openPhotoPoster(id)
                    1 -> showPainDialog(id)
                    else -> exportMotion(id, mode, 30)
                }
            }
            .show()
    }

    /** 照片海报：打开本机编辑器页（选照片 / 拖组件 / 裁切都在页面里做）。 */
    private fun openPhotoPoster(id: String) {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        val prefs = getSharedPreferences("gc_prefs", MODE_PRIVATE)
        val mode = prefs.getString("share_privacy", "trim") ?: "trim"
        val safe = try {
            java.net.URLEncoder.encode(id, "UTF-8")
        } catch (t: Throwable) {
            id
        }
        web.loadUrl("http://127.0.0.1:$port/photo-share?aid=$safe&privacy=$mode")
    }

    /**
     * 分享前脱敏：轨迹起终点能反推住址，所以出图前先问一次档位。
     * 这一步同时充当「分享前确认」——点「生成并分享」才会真的出图并弹分享面板。
     * 选择存在 gc_prefs（与存密码的 gc_secrets 分开），默认 trim。
     */
    private fun askPrivacy(id: String) {
        val prefs = getSharedPreferences("gc_prefs", MODE_PRIVATE)
        val saved = prefs.getString("share_privacy", "trim") ?: "trim"
        val found = PRIVACY_MODES.indexOf(saved)
        var checked = if (found >= 0) found else 1
        // 分圈距离（只重画这张活动图的分圈表，不影响总距离/配速/轨迹）：
        // 0 = 跟随手表原始分圈；1/2/5/10 km 预设；-1 = 自定义。选过的记在
        // gc_prefs.share_lap_km，下次默认沿用（用户 2027-01-02 要按 5 km 分圈）。
        val savedKm = prefs.getFloat("share_lap_km", 0f).toDouble()
        val presetKm = doubleArrayOf(0.0, 1.0, 2.0, 5.0, 10.0)
        val isPreset = { v: Double -> presetKm.any { kotlin.math.abs(it - v) < 1e-6 } }
        var lapPick = when {
            savedKm <= 0.0 -> 0.0
            isPreset(savedKm) -> savedKm
            else -> -1.0
        }
        var customVal = if (savedKm > 0.0 && !isPreset(savedKm)) savedKm
            else prefs.getFloat("share_lap_custom_km", 5f).toDouble()
        val lapBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        fun paintChip(tv: TextView, on: Boolean) {
            tv.setTextColor(if (on) ArkTheme.onAccent else ArkTheme.ink)
            tv.background = GradientDrawable().apply {
                cornerRadius = dp(9).toFloat()
                setColor(if (on) ArkTheme.accent else android.graphics.Color.TRANSPARENT)
                if (!on) setStroke(1, ArkTheme.alpha(ArkTheme.ink, 0.24f))
            }
        }
        lapBox.addView(TextView(this).apply {
            text = "分圈距离（只影响这张图的分圈表）"
            textSize = 13f
            setTextColor(ArkTheme.ink2)
            setPadding(0, 0, 0, dp(4))
        })
        val edit = EditText(this).apply {
            setSingleLine(true)
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            hint = "自定义公里数（0.5–100）"
            setText(customVal.toString())
            visibility = if (lapPick == -1.0) View.VISIBLE else View.GONE
        }
        val opts = listOf(
            0.0 to "跟随手表", 1.0 to "每 1 km", 2.0 to "每 2 km",
            5.0 to "每 5 km", 10.0 to "每 10 km", -1.0 to "自定义"
        )
        val chipViews = mutableListOf<Pair<Double, TextView>>()
        var chipRow: LinearLayout? = null
        opts.forEachIndexed { idx, (v, lab) ->
            if (idx % 3 == 0) {
                chipRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
                lapBox.addView(chipRow, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply {
                    topMargin = if (idx == 0) dp(2) else dp(6)
                })
            }
            val chip = TextView(this).apply {
                text = lab
                textSize = 13f
                gravity = Gravity.CENTER
                setPadding(0, dp(8), 0, dp(8))
                setSingleLine(true)
            }
            paintChip(chip, lapPick == v)
            chip.setOnClickListener {
                lapPick = v
                chipViews.forEach { (pv, tv) -> paintChip(tv, pv == lapPick) }
                edit.visibility = if (lapPick == -1.0) View.VISIBLE else View.GONE
            }
            val lp = LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f)
            lp.marginEnd = if (idx % 3 == 2) 0 else dp(6)
            chipRow?.addView(chip, lp)
            chipViews.add(v to chip)
        }
        lapBox.addView(edit, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply {
            topMargin = dp(8)
        })
        ArkDialog(this)
            .setTitle("分享时如何显示轨迹")
            .setMessage(
                "完整轨迹可能暴露住址或常走的路线。活动图会先保存到相册。\n\n" +
                    "设置地图密钥后，底图会按保留的轨迹取景。隐藏轨迹时也会隐藏地图。\n\n" +
                    "回放视频在后台生成，可在「我的 → 导出文件」查看进度。"
            )
            .setView(lapBox)
            .setSingleChoiceItems(PRIVACY_LABELS, checked) { _, which -> checked = which }
            .setNeutralButton("更多") { _, _ ->
                prefs.edit().putString("share_privacy", PRIVACY_MODES[checked]).apply()
                showMoreActions(id)
            }
            .setNegativeButton("取消", null)
            .setPositiveButton("生成并分享") { _, _ ->
                val mode = PRIVACY_MODES[checked]
                var km = lapPick
                var bad = false
                if (lapPick == -1.0) {
                    val v = edit.text.toString().trim().toDoubleOrNull()
                    if (v == null || v < 0.5 || v > 100.0) bad = true else km = v
                }
                if (bad) {
                    toast("自定义分圈距离填 0.5–100 公里")
                } else {
                    val ed = prefs.edit().putString("share_privacy", mode)
                        .putFloat("share_lap_km", km.toFloat())
                    if (lapPick == -1.0) ed.putFloat("share_lap_custom_km", km.toFloat())
                    ed.apply()
                    Log.d(TAG, "share privacy=$mode lap_km=$km")
                    exportActivity(id, mode, km)
                }
            }
            .show()
    }

    /**
     * 赛季结算分享图。结算页上的「保存这张图」按钮通过 `data-act="runShare"` 走到这里。
     *
     * 图片本身不含 GPS、昵称和别人名字（`runcard` 只放结局、总行程、士气与四段路），
     * 所以不需要像活动图那样先问一次脱敏档位——问一次反而显得图里有什么见不得人。
     */
    private fun exportRunCard() {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        busy(true)
        thread {
            val r = apiCall("expedition_card_html", 0)
            ui {
                if (!r.optBoolean("ok")) {
                    busy(false)
                    toast("出图失败：${r.optString("error")}")
                    return@ui
                }
                renderToPng(
                    fileUrl(r.optString("html")),
                    r.optInt("width", 1080), r.optInt("height", 1920),
                    "garmin-run", "分享这一季：${r.optString("title")}",
                    r.optInt("export_width", 1080), r.optInt("export_height", 1920),
                    r.optString("export_bg", "#0F1319"),
                    r.optBoolean("export_trim", true),
                )
            }
        }
    }

    /** 单次活动图：先出 HTML（画布 1080×2250），再截成 1080×1920 的 PNG 分享。 */
    private fun exportActivity(id: String, privacy: String = "trim", lapKm: Double = 0.0) {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        busy(true)
        thread {
            // 第 5 个参数是分享脱敏档位；第 6/7 个是高驰凭据——高驰活动的明细
            // 走高驰接口抓，绝不能弹佳明登录框（旧内核只有 4 个形参，
            // 所以这个 APK 必须与新 Python 内核一起打包：sync_python.bat）。
            // 第 8 个是分圈距离（0 = 跟随手表），只重画分圈表。
            val r = apiCall("act_card_html", id, null, secrets.email(),
                            secrets.password(), privacy,
                            secrets.corosEmail() ?: "", secrets.corosPassword() ?: "",
                            lapKm)
            ui {
                if (!r.optBoolean("ok")) {
                    busy(false)
                    if (r.optBoolean("need_login")) {
                        toast("这条活动的明细需要先联网登录抓一次")
                        if (r.optString("source") == "coros") askCorosLogin() else askGarminLogin()
                    } else {
                        toast("活动图失败：${r.optString("error")}")
                    }
                    return@ui
                }
                val mode = r.optString("privacy", "none")
                val tag = if (mode == "none") "" else "（已脱敏）"
                if (mode != "none") toast(r.optString("privacy_note"))
                renderToPng(
                    fileUrl(r.optString("html")),
                    r.optInt("width", 1080), r.optInt("height", 2250),
                    "garmin-run", "分享活动图$tag：${r.optString("name")}",
                    r.optInt("export_width", 1080), r.optInt("export_height", 1920),
                    r.optString("export_bg", "#0F1319"),
                    r.optBoolean("export_trim", true),
                    // 分圈超过 10 张：宽度铺满、高度随内容延展（长图）
                    r.optBoolean("export_tall", false),
                    // 2 倍超采样：1080 宽成品在高分屏全屏看会被放大，1 倍栅格发虚
                    r.optInt("render_scale", 1),
                    // 高度上限（CSS px）：≤10 km 一屏、>10 km 长图
                    r.optInt("export_max_height", 6000),
                )
            }
        }
    }

    /** 照片海报：服务端出 1080×1350 HTML，离屏 WebView 截图分享（与活动图同一套导出通道）。 */
    private fun exportPhotoPoster(id: String, privacy: String = "trim") {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        val prefs = getSharedPreferences("gc_prefs", MODE_PRIVATE)
        prefs.edit().putString("share_privacy", privacy).apply()
        busy(true)
        thread {
            val r = apiCall("photo_share_html", id, privacy, secrets.email(),
                secrets.password(), secrets.corosEmail() ?: "", secrets.corosPassword() ?: "")
            ui {
                if (!r.optBoolean("ok")) {
                    busy(false)
                    if (r.optBoolean("need_login")) {
                        toast("这条活动的明细需要先联网登录抓一次")
                        if (r.optString("source") == "coros") askCorosLogin() else askGarminLogin()
                    } else {
                        toast("照片海报失败：${r.optString("error")}")
                    }
                    return@ui
                }
                val mode = r.optString("privacy", "none")
                val tag = if (mode == "none") "" else "（已脱敏）"
                if (mode != "none") toast(r.optString("privacy_note"))
                renderToPng(
                    fileUrl(r.optString("html")),
                    r.optInt("width", 1080), r.optInt("height", 1350),
                    "garmin-run", "分享照片海报$tag：${r.optString("name")}",
                    r.optInt("export_width", 1080), r.optInt("export_height", 1350),
                    r.optString("export_bg", "#0B1018"),
                    r.optBoolean("export_trim", false),
                    false,
                    r.optInt("render_scale", 2),
                    r.optInt("export_max_height", 6000),
                    // 照片海报是满幅照片，必须铺满 1080×1350：不补安全边、
                    // 不多加 32px 高度余量，否则四周会露出一圈导出底色（黑边）。
                    r.optBoolean("export_fill", false),
                )
            }
        }
    }

    private fun fileUrl(path: String): String =
        "http://127.0.0.1:$port/" + path.replace('\\', '/').substringAfterLast('/')

    /** 轨迹回放视频：页面逐帧推帧 → 原生 MediaCodec 编码，不依赖 ffmpeg。 */
    private fun exportMotion(id: String, privacy: String, duration: Int = 30) {
        if (port == 0) {
            toast("还在启动，稍等一下")
            return
        }
        busy(true)
        thread {
            val r = apiCall("motion_html", id, 24, duration, privacy)
            if (!r.optBoolean("ok")) {
                ui {
                    busy(false)
                    toast(r.optString("error", "生成回放失败"))
                }
                return@thread
            }
            // 真机上排查底图缩放：k 是底图与轨迹共用的视口缩放，
            // ratio 是变换前轨迹外框占画幅的比例（过大 = 旧版会顶到边缘）。
            Log.i(TAG, "motion view=" + r.optJSONObject("view"))
            // 原生预抽素材帧：必须在起 WebView 之前做完 —— 这时还没有监督
            // 线程，不会撞上「连续 5 分钟没有新帧」的判死。抽不到帧的段
            // n=0，页面退回静态封面，绝不再在 WebView 里 drawImage(<video>)。
            prepareClipFrames(r)
            ui {
                startMotionView(
                    r.optString("run"), r.optInt("frames"), r.optInt("fps", 24),
                    r.optString("html"), r.optString("name", "跑步回放"),
                )
            }
        }
    }

    /**
     * 把每段视频按 12fps 抽成缩略 JPEG，再写 `_clips.json` 给页面按 ci 取图。
     *
     * 帧数必须跟着**素材时长**走：页面要求 12fps（`CLIP_FPS`），旧版把
     * maxFrames 硬编码成 96，任何 ≥8 秒的素材都只抽 96 帧（10s→9.6fps、
     * 20s→4.8fps、30s→3.2fps），画面卡成幻灯片，而且长短视频抽出来的格数
     * 一模一样（2026-12-27 反馈）。现在按 `ceil(dur × 12)` 给足，只有超过
     * 2 分钟的素材才会撞上 1440 帧防呆上限而降格率。
     */
    private fun prepareClipFrames(r: org.json.JSONObject) {
        val arr = r.optJSONArray("clips") ?: return
        val dir = r.optString("dir")
        if (arr.length() == 0 || dir.isEmpty()) return
        val root = java.io.File(dir)
        val index = org.json.JSONObject()
        for (i in 0 until arr.length()) {
            val c = arr.optJSONObject(i) ?: continue
            val ci = c.optInt("ci", i)
            val t0 = System.currentTimeMillis()
            val dur = c.optDouble("dur", 0.0)
            val want = if (dur > 0.0) {
                Math.ceil(dur * REEL_CLIP_FPS).toInt().coerceIn(1, REEL_CLIP_FRAMES_MAX)
            } else {
                REEL_CLIP_FRAMES_FALLBACK
            }
            // 12fps / 720px：8fps 时卡片画面明显一顿一顿，成片 24fps 只是把
            // 它按住 3 帧。分辨率让到 720 换回体积。帧数按时长给足，页面会
            // 按滑动窗口惰性解码，不再一次性把整段帧塞进内存（见 motion.py）。
            val info = MotionClips.extract(
                c.optString("file"), java.io.File(root, "c$ci"),
                REEL_CLIP_FPS, want, 720, c.optInt("rotate", 0))
            try {
                index.put(ci.toString(), org.json.JSONObject()
                    .put("n", info.n).put("fps", info.fps)
                    .put("w", info.w).put("h", info.h))
            } catch (_: Throwable) {}
            Log.i(TAG, "motion clip ${c.optString("name")}: ${info.n} 帧 @ " +
                "${String.format(Locale.US, "%.1f", info.fps)}fps " +
                "${info.w}x${info.h}, 时长 ${String.format(Locale.US, "%.1f", dur)}s, " +
                "${(System.currentTimeMillis() - t0) / 1000}s")
        }
        try {
            java.io.File(root, "_clips.json").writeText(index.toString(), Charsets.UTF_8)
        } catch (t: Throwable) {
            Log.w(TAG, "写 _clips.json 失败: ${t.message}")
        }
    }

    /**
     * 出片前的「时间轴校准」。
     *
     * 素材的拍摄时间来自相册/文件系统，手机和手表的钟常差几十秒。差 10 秒
     * 就够让整条 HUD（心率、配速、里程）对不上画面，用户会以为算法错了。
     * 网页端一直有这条「对齐」滑块，App 端之前漏了，只能盲生成。
     *
     * 先问后端「这段素材落在哪次活动、从第几秒开始」，再给一个 ±120 秒的滑块。
     */
    private fun panelCalibrate(o: JSONObject) {
        val id = o.optString("id", "")
        if (id.isBlank()) return
        busy(true)
        thread {
            val p = apiCall("panel_plan", id)
            ui {
                busy(false)
                if (p.optBoolean("ok")) {
                    showCalibDialog(id, p)
                } else {
                    toast(p.optString("error", "这段素材对不上活动"))
                }
            }
        }
    }

    /**
     * 校准框：**带画面预览**。
     *
     * 只有「视频从轨迹第 19:25 开始」这种数字是没法判断对错的 —— 得看到画面
     * 里手表上的心率/里程，再让下面这行数字和它一致。所以：
     *
     *   上滑块「视频位置」→ 取那一帧贴出来（看表）
     *   下滑块「对齐偏移」→ 换 HUD 的数字（心率/配速/用时/里程）
     *
     * 轨迹序列由 `panel_plan` 一次性发过来（1Hz），插值在本地做，拖动才不会卡。
     */
    private fun showCalibDialog(clipId: String, plan: JSONObject) {
        val path = plan.optString("path", "")
        val segA = plan.optDouble("segA", 0.0)
        val title = plan.optString("title", "跑步")
        val dateLabel = plan.optString("dateLabel", "")
        val shot = plan.optString("shotLabel", "")
        val totalDur = plan.optDouble("totalDur", 0.0)
        val clipDur = plan.optDouble("clipDur", 0.0).coerceAtLeast(1.0)
        val approx = plan.optBoolean("approx", false)
        val gap = plan.optDouble("segGap", 0.0)
        val rot = plan.optJSONObject("clip")?.optInt("rotate", 0) ?: 0
        val ser = plan.optJSONObject("series")
        val ts = dblArr(ser, "t")
        val ds = dblArr(ser, "d")
        val hs = dblArr(ser, "hr")
        val cs = dblArr(ser, "cad")

        var offset = 0.0
        var pos = 0.0

        fun hms(v: Double): String {
            val t = v.coerceAtLeast(0.0).toInt()
            return String.format(Locale.US, "%d:%02d", t / 60, t % 60)
        }

        /** 第一个 ts[i] <= t 的下标（二分），没有就 0。 */
        fun idxAt(t: Double): Int {
            if (ts.isEmpty()) return 0
            var lo = 0
            var hi = ts.size - 1
            if (t <= ts[0]) return 0
            if (t >= ts[hi]) return hi
            while (hi - lo > 1) {
                val m = (lo + hi) / 2
                if (ts[m] <= t) lo = m else hi = m
            }
            return lo
        }

        /** 1Hz 序列线性插值；返回 [距离(米), 心率, 配速(秒每公里，-1=无), 步频]。 */
        fun sample(t: Double): DoubleArray {
            if (ts.isEmpty()) return doubleArrayOf(0.0, 0.0, -1.0, 0.0)
            val i = idxAt(t)
            val j = if (i > 0) i - 1 else 0
            val span = (ts[i] - ts[j]).let { if (it == 0.0) 1.0 else it }
            val f = ((t - ts[j]) / span).coerceIn(0.0, 1.0)
            val dist = ds.getOrElse(j) { 0.0 } + (ds.getOrElse(i) { 0.0 } - ds.getOrElse(j) { 0.0 }) * f
            val a = hs.getOrElse(j) { 0.0 }.toInt()
            val b = hs.getOrElse(i) { 0.0 }.toInt()
            val hr = when {
                a > 0 && b > 0 -> Math.round(a + (b - a) * f).toInt()
                b > 0 -> b
                else -> a
            }
            // 配速：向两侧各 15 秒取平均（和页面 `sample()` 一致）
            val ia = idxAt((t - 15).coerceAtLeast(0.0))
            val ib = idxAt((t + 15).coerceAtMost(ts.last()))
            val dd = ds.getOrElse(ib) { 0.0 } - ds.getOrElse(ia) { 0.0 }
            val dt = ts.getOrElse(ib) { 0.0 } - ts.getOrElse(ia) { 0.0 }
            val pace = if (dd > 20 && dt > 0) dt / (dd / 1000.0) else -1.0
            val ca = cs.getOrElse(j) { 0.0 }.toInt()
            val cb = cs.getOrElse(i) { 0.0 }.toInt()
            val cad = when {
                ca > 0 && cb > 0 -> Math.round(ca + (cb - ca) * f).toInt()
                cb > 0 -> cb
                else -> ca
            }
            return doubleArrayOf(dist, hr.toDouble(), pace, cad.toDouble())
        }

        fun paceTxt(p: Double): String {
            if (!p.isFinite() || p <= 0) return "—"
            val m = (p / 60).toInt()
            val sec = Math.round(p - m * 60).toInt()
            return String.format(Locale.US, "%d'%02d\"", m, sec)
        }

        val pad = dp(20)
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, dp(10), pad, dp(4))
        }
        box.addView(TextView(this).apply {
            text = if (dateLabel.isBlank()) title else "$title · $dateLabel"
            textSize = 12.5f
            setTextColor(0xFF9FB0C4.toInt())
        })

        // 画面：上面那块是「表盘」，用来和下面的数字对照
        val iv = ImageView(this).apply {
            scaleType = ImageView.ScaleType.FIT_CENTER
            background = android.graphics.drawable.GradientDrawable().apply {
                cornerRadius = dp(10).toFloat()
                setColor(0xFF12161B.toInt())
            }
            clipToOutline = true
        }
        box.addView(iv, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, dp(190)).apply {
            topMargin = dp(8)
        })

        val posLbl = TextView(this).apply {
            textSize = 12f
            setTextColor(0xFFE8F0FB.toInt())
            setPadding(0, dp(8), 0, 0)
        }
        box.addView(posLbl)
        val posSb = SeekBar(this).apply {
            max = (clipDur * 2).toInt().coerceAtLeast(2)   // 0.5 秒一步
            progress = 0
        }
        box.addView(posSb)

        val offLbl = TextView(this).apply {
            textSize = 12f
            setTextColor(0xFFE8F0FB.toInt())
            setPadding(0, dp(4), 0, 0)
        }
        box.addView(offLbl)
        val offSb = SeekBar(this).apply {
            max = 240                                      // -120..+120 秒
            progress = 120
        }
        box.addView(offSb)

        val valTxt = TextView(this).apply {
            textSize = 16f
            setTextColor(0xFF34D399.toInt())
            setPadding(0, dp(10), 0, 0)
        }
        box.addView(valTxt)
        val detail = TextView(this).apply {
            textSize = 11.5f
            setTextColor(0xFF7C8FA8.toInt())
            setPadding(0, dp(6), 0, 0)
        }
        box.addView(detail)

        val px = (resources.displayMetrics.widthPixels * 0.8f).toInt().coerceAtLeast(360)
        var token = 0
        fun loadFrame() {
            if (path.isBlank()) return
            token++
            val mine = token
            val at = (pos * 1000).toLong()
            thread {
                val b = try {
                    ClipMeta.frame(path, at, px, rot)
                } catch (t: Throwable) {
                    Log.w(TAG, "calib frame", t); null
                }
                ui { if (mine == token && b != null) iv.setImageBitmap(b) }
            }
        }

        fun refresh() {
            pos = posSb.progress / 2.0
            offset = (offSb.progress - 120).toDouble()
            posLbl.text = "视频第 " + String.format(Locale.US, "%.1f", pos) +
                " 秒（拖这里找画面里的表）"
            val sign = if (offset > 0) "+" else ""
            offLbl.text = "对齐 " + sign + offset.toInt() + " 秒（拖这里让下面的数字和表一致）"
            val actT = (segA + offset + pos).coerceAtLeast(0.0)
            val sv = sample(actT)
            val dist = sv[0]
            val hr = sv[1].toInt()
            val pace = sv[2]
            val cad = sv[3].toInt()
            val parts = ArrayList<String>(5)
            parts.add("用时 " + hms(actT))
            parts.add("配速 " + paceTxt(pace))
            if (hr > 0) parts.add("心率 " + hr)
            if (cad > 0) parts.add("步频 " + cad)
            parts.add(String.format(Locale.US, "%.2f km", dist / 1000.0))
            valTxt.text = parts.joinToString("  ·  ")
            detail.text = buildString {
                append("视频 ").append(clipDur.toInt()).append(" 秒")
                if (shot.isNotBlank()) append(" · 拍摄 ").append(shot)
                append("　轨迹总长 ").append(hms(totalDur))
                if (approx) append("\n⚠ 拍摄时间不在活动时段内，位置是估算的")
                else if (gap > 0) append("\n⚠ 与活动相差约 ").append(gap.toInt()).append(" 秒")
            }
        }

        posSb.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(bar: SeekBar?, progress: Int, fromUser: Boolean) {
                refresh()
            }
            override fun onStartTrackingTouch(bar: SeekBar?) {}
            override fun onStopTrackingTouch(bar: SeekBar?) {
                loadFrame()                       // 松手才取帧，拖动时不卡
            }
        })
        offSb.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(bar: SeekBar?, progress: Int, fromUser: Boolean) {
                refresh()
            }
            override fun onStartTrackingTouch(bar: SeekBar?) {}
            override fun onStopTrackingTouch(bar: SeekBar?) {}
        })
        refresh()
        // 打开就先把第一帧贴出来，别让人对着空框拖
        iv.postDelayed({ loadFrame() }, 120)

        ArkDialog(this)
            .setTitle("校准视频与轨迹")
            .setView(android.widget.ScrollView(this).apply { addView(box) })
            .setNegativeButton("取消", null)
            .setPositiveButton("开始生成") { _, _ ->
                startPanelExport(clipId, offset, plan)
            }
            .show()
    }

    private fun dblArr(o: JSONObject?, key: String): DoubleArray {
        val a = o?.optJSONArray(key) ?: return DoubleArray(0)
        return DoubleArray(a.length()) { a.optDouble(it, 0.0) }
    }

    /**
     * 素材页 → 「生成面板视频」：视频面板（HUD 叠加）出片。
     *
     * 和回放出片同一条管线，只换掉「视频帧从哪来」：
     *   `panel_html` 按拍摄时间匹配到活动 → 原生把这段素材**全幅**抽成
     *   `_frames/<run>/v/<k>.jpg` → 离屏 WebView 逐帧贴图 + 画 HUD →
     *   整幅 JPEG POST 回 `/__frame` → MediaCodec 编码 + 混原声。
     *
     * 为什么不让页面直接放 `<video>`：`seek` 之后 `drawImage` 常常还是上一帧，
     * 成片就是「HUD 流畅、画面卡顿」（网页端为此重做了三次）。视频帧交给原生
     * 解码器，帧率天然对齐。
     */
    private fun startPanelExport(clipId: String, offset: Double = 0.0,
                                 plan: JSONObject? = null,
                                 onFinish: (() -> Unit)? = null) {
        clipDialog?.dismiss()
        busy(true, 0)
        thread {
            // 12fps 就够：HUD 数据是 1Hz，只有进度头逐帧动。原来传 30，
            // 帧数直接乘 2.5 倍 —— 这是「12fps 不该这么慢」的主因之一。
            val r = apiCall("panel_html", "", clipId, 12, offset)
            if (!r.optBoolean("ok")) {
                ui {
                    busy(false)
                    toast(r.optString("error", "准备失败"))
                    onFinish?.invoke()
                }
                return@thread
            }
            val dir = java.io.File(r.optString("dir"))
            val hudCount = r.optInt("frames", 0)          // HUD 层数（12fps）
            val hudFps = r.optInt("fps", 12)
            val run = r.optString("run", "")
            val html = r.optString("html", "")
            val cl = r.optJSONObject("clip") ?: JSONObject()
            val src = cl.optString("path", "")
            if (hudCount < 2 || run.isBlank() || html.isBlank() || src.isBlank()) {
                ui {
                    busy(false)
                    toast("面板数据不完整，重试一次")
                    onFinish?.invoke()
                }
                return@thread
            }
            // 视频必须是**原片帧率**：之前按 HUD 的 12fps 抽帧，等于把视频也
            // 降成 12fps（用户：「hud 的帧率降了，怎么视频也降了」）。
            // 现在两者分开：视频按源 fps 抽、按源 fps 编，HUD 只做 12fps 的图层。
            val dur = r.optDouble("duration", 0.0)
            val vFps = MotionClips.fpsOf(src).coerceIn(10, 60)
            val vFrames = minOf(6000, maxOf(2, Math.round(dur * vFps).toInt()))
            val t0 = System.currentTimeMillis()
            // 长边跟成片一致：横版成片是 1920x1080，按 1080 抽会先缩一半再放大回去
            // （画面糊一层）。竖版本来就是 1080 宽，两者都取 max 即可。
            val outW = r.optInt("width", 1080).coerceAtLeast(2)
            val outH = r.optInt("height", 1920).coerceAtLeast(2)
            val info = MotionClips.extract(src, dir, vFps, vFrames, maxOf(outW, outH),
                cl.optInt("rotate", 0), cl.optInt("w", 0), cl.optInt("h", 0),
                prefix = "f_") { d, n ->
                // 逐帧 seek 抽 1000 帧要一两分钟，这段必须报进度，否则进度条
                // 一直不动，用户以为卡死了。
                ui {
                    busy(true, d * PANEL_PREPARE_PCT / max(1, n))
                }
            }
            Log.i(TAG, "panel clip frames ${info.n}/$vFrames @ ${info.w}x${info.h} " +
                "${vFps}fps, ${(System.currentTimeMillis() - t0) / 1000}s, run=$run")
            if (info.n < 2) {
                ui {
                    busy(false)
                    toast("素材抽帧失败，重新导入一次再试")
                    onFinish?.invoke()
                }
                return@thread
            }
            val hudPlan = plan ?: apiCall("panel_plan", clipId)
            val hud = if (hudPlan.optBoolean("ok", false)) {
                PanelHud(hudPlan).also { it.offset = offset }
            } else null
            Log.i(TAG, "panel out ${outW}x${outH} hud=${hud != null}, " +
                "track=${(hudPlan.optJSONArray("track") ?: org.json.JSONArray()).length()}, " +
                "hudFrames=$hudCount/$hudFps fps")
            ui {
                // 素材可能比记录短几十毫秒：以实际抽到的帧数为准
                startMotionView(run, minOf(vFrames, info.n), vFps, html,
                    r.optString("name", "视频面板"), "面板视频",
                    hud = hud, noPage = true, outW = outW, outH = outH,
                    commitClip = clipId, onFinish = onFinish)
            }
        }
    }

    /**
     * 离屏 WebView 加载动画页：页面自己逐帧 JPEG POST 到 /__frame。
     *
     * v42 之前是「等 720 帧全部写盘 → 才开始编码」两段串行，30 秒的片子要等
     * 两遍耗时。现在 WebView 一起就起编码线程，按帧号边收边编；帧齐立刻拆掉
     * WebView 释放内存（编码只读盘上的 JPEG，不再依赖它）。
     */
    private fun startMotionView(run: String, frames: Int, fps: Int,
                                htmlPath: String, title: String,
                                kind: String = "回放",
                                hud: PanelHud? = null,
                                noPage: Boolean = false,
                                outW: Int = 1080, outH: Int = 1920,
                                commitClip: String = "",
                                onFinish: (() -> Unit)? = null) {
        val name = htmlPath.substringAfterLast('/')
        val url = "http://127.0.0.1:$port/$name?export=1&total=$frames&fps=$fps&run=$run"
        // 面板出片不需要 WebView：HUD 由 PanelHud 在编码器里直接画，
        // 视频帧由原生抽好 —— 一张图都不用过浏览器。
        val view: WebView? = if (noPage) {
            null
        } else {
            WebView(this).apply {
                settings.javaScriptEnabled = true
                settings.textZoom = 100
            // 路线页要用 navigator.geolocation 取起点。WebView 默认关着它，
            // 而且真正弹系统授权框的是下面 onGeolocationPermissionsShowPrompt。
            settings.setGeolocationEnabled(true)
                // 离屏也必须挂进窗口才会真正渲染；软件层避免取不到内容
                setLayerType(View.LAYER_TYPE_SOFTWARE, null)
                translationY = 8000f
            }
        }
        if (view != null) pull.addView(view, FrameLayout.LayoutParams(outW, outH))

        val cancel = AtomicBoolean(false)
        val encoded = AtomicBoolean(false)
        val detached = AtomicBoolean(false)
        val rendered = AtomicBoolean(false)
        val renderDone = AtomicInteger(0)
        val encodeDone = AtomicInteger(0)
        val startedAt = System.currentTimeMillis()
        // 全流水线共享的「最后一次有进展」时刻：渲染侧帧数增长、编码侧每拿到
        // 一帧或编完一帧都会刷新它。慢机器只要还在推进就一直续期，不会超时。
        val lastProgressAt = AtomicLong(System.currentTimeMillis())
        val pctLock = Any()
        var lastPct = -1
        // 并行流水线的真实完成度 = 渲染与编码里**较慢**的那条。
        // v42 用 max(渲染 0~70, 编码 70~100)：编码编完第 0 帧就报 70，
        // 进度条瞬间假跳到 70%，之后渲染侧所有上报都被单调保护吞掉，
        // 只剩每 24~29 帧才涨 1% 的编码刻度。这里改成两条线程各报帧数，
        // 统一按 min(r, e) 换算，绝不虚高。
        // 面板出片没有 WebView（HUD 是原生画的），`renderDone` 永远是 0 ——
        // 取 min(render, encode) 会让进度条**一直停在 0%**，编码其实在跑。
        // 所以面板模式只看编码帧数，并且从抽帧让出的那段之后起算。
        val hudMode = hud != null
        fun report(force: Int? = null) {
            val done = if (hudMode) encodeDone.get()
                       else minOf(renderDone.get(), encodeDone.get())
            val raw = (done * 100L / max(1, frames)).toInt().coerceIn(0, 100)
            val v = force ?: if (hudMode) {
                PANEL_PREPARE_PCT + raw * (100 - PANEL_PREPARE_PCT) / 100
            } else raw
            val show = synchronized(pctLock) {
                if (v <= lastPct) -1 else {
                    lastPct = v
                    v
                }
            }
            if (show >= 0) {
                ui {
                    busy(true, show)   // 顶部细线跟着真实进度走
                }
                // 同时落一份到磁盘：「我的 → 产物文件」靠它显示进度条，
                // 用户切走、锁屏回来也还能看到「还在生成」。
                writeJob(run, title, show, "生成$kind")
                // 前台服务的通知也跟着走：用户切到别的 App 时，只有通知栏
                // 还能看到进度 —— 这同时也是进程不被冻结的凭据。
                MotionService.update(this@MainActivity, show, "生成$kind")
            }
        }
        fun detach() {
            if (!detached.compareAndSet(false, true)) return
            ui {
                if (view != null) try {
                    pull.removeView(view)
                } catch (t: Throwable) {
                    Log.w(TAG, "remove motion view", t)
                }
                view?.destroy()
            }
        }
        // 前台服务保活：不挂这个，切到后台/锁屏后进程会被冻结，
        // 逐帧渲染跟着停，用户看到的就是「必须停在进度条这一页」。
        MotionService.start(this@MainActivity, "生成$kind")
        report()
        if (view != null) view.loadUrl(url)

        // 只管显示、诊断与兜底取消，不再决定什么时候开始编码
        thread {
            var lastFrames = -1
            var loggedPre = ""
            while (!encoded.get() && !cancel.get()) {
                Thread.sleep(700)
                // 离屏 WebView 被判定不可见时，浏览器会把 JS 定时器节流到
                // 一分钟一次，逐帧导出就表现为「卡住不动、手指一搓才继续」。
                // 每轮踢一下定时器，让页面侧的时间推进不被冻住。
                try {
                    if (!detached.get()) view?.resumeTimers()
                } catch (t: Throwable) {
                    Log.w(TAG, "resumeTimers", t)
                }
                val st = apiCall("motion_status", run)
                val n = st.optInt("frames")
                // 每段视频的预抽帧结果：真机上能确认走的是新路径、
                // 抽到多少格真正有画面（lit=0 就说明视频解码有问题）
                st.optJSONObject("diag")?.optJSONObject("preload")?.let { p ->
                    val key = "${p.optString("name")}/${p.optInt("n")}/${p.optInt("lit")}"
                    if (key != loggedPre) {
                        loggedPre = key
                        Log.i(TAG, "motion preload: ${p.optString("name")} " +
                            "${p.optInt("lit")}/${p.optInt("n")} frames " +
                            "@${p.optDouble("fps")}fps " +
                            "${p.optInt("w")}x${p.optInt("h")}")
                    }
                }
                if (n > lastFrames) {
                    lastFrames = n
                    lastProgressAt.set(System.currentTimeMillis())
                }
                renderDone.set(n)
                report()
                if (n >= frames && n > 0) {
                    if (rendered.compareAndSet(false, true)) {
                        Log.i(TAG, "motion render done: " +
                            "${(System.currentTimeMillis() - startedAt) / 1000}s, " +
                            "$n frames")
                    }
                    detach()
                }
                // 慢但持续推进时 lastProgressAt 一直被刷新，这里永远不触发。
                // 只有连续 grace 分钟一帧都没动，才判定页面/编码器真的卡死。
                // 诊断也放到卡死时才判：旧版「30 秒还没 0 帧」会把加载慢的
                // WebView 误杀（而且 diag 是空对象，那个分支其实从来没命中）。
                val grace = if (lastFrames > 0) MOTION_STALL_MS
                            else MOTION_FIRST_FRAME_MS
                if (System.currentTimeMillis() - lastProgressAt.get() <= grace) continue
                val diag = st.optJSONObject("diag")
                val hasDiag = diag != null && diag.length() > 0
                val baseOk = diag?.optBoolean("base", true) ?: true
                val msg = when {
                    lastFrames <= 0 && !baseOk ->
                        "底图没能加载：先到「我的 → 地图底图」配置高德 Key，再试一次"
                    lastFrames <= 0 && !hasDiag ->
                        "播放页没有开始渲染（WebView 未就绪），请重试"
                    else -> "回放生成已停止：连续 ${grace / 60_000} 分钟没有新帧" +
                        "（已收 ${max(0, lastFrames)}/$frames 帧），请重试"
                }
                Log.w(TAG, "motion stalled: $msg, render=$n/$frames, " +
                    "encode=${encodeDone.get()}/$frames")
                cancel.set(true)
                apiCall("motion_cleanup", run)
                detach()
                clearJob(run)
                MotionService.stop(this@MainActivity)
                ui { busy(false); toast(msg) }
                break
            }
        }

        // 编码线程：与 WebView 渲染并行
        thread {
            val ok = encodeMotion(run, fps, title, frames, cancel, startedAt,
                lastProgressAt,
                { done ->
                    encodeDone.set(done)
                    if (done > 0) lastProgressAt.set(System.currentTimeMillis())
                    report()
                }, { detach() }, hud = hud, outW = outW, outH = outH,
                commitClip = commitClip)
            encoded.set(true)
            if (ok) report(100)   // 只有成功才强制到 100%，超时后别显示满格
            detach()
            clearJob(run)
            // 收掉前台服务：通知消失，进程回到正常优先级
            MotionService.stop(this@MainActivity)
            // 统一收尾：成功、失败、诊断取消还是超时，都得把进度线收掉
            ui {
                busy(false)
                // 生成完成的提示由 encodeMotion 给（带耗时与编码方式）；
                // 这里只负责一件事：人在产物页时把列表刷出来。
                if (ok && web.url?.contains("/files") == true) reload()
                onFinish?.invoke()
            }
        }
    }

    /**
     * 把回放生成进度写到 `output/_progress/<run>.json`。
     *
     * 为什么落盘而不是只在内存：生成要跑几分钟，用户会切 tab、锁屏、去翻别的页面。
     * 「我的 → 产物文件」每 2 秒拉一次 `/__progress`，读的就是这些文件，
     * 所以切走再回来仍然能看到「还在生成 42%」。
     */
    private fun writeJob(run: String, name: String, pct: Int, stage: String) {
        try {
            val d = File(filesDir, "output/_progress").apply { mkdirs() }
            val obj = JSONObject()
                .put("run", run)
                .put("name", name)
                .put("pct", pct)
                .put("stage", stage)
                .put("at", System.currentTimeMillis())
            File(d, "$run.json").writeText(obj.toString(), Charsets.UTF_8)
        } catch (t: Throwable) {
            Log.w(TAG, "write job progress failed", t)
        }
    }

    private fun clearJob(run: String) {
        try {
            File(File(filesDir, "output/_progress"), "$run.json").delete()
        } catch (t: Throwable) {
            Log.w(TAG, "clear job progress failed", t)
        }
    }

    /** 等第 i 帧落盘。服务端用 .tmp + os.replace 原子改名，文件出现即完整。
     *  超时看的是**整条流水线的心跳**，不是这一帧等了多久：渲染慢时每帧可能
     *  要好几秒甚至几十秒，旧版固定 120 秒死线会在正常推进中把编码器掐断。 */
    private fun awaitFrame(dir: File, i: Int, cancel: AtomicBoolean,
                           lastProgressAt: AtomicLong): File? {
        val f = File(dir, String.format(Locale.US, "f_%05d.jpg", i))
        while (!cancel.get()) {
            if (f.isFile && f.length() > 1024) {
                lastProgressAt.set(System.currentTimeMillis())
                return f
            }
            if (System.currentTimeMillis() - lastProgressAt.get() >
                MOTION_STALL_MS) return null
            Thread.sleep(12)
        }
        return null
    }

    private fun encodeMotion(run: String, fps: Int, title: String, total: Int,
                             cancel: AtomicBoolean, startedAt: Long,
                             lastProgressAt: AtomicLong,
                             report: (Int) -> Unit, detach: () -> Unit,
                             hud: PanelHud? = null,
                             outW: Int = 1080, outH: Int = 1920,
                             commitClip: String = ""): Boolean {
        val st = apiCall("motion_status", run)
        val dir = File(st.optString("dir"))
        // 页面是先 POST 时间轴、再推第 0 帧。等到时间轴和首帧都在，
        // 音频清单就一定是齐的，不会出现「编完了才发现没混音」。
        // 不再自带 60 秒死线：首帧慢交给监督线程按「零进展」统一判定，
        // 也由它给出具体原因，这里只管等 cancel。
        var ready = false
        while (!cancel.get()) {
            if (File(dir, "_timeline.json").isFile && File(dir, "f_00000.jpg").isFile) {
                ready = true
                break
            }
            // 监督线程万一挂了，这里也不能无限空转。门槛必须比它的
            // FIRST_FRAME + STALL 更宽，保证正常情况下先由监督线程给出原因。
            if (System.currentTimeMillis() - lastProgressAt.get() >
                MOTION_FIRST_FRAME_MS + MOTION_STALL_MS) break
            Thread.sleep(200)
        }
        if (!ready || cancel.get()) {
            // cancel=true 说明监督线程已经弹过具体诊断，别重复弹
            if (!cancel.get()) ui { toast("没有收到帧，回放生成失败，请重试") }
            return false
        }
        val out = File(File(filesDir, "output"),
            "motion-" + SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(Date()) + ".mp4")
        // 时间轴落在帧目录里，cleanup 会连它一起删，所以先取再编码。
        // 取不到（没视频素材 / 老页面没回传）就是空列表，编码器退回无声。
        val ar = apiCall("motion_audio", run)
        val segments = ArrayList<MotionAudio.Segment>()
        val rows = ar.optJSONArray("items")
        if (rows != null) {
            for (i in 0 until rows.length()) {
                val o = rows.optJSONObject(i) ?: continue
                val f = o.optString("file", "")
                if (f.isNotEmpty()) {
                    segments.add(MotionAudio.Segment(
                        f, o.optDouble("at", 0.0), o.optDouble("dur", 0.0)))
                }
            }
        }
        val r = MotionEncoder.encode(
            dir, out, outW, outH, fps, segments,
            frameCount = total,
            frameAt = MotionEncoder.FrameAt { i ->
                awaitFrame(dir, i, cancel, lastProgressAt)
            },
            hud = hud,
            cancelled = { cancel.get() },
            onProgress = report)
        apiCall("motion_cleanup", run)
        if (cancel.get()) return false   // 监督线程已经弹过具体原因
        // 面板成片登记成**素材**，并把原素材的拍摄时间继承过来（同时写回
        // mvhd）。这样它带着原来的拍摄时刻进素材库，回放按时间对齐就能把
        // 它插回原位；原片标成「已被顶替」，回放不再并排播两遍。
        if (r.ok && commitClip.isNotEmpty()) {
            val c = apiCall("panel_commit", out.absolutePath, commitClip)
            if (c.optBoolean("ok")) {
                Log.i(TAG, "panel commit: id=${c.optString("id")} " +
                    "t=${c.optLong("t_utc")} src=${c.optString("t_source")}")
            } else {
                Log.w(TAG, "panel commit failed: ${c.optString("error")}")
            }
        }
        detach()
        val seconds = (System.currentTimeMillis() - startedAt) / 1000
        Log.i(TAG, "motion export done: ${seconds}s, ${r.via} ${r.width}x${r.height}, " +
            "ok=${r.ok}, audio=${r.audioSegments}, frames=$total, msg=${r.message}")
        ui {
            busy(false)
            if (!r.ok) {
                toast("编码失败：${r.message}")
                return@ui
            }
            val uri = saveVideoToGallery(out)
            if (uri == null) {
                toast("回放已生成，但写不进相册：${out.name}")
                return@ui
            }
            val tail = if (r.audioSegments > 0)
                "（含 ${r.audioSegments} 段素材原声）" else ""
            toast("回放已存相册 · ${seconds}s · ${r.via} 编码$tail")
            // 不再自动弹分享面板：生成已经改成后台任务，这几分钟里用户很可能
            // 切到了别的页面，突然盖一层分享面板等于打断。要分享去相册，
            // 或到「我的 → 产物文件」找到这个 mp4。
        }
        return r.ok && !cancel.get()     // 只有真的成了才把进度推到 100%
    }

    private fun saveVideoToGallery(f: File): Uri? = try {
        val values = ContentValues().apply {
            put(MediaStore.Video.Media.DISPLAY_NAME, f.name)
            put(MediaStore.Video.Media.MIME_TYPE, "video/mp4")
            put(MediaStore.Video.Media.RELATIVE_PATH,
                Environment.DIRECTORY_MOVIES + "/GarminCoach")
        }
        val uri = contentResolver.insert(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, values)
        if (uri == null) null else {
            contentResolver.openOutputStream(uri)?.use { out ->
                f.inputStream().use { it.copyTo(out) }
            }
            uri
        }
    } catch (t: Throwable) {
        Log.e(TAG, "save video", t)
        null
    }

    private fun shareVideo(uri: Uri, title: String) {
        val i = Intent(Intent.ACTION_SEND).apply {
            type = "video/mp4"
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        startActivity(Intent.createChooser(i, title))
    }

    /**
     * 离屏 WebView 出图。原先直接把 API 的 height 当位图高度：density、
     * overview 缩放和父容器重测量一叠加，页面会被放大后按固定画布裁掉四边；
     * 而 1080×2250 这种非 9:16 长图又会被系统分享面板二次 centerCrop。
     *
     * 更隐蔽的一层：HTML 写死了 `width=1080,initial-scale=1` 的 viewport，
     * `useWideViewPort` 于是把布局视口设成 1080 CSS px，可控件本身只有
     * 1080 **物理像素**（≈360dp）。`initial-scale=1` 让 1 CSS px 摊到
     * density 个物理像素，整页按 2~4 倍画到画布之外，`draw(Canvas)` 只截到
     * 左上角一块——分享预览里就成了「只剩一角、数字特别大」。旧自校正拿
     * `window.innerWidth`（布局视口）当可视宽度，所以完全没发现这件事。
     *
     * 现在改成三段自校正，不再猜 density：
     *   1) load 前给 100/density 的初始缩放，尽量让 1 CSS px = 1 物理 px；
     *   2) 探针读 `visualViewport.width`，算出该给画布套的 transform scale(f)，
     *      把 1080 CSS px 的版心恰好铺满控件宽度（f = 可视 CSS 宽 / 画布宽）；
     *   3) 按内容真实高度加高 View，draw(Canvas) 后裁掉空白，再 contain
     *      收进 9:16，四周留同色安全带，防分享面板再做一次 centerCrop。
     * 成品恒为 exportW×exportH，且内容永远完整。
     */
    private fun renderToPng(
        url: String, w: Int, h: Int, prefix: String, shareTitle: String,
        exportW: Int, exportH: Int, bgHex: String, trimSrc: Boolean = true,
        tall: Boolean = false, scale: Int = 1, maxH: Int = 6000,
        fill: Boolean = false,
    ) {
        // `scale` 是超采样倍数：画布 CSS 尺寸不变，控件与 initialScale 一起放大，
        // 文字/SVG 按更大的栅格重绘（不是把小图放大）。月报 1080×1350 在长屏上
        // 全屏看会被放大近两倍，1 倍栅格就发虚，所以 Python 端给 render_scale=2。
        val k = scale.coerceIn(1, 3)
        val cw = w * k
        val ch = h * k
        val bg = try {
            Color.parseColor(bgHex)
        } catch (t: Throwable) {
            0xFF12161B.toInt()
        }
        val density = resources.displayMetrics.density.coerceAtLeast(1f)
        val view = WebView(this).apply {
            settings.javaScriptEnabled = true
            // 布局视口必须是 HTML 写死的 1080 CSS px，否则固定版心会重排。
            settings.useWideViewPort = true
            // overview 只在「内容比控件宽」时生效；这里布局视口宽恰好等于
            // 内容宽，它反而不缩，还会和下面的 initialScale 抢控制权。
            settings.loadWithOverviewMode = false
            // 系统字体缩放会撑破固定版心（主 WebView 也是这么设的）。
            settings.textZoom = 100
            // 路线页要用 navigator.geolocation 取起点。WebView 默认关着它，
            // 而且真正弹系统授权框的是下面 onGeolocationPermissionsShowPrompt。
            settings.setGeolocationEnabled(true)
            // 100% 时 1 CSS px = 1dp = density 个物理像素；降到 100/density
            // 就约等于 1 CSS px = 1 物理像素。探针还会实测并二次校正。
            setInitialScale((100.0 * k / density).roundToInt().coerceIn(10, 100))
            // 硬件加速下离屏 WebView 的 RenderNode 常画不进 Canvas，
            // 软件层才能让 draw(Canvas) 拿到完整内容，代价只是出图慢一点。
            setLayerType(View.LAYER_TYPE_SOFTWARE, null)
            setBackgroundColor(bg)
            // 放到屏幕外：必须挂进窗口才会真正布局和渲染，
            // 但 draw(canvas) 画的是它自己的内容，不受位移影响。
            translationY = 8000f
        }
        pull.addView(view, FrameLayout.LayoutParams(cw, ch))
        forceSize(view, cw, ch)

        var done = false
        var measured = false
        var probed = false
        // 父容器每次重测量都可能把高度改回去，截图前统一按这个值再钉一次。
        var targetH = ch

        fun cleanup(v: WebView) {
            busy(false)
            try {
                pull.removeView(v)
            } catch (t: Throwable) {
                Log.w(TAG, "remove render view", t)
            }
            v.destroy()
        }

        fun capture(v: WebView) {
            if (done) return
            done = true
            try {
                // 父容器可能重新测量过：截图前按自校正后的高度再钉一次尺寸。
                forceSize(v, v.width.coerceAtLeast(1), targetH)
                val vw = v.width.coerceAtLeast(1)
                val vh = v.height.coerceAtLeast(1)
                val raw = Bitmap.createBitmap(vw, vh, Bitmap.Config.ARGB_8888)
                v.draw(Canvas(raw))
                // 四边裁掉页面自带的底色留白（全部贴边）：页面 padding 经
                // contain 缩放后仍是成品最大的「边框」来源，只有先裁掉，
                // 内容才能贴着安全带排，四边只剩安全带和 contain 的微差。
                // 一图流画幅本来就是 9:16、页面 padding 就是设计留白，
                // 裁掉反而让上下被撑大，所以由 export_trim 决定裁不裁。
                val corners = if (trimSrc) contentBounds(raw, bg) else null
                if (trimSrc && corners == null) {
                    throw IllegalStateException("页面没有渲染出内容（整张都是底色）")
                }
                val left = if (corners != null) max(0, corners[0] - 2) else 0
                val top = if (corners != null) max(0, corners[1] - 2) else 0
                val right = if (corners != null) min(vw, corners[2] + 2) else vw
                val bottom = if (corners != null) min(vh, corners[3] + 2) else vh
                if (right - left < 64 || bottom - top < 64) {
                    throw IllegalStateException(
                        "内容区域过小（${right - left}x${bottom - top}），疑似没渲染完整")
                }
                val cropped = Bitmap.createBitmap(raw, left, top, right - left, bottom - top)
                // 长图由服务端按**里程**决定（≤10 km 一屏、>10 km 长图），这里不抢决策。
                // 只留一条兜底：内容比画框高出 35% 以上时仍然拉伸成长图 ——
                // 那说明服务端的判断明显不对（比如短距离但圈数极多），
                // 硬塞进 9:16 会把字缩到看不清。正常差值（几个百分点）交给 contain。
                val tallReal = !fill && (tall || cropped.height > (exportH * k * 1.35).toInt())
                if (tallReal != tall) {
                    Log.d(TAG, "auto tall: cropped=${cropped.height} frame=${exportH * k}")
                }
                // maxH 是 CSS px，按超采样倍数换成设备像素再比较
                val out = fitToFrame(cropped, exportW * k, exportH * k, bg,
                    tallReal, maxH * k, fill)
                Log.d(TAG, "render view=${vw}x${vh} " +
                    "crop=[$left,$top ${right - left}x${bottom - top}] " +
                    "out=${out.width}x${out.height} bg=$bgHex targetH=$targetH")
                if (prefix == "grid") {
                    // 九宫格：微信要的是 9 张独立图，不是一张 3240 的大图。
                    // 存一张大图用户还得自己裁九次——等于没做。
                    val uri = saveGrid(out, prefix)
                    shareImage(uri, shareTitle)
                    toast("九宫格已存相册（9 张）")
                } else {
                    val uri = saveToGallery(out, prefix)
                    shareImage(uri, shareTitle)
                    toast("原图已存相册/GarminCoach")
                }
            } catch (t: Throwable) {
                fatal("截图失败", t)
            } finally {
                cleanup(v)
            }
        }

        fun handleProbe(v: WebView, value: String?) {
            if (done || probed) return
            probed = true
            val raw = (value ?: "").trim().trim('"')
            val parts = raw.split("|")
            val cssW = parts.getOrNull(0)?.toIntOrNull() ?: 0
            val cssH = parts.getOrNull(1)?.toIntOrNull() ?: 0
            val innerW = parts.getOrNull(2)?.toIntOrNull() ?: 0
            val vvW = parts.getOrNull(4)?.toIntOrNull() ?: 0
            val dpr = parts.getOrNull(5)?.toDoubleOrNull() ?: 0.0
            val vw = v.width.coerceAtLeast(1)

            // innerWidth 是布局视口，不是「屏幕上能看见多少 CSS px」。
            // visualViewport.width 才和 draw(Canvas) 的真实缩放一一对应：
            // density=3 且 initial-scale=1 时它只有 360，而画布是 1080。
            val visibleCss = when {
                vvW > 0 -> vvW
                innerW > 0 -> innerW          // 旧探针：保守不缩放
                else -> (vw / density).roundToInt()
            }
            val f = if (cssW > 0 && visibleCss > 0)
                (visibleCss.toDouble() / cssW).coerceIn(0.1, 4.0) else 1.0
            // 归一之后内容高度 = cssH * vw / cssW，与 density、页面缩放无关。
            // fill 模式（满幅照片）不能多给余量：多出来的那 32px 会被当成底色
            // 留在成品最下边，变成一条黑边。
            val needed = if (cssW > 0)
                ceil(cssH * vw.toDouble() / cssW).toInt() + (if (fill) 0 else 32) else 0
            // 探针给的是**真实内容高度**：比初始画幅大就延展、小就收紧。
            // 以前只增不减，短活动就会带着一大片空白出图（页脚下面空一大块）。
            // fill（满幅照片）不动高度：画幅本身就是成品比例，改一像素都会露底。
            if (!fill) {
                if (needed > targetH) targetH = needed
                else if (needed > 400) targetH = needed
            }
            Log.d(TAG, "render probe='$raw' view=${vw}x${v.height} " +
                "visibleCss=$visibleCss f=$f needed=$needed dpr=$dpr")

            if (targetH > v.height + 2) {
                val lp = v.layoutParams ?: FrameLayout.LayoutParams(vw, targetH)
                lp.height = targetH
                v.layoutParams = lp
                forceSize(v, vw, targetH)
            }
            // 版本号 + 实测缩放系数只给调试包看：真机测试时一眼能确认装的是新包，
            // 也能把 ×0.xx 直接报回来对账。正式包里这是纯噪音，还显得没打磨。
            // 工程没开 buildConfig 特性（AGP 8 默认不生成），用 debuggable 标记判断。
            val debuggable =
                (applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
            if (debuggable) {
                val ver = try {
                    packageManager.getPackageInfo(packageName, 0).versionName ?: "?"
                } catch (t: Throwable) {
                    "?"
                }
                toast("$ver 出图缩放 ×" + String.format(Locale.US, "%.2f", f))
            }
            if (abs(f - 1.0) > 0.02) {
                // 画布比可视视口宽：套 transform 把版心缩进控件，等一帧再截。
                // 这一步是修复「分享预览只剩一角」的关键，绝不靠裁图补救。
                val js = "window.__gcFit ? window.__gcFit($f) : ''"
                v.evaluateJavascript(js) { _ ->
                    v.postVisualStateCallback(
                        EXPORT_FIT_FRAME_ID,
                        object : WebView.VisualStateCallback() {
                            override fun onComplete(requestId: Long) { capture(v) }
                        },
                    )
                    // 离屏 WebView 某些版本不回调 VisualStateCallback，定时兜底。
                    v.postDelayed({ capture(v) }, 700)
                }
            } else {
                v.post { capture(v) }
            }
        }

        fun measure(v: WebView) {
            if (done || measured) return
            measured = true
            var answered = false
            try {
                v.evaluateJavascript(EXPORT_PROBE_JS) { value ->
                    answered = true
                    handleProbe(v, value)
                }
            } catch (t: Throwable) {
                Log.w(TAG, "probe failed", t)
                answered = true
                handleProbe(v, null)
            }
            // 探针回调丢了也得出图：按兜底尺寸截，最终仍归一到 9:16。
            v.postDelayed({ if (!answered && !done) handleProbe(v, null) }, 1500)
        }

        view.webViewClient = object : WebViewClient() {
            override fun onPageFinished(v: WebView, u: String) {
                // 首帧真正画完再量，autofit 脚本和字体此时才生效。
                v.postVisualStateCallback(
                    EXPORT_FRAME_ID,
                    object : WebView.VisualStateCallback() {
                        override fun onComplete(requestId: Long) { measure(v) }
                    },
                )
                // 离屏 WebView 某些版本不回调 VisualStateCallback，定时兜底。
                v.postDelayed({ measure(v) }, 900)
            }
        }
        // 页面加载不出来时别让进度圈一直转。
        view.postDelayed({
            if (!done) {
                done = true
                toast("生成图片超时，请重试")
                cleanup(view)
            }
        }, 10000)
        view.loadUrl(url)
    }

    /** 手工 measure/layout：addView 之后父容器会再测一次，截图前再钉一次尺寸。 */
    private fun forceSize(v: View, w: Int, h: Int) {
        v.measure(
            View.MeasureSpec.makeMeasureSpec(w, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(h, View.MeasureSpec.EXACTLY),
        )
        v.layout(0, 0, w, h)
    }

    /** 四边扫描内容边界 [l, t, r, b)：整行/整列都是底色的边缘才裁，绝不碰内容像素。 */
    private fun contentBounds(bmp: Bitmap, bg: Int): IntArray? {
        val w = bmp.width
        val h = bmp.height
        val px = IntArray(w * h)
        bmp.getPixels(px, 0, w, 0, 0, w, h)
        val br = Color.red(bg)
        val bgc = Color.green(bg)
        val bb = Color.blue(bg)
        fun isBg(c: Int) = abs(Color.red(c) - br) <= 6 &&
            abs(Color.green(c) - bgc) <= 6 && abs(Color.blue(c) - bb) <= 6
        var top = 0
        outer@ while (top < h) {
            var x = 0
            while (x < w) {
                if (!isBg(px[top * w + x])) break@outer
                x += 3
            }
            top++
        }
        if (top == h) return null
        var bottom = h
        outerBottom@ while (bottom > top) {
            var x = 0
            while (x < w) {
                if (!isBg(px[(bottom - 1) * w + x])) break@outerBottom
                x += 3
            }
            bottom--
        }
        var left = 0
        outerLeft@ while (left < w) {
            var y = top
            while (y < bottom) {
                if (!isBg(px[y * w + left])) break@outerLeft
                y += 3
            }
            left++
        }
        var right = w
        outerRight@ while (right > left) {
            var y = top
            while (y < bottom) {
                if (!isBg(px[y * w + right - 1])) break@outerRight
                y += 3
            }
            right--
        }
        return intArrayOf(left, top, right, bottom)
    }

    /**
     * contain 收进标准 9:16：只缩不裁。四周留一圈与卡片同色的安全带，
     * 因为各家分享面板的预览框未必是 9:16，centerCrop 时会先切掉边框，
     * 不会碰到日期、轨迹和表格。安全带与底色同色，肉眼看不出来。
     *
     * 安全带定为画幅高的 1.6%（1920 → 31px）：配合出图前的四边 trim
     * （裁掉页面自带底色留白，Kotlin 与桌面 pngutil.trim_bg 同一套规则），
     * 活动图与一图流的四边都只剩安全带和 contain 的微差 ≈ 2~3%。
     */
    /** 长图高度上限（见 fitToFrame）：1080×6000 = 26 MB，再长低端机 OOM。 */
    private val TALL_MAX_H = 6000

    /**
     * 收框。两种模式：
     *
     * * 默认（9:16 contain）：内容等比缩进 dw×dh，四周补同色安全带。一图流、
     *   赛季图用它——分享面板对 9:16 的预览最规整。
     * * `tall`（长图）：**宽度铺满 dw、高度按内容比例延展**，成品 1080×N 可以
     *   高出屏幕。分圈不再合并之后，十几圈收进 9:16 要缩到 60% 以下，字和柱状图
     *   全糊；宁可图变长、分享预览只露一截，也不把内容压小。
     */
    private fun fitToFrame(src: Bitmap, dw: Int, dh: Int, bg: Int,
                           tall: Boolean = false, maxH: Int = TALL_MAX_H,
                           fill: Boolean = false): Bitmap {
        if (tall) {
            // 按**宽度**定标：成品宽度恒为 dw（铺满手机屏），高度随内容延展。
            // 左右各留 24px 深色边——裁掉页面 padding 之后卡片是贴边的，
            // 一点不留会显得满：留窄边既不缩小内容，也还有呼吸。
            val pad = (dw * 0.022).roundToInt().coerceAtLeast(12)
            val boxW = (dw - 2 * pad).coerceAtLeast(1)
            var s = boxW.toDouble() / src.width
            var th = max(1, (src.height * s).roundToInt())
            if (maxH > 0 && th > maxH) {
                // 高度封顶、宽度随之收窄：1080×9000 的 ARGB 位图要 39 MB，
                // 低端机直接 OOM。上限由服务端按里程给（≤10km 一屏、>10km 放长）。
                s *= maxH.toDouble() / th
                th = maxH
            }
            val tw = max(1, (src.width * s).roundToInt())
            val scaled = if (tw == src.width && th == src.height) src
            else Bitmap.createScaledBitmap(src, tw, th, true)
            val out = Bitmap.createBitmap(dw, th, Bitmap.Config.ARGB_8888)
            out.eraseColor(bg)
            Canvas(out).drawBitmap(scaled, ((dw - tw) / 2).toFloat(), 0f, null)
            if (scaled !== src) scaled.recycle()
            return out
        }
        // fill 模式：满幅页面（照片海报）源图本来就和成品同比例，别再补安全边，
        // 补了就是成品四周一圈导出底色；直接等比铺满整幅。
        val pad = if (fill) 0 else max(12, (dh * 0.016).roundToInt())
        val boxW = (dw - 2 * pad).coerceAtLeast(1)
        val boxH = (dh - 2 * pad).coerceAtLeast(1)
        val s = min(boxW.toDouble() / src.width, boxH.toDouble() / src.height)
        val tw = max(1, (src.width * s).roundToInt())
        val th = max(1, (src.height * s).roundToInt())
        val scaled = if (tw == src.width && th == src.height) src
        else Bitmap.createScaledBitmap(src, tw, th, true)
        val out = Bitmap.createBitmap(dw, dh, Bitmap.Config.ARGB_8888)
        out.eraseColor(bg)
        Canvas(out).drawBitmap(scaled, (dw - tw) / 2f, (dh - th) / 2f, null)
        // 中间位图用完立刻回收：1080×1920 的 ARGB_8888 一张就是 8.3 MB，
        // 出图这一下同时存在原图 + 缩放图 + 成品，低端机容易顶到堆上限。
        if (scaled !== src) scaled.recycle()
        return out
    }

    /**
     * 把九宫格整图切成 9 张 1080×1080 存相册，返回第 1 张用于分享面板。
     * 用位图切而不是再渲染 9 个页面：已经是同一张画布，切出来像素完全一致。
     */
    private fun saveGrid(bmp: Bitmap, prefix: String): Uri {
        val cell = minOf(bmp.width, bmp.height) / 3
        var first: Uri? = null
        for (r in 0 until 3) {
            for (c in 0 until 3) {
                val part = Bitmap.createBitmap(bmp, c * cell, r * cell, cell, cell)
                val uri = saveToGallery(part, "$prefix-${r * 3 + c + 1}")
                if (first == null) first = uri
                part.recycle()
            }
        }
        return first ?: throw IllegalStateException("没切出图片")
    }

    private fun saveToGallery(bmp: Bitmap, prefix: String): Uri {
        val name = prefix + "-" +
            SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(Date()) + ".png"
        val values = ContentValues().apply {
            put(MediaStore.Images.Media.DISPLAY_NAME, name)
            put(MediaStore.Images.Media.MIME_TYPE, "image/png")
            put(
                MediaStore.Images.Media.RELATIVE_PATH,
                Environment.DIRECTORY_PICTURES + "/GarminCoach",
            )
        }
        val uri = contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
            ?: throw IllegalStateException("写不进相册")
        contentResolver.openOutputStream(uri).use { out ->
            if (out == null || !bmp.compress(Bitmap.CompressFormat.PNG, 100, out)) {
                throw IllegalStateException("压缩失败")
            }
        }
        return uri
    }

    private fun shareImage(uri: Uri, title: String) {
        val i = Intent(Intent.ACTION_SEND).apply {
            type = "image/png"
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        startActivity(Intent.createChooser(i, title))
    }

    // ------------------------------------------------------------ 小工具
    /** 系统文件选择器：规程 PDF、报名截图、补充说明都能选。 */
    private fun pickAttachment(slug: String?) {
        pendingAttachSlug = slug
        val i = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "*/*"
            putExtra(Intent.EXTRA_MIME_TYPES, arrayOf(
                "application/pdf", "image/*", "text/*",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
        }
        try {
            startActivityForResult(i, REQ_ATTACH)
        } catch (t: Throwable) {
            toast("打不开文件选择器：" + (t.message ?: t.javaClass.simpleName))
        }
    }

    /**
     * 把选中的文件传到赛事目录（走本机回环）。
     *
     * 文件名用 ContentResolver 查到的显示名：content:// 的 Uri 末段是个随机 id，
     * 直接拿来当文件名，用户就再也认不出哪份是规程、哪份是参赛号了。
     */
    private fun uploadAttachment(uri: Uri) {
        val name = run {
            try {
                contentResolver.query(uri, null, null, null, null)?.use { c ->
                    val i = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
                    if (i >= 0 && c.moveToFirst()) c.getString(i) else null
                }
            } catch (t: Throwable) {
                null
            }
        } ?: "附件"
        toast("正在上传 " + name + "…")
        thread {
            try {
                val bytes = contentResolver.openInputStream(uri)?.use { it.readBytes() }
                    ?: throw IllegalStateException("读不到文件内容")
                if (bytes.isEmpty()) throw IllegalStateException("这个文件是空的")
                if (bytes.size > 20 * 1024 * 1024)
                    throw IllegalStateException("文件超过 20 MB")
                val p = port
                if (p <= 0) throw IllegalStateException("本地服务还没起来，稍后再试")
                val q = java.net.URLEncoder.encode(name, "UTF-8")
                val s = java.net.URLEncoder.encode(pendingAttachSlug ?: "", "UTF-8")
                val c = java.net.URL(
                    "http://127.0.0.1:$p/__event/attach?slug=$s&name=$q").openConnection()
                        as java.net.HttpURLConnection
                c.requestMethod = "POST"
                c.doOutput = true
                c.connectTimeout = 20000
                c.readTimeout = 60000
                c.setRequestProperty("Content-Type", "application/octet-stream")
                c.setFixedLengthStreamingMode(bytes.size)
                // 不自动跟随 303：目的地带着 ok= 与 at=docs，跟随之后这些就丢了，
                // 页面刷新出来看不到「已添加附件」那条绿条
                c.instanceFollowRedirects = false
                c.outputStream.use { it.write(bytes) }
                val code = c.responseCode
                val loc = c.getHeaderField("Location")
                val txt = (if (code in 200..299) c.inputStream else c.errorStream)
                    ?.bufferedReader()?.use { it.readText() } ?: ""
                c.disconnect()
                ui {
                    if (code in 200..399 && loc != null) {
                        if (this::web.isInitialized) {
                            web.loadUrl("http://127.0.0.1:$p" + loc)
                        }
                    } else if (code in 200..399) {
                        if (this::web.isInitialized) {
                            web.loadUrl("http://127.0.0.1:$p/event")
                        }
                    } else {
                        val msg = try {
                            JSONObject(txt).optString("error", "上传失败")
                        } catch (t: Throwable) {
                            "上传失败（HTTP " + code + "）"
                        }
                        ArkDialog(this).setTitle("上传失败")
                            .setMessage(msg).setPositiveButton("好", null).show()
                    }
                }
            } catch (t: Throwable) {
                ui {
                    ArkDialog(this).setTitle("上传失败")
                        .setMessage(t.message ?: t.javaClass.simpleName)
                        .setPositiveButton("好", null).show()
                }
            }
        }
    }

    /**
     * 用系统应用打开本机服务上的附件（规程 PDF、参赛号截图）。
     *
     * 为什么不在 WebView 里直接点链接：Android WebView 没有 PDF 渲染器，
     * 点了只会白屏；而 127.0.0.1 属于「同源」，shouldOverrideUrlLoading
     * 也不会触发。交给系统后，浏览器 / PDF 阅读器 / 相册都能读这个地址。
     */
    private fun openLocalFile(rel: String) {
        val p = port
        if (p <= 0) {
            toast("本地服务还没起来，稍后再试")
            return
        }
        val path = if (rel.startsWith("/")) rel else "/" + rel
        try {
            startActivity(Intent(Intent.ACTION_VIEW,
                Uri.parse("http://127.0.0.1:" + p + path)))
        } catch (t: Throwable) {
            toast("没有能打开它的应用：" + (t.message ?: t.javaClass.simpleName))
        }
    }

    // ------------------------------------------------------ 高德地图直达
    /**
     * 用 androidamap:// 直接拉起高德 App，不再绕 uri.amap.com 网页。
     *
     * 网页 URI 的 callnative=1 要先由浏览器打开高德 H5、再由 H5 唤起 App，
     * 国产 ROM / 浏览器常把这一跳拦掉，用户看到的就是「打开网页」。
     * payload 形如 `经度,纬度,URL编码的名称`，坐标已是 GCJ-02（dev=0）。
     * 没装高德时回退到原来的网页 URI，功能不至于丢。
     */
    private fun openAmap(payload: String, nav: Boolean) {
        val parts = payload.split(",", limit = 3)
        val lon = parts.getOrNull(0)?.toDoubleOrNull()
        val lat = parts.getOrNull(1)?.toDoubleOrNull()
        if (lon == null || lat == null) {
            toast("导航坐标无效")
            return
        }
        val poi = try {
            java.net.URLDecoder.decode(parts.getOrNull(2) ?: "", "UTF-8")
        } catch (t: Throwable) {
            ""
        }
        val encPoi = try {
            java.net.URLEncoder.encode(if (poi.isBlank()) "位置" else poi, "UTF-8")
        } catch (t: Throwable) {
            ""
        }
        // 官方文档：dev=0 表示传的是已加密（GCJ-02）坐标；style 虽被
        // 8.2.6 起的用户本地设置覆盖，仍属必填参数。
        val scheme = StringBuilder(
            if (nav) "androidamap://navi?" else "androidamap://viewMap?")
            .append("sourceApplication=RunnerCoach")
            .append("&poiname=").append(encPoi)
            .append("&lat=").append(lat)
            .append("&lon=").append(lon)
            .append("&dev=0")
        if (nav) scheme.append("&style=2")
        val amap = Intent(Intent.ACTION_VIEW, Uri.parse(scheme.toString())).apply {
            addCategory(Intent.CATEGORY_DEFAULT)
            setPackage(AMAP_PKG)
        }
        try {
            // Android 11+ 包可见性：Manifest 没声明 <queries> 的话，
            // resolveActivity 即使装了高德也返回 null。
            if (amap.resolveActivity(packageManager) != null) {
                startActivity(amap)
                return
            }
        } catch (t: Throwable) {
            Log.w(TAG, "高德地图不可用", t)
        }
        val web = if (nav)
            "https://uri.amap.com/navigation?to=$lon,$lat,$encPoi" +
                "&mode=car&coordinate=gaode&callnative=1&src=RunnerCoach"
        else
            "https://uri.amap.com/marker?position=$lon,$lat&name=$encPoi" +
                "&coordinate=gaode&callnative=1&src=RunnerCoach"
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(web)))
            toast("未安装高德地图，已打开网页版")
        } catch (t: Throwable) {
            toast("打不开地图：" + (t.message ?: t.javaClass.simpleName))
        }
    }

    // ------------------------------------------------------ CP 表截图识别
    /**
     * 选一张规程里的 CP 表截图，交给本地服务用大模型识别。
     *
     * 只做「从文件/相册选」：CP 表绝大多数是公众号截图、已经在相册里；
     * 纸质规程想拍就先拍再选，比再写一套拍照 + 临时文件的流程省事。
     */
    private fun askCpImage(slug: String) {
        pendingCpSlug = slug
        try {
            startActivityForResult(
                Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                    addCategory(Intent.CATEGORY_OPENABLE)
                    type = "image/*"
                },
                REQ_CP_IMG,
            )
        } catch (t: Throwable) {
            toast("打不开相册：${t.message}")
        }
    }

    /** 图片原样 POST 给 Python 侧识别；写盘与校验都在那边做。 */
    private fun importCpImage(uri: Uri) {
        val slug = pendingCpSlug.ifBlank {
            try {
                android.net.Uri.parse(web.url ?: "").getQueryParameter("slug") ?: ""
            } catch (t: Throwable) {
                ""
            }
        }
        toast("正在识别 CP 表…要十几秒")
        thread {
            try {
                val bytes = contentResolver.openInputStream(uri)?.use { it.readBytes() }
                    ?: throw IllegalStateException("读不到图片")
                if (bytes.isEmpty()) throw IllegalStateException("这张图是空的")
                if (bytes.size > 12 * 1024 * 1024)
                    throw IllegalStateException("图片超过 12 MB，先裁一下再传")
                val p = port
                if (p <= 0) throw IllegalStateException("本地服务还没起来，稍后再试")
                val mime = contentResolver.getType(uri) ?: "image/jpeg"
                val q = if (slug.isNotBlank())
                    "?slug=" + java.net.URLEncoder.encode(slug, "UTF-8") else ""
                val c = java.net.URL("http://127.0.0.1:$p/__event/cp_ocr$q")
                    .openConnection() as java.net.HttpURLConnection
                c.requestMethod = "POST"
                c.doOutput = true
                c.connectTimeout = 20000
                // 视觉请求慢：给足 2 分钟，别在模型还在读图时先超时
                c.readTimeout = 120000
                c.setRequestProperty("Content-Type", mime)
                c.setFixedLengthStreamingMode(bytes.size)
                c.outputStream.use { it.write(bytes) }
                val code = c.responseCode
                val txt = (if (code in 200..299) c.inputStream else c.errorStream)
                    ?.bufferedReader()?.use { it.readText() } ?: ""
                c.disconnect()
                val o = JSONObject(txt)
                ui {
                    // 用弹窗而不是 toast：识别要等十几秒，用户这期间多半在看别的；
                    // toast 一闪就没了，根本不知道成没成（用户反馈）。
                    if (o.optBoolean("ok")) {
                        ArkDialog(this@MainActivity)
                            .setTitle("识别完成")
                            .setMessage(
                                "认出 " + o.optInt("n") + " 个 CP，最远到 " +
                                    o.optDouble("km") + " km。\n\n" +
                                    "往下滑到「调整 → CP 表」核对每一行的里程与关门，" +
                                    "确认无误再点保存。"
                            )
                            .setPositiveButton("看看结果") { _, _ ->
                                if (this@MainActivity::web.isInitialized) web.reload()
                            }
                            .setNegativeButton("稍后", null)
                            .show()
                    } else {
                        ArkDialog(this@MainActivity)
                            .setTitle("识别失败")
                            .setMessage(o.optString("error", "识别失败，换个图再试"))
                            .setPositiveButton("好", null)
                            .show()
                    }
                }
            } catch (t: Throwable) {
                ui { toast("识别失败：" + (t.message ?: t.javaClass.simpleName)) }
            }
        }
    }

    // ------------------------------------------------------------ GPX 导入
    /**
     * 从 intent 里取 GPX 的 Uri。
     *
     * 支持三种入口：ACTION_VIEW（文件管理器「用其他应用打开」）、
     * ACTION_SEND（微信 / 浏览器「分享到」）、ACTION_EDIT（少数文件管理器）。
     * 不校验扩展名——有些来源只给 MIME，扩展名反而缺失；真正的内容合法性
     * 由 Python 侧的 GPX 解析器把关（解析失败会明确报错，不会写脏数据）。
     */
    private fun gpxFrom(it: Intent?): Uri? {
        if (it == null) return null
        return when (it.action) {
            Intent.ACTION_VIEW, Intent.ACTION_EDIT -> it.data
            Intent.ACTION_SEND -> {
                @Suppress("DEPRECATION")
                it.getParcelableExtra<Uri>(Intent.EXTRA_STREAM) ?: it.data
            }
            else -> null
        }
    }

    /** 系统文件选择器：只列 GPX / XML，避免在几千个文件里翻。 */
    private fun pickGpx() {
        val i = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            // 只列 GPX：标准 MIME 是 application/gpx+xml；不带 octet-stream 兜底，
            // 有些文件管理器会把 .gpx 报成它，去掉就一个文件都看不见了。
            // 至于 text/xml / application/xml 一律去掉——留着会把手机里
            // 所有 xml 都摆上来，等于没过滤。
            type = "*/*"
            putExtra(Intent.EXTRA_MIME_TYPES, arrayOf(
                "application/gpx+xml", "application/octet-stream"))
        }
        try {
            startActivityForResult(i, REQ_GPX)
        } catch (t: Throwable) {
            toast("打不开文件选择器：" + (t.message ?: t.javaClass.simpleName))
        }
    }

    /** 文件的显示名（选完核对扩展名用）。拿不到就返回空串。 */
    private fun pickName(uri: Uri): String = try {
        contentResolver.query(uri, null, null, null, null)?.use { c ->
            if (!c.moveToFirst()) "" else {
                val i = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
                if (i >= 0) c.getString(i) ?: "" else ""
            }
        } ?: ""
    } catch (t: Throwable) {
        ""
    }

    /**
     * 把 GPX 交给本地服务解析。
     *
     * 读 content:// 必须走 ContentResolver（不能当路径直接读），
     * 上传走回环 HTTP：Python 侧已经有解析器，两边共用一份逻辑，
     * 不做第二套 Kotlin 解析（否则数字会和桌面端对不上）。
     */
    private fun importGpx(uri: Uri) {
        // 必须是「当前正在看的这一场」。以前不带 slug，后端只能按日期取「下一场」，
        // 结果在 105K 页面导入的轨迹落到了 43K 的目录里（用户 2026-11-12 反馈）。
        val curSlug = try {
            android.net.Uri.parse(web.url ?: "").getQueryParameter("slug") ?: ""
        } catch (t: Throwable) {
            ""
        }
        // 文件选择器只能按 MIME 过滤，octet-stream 那一档什么都能混进来。
        // 这里按名字再拦一道：省一次上传、也省一句「解析失败」。
        val nm = pickName(uri)
        if (nm.isNotBlank()) {
            val low = nm.lowercase()
            if (!low.endsWith(".gpx") && !low.endsWith(".xml")) {
                toast("这不是 GPX 文件（$nm），请选 .gpx")
                return
            }
        }
        toast("正在读取 GPX…")
        thread {
            try {
                val bytes = contentResolver.openInputStream(uri)?.use { it.readBytes() }
                    ?: throw IllegalStateException("读不到文件内容")
                if (bytes.isEmpty()) throw IllegalStateException("这个文件是空的")
                if (bytes.size > 40 * 1024 * 1024)
                    throw IllegalStateException("文件超过 40 MB，不像 GPX")
                val p = port
                if (p <= 0) throw IllegalStateException("本地服务还没起来，稍后再试")
                val q = if (curSlug.isNotBlank())
                    "?slug=" + java.net.URLEncoder.encode(curSlug, "UTF-8") else ""
                val c = java.net.URL("http://127.0.0.1:$p/__event/gpx$q")
                    .openConnection() as java.net.HttpURLConnection
                c.requestMethod = "POST"
                c.doOutput = true
                c.connectTimeout = 20000
                c.readTimeout = 90000
                c.setRequestProperty("Content-Type", "application/gpx+xml")
                c.setFixedLengthStreamingMode(bytes.size)
                c.outputStream.use { it.write(bytes) }
                val code = c.responseCode
                val txt = (if (code in 200..299) c.inputStream else c.errorStream)
                    ?.bufferedReader()?.use { it.readText() } ?: ""
                c.disconnect()
                val o = JSONObject(txt)
                ui {
                    if (o.optBoolean("ok")) {
                        val off = if (o.optBoolean("ascent_off"))
                            "（与官方 +${o.optInt("official_ascent")} m 差 >10%，以官方为准）"
                        else ""
                        toast("已导入 ${o.optDouble("km")} km / +${o.optInt("ascent")} m$off")
                        if (this::web.isInitialized) {
                            // 跳回「刚导入的那一场」，不是按日期猜的下一场
                            val sl = o.optString("slug", "")
                            val go = if (sl.isNotBlank())
                                "/event?slug=" + java.net.URLEncoder.encode(sl, "UTF-8") +
                                    "&imported=1"
                            else "/event?imported=1"
                            web.loadUrl("http://127.0.0.1:$p$go")
                        }
                    } else {
                        ArkDialog(this).setTitle("导入失败")
                            .setMessage(o.optString("error", "未知错误"))
                            .setPositiveButton("好", null).show()
                    }
                }
            } catch (t: Throwable) {
                ui {
                    ArkDialog(this).setTitle("导入失败")
                        .setMessage(t.message ?: t.javaClass.simpleName)
                        .setPositiveButton("好", null).show()
                }
            }
        }
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    /**
     * 顶部进度线。`pct` 给了就走确定进度，没给就是跑马灯。
     *
     * 以前是居中大圆圈：出回放要几分钟，页面被盖住、点不动，看着像死机。
     * 现在它只占 6dp，用户该干嘛干嘛，进度靠「产物」页和顶部进度线看。
     */
    private fun busy(on: Boolean, pct: Int = -1) {
        if (!on) {
            bar.visibility = View.GONE
            bar.isIndeterminate = true
            nudgeHandler.removeCallbacks(nudge)
            return
        }
        bar.visibility = View.VISIBLE
        if (pct in 0..100) {
            bar.isIndeterminate = false
            bar.progress = pct
        } else {
            bar.isIndeterminate = true
        }
        // 生成期间定时戳一下页面：WebView 在空闲/不可见时会节流 JS 定时器，
        // 用户「不摸屏幕进度就不动」就是这么来的。页面没有 gcTick 时是空操作。
        nudgeHandler.removeCallbacks(nudge)
        nudgeHandler.postDelayed(nudge, 1200)
    }

    private val nudgeHandler = android.os.Handler(android.os.Looper.getMainLooper())
    private val nudge = object : Runnable {
        override fun run() {
            try {
                web.evaluateJavascript("window.gcTick&&window.gcTick()", null)
            } catch (_: Throwable) {
            }
            nudgeHandler.postDelayed(this, 1200)
        }
    }

    private fun toast(msg: String) {
        Toast.makeText(this, Lang.tr(msg) ?: msg, Toast.LENGTH_LONG).show()
    }

    private fun ui(block: () -> Unit) = runOnUiThread(block)

    // ------------------------------------------------------------ 系统日历提醒
    /**
     * 「到点通知」交给系统日历：不用常驻后台、不用精确闹钟权限，国产 ROM
     * 的电池优化也掐不掉日历自己的提醒。
     *
     * Python 侧 `calendar_list` 已经算好本地时间、提前分钟数和 uid，这里只做
     * 增删改：按 DESCRIPTION 里的 `#RunnerCoach rcuid=xxx` 找回自己建过的事件
     * （App 数据被清掉也不会留下一堆孤儿），清单里没有的就删掉——标「已订」、
     * 改期、删行程都会自然收敛，不需要两端各维护一份状态表。
     */
    private val CAL_UID_RE = Regex("rcuid=([A-Za-z0-9:]+)")
    private val CAL_AUTO_GAP = 2 * 60 * 1000L

    private fun calPrefs() = getSharedPreferences("runnercoach_calendar", MODE_PRIVATE)

    private fun hasCalendarPermission(): Boolean =
        checkSelfPermission(Manifest.permission.READ_CALENDAR) ==
            PackageManager.PERMISSION_GRANTED &&
        checkSelfPermission(Manifest.permission.WRITE_CALENDAR) ==
            PackageManager.PERMISSION_GRANTED

    private fun calAutoSyncDue(): Boolean =
        calPrefs().getBoolean("on", false) && hasCalendarPermission() &&
        System.currentTimeMillis() - calPrefs().getLong("last", 0L) > CAL_AUTO_GAP

    private fun showCalendarDialog() {
        val on = calPrefs().getBoolean("on", false)
        ArkDialog(this)
            .setTitle("系统日历提醒")
            .setMessage(
                "把「该订了」待办和已填好的航班 / 高铁 / 住宿写进系统日历，" +
                "由日历在到期时弹出通知，不用打开这个 App。\n\n" +
                "需要日历读写权限；事件写在你的默认日历里，描述带 " +
                "#RunnerCoach 标记。改期、填好行程、删行程后会自动同步，" +
                "手动删掉的事件下次同步会补回；如需彻底停止请点「关闭并删除提醒」。\n\n" +
                "当前状态：" + (if (on) "已开启" else "未开启"))
            .setPositiveButton("立即同步") { _, _ -> startCalendarSync(false) }
            .setNegativeButton("关闭并删除提醒") { _, _ -> disableCalendar() }
            .setNeutralButton("取消", null)
            .show()
    }

    private fun startCalendarSync(silent: Boolean) {
        if (!hasCalendarPermission()) {
            // 静默同步绝不弹权限框：用户没主动点，不该被系统弹窗打断
            if (silent) return
            requestPermissions(
                arrayOf(Manifest.permission.READ_CALENDAR,
                        Manifest.permission.WRITE_CALENDAR), REQ_CALENDAR)
            return
        }
        thread {
            val msg = try {
                syncCalendarEvents()
            } catch (t: Throwable) {
                Log.e(TAG, "calendar sync failed", t)
                "失败：写入日历时出错（" + (t.message ?: t.javaClass.simpleName) + "）"
            }
            if (silent) {
                Log.i(TAG, "calendar auto sync: $msg")
            } else {
                ui { showCalendarResult(msg) }
            }
        }
    }

    private fun showCalendarResult(msg: String) {
        ArkDialog(this)
            .setTitle(if (msg.startsWith("失败") || msg.startsWith("系统里"))
                          "日历同步没完成" else "日历同步完成")
            .setMessage(msg)
            .setPositiveButton("知道了", null)
            .show()
    }

    /** 找一个可写的日历：优先可见的，取权限最高的那个。国产 ROM 常只有本地日历。 */
    private fun writableCalendarId(): Long? {
        val cur = contentResolver.query(
            CalendarContract.Calendars.CONTENT_URI,
            arrayOf(CalendarContract.Calendars._ID,
                    CalendarContract.Calendars.CALENDAR_ACCESS_LEVEL,
                    CalendarContract.Calendars.VISIBLE),
            null, null, null) ?: return null
        var best: Long? = null
        var score = -1
        cur.use {
            val idC = it.getColumnIndex(CalendarContract.Calendars._ID)
            val lvC = it.getColumnIndex(CalendarContract.Calendars.CALENDAR_ACCESS_LEVEL)
            val vsC = it.getColumnIndex(CalendarContract.Calendars.VISIBLE)
            while (it.moveToNext()) {
                if (idC < 0 || lvC < 0 ||
                    it.getInt(lvC) < CalendarContract.Calendars.CAL_ACCESS_CONTRIBUTOR) continue
                val s = (if (vsC >= 0 && it.getInt(vsC) == 1) 2 else 0) +
                        (it.getInt(lvC) - CalendarContract.Calendars.CAL_ACCESS_CONTRIBUTOR)
                if (s > score) {
                    score = s
                    best = it.getLong(idC)
                }
            }
        }
        return best
    }

    /**
     * 已写过的事件 uid → eventId。查全表再本地过滤，不用 SQL LIKE：
     * 部分国产 ROM 的 CalendarProvider 对 selection 支持不全，查询失败比
     * 多读几百行描述严重得多；数据只在本机内存里过一遍，不外传。
     */
    private fun existingCalendarEvents(): Map<String, Long> {
        val out = HashMap<String, Long>()
        val cur = contentResolver.query(
            CalendarContract.Events.CONTENT_URI,
            arrayOf(CalendarContract.Events._ID, CalendarContract.Events.DESCRIPTION),
            null, null, null) ?: return out
        cur.use {
            val idC = it.getColumnIndex(CalendarContract.Events._ID)
            val dsC = it.getColumnIndex(CalendarContract.Events.DESCRIPTION)
            // 万一厂商裁掉了 DESCRIPTION，宁可整轮失败，也不能当成「没写过」
            // 把清单全插一遍——那会在用户日历里堆出一串重复事件。
            if (idC < 0 || dsC < 0) {
                throw IllegalStateException("日历 Provider 没返回描述列，已停止同步")
            }
            while (it.moveToNext()) {
                val desc = it.getString(dsC) ?: ""
                if (!desc.contains("#RunnerCoach")) continue
                val uid = CAL_UID_RE.find(desc)?.groupValues?.get(1) ?: continue
                out[uid] = it.getLong(idC)
            }
        }
        return out
    }

    /** 同步一遍。返回给对话框的结果文案，失败以「失败」开头。 */
    private fun syncCalendarEvents(): String {
        val r = apiCall("calendar_list")
        if (!r.optBoolean("ok", false)) {
            return "失败：读取提醒清单（" + r.optString("error") + "）"
        }
        val items = r.optJSONArray("items") ?: JSONArray()
        val calId = writableCalendarId()
            ?: return "系统里没有可写的日历，请先在日历 App 里建一个本地日历"
        val existing = existingCalendarEvents()
        val fmt = SimpleDateFormat("yyyy-MM-dd'T'HH:mm", Locale.US).apply {
            timeZone = TimeZone.getDefault()
        }
        val zone = TimeZone.getDefault().id
        var added = 0
        var updated = 0
        var removed = 0
        val keep = HashSet<String>()

        for (i in 0 until items.length()) {
            val it = items.optJSONObject(i) ?: continue
            val uid = it.optString("uid")
            val start = try {
                fmt.parse(it.optString("at"))?.time
            } catch (t: Throwable) {
                null
            }
            if (uid.isBlank() || start == null) continue
            keep.add(uid)
            val dur = max(1, it.optInt("duration", 30)) * 60_000L
            // 更新时不带 CALENDAR_ID：官方明确说事件建好后不该改日历归属
            val values = ContentValues().apply {
                put(CalendarContract.Events.TITLE, it.optString("title"))
                put(CalendarContract.Events.DESCRIPTION, it.optString("desc"))
                put(CalendarContract.Events.DTSTART, start)
                put(CalendarContract.Events.DTEND, start + dur)
                put(CalendarContract.Events.EVENT_TIMEZONE, zone)
                put(CalendarContract.Events.AVAILABILITY,
                    CalendarContract.Events.AVAILABILITY_FREE)
            }
            val old = existing[uid]
            val eventId: Long
            if (old != null) {
                contentResolver.update(
                    ContentUris.withAppendedId(CalendarContract.Events.CONTENT_URI, old),
                    values, null, null)
                eventId = old
                updated++
            } else {
                values.put(CalendarContract.Events.CALENDAR_ID, calId)
                val uri = contentResolver.insert(
                    CalendarContract.Events.CONTENT_URI, values)
                    ?: return "失败：日历没接受这条事件，换个日历再试"
                eventId = ContentUris.parseId(uri)
                added++
            }
            // 提醒先清后插：改了提前量不能把旧的那条留在日历里
            contentResolver.delete(
                CalendarContract.Reminders.CONTENT_URI,
                "${CalendarContract.Reminders.EVENT_ID}=?",
                arrayOf(eventId.toString()))
            val mins = it.optJSONArray("minutes") ?: JSONArray().put(0)
            for (j in 0 until mins.length()) {
                contentResolver.insert(
                    CalendarContract.Reminders.CONTENT_URI,
                    ContentValues().apply {
                        put(CalendarContract.Reminders.EVENT_ID, eventId)
                        put(CalendarContract.Reminders.MINUTES, mins.optInt(j, 0))
                        put(CalendarContract.Reminders.METHOD,
                            CalendarContract.Reminders.METHOD_ALERT)
                    })
            }
        }
        // 清单里没有的：已订、过期、改期、删掉行程——一律从日历移除
        for ((uid, id) in existing) {
            if (uid in keep) continue
            contentResolver.delete(
                ContentUris.withAppendedId(CalendarContract.Events.CONTENT_URI, id),
                null, null)
            contentResolver.delete(
                CalendarContract.Reminders.CONTENT_URI,
                "${CalendarContract.Reminders.EVENT_ID}=?",
                arrayOf(id.toString()))
            removed++
        }
        calPrefs().edit()
            .putBoolean("on", true)
            .putLong("last", System.currentTimeMillis())
            .apply()
        return ("已写入 $added 条、更新 $updated 条、清除 $removed 条。\n" +
                "到点由系统日历弹通知；部分机型还需在系统设置里允许日历通知。")
    }

    /** 关掉同步并把之前写的事件全部撤掉，不在用户日历里留垃圾。 */
    private fun disableCalendar() {
        calPrefs().edit().putBoolean("on", false).apply()
        if (!hasCalendarPermission()) {
            toast("已关闭日历同步")
            return
        }
        thread {
            var n = 0
            try {
                for ((_, id) in existingCalendarEvents()) {
                    contentResolver.delete(
                        ContentUris.withAppendedId(
                            CalendarContract.Events.CONTENT_URI, id), null, null)
                    n++
                }
            } catch (t: Throwable) {
                Log.e(TAG, "calendar clear failed", t)
            }
            val count = n
            ui { toast("已关闭日历同步，清除了 $count 条事件") }
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int, permissions: Array<out String>, grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_GEO) {
            // 网页还在等这个回调；无论允许与否都要回话，否则它一直挂着。
            val ok = grantResults.isNotEmpty() &&
                grantResults.all { it == PackageManager.PERMISSION_GRANTED }
            geoCallback?.invoke(geoOrigin, ok, false)
            geoCallback = null
            geoOrigin = null
            if (!ok) toast("没给定位权限：可以直接填坐标，或生成后拖地图上的圆点")
            return
        }
        if (requestCode != REQ_CALENDAR) return
        if (grantResults.isNotEmpty() &&
            grantResults.all { it == PackageManager.PERMISSION_GRANTED }) {
            startCalendarSync(false)
        } else {
            ArkDialog(this)
                .setTitle("需要日历权限")
                .setMessage(
                    "没有日历读写权限就写不进提醒。可以在 系统设置 → 应用 → " +
                    "RunnerCoach → 权限 里打开；不开也不影响 App 内的「该订了」清单。")
                .setPositiveButton("知道了", null)
                .show()
        }
    }

    /**
     * 唯一的一条 Python 调用通路。
     *
     * 参数走 JSON 数组，结果走 JSON 对象；Python 侧的 `call()` 负责把关，
     * 失败也返回 `{"ok": false, "error": ...}`，所以这里不用再判断别的。
     */
    private fun apiCall(name: String, vararg args: Any?): JSONObject = try {
        val payload = JSONArray().apply { args.forEach { put(it ?: JSONObject.NULL) } }
        JSONObject(api.callAttr("call", name, payload.toString()).toString())
    } catch (t: Throwable) {
        Log.e(TAG, "apiCall($name) failed", t)
        JSONObject().put("ok", false).put("error", t.message ?: t.javaClass.simpleName)
    }

    /**
     * 致命错误用对话框，不用 toast——toast 三秒就没了，
     * 用户截图时早消失，远程根本对不了账。
     */
    private fun fatal(scope: String, t: Throwable) =
        fatal(scope, t.message ?: t.javaClass.simpleName)

    private fun fatal(scope: String, detail: String) {
        Log.e(TAG, "$scope: $detail")
        ui {
            // 启动失败时立刻撤掉开屏，否则错误对话框被这层盖住，用户只看到图标。
            splash?.let { (it.parent as? ViewGroup)?.removeView(it) }
            splash = null
            splashGone = true
            ArkDialog(this)
                .setTitle(scope)
                .setMessage(detail)
                .setPositiveButton("知道了", null)
                .show()
        }
    }

    private companion object {
        const val TAG = "GarminCoach"

        /** 回放卡片素材帧率：必须与 motion.py 的 `CLIP_FPS` 一致。 */
        const val REEL_CLIP_FPS = 12
        /** 单段素材抽帧防呆上限：12fps × 120 秒（超过 2 分钟才降格率）。 */
        const val REEL_CLIP_FRAMES_MAX = REEL_CLIP_FPS * 120
        /** 清单里缺 `dur` 时的兜底格数（旧口径 8 秒素材）。 */
        const val REEL_CLIP_FRAMES_FALLBACK = 96

        /**
         * 回放导出的超时语义（v44）：**慢不是失败，卡死才是**。
         *
         * 旧版按「从点击起 12 分钟」一刀切：真机一帧要几秒时，进度还在走，
         * 到点却直接 cancel 并弹「回放生成超时，请重试」；用户重试又是同样的
         * 12 分钟，永远出不了片。现在只认「连续这么久没有任何新帧」：只要
         * 渲染帧数或编码帧数还在增长就一直续期，没有总时长上限。
         * 首帧前单独放宽，因为 WebView 要加载底图、照片和视频。
         */
        const val MOTION_STALL_MS = 5 * 60 * 1000L

        /**
         * 面板出片里「抽帧」占的进度份额。
         *
         * 抽帧是逐帧 seek，1000 帧要一两分钟，比编码还慢；编码只占后面一截。
         * 不给它一段进度，用户看到的就是「准备素材画面」+ 进度条 0% 干等，
         * 然后突然跳到编码（2026-11-30 报的）。
         */
        const val PANEL_PREPARE_PCT = 25
        const val MOTION_FIRST_FRAME_MS = 3 * 60 * 1000L

        /** 与 garmin_cn/privacy.py 的 MODES 一一对应，顺序不能改。 */
        val PRIVACY_MODES = arrayOf("none", "trim", "hide")
        val PRIVACY_LABELS = arrayOf<CharSequence>(
            "保留完整轨迹",
            "隐藏首尾各 200 米（推荐）",
            "隐藏整条轨迹和出发时间",
        )

        /** postVisualStateCallback 的请求号，非零即可，两个阶段各用一个。 */
        const val EXPORT_FRAME_ID = 77L
        const val EXPORT_FIT_FRAME_ID = 78L

        /** 相册选素材的请求号。 */
        const val REQ_VIDEO = 1001
        const val REQ_BUNDLE = 1002
        const val REQ_MEAL_PICK = 1003
        const val REQ_MEAL_SHOT = 1004
        /** GPX 必须让开 1003/1004（1.0.8 拍照识热量已占用） */
        const val REQ_GPX = 1005
        const val REQ_CP_IMG = 1006
        /** 赛事资料附件上传（PDF / 图片 / 文本）。
         *  别再复用 1006：CP 表识别也是 1006，onActivityResult 先判
         *  REQ_CP_IMG，附件会被当成 CP 表截图 POST 到 /__event/cp_ocr
         *  （1.3.0 实测：点「传附件」弹出「正在识别 CP 表…」）。 */
        const val REQ_ATTACH = 1009
        const val REQ_FILE_CHOOSER = 1007
        const val REQ_GEO = 1011   // 1008 已被 REQ_CALENDAR 占用
        /** 系统日历读写权限申请 */
        const val REQ_CALENDAR = 1008
        /** 通知权限（Android 13+）。没授权时通知会被系统静默丢弃，不报错。 */
        const val REQ_NOTIFY = 1010
        /** 高德地图包名：直接唤起导航要用，Android 11+ 还需在 Manifest 声明 <queries> */
        const val AMAP_PKG = "com.autonavi.minimap"

        /**
         * 读 HTML 里的导出探针；旧版 Python 没有探针时返回空串，走尺寸兜底。
         * 返回 "画布CSS宽|画布CSS高|innerWidth|scrollHeight|visualViewport.width|dpr"。
         */
        const val EXPORT_PROBE_JS =
            "window.__gcExportInfo ? window.__gcExportInfo() : ''"

        /** 从页面 `:root` 读皮肤 token，供原生壳跟随配色。 */
        const val NATIVE_THEME_JS = """
            (function(){
              var s = getComputedStyle(document.documentElement);
              var g = function(n){ return (s.getPropertyValue(n) || '').trim(); };
              return JSON.stringify({
                bg: g('--bg'), surface: g('--surface'), surface2: g('--surface-2'),
                ink: g('--ink'), ink2: g('--ink-2'), ink3: g('--ink-3'),
                brand: g('--brand'), brandInk: g('--brand-ink'),
                nativeTop: g('--native-top'), nativeBottom: g('--native-bottom'),
                nativeStatus: g('--native-status'), nativeNav: g('--native-nav'),
                nativeAccent: g('--native-accent'), chamfered: g('--native-chamfer')
              });
            })();
        """

        /** 注入到本机看板：给活动行加可点反馈，并把点击交给原生出图。 */
        const val BIND_JS = """
            (function(){
              if (window.__gcBound) return;
              window.__gcBound = true;
              var s = document.createElement('style');
              s.textContent = 'tr[data-aid]{cursor:pointer} tr[data-aid]:active{background:var(--brand-soft,rgba(37,99,235,.15))}';
              document.head.appendChild(s);
              document.addEventListener('click', function(e){
                var n = e.target;
                while (n && n !== document) {
                  if (n.tagName === 'TR' && n.getAttribute('data-aid')) {
                    if (window.GC) GC.activity(n.getAttribute('data-aid'));
                    return;
                  }
                  n = n.parentNode;
                }
              }, false);
            })();
        """
    }
}
