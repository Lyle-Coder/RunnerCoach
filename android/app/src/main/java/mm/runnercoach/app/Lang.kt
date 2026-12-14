package mm.runnercoach.app

import android.content.Context
import org.json.JSONObject
import java.io.File

/**
 * 原生壳的语言状态。
 *
 * 为什么不从 Python 读：tab 栏在 `onCreate` 就建好了，那时 Python 还在启动。
 * `config.json` 就在 filesDir 里，直接同步读一行，启动第一帧就是对的。
 * Python 页面自己读同一份配置（`appapi.lang()`），两边不会打架。
 */
object Lang {
    @Volatile
    var code: String = "zh"
        private set

    fun load(ctx: Context) {
        code = "zh"
        try {
            val f = File(ctx.filesDir, "config.json")
            if (f.isFile) {
                val v = JSONObject(f.readText(Charsets.UTF_8)).optString("lang", "zh")
                code = if (v == "en") "en" else "zh"
            }
        } catch (_: Throwable) {
            code = "zh"
        }
    }

    fun set(value: String) {
        code = if (value == "en") "en" else "zh"
    }

    val en: Boolean get() = code == "en"

    /** 原生文案：中文原文 + 英文，调用点自己决定放哪一句。 */
    fun t(zh: String, enText: String): String = if (en) enText else zh

    /**
     * 弹窗/Toast 的统一翻译。中文查 NativeEn；没收录的原样返回。
     * `a · b` 这种组合标签逐段查，和网页端的规则一致。
     */
    fun tr(raw: CharSequence?): CharSequence? {
        if (raw == null || !en) return raw
        val s = raw.toString()
        if (s.isBlank()) return raw
        NativeEn.MAP[s]?.let { return it }
        val trimmed = s.trim()
        if (trimmed != s) {
            val got = NativeEn.MAP[trimmed]
            if (got != null) {
                val lead = s.take(s.length - s.trimStart().length)
                val tail = s.takeLast(s.length - s.trimEnd().length)
                return lead + got + tail
            }
        }
        if (s.contains(" · ")) {
            val parts = s.split(" · ")
            val out = mutableListOf<String>()
            for (p in parts) {
                val hit = NativeEn.MAP[p] ?: break
                out.add(hit)
            }
            if (out.size == parts.size) return out.joinToString(" · ")
        }
        for ((zh, enText) in PREFIX) {
            if (s.startsWith(zh)) return enText + s.removePrefix(zh)
        }
        return raw
    }

    /** 动态句子只翻前缀，后面的错误原文/数字原样保留。 */
    private val PREFIX = listOf(
        "切换失败：" to "Switch failed: ",
        "退出失败：" to "Sign-out failed: ",
        "导入失败：" to "Import failed: ",
        "状态读取失败：" to "Could not read status: ",
        "打不开相册：" to "Could not open gallery: ",
        "上次登录失败：" to "Last sign-in failed: ",
        "回放已存相册 · " to "Replay saved to gallery · ",
        "已选 " to "Selected ",
        "已同步 " to "Synced ",
        "错误 " to "Error ",
        "建议从 " to "Please download again from ",
    )
}
