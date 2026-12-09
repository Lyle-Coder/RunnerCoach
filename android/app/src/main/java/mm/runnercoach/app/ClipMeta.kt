package mm.runnercoach.app

import android.graphics.Bitmap
import android.media.MediaMetadataRetriever
import java.io.Closeable
import java.io.File
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * 视频朝向的唯一判定处。
 *
 * 这个项目里关于「帧要不要再转」曾经得出过互相矛盾的结论，两边看着都有道理：
 *
 *  - `MediaMetadataRetriever.getFrameAtTime` 在部分内核上**会**替我们应用 tkhd
 *    旋转，在另一部分上不会；
 *  - 部分机型 `METADATA_KEY_VIDEO_WIDTH/HEIGHT` 报的就是**旋转后**的宽高，
 *    再按 rotation 交换一次就多转 90°；
 *  - 素材页「剪辑」在 2.1.21 及以前用 MediaMuxer 重封装却没写
 *    `setOrientationHint`，竖拍素材的容器直接变成横的、内容是躺着的 ——
 *    而 clips.json 里登记的仍是竖的显示宽高，于是**所有**拿它画图的路径都歪。
 *
 * 所以这里不靠猜：抽一小帧出来，看它的宽高比更接近「原始比例」还是「交换后的
 * 比例」，这一步就能确定当前内核有没有应用 tkhd。剩下的角度由我们自己补齐。
 */
object ClipMeta {

    /**
     * `w`/`h` 是**视觉**宽高（摆正之后）；`rot` 是把解出来的帧摆正还需要
     * 顺时针转的角度（**不含**用户自己点的旋转）；`fW`/`fH` 是解码器给出的
     * 原始帧尺寸（请求缩放时按它算，否则会被塞进错误的框里出现黑边）。
     */
    data class Info(
        val w: Int, val h: Int, val rot: Int,
        val fW: Int, val fH: Int,
        /** `lost=true`：这个文件重封装时把 orientation hint 丢掉了，靠登记宽高反推。 */
        val lost: Boolean = false,
        /** 容器原本写的 tkhd 角度。MediaPlayer 不替我们转，画面要自己叠它。 */
        val cRot: Int = 0,
    )

    /** 同一个文件一屏里会被问很多次（列表 + 预览 + 出片），别重复抽探针帧。 */
    private val cache = HashMap<String, Info>()

    fun forget(path: String) {
        cache.keys.filter { it.startsWith("$path|") }.forEach { cache.remove(it) }
    }

    fun of(path: String, expectW: Int = 0, expectH: Int = 0): Info =
        Reader(path, expectW, expectH).use { it.info }

    /** 取一帧并摆正（含调用方额外要求的角度）。逐帧循环里请直接用 [Reader]。 */
    fun frame(path: String, us: Long, longEdge: Int, extraRot: Int = 0,
              expectW: Int = 0, expectH: Int = 0): Bitmap? =
        Reader(path, expectW, expectH).use { it.frame(us, longEdge, extraRot) }

    /** 顺时针旋转（0° 原样返回，不拷贝）。 */
    fun rotate(bmp: Bitmap, deg: Int): Bitmap {
        val d = ((deg % 360) + 360) % 360
        if (d == 0) return bmp
        return try {
            val m = android.graphics.Matrix().apply { postRotate(d.toFloat()) }
            val out = Bitmap.createBitmap(bmp, 0, 0, bmp.width, bmp.height, m, true)
            if (out !== bmp) bmp.recycle()
            out
        } catch (t: Throwable) {
            bmp
        }
    }

    private fun even(v: Int) = max(2, v / 2 * 2)

    /**
     * 一次打开、连续取帧。抽帧（回放 / 面板出片）逐帧调 [frame]，
     * 每帧都 setDataSource 会慢一个数量级。
     */
    class Reader(path: String, expectW: Int = 0, expectH: Int = 0) : Closeable {
        private val mmr = MediaMetadataRetriever()
        val info: Info
        val durMs: Long

