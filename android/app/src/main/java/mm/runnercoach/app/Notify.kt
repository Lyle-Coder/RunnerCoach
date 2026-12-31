package mm.runnercoach.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject

/**
 * 小组通知：有人评论你的动态、组里新建了赛事。
 *
 * 只由 [SyncJob] 在后台任务里调。**前台不发**——用户正盯着页面，
 * 这时候弹通知是噪音；页面自己会刷新。
 *
 * 为什么用系统 Notification 而不是 androidx 的 NotificationCompat
 * ------------------------------------------------------------
 * 依赖块是空的（见 build.gradle.kts），引 core 只为省几行兼容代码不值得。
 * 本项目 minSdk 29，`Notification.Builder(ctx, channelId)` 从 26 就有。
 *
 * 权限的坑
 * --------
 * Android 13 起 POST_NOTIFICATIONS 是运行时权限。没授权时 `notify()`
 * **不抛异常，只是静默丢弃**。所以「发了通知但看不到了」先查权限，
 * 别去查 Python 那边有没有产生 news。
 */
object Notify {
    const val CH = "group_news"
    /** 「刚跑完」单独一个渠道：用户可能想留运动提醒、但关掉小组消息。 */
    const val CH_RUN = "run_done"
    /**
     * 「今早练什么」单独一个渠道。
     *
     * 这是唯一一条**用户没要求、我们自己推的**通知，所以必须能被单独关掉：
     * 有人愿意看「跑完提醒」，但不想要每天早上被安排一次。
     */
    const val CH_COACH = "coach_today"
    private const val TAG = "Notify"

    /** 建渠道。幂等，重复建会被系统忽略。 */
    fun ensureChannel(ctx: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = ctx.getSystemService(NotificationManager::class.java) ?: return
        if (nm.getNotificationChannel(CH) != null) return
        nm.createNotificationChannel(
            NotificationChannel(CH, "小组动态", NotificationManager.IMPORTANCE_DEFAULT).apply {
                description = "有人评论你的动态、组里新建了赛事"
                setShowBadge(true)
            }
        )
    }

    /** 有权限才发。33 以下默认有。 */
    fun allowed(ctx: Context): Boolean =
        Build.VERSION.SDK_INT < 33 ||
            ctx.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED

