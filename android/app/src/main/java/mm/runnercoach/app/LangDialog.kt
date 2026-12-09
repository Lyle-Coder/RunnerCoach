package mm.runnercoach.app

import android.app.AlertDialog
import android.content.Context
import android.content.DialogInterface

/**
 * 自动翻标题/正文/按钮的 AlertDialog.Builder。
 *
 * 原生弹窗有几十处，逐个包 `Lang.t` 既容易漏又把业务代码改得很吵；这里
 * 继承 Builder，在入口统一翻。只翻用户能看见的文案，列表项也逐条翻。
 * 动态数字（「已同步 N 天」）没命中字典时保持原文，不会翻坏。
 */
class LangDialog : AlertDialog.Builder {
    constructor(context: Context) : super(context)
    constructor(context: Context, themeResId: Int) : super(context, themeResId)

    override fun setTitle(title: CharSequence?): AlertDialog.Builder =
        super.setTitle(Lang.tr(title))

    override fun setMessage(message: CharSequence?): AlertDialog.Builder =
        super.setMessage(Lang.tr(message))

    override fun setPositiveButton(
        text: CharSequence?, listener: DialogInterface.OnClickListener?
    ): AlertDialog.Builder = super.setPositiveButton(Lang.tr(text), listener)

    override fun setNegativeButton(
        text: CharSequence?, listener: DialogInterface.OnClickListener?
    ): AlertDialog.Builder = super.setNegativeButton(Lang.tr(text), listener)

    override fun setNeutralButton(
        text: CharSequence?, listener: DialogInterface.OnClickListener?
    ): AlertDialog.Builder = super.setNeutralButton(Lang.tr(text), listener)

    override fun setItems(
        items: Array<out CharSequence>?, listener: DialogInterface.OnClickListener?
    ): AlertDialog.Builder = super.setItems(trAll(items), listener)

    override fun setSingleChoiceItems(
        items: Array<out CharSequence>?, checkedItem: Int,
        listener: DialogInterface.OnClickListener?
    ): AlertDialog.Builder = super.setSingleChoiceItems(trAll(items), checkedItem, listener)

    override fun setMultiChoiceItems(
        items: Array<out CharSequence>?, checkedItems: BooleanArray?,
        listener: DialogInterface.OnMultiChoiceClickListener?
    ): AlertDialog.Builder = super.setMultiChoiceItems(trAll(items), checkedItems, listener)

    private fun trAll(items: Array<out CharSequence>?): Array<CharSequence>? =
        items?.map { Lang.tr(it) ?: it }?.toTypedArray()
}
