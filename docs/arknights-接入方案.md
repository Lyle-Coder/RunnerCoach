# arknights 皮肤接入方案

> 皮肤名固定为 `arknights`。样稿在 `preview/arknights/`，样式唯一来源 `ark2.css`。
> 本文只写落点与顺序，不改代码；执行时按条目逐项打勾。

## 一、语言边界（先记住三条）

1. **一套变量**：深墨底 `#080D11`、卡面 `#131F27→#0C1419`、强调色只有钢青 `#1B8399/#4EC4D6/#6FE0EF`。
   第二种强调色（琥珀 `#C98A2E`）只用于心率，不参与界面状态。
2. **切角永远右下**，三档 54 / 26 / 12，同一元素只用一档；标签与按钮走左下 8px。
3. **卡片投影只能 `drop-shadow`**（`clip-path` 会裁 `box-shadow`），层级靠串联层数区分，主卡三层、普通两层。

## 二、App 页面接入

样稿 DOM 与产品 DOM 不同，不能只追加 CSS（现有 `ui.CSS` 是硬编码浅色）。
逐页替换渲染函数，顺序按改动风险从低到高：

| 顺序 | 样稿 | 产品函数 | 备注 |
|---|---|---|---|
| 1 | `me2.html` | `ui.me_page()` (4040) | 结构最简单，5 行列表 + 年报入口 |
| 2 | `plan2.html` | `ui.plan_page()` (2869) | 周分布柱 + 逐日 D1–D7，注意 7 行高度要压在 1920 内 |
| 3 | `squad2.html` | `webapp`/`webgroup` 组页 | 榜单行用 `.row` 92px，自己那行加 `background:#132029` |
| 4 | `route2.html` | `ui` 路线页 | 地图与 SVG 必须同比例 + `preserveAspectRatio="none"` |
| 5 | `home2.html` | `ui.home_page()` (2086) | 最复杂，最后做；底纹 `.bg` 与 `_NAV` 一起改 |

**共用改动**（做第 1 页时一并落地）：

- `ui.CSS` 末尾追加 `ark2.css` 的深色变量与组件（或新模块 `garmin_cn/skin_arknights.py` 输出 CSS 字符串，`ui.page()` 注入）。
- `.pnl > .bd` 必须是 `position:relative`（内容撑高），**不要照抄旧 `ark.css` 的 `absolute; inset:0`**，
  否则卡片高度塌成 0、内容互相重叠——这次样稿踩过。
- 底部导航 `_NAV` 与 `_WEB_TABS` 两处同改，选中态：亮青 + 顶部 3px 线。
- 空状态、加载骨架、错误页用 `states2.html`，错误文案必须说原因（佳明会话过期 → 重新连接）。

## 三、导出图接入

产品已有 `exporttheme.py`（`palette()` / `recolor_export()`）与 `TH` 主题机，
**不要另写一套换色逻辑**，注册一个调色板即可：

1. 在主题调色板表里加 `arknights`：
   - `bg #080D11`、`surface #0C1419`、`surface2 #131F27`
   - `ink #EAF2F6`、`ink2 #9DB4C0`、`ink3 #6E8C9A`
   - `accent #4EC4D6`、`accent2 #1B8399`、`warn #C98A2E`
   - `kind dark`
2. 跑 `exporttheme.check()` 确认所有 token 都有值。
3. 三张导出图对应关系：

| 图 | 样稿 | 产品入口 | 要点 |
|---|---|---|---|
| 活动一图流 | `share-activity-v4.png` | `actcard.py` | 已完成样稿；统计图统一 `.plate`，辉光 `g1/g2` 抽文档级 defs |
| 周报 | `share-w50-2.png` | `card.py` 周报卡 | 7 柱日期标签；柱高按 `h-64` 算，否则标签被裁 |
| 月报 | `share-monthly-2.png` | `card.py` 月报卡 | 4 周柱 + 身体/负荷四指标 |

4. 导出图裁底仍用青色像素判定（`b>85 and b−r>22`），不要用亮度阈值。

## 四、开关与回滚

- 配置项 `RC_SKIN`，空值 = 现有浅色界面；`arknights` = 新皮肤。
- `ui.page()` 里按 `RC_SKIN` 选择注入哪份 CSS，默认不改变现有行为。
- 上线顺序：导出图调色板（只影响分享图）→ 我的 → 训练 → 小组 → 路线 → 首页。
  每步单独发代码包，回滚只需把 `RC_SKIN` 置空。

## 五、已知坑（来自这轮样稿）

| 坑 | 现象 | 处理 |
|---|---|---|
| `.bd` 绝对定位 | 卡片高度 0，内容互相压 | 改 `position:relative` |
| 抽屉 `clip-path` 写成 `0 26px` | 整块顶部下移 26px | 右上切角：`0 0, calc(100%−54px) 0, 100% 54px, 100% 100%, 0 100%` |
| Toast `bottom:240px` | 压在抽屉选项上 | 抬到抽屉上方（660px） |
| 四角括号 `inset:7px` | 压住表头文字 | 贴边 3px、线 1px、内容左右内缩 16–20px |
| 7 列柱图 `h−46` | 日期标签被裁 | 改 `h−64` |
| 预览页引用相对底图 | 打开像坏图 | 底图 base64 内联（`tmp/build_v4.py` 已固化） |

## 六、验收口径

- 每页 1080×1920 截图，底部 tab 不压内容、页脚可见。
- 同一屏最多两个 `.tag`；英文标签要有语义（PLAN / ROUTE / SQUAD / ARCHIVE）。
- 背景网格 alpha ≤ .03；卡片投影不用 `box-shadow`；不出现圆角。
- 导出图：1080 宽，裁底后高度按内容；文件名带版本，同名重发等于没发。