        init {
            mmr.setDataSource(path)
            durMs = mmr.extractMetadata(
                MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0L
            val key = "$path|$expectW|$expectH|${File(path).length()}"
            val hit = cache[key]
            info = if (hit != null) hit
                   else measure(mmr, expectW, expectH).also { cache[key] = it }
        }

        fun frame(us: Long, longEdge: Int, extraRot: Int = 0): Bitmap? {
            if (info.fW <= 0 || info.fH <= 0) return null
            val s = min(1.0, longEdge.toDouble() / max(info.fW, info.fH))
            val tw = even((info.fW * s).toInt())
            val th = even((info.fH * s).toInt())
            var bmp = try {
                mmr.getScaledFrameAtTime(us, MediaMetadataRetriever.OPTION_CLOSEST, tw, th)
            } catch (_: Throwable) { null }
            if (bmp == null) {
                bmp = try {
                    mmr.getScaledFrameAtTime(
                        us, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, tw, th)
                } catch (_: Throwable) { null }
            }
            val b = bmp ?: return null
            return rotate(b, info.rot + extraRot)
        }

        override fun close() {
            try { mmr.release() } catch (_: Throwable) {}
        }
    }

    /** 只读元数据 + 一帧探针，得出「帧要不要转」。 */
    private fun measure(mmr: MediaMetadataRetriever,
                        expectW: Int, expectH: Int): Info {
        val w0 = mmr.extractMetadata(
            MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH)?.toIntOrNull() ?: 0
        val h0 = mmr.extractMetadata(
            MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT)?.toIntOrNull() ?: 0
        val tkhd = (((mmr.extractMetadata(
            MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION)?.toIntOrNull() ?: 0)
            % 360) + 360) % 360
        if (w0 <= 0 || h0 <= 0) {
            // 读不出尺寸：按登记的显示尺寸兜底，别让预览框变成 0×0
            return Info(expectW.coerceAtLeast(0), expectH.coerceAtLeast(0), 0, 0, 0,
                cRot = tkhd)
        }

        val applied = appliesTkhd(mmr, w0, h0, tkhd)
        // 解码器已经转过 → 帧就是视觉方向；否则要按 tkhd 自己转
        val frameSwap = applied && (tkhd == 90 || tkhd == 270)
        val fW = if (frameSwap) h0 else w0
        val fH = if (frameSwap) w0 else h0
        var rot = if (applied) 0 else tkhd

        // 容器丢了 rotation（老版本剪辑的产物）：登记的显示宽高是竖的、文件却是横的
        // → 内容躺着。补一个 +90°（tkhd 的 90 就是顺时针 90）。
        var lost = false
        if (rot == 0 && tkhd == 0 && expectW > 0 && expectH > 0) {
            if ((expectH > expectW) != (fH > fW)) {
                rot = 90
                lost = true
            }
        }

        val rs = rot == 90 || rot == 270
        return Info(
            w = if (rs) fH else fW,
            h = if (rs) fW else fH,
            rot = rot, fW = fW, fH = fH, lost = lost, cRot = tkhd)
    }

    /**
     * 这个内核的 `getScaledFrameAtTime` 有没有替我们应用 tkhd？
     *
     * 请求一个「原始比例」的框，再看回来那张图的宽高比：贴着原始比例说明没转，
     * 贴着交换后的比例说明已经转过了。tkhd 是 0/180 时两种比例一样，无所谓。
     */
    private fun appliesTkhd(mmr: MediaMetadataRetriever, w0: Int, h0: Int,
                            tkhd: Int): Boolean {
        if (tkhd != 90 && tkhd != 270) return false
        if (w0 == h0) return false
        val s = 256.0 / max(w0, h0)
        val rw = even(max(16, (w0 * s).toInt()))
        val rh = even(max(16, (h0 * s).toInt()))
        val b = try {
            mmr.getScaledFrameAtTime(0, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, rw, rh)
        } catch (_: Throwable) { null } ?: return false
        return try {
            val ar = b.width.toDouble() / max(1, b.height)
            val aStored = w0.toDouble() / h0
            val aTurned = h0.toDouble() / w0
            abs(ar - aTurned) < abs(ar - aStored)
        } finally {
            try { b.recycle() } catch (_: Throwable) {}
        }
    }
}
