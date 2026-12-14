package mm.runnercoach.app

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import java.io.File

/**
 * 只读出口：把 filesDir 里的 widget_<id>.png 暴露成 content://。
 *
 * 桌面 ImageView 用 setImageViewUri 读图，图片不经过 Binder，所以可以
 * 直接画 1400px 的高清图；provider 不导出，只给桌面包 grant 读权限。
 */
class WidgetImageProvider : ContentProvider() {
    override fun onCreate(): Boolean = true

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor? {
        val name = uri.lastPathSegment ?: return null
        if (!name.startsWith("widget_") || !name.endsWith(".png") ||
            name.contains('/') || name.contains("..")
        ) return null
        val f = File(context?.filesDir ?: return null, name)
        if (!f.isFile || f.length() <= 0) return null
        return ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY)
    }

    override fun query(
        uri: Uri, projection: Array<String>?, selection: String?,
        selectionArgs: Array<String>?, sortOrder: String?,
    ): Cursor? = null

    override fun getType(uri: Uri): String = "image/png"

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null

    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<String>?): Int = 0

    override fun update(
        uri: Uri, values: ContentValues?, selection: String?,
        selectionArgs: Array<String>?,
    ): Int = 0
}
