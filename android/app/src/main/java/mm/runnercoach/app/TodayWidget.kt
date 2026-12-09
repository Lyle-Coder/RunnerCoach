package mm.runnercoach.app

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.os.Bundle
import android.util.Log
import android.widget.RemoteViews
import com.chaquo.python.Python
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors

/**
 * 桌面小组件：把「辉光看板」画成透明底的图贴在桌面上。
 *
 * 取数走 Python（`appapi.widget_data`），绘制走原生 Canvas（见 WidgetRender），
 * 因为小组件没有 Activity 窗口，离屏 WebView 渲不出来。
 *
 * 三种规格由系统回调的 options 决定（2×4 / 3×4 / 4×4），改尺寸时重新画一张。
 * 刷新周期 30 分钟（`updatePeriodMillis`），这是系统允许的最快值。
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

    private fun update(
        ctx: Context, mgr: AppWidgetManager, id: Int,
        opts: Bundle? = null,
    ) {
        val o = opts ?: loadOptions(ctx, id) ?: mgr.getAppWidgetOptions(id)
        if (opts != null) saveOptions(ctx, id, opts)
        // 当前格子就是 MIN 这一组；MAX 是「最多能拉到多大」，不是当前
        // 高度。之前拿 MIN_WIDTH × MAX_HEIGHT 算，宽格子会被当成更高的
        // 比例，fitCenter 后左右留白。
        val minW = o.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH, 140)
        val minH = o.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT, 280)
        val w = minW.coerceAtLeast(1)
        val h = minH.coerceAtLeast(1)
        val size = WidgetRender.pick(w, h)
        // 画布也按桌面实际宽高比生成：比如 2×4 是 420×840，
        // ColorOS 报 193×274 时就画 591×840，不再用固定 630×840 留白。
        val ratio = w.toFloat() / h
        val pxW: Int
        val pxH: Int
        if (ratio >= 1f) {
            pxW = 840
            pxH = Math.max(1, Math.round(840f / ratio).toInt())
        } else {
            pxH = 840
            pxW = Math.max(1, Math.round(840f * ratio).toInt())
        }

        val views = RemoteViews(ctx.packageName, R.layout.widget_card)
        val raw = try {
            WidgetRender.render(loadData(ctx), size, pxW, pxH)
        } catch (t: Throwable) {
            Log.w(TAG, "render", t)
            // 画不出来也不能留白：退回上一次的图，没有就提示打开 App
            loadCached(ctx, size) ?: fallback(ctx, size)
        }
        // RemoteViews 走 Binder；840×840 的 ARGB 图接近 2.8 MB，部分 ROM
        // （OPPO/ColorOS 实测）会直接拒绝或让桌面只显示空白。缩到 448px
        // 以内再发，透明像素用 ARGB 保留，不能转 RGB_565（透明会变黑）。
        val bmp = fitForRemoteViews(raw)
        views.setImageViewBitmap(R.id.widget_img, bmp)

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
        saveCached(ctx, size, bmp)
    }

    private fun fitForRemoteViews(src: Bitmap): Bitmap {
        // 2×4 实机内容区约 496×928 px：448 会被放大两倍发虚，560 时
        // ARGB 约 650 KB，仍在 Binder 1 MB 内（ColorOS 实测可正常显示）。
        val maxSide = 560
        val scale = minOf(1.0, maxSide.toDouble() / maxOf(src.width, src.height))
        val w = Math.max(1, Math.round(src.width * scale).toInt())
        val h = Math.max(1, Math.round(src.height * scale).toInt())
        val scaled = if (w == src.width && h == src.height) src
        else Bitmap.createScaledBitmap(src, w, h, true)
        // copy 一定产生新对象；即使尺寸没变也走一次，确保 RemoteViews
        // 拿到的是普通软件位图，而不是可能的 hardware bitmap。
        val out = scaled.copy(Bitmap.Config.ARGB_8888, false) ?: scaled
        if (scaled !== src) src.recycle()
        if (out !== scaled) scaled.recycle()
        return out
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

    private fun cacheFile(ctx: Context, size: WidgetRender.Size): File =
        File(ctx.filesDir, "widget_${size.name}.png")

    private fun loadCached(ctx: Context, size: WidgetRender.Size): Bitmap? = try {
        val f = cacheFile(ctx, size)
        if (f.isFile && f.length() > 0) {
            android.graphics.BitmapFactory.decodeFile(f.absolutePath)
        } else null
    } catch (t: Throwable) {
        null
    }

    private fun saveCached(ctx: Context, size: WidgetRender.Size, bmp: Bitmap) {
        try {
            cacheFile(ctx, size).outputStream().use {
                bmp.compress(Bitmap.CompressFormat.PNG, 100, it)
            }
        } catch (t: Throwable) {
            Log.w(TAG, "save cache", t)
        }
    }

    /** 连缓存都没有时的兜底：画一张「打开 App 同步」，不能留一块透明的空白。 */
    private fun fallback(ctx: Context, size: WidgetRender.Size): Bitmap = try {
        WidgetRender.render(
            JSONObject().put("ok", false).put("error", "打开 App 同步"), size)
    } catch (t: Throwable) {
        Log.w(TAG, "fallback", t)
        Bitmap.createBitmap(size.pxW, size.pxH, Bitmap.Config.ARGB_8888)
    }
}
