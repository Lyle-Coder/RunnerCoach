#!/usr/bin/env bash
# 把 Python 包同步进 App 的 source set。
#
# 为什么是「复制」而不是「引用上层目录」：Chaquopy 只认 src/main/python 下的模块，
# 用符号链接在 Windows 上会出问题，gradle 里跨目录 srcDir 又容易和增量构建打架。
# 复制一份、构建前跑一次，简单且不会有两套代码各说一套——源头永远是仓库根目录。
set -eu
cd "$(dirname "$0")"
ROOT="$(cd .. && pwd)"
DST="app/src/main/python"

rm -rf "$DST/garmin_cn" "$DST/kernel"
mkdir -p "$DST"
# rm 被拦下时（沙箱/杀软/权限）`cp -R` 会把源码拷进已存在的目录，变成
# `garmin_cn/garmin_cn/`：顶层还是上一版的文件，构建照样成功 —— 2026-11-30
# 就是这样发出了「gradle 2.1.34、包里 2.1.33」的 APK。先确认目录真的没了。
for d in "$DST/garmin_cn" "$DST/kernel"; do
  if [ -e "$d" ]; then
    echo "× 删不掉 $d：上一次的目录还在，先手动删掉再同步"
    exit 1
  fi
done
cp -R "$ROOT/garmin_cn" "$DST/garmin_cn"
# 领域内核（纯函数，无 I/O）：App 与服务端共用同一份计算。
cp -R "$ROOT/kernel" "$DST/kernel"
# 内核的测试与金标准只在桌面跑，不进 APK。
rm -rf "$DST/kernel/tests"
find "$DST" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true

# 自检只在桌面端跑（`run.bat selftest`），App 里没有任何入口调用它。
# 近 2000 行断言进 APK 只是白占体积和启动时的字节码加载，同步时剔掉。
rm -f "$DST/garmin_cn/selftest.py"

# 复制完必须核对版本号：`__version__` 是 App 里显示的那个，也是代码包比对基线
# 的依据。它比 versionName 旧 → 用户装完还显示旧版本、新代码包被拒收。
SRC_VER=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/garmin_cn/__init__.py")
DST_VER=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$DST/garmin_cn/__init__.py")
if [ -z "$DST_VER" ] || [ "$SRC_VER" != "$DST_VER" ]; then
  echo "× 同步后版本不一致：源码 $SRC_VER / 拷贝 $DST_VER"
  exit 1
fi

echo "已同步 $(find "$DST/garmin_cn" -name '*.py' | wc -l) 个 .py 到 $DST/garmin_cn（${DST_VER}）"
