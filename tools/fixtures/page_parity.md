# App ↔ 网页版 结构差异（自动生成，勿手改）

由 `python tools/page_parity.py --save` 生成。
`diff = 0` 表示两端结构完全一致；不为 0 的是网页版**有意**的差异
（去掉本机动作、换成 /app 链接），改动时要求两边同步更新。

| 页面 | App 节点 | 网页节点 | 差异行 |
|---|---|---|---|
| home | 149 | 149 | 0 |
| plan | 115 | 116 | 3 |
| history | 94 | 94 | 0 |
| me | 224 | 160 | 110 |
| privacy | 59 | 56 | 35 |
| posture | 462 | 462 | 0 |
| event | 51 | 51 | 0 |
| ai | 118 | 118 | 0 |
| training | 52 | 54 | 4 |

## plan

```diff
-div.btn
+form
+button.btn
```

## me

```diff
-span.chip.ok
+span.chip
-div.row
+a.row
-div.row
+a.row
-div.row
-span.brand.ic
+div.pager
+form
+button.btn.primary
+a.btn
+a.row
+span.b.ic
-div.row
-span.b.ic
-span.tx
-span.t
-span.d
-span.on.sw
-i
-div.row
-span.a.ic
-span.tx
-span.t
-span.d
-span.off.sw
-i
-div.row
+a.row
-div.row
-span.a.ic
-span.tx
-span.t
-span.d
-span.rv
+div.card
+div#webpush-slot
-div.act
-span.ai
-span.at
-span.ad
-div.act
+a.act
+a.act
+span.ai
+span.at
+span.ad
+section.sec
+div.sec-head
+h2
-div.lab
-div.acts
-div.act
-span.ai
-span.at
-span.ad
-div.act
-span.ai
-span.at
-span.ad
-a.act
-span.ai
-span.at
-span.ad
-a.act
-span.ai
-span.at
-span.ad
-div.act
-span.ai
-span.at
-span.ad
-div.lab
-div.acts
-a.act
-span.ai
-span.at
-span.ad
-a.act
... 另有 30 行
```

## privacy

```diff
-br
-section.sec
-div.sec-head
-h2
-div.card
-div.note
-section.sec
-div.sec-head
-h2
-div.card
-div.note
-br
-b
-br
-b
-br
-b
-br
-b
+section.sec
+div.sec-head
+h2
+div.card
+div.note
+b
+section.sec
+div.sec-head
+h2
+div.card
+div.note
+section.sec
+div.sec-head
+h2
+div.card
+div.note
```

## training

```diff
-button.btn#coros-auth
+b
+form
+button.btn.primary
```

