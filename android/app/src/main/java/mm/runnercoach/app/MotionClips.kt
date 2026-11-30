package mm.runnercoach.app

import android.graphics.Bitmap
import java.io.File
import java.io.FileOutputStream
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min

/**
 * 原生视频抽帧：回放卡片和「视频面板」出片共用。
 *
 * 为什么不在 WebView 里抽：Android WebView 的 `drawImage(<video>)` 会**同步**
 * 等解码器出帧，主线程被它占住时 `setTimeout` 兜底根本跑不了。v46/v47 两版把
 * 「逐格随机 seek」改成「整段顺序预抽」都没绕开这一步 —— 真机上一段 6 秒素材
 * 仍要 5 分钟以上，最后被编码线程的「连续 5 分钟没有新帧」判死。
 * 原生 MediaMetadataRetriever 在同一台机器上快一两个数量级，且不占 WebView。
 *
 * 朝向一律走 [ClipMeta]：竖拍视频的容器旋转、设备差异、老版本剪辑丢掉
 * orientation hint 这几种情况都在那里统一判定，这里只管「取第 us 微秒那一帧」。
 *
 * 输出：`<dir>/0.jpg`、`1.jpg`…（长边 <= longEdge）。
 */
object MotionClips {

    /** 抽帧 JPEG 质量。卡片是成片里最亮眼的元素，82 会有可见块状伪影。 */
    private const val JPEG_QUALITY = 92

    /** n = 实际抽到的帧数；fps = 实际格率（长素材会被 maxFrames 压低）。 */
    data class Info(val n: Int, val fps: Double, val w: Int, val h: Int)

    /**
     * @param rotate 用户自己点的旋转（素材页「旋转 90°」累计值）。
     * @param expectW/expectH clips.json 里登记的**显示**宽高，用来识别
     *   「容器旋转被丢掉」的老素材（`ClipMeta.Info.lost`）。
     */
    fun extract(src: String, outDir: File, targetFps: Int, maxFrames: Int,
                longEdge: Int, rotate: Int = 0, expectW: Int = 0, expectH: Int = 0,
                cancelled: () -> Boolean = { false }): Info {
        if (src.isBlank()) return Info(0, 0.0, 0, 0)
        if (!File(src).isFile) return Info(0, 0.0, 0, 0)
        return try {
            ClipMeta.Reader(src, expectW, expectH).use { rd ->
                val durMs = rd.durMs
                if (durMs <= 0) return Info(0, 0.0, 0, 0)
                val n = max(1, min(maxFrames, ceil(durMs / 1000.0 * targetFps).toInt()))
                val fps = n * 1000.0 / durMs
                outDir.mkdirs()
                var done = 0
                var outW = 0
                var outH = 0
                for (i in 0 until n) {
                    if (cancelled()) break
                    val us = (i * 1_000_000L / max(0.001, fps)).toLong()
                    val bmp = rd.frame(us, longEdge, rotate) ?: continue
                    if (outW == 0) { outW = bmp.width; outH = bmp.height }
                    try {
                        FileOutputStream(File(outDir, "$i.jpg")).use {
                            bmp.compress(Bitmap.CompressFormat.JPEG, JPEG_QUALITY, it)
                        }
                        done++
                    } finally {
                        bmp.recycle()
                    }
                }
                if (done == 0) Info(0, 0.0, 0, 0)
                else Info(done, fps, outW, outH)
            }
        } catch (t: Throwable) {
            Info(0, 0.0, 0, 0)
        }
    }
}
