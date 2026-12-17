package mm.runnercoach.app

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.os.Bundle
import android.util.Log
import android.widget.RemoteViews
import com.chaquo.python.Python
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.Executors
import kotlin.math.max
import kotlin.math.min

/**
 * 桌面小组件：把「辉光看板」画成一张深色图贴在桌面上。
 *
 * 取数走 Python（`appapi.widget_data`），绘制走原生 Canvas（见 WidgetRender）。
 * 图片不走 RemoteViews 的位图参数：那受 Binder 1MB 限制，560px 的图在
 * 1300px 的宽格子上会被拉糊。这里把高清 PNG 写进 filesDir，由
 * WidgetImageProvider 以 content:// 交给桌面 ImageView，格子多大就画多大。
 * 刷新周期 30 分钟（`updatePeriodMillis`），系统允许的最快值。
 */
class TodayWidget : AppWidgetProvider() {
    companion object {
        private const val TAG = "TodayWidget"
        private const val PREFS = "gc_widget"

        // ColorOS 在 App 更新后会拿默认尺寸覆盖 getAppWidgetOptions，
        // 用户拉伸过的格子会退回 2×4；把最后一次 resize 回调的尺寸存下来，
        // onUpdate 时优先用它，避免更新一次 App 就把宽格子画成窄条。
        private val OPT_KEYS = listOf(
            AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH to "minw",
            AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT to "minh",
            AppWidgetManager.OPTION_APPWIDGET_MAX_WIDTH to "maxw",
            AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT to "maxh",
        )

        private fun optKey(id: Int, name: String) = "opt_${id}_$name"

        private fun saveOptions(ctx: Context, id: Int, o: Bundle) {
            val e = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            OPT_KEYS.forEach { (key, name) ->
                val v = o.getInt(key, -1)
                if (v > 0) e.putInt(optKey(id, name), v)
            }
            e.apply()
        }

        private fun loadOptions(ctx: Context, id: Int): Bundle? {
            val sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            val minW = sp.getInt(optKey(id, "minw"), -1)
            val minH = sp.getInt(optKey(id, "minh"), -1)
            if (minW <= 0 || minH <= 0) return null
            return Bundle().apply {
                putInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH, minW)
                putInt(AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT, minH)
                val maxW = sp.getInt(optKey(id, "maxw"), -1)
                val maxH = sp.getInt(optKey(id, "maxh"), -1)
                if (maxW > 0) putInt(AppWidgetManager.OPTION_APPWIDGET_MAX_WIDTH, maxW)
                if (maxH > 0) putInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT, maxH)
            }
        }

        /** 系统 onUpdate 只有 10 秒，取数 + 绘制放到后台，用 goAsync 续命。 */
        private val pool = Executors.newSingleThreadExecutor()

        fun refreshAll(ctx: Context) {
            val mgr = AppWidgetManager.getInstance(ctx)
            val ids = mgr.getAppWidgetIds(ComponentName(ctx, TodayWidget::class.java))
            if (ids.isEmpty()) return
            val i = Intent(ctx, TodayWidget::class.java).apply {
                action = AppWidgetManager.ACTION_APPWIDGET_UPDATE
                putExtra(AppWidgetManager.EXTRA_APPWIDGET_IDS, ids)
            }
            ctx.sendBroadcast(i)
        }

        /**
         * 桌面包读取 content:// 需要授权。grantUriPermission 按包名给即可，
         * 这里把 HOME 应用和 ColorOS 常见桌面/负一屏都带上。
         */
        private fun grantImage(ctx: Context, uri: Uri) {
            val pkgs = mutableSetOf(
                "com.android.launcher",
                "com.oplus.launcher",
                "com.coloros.assistantscreen",
            )
            try {
                val home = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
                ctx.packageManager.queryIntentActivities(home, 0).forEach {
                    pkgs += it.activityInfo.packageName
                }
            } catch (t: Throwable) {
                Log.w(TAG, "home packages", t)
            }
            pkgs.forEach { pkg ->
                try {
                    ctx.grantUriPermission(pkg, uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
                } catch (t: Throwable) {
                    // 包不存在之类，忽略
                }
            }
        }
    }

    override fun onUpdate(ctx: Context, mgr: AppWidgetManager, ids: IntArray) {
        val pending = goAsync()
        pool.execute {
            try {
                ids.forEach { id -> update(ctx, mgr, id) }
            } catch (t: Throwable) {
                Log.w(TAG, "update", t)
            } finally {
                try {
                    pending.finish()
                } catch (t: Throwable) {
                }
            }
        }
    }

    override fun onAppWidgetOptionsChanged(
        ctx: Context, mgr: AppWidgetManager, id: Int, newOptions: Bundle,
    ) {
        // 用户拉伸了格子：尺寸变了就重画，内容密度跟着变
        val pending = goAsync()
        pool.execute {
            try {
                update(ctx, mgr, id, newOptions)
            } catch (t: Throwable) {
                Log.w(TAG, "resize", t)
            } finally {
                try {
                    pending.finish()
                } catch (t: Throwable) {
                }
            }
        }
    }

    override fun onDeleted(ctx: Context, appWidgetIds: IntArray) {
        val sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
        appWidgetIds.forEach { id ->
            OPT_KEYS.forEach { (_, name) -> sp.remove(optKey(id, name)) }
            try {
                File(ctx.filesDir, "widget_$id.png").delete()
            } catch (_: Throwable) {
            }
        }
        sp.apply()
    }

    private fun update(
        ctx: Context, mgr: AppWidgetManager, id: Int,
        opts: Bundle? = null,
    ) {
        val o = opts ?: loadOptions(ctx, id) ?: mgr.getAppWidgetOptions(id)
        if (opts != null) saveOptions(ctx, id, opts)
        // 当前格子就是 MIN 这一组；MAX 是「最多能拉到多大」，不是当前高度。
        val minW = o.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH, 140)
        val minH = o.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT, 280)
        val wDp = minW.coerceAtLeast(1)
        val hDp = minH.coerceAtLeast(1)

        val ratio = wDp.toFloat() / hDp
        // 逻辑画布长边统一按 840（与 WidgetRender.Size 的 840 基准一致），
        // 之前竖版/方形用 560 却仍沿用 840 基准的字号，导致文字放大 1.5 倍溢出卡片。
        // 输出分辨率仍按格子 dp×density 放大，最多 1400px。
        val designMax = 840f
        val designW: Float
        val designH: Float
        if (ratio >= 1f) {
            designW = designMax
            designH = designMax / ratio
        } else {
            designH = designMax
            designW = designMax * ratio
        }
        val size = WidgetRender.pick(designW.toInt(), designH.toInt())

        val density = ctx.resources.displayMetrics.density
        val viewW = (wDp * density).toInt().coerceAtLeast(1)
        val viewH = (hDp * density).toInt().coerceAtLeast(1)
        val outScale = min(1f, 1400f / max(viewW, viewH).toFloat())
        val outW = max(1, (viewW * outScale).toInt())
        val outH = max(1, (viewH * outScale).toInt())

        val data = loadData(ctx)
        val raw = try {
            WidgetRender.render(data, size, outW, outH, outW / designW)
        } catch (t: Throwable) {
            Log.w(TAG, "render", t)
            return
        }
        val file = File(ctx.filesDir, "widget_$id.png")
        val tmp = File(ctx.filesDir, "widget_$id.png.tmp")
        try {
            FileOutputStream(tmp).use { out ->
                raw.compress(Bitmap.CompressFormat.PNG, 100, out)
            }
            if (!tmp.renameTo(file)) {
                tmp.copyTo(file, overwrite = true)
                tmp.delete()
            }
        } catch (t: Throwable) {
            Log.w(TAG, "png", t)
            tmp.delete()
            raw.recycle()
            return
        }
        raw.recycle()

        // 加一个时间戳，确保桌面每次拿到的都是新 URI，不会读到旧缓存。
        val uri = Uri.parse(
            "content://${ctx.packageName}.widget/widget_$id.png?v=${System.currentTimeMillis()}",
        )
        grantImage(ctx, uri)

        val views = RemoteViews(ctx.packageName, R.layout.widget_card)
        views.setImageViewUri(R.id.widget_img, uri)

        // 点一下打开 App
        val open = ctx.packageManager.getLaunchIntentForPackage(ctx.packageName)
        if (open != null) {
            open.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
            views.setOnClickPendingIntent(
                R.id.widget_img,
                PendingIntent.getActivity(
                    ctx, id, open,
                    PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                ),
            )
        }
        try {
            mgr.updateAppWidget(id, views)
        } catch (t: Throwable) {
            Log.w(TAG, "updateAppWidget", t)
        }
    }

    /** Python 取数；失败返回空对象，绘制那边会显示「待同步」。 */
    private fun loadData(ctx: Context): JSONObject {
        return try {
            if (!Python.isStarted()) {
                return JSONObject().put("ok", false)
            }
            val mod = Python.getInstance().getModule("garmin_cn.appapi")
            val raw = mod.callAttr("widget_data").toString()
            JSONObject(raw)
        } catch (t: Throwable) {
            Log.w(TAG, "widget_data", t)
            JSONObject().put("ok", false)
        }
    }
}