    /**
     * 把 bg.catch_up() 给的 news 数组按组汇总成通知。
     *
     * **一个组一条**，不按事件一条一条弹：11 个人的组一天能攒出七八条，
     * 那样通知栏会被这一个 App 占满，用户第一次就会关掉通知。
     */
    fun emit(ctx: Context, arr: JSONArray) {
        if (arr.length() == 0) return
        val byGid = LinkedHashMap<Int, MutableList<JSONObject>>()
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val gid = o.optInt("gid")
            if (gid <= 0) continue
            byGid.getOrPut(gid) { mutableListOf() }.add(o)
        }
        for ((gid, items) in byGid) {
            val gname = items.first().optString("gname").ifBlank { "小组" }
            val text = if (items.size == 1) {
                one(items.first())
            } else {
                // 多条时先给总数，再补最新那条，点进去看全部
                items.size.toString() + " 条新消息 · " + one(items.first())
            }
            post(ctx, gid, gname, text)
        }
    }

    private fun one(o: JSONObject): String = when (o.optString("kind")) {
        "comment" -> {
            val who = o.optString("by")
            val t = o.optString("text")
            val pre = if (o.optBoolean("on_my_act")) "评论了你的动态"
            else "在你参与的动态下留言"
            if (t.isBlank()) who + " " + pre else who + " " + pre + "：" + t
        }
        "challenge" -> {
            val k = kindName(o.optString("ckind"))
            o.optString("by") + " 建了" + (if (k.isEmpty()) "" else k) +
                "赛事「" + o.optString("title") + "」"
        }
        // 队友今天的运动。三档：
        //   1) 服务端给了整句（`text`）就用它 —— 措辞改动不用等 APK；
        //   2) 否则按 sport 选动词：**骑行绝不能说成「跑了」**
        //      （2026-11-28 用户报的就是 130 km 骑行写成「今天跑了」）；
        //   3) 没距离（器械、室内）只说「完成了一次训练」，不写「0.0 km」。
        "act" -> {
            // `one()` 是表达式函数体，**不能用 `return`**（Kotlin 不允许），
            // 所以这里写成一个 if/else 表达式。
            val pre = o.optString("text")
            val km = o.optDouble("km", 0.0)
            val who = o.optString("by")
            val verb = when (o.optString("sport")) {
                "ride" -> "骑了"
                "walk" -> "徒步了"
                "run" -> "跑了"
                else -> ""
            }
            val kmTxt = String.format(java.util.Locale.US, "%.1f", km)
            if (pre.isNotBlank()) pre
            else if (verb.isEmpty()) {
                if (km > 0.05) who + " 今天运动了 " + kmTxt + " km"
                else who + " 今天完成了一次训练"
            } else if (km > 0.05) who + " 今天" + verb + " " + kmTxt + " km"
            else who + " 今天完成了一次训练"
        }
        else -> "有新的小组动态"
    }

    private fun kindName(k: String): String = when (k) {
        "distance" -> "里程"
        "acts" -> "次数"
        "elevation" -> "爬升"
        "explore" -> "探索"
        "speed" -> "配速"
        else -> ""
    }

    private fun post(ctx: Context, gid: Int, title: String, text: String) {
        if (!allowed(ctx)) {
            Log.i(TAG, "没有通知权限，丢掉一条组 $gid 的通知")
            return
        }
        ensureChannel(ctx)
        // 点通知直接进这个组。extra 由 MainActivity 读，port 还没起来时会先存着。
        val it = Intent(ctx, MainActivity::class.java).apply {
            putExtra("gid", gid)
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pi = PendingIntent.getActivity(
            ctx, gid, it,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = Notification.Builder(ctx, CH)
            .setSmallIcon(R.drawable.ic_tab_group)
            .setContentTitle(Lang.tr(title))
            .setContentText(Lang.tr(text))
            // 评论可能长，收起态截断、展开态给全文
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .setContentIntent(pi)
            .build()
        try {
            // 用 gid 当通知 id：同一个组只保留最新一条，不会堆成一列
            ctx.getSystemService(NotificationManager::class.java)?.notify(gid, n)
        } catch (t: Throwable) {
            Log.w(TAG, "通知发不出去", t)
        }
    }
    /**
     * 「刚跑完」：Health Connect 一出现新的运动会话就发一条。
     *
     * 和小组通知分两个渠道（[CH_RUN]）：运动提醒是用户主动要的，小组消息可能是
     * 被动接收的，混在一个渠道里关掉一个就会连另一个一起关。
     *
     * 固定用同一个通知 id：一次跑步只该有一条，反复唤醒不能变成刷屏。
     */
    fun emitRun(ctx: Context, km: Double, minutes: Long,
                paceSec: Int = 0, date: String = "") {
        if (!allowed(ctx)) {
            Log.i(TAG, "没有通知权限，丢掉一条跑完提醒")
            return
        }
        ensureRunChannel(ctx)
        val head = "刚跑完"
        val text = buildString {
            if (km > 0.05) append(String.format(java.util.Locale.CHINA, "%.2f km", km))
            if (minutes > 0) {
                if (isNotEmpty()) append(" · ")
                append(minutes).append(" 分钟")
            }
            // 配速是跑者第一眼想看的数：固定 Locale.US，免得某些区域把 ' 换成别的
            if (paceSec > 0) {
                if (isNotEmpty()) append(" · ")
                append(String.format(java.util.Locale.US, "%d'%02d\"",
                    paceSec / 60, paceSec % 60))
            }
            if (isEmpty()) append("点开查看")
        }
        // 点进去直接是那一天看板：那里有这次活动的逐条明细，
        // 比落在今日页再找一遍强。
        val it = Intent(ctx, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            if (date.isNotBlank()) putExtra("rc_view", date)
        }
        val pi = PendingIntent.getActivity(
            ctx, 9001, it,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = Notification.Builder(ctx, CH_RUN)
            .setSmallIcon(R.drawable.ic_tab_today)
            .setContentTitle(Lang.tr(head))
            .setContentText(Lang.tr(text))
            .setStyle(Notification.BigTextStyle()
                .bigText(if (date.isNotBlank()) text + " · 点开看这次的数据" else text))
            .setAutoCancel(true)
            .setContentIntent(pi)
            .build()
        val nm = ctx.getSystemService(NotificationManager::class.java) ?: return
        nm.notify(9001, n)
    }

    /**
     * 今早该练什么。一天最多一条，由 Python 侧判断（`bg._coach_notice`）。
     *
     * 为什么内容全在 Python：休息日不发、已经练过不发、没同步上不发，这三条
     * 判断要用到恢复度、课表、今天的活动记录，Kotlin 这边看不到。这边只负责
     * 「弹出来、点进去」。
     */
    fun emitCoach(ctx: Context, title: String, body: String, path: String = "") {
        if (title.isBlank()) return
        if (!allowed(ctx)) {
            Log.i(TAG, "没有通知权限，丢掉一条训练提醒")
            return
        }
        ensureCoachChannel(ctx)
        val it = Intent(ctx, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            // 年报送达这种带目的地的通知：点开直接进对应本地页面（/year 等）
            if (path.startsWith("/")) putExtra("rc_path", path)
        }
        // 固定 id：一天只有一条，不该堆成一列
        val pi = PendingIntent.getActivity(
            ctx, 9003, it,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = Notification.Builder(ctx, CH_COACH)
            .setSmallIcon(R.drawable.ic_tab_today)
            .setContentTitle(Lang.tr(title))
            .setContentText(Lang.tr(body))
            .setStyle(Notification.BigTextStyle().bigText(body))
            .setAutoCancel(true)
            .setContentIntent(pi)
            .build()
        try {
            ctx.getSystemService(NotificationManager::class.java)?.notify(9003, n)
        } catch (t: Throwable) {
            Log.w(TAG, "训练提醒发不出去", t)
        }
    }

    private fun ensureCoachChannel(ctx: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = ctx.getSystemService(NotificationManager::class.java) ?: return
        if (nm.getNotificationChannel(CH_COACH) != null) return
        nm.createNotificationChannel(
            NotificationChannel(CH_COACH, Lang.tr("今日训练").toString(), NotificationManager.IMPORTANCE_DEFAULT).apply {
                description = Lang.tr("早上告诉你今天该练什么，休息日不发").toString()
                setShowBadge(false)
            }
        )
    }

    private fun ensureRunChannel(ctx: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = ctx.getSystemService(NotificationManager::class.java) ?: return
        if (nm.getNotificationChannel(CH_RUN) != null) return
        nm.createNotificationChannel(
            NotificationChannel(CH_RUN, Lang.tr("跑完提醒").toString(), NotificationManager.IMPORTANCE_DEFAULT).apply {
                description = Lang.tr("手表同步到手机后，立刻告诉你这次跑了多少").toString()
                setShowBadge(false)
            }
        )
    }

    /**
     * 「我的」页那条「发一条测试通知」。
     *
     * 为什么需要它：跑完提醒要等后台真的跑一轮（15 分钟周期）才可能弹，
     * 用户没法验证「到底是没跑完、还是通知被系统关了」。点一下就能把
     * 「通知权限 + 渠道 + 弹得出来」这三件事一次验完。
     *
     * 返回是否真的发出去了（false = 权限被关，调用方要给出下一步指引）。
     */
    fun test(ctx: Context): Boolean {
        if (!allowed(ctx)) return false
        ensureRunChannel(ctx)
        val it = Intent(ctx, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pi = PendingIntent.getActivity(
            ctx, 9002, it,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = Notification.Builder(ctx, CH_RUN)
            .setSmallIcon(R.drawable.ic_tab_today)
            .setContentTitle(Lang.tr("提醒是通的"))
            .setContentText(Lang.tr("这条能弹出来，跑完就会这样提醒你"))
            .setStyle(Notification.BigTextStyle().bigText(
                "这条能弹出来，跑完就会这样提醒你。\n" +
                "只有「后台那一轮拉到了新活动」才会弹，所以最快 15 分钟一次。"))
            .setAutoCancel(true)
            .setContentIntent(pi)
            .build()
        val nm = ctx.getSystemService(NotificationManager::class.java) ?: return false
        nm.notify(9002, n)
        return true
    }

    /** 通知每一条现在能不能弹（权限 + 渠道），给「我的」页显示状态用。 */
    fun statusText(ctx: Context): String {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = ctx.getSystemService(NotificationManager::class.java)
            val ch = nm?.getNotificationChannel(CH_RUN)
            if (ch != null && ch.importance == NotificationManager.IMPORTANCE_NONE) {
                return "被关掉了：设置 → 通知 → RunnerCoach → 跑完提醒"
            }
        }
        return if (allowed(ctx)) "已开启" else "没有通知权限：设置 → 通知 → RunnerCoach"
    }

}
