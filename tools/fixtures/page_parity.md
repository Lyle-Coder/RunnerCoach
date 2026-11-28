# App ↔ 网页版 结构差异（自动生成，勿手改）

由 `python tools/page_parity.py --save` 生成。
`diff = 0` 表示两端结构完全一致；不为 0 的是网页版**有意**的差异
（去掉本机动作、换成 /app 链接），改动时要求两边同步更新。

| 页面 | App 节点 | 网页节点 | 差异行 |
|---|---|---|---|
| home | 186 | 186 | 0 |
| plan | 105 | 106 | 27 |
| history | 81 | 81 | 0 |
| me | 150 | 104 | 92 |
| privacy | 57 | 55 | 34 |
| posture | 461 | 461 | 0 |
| event | 51 | 51 | 0 |
| ai | 106 | 106 | 0 |
| training | 52 | 54 | 4 |

## plan

```diff
+div.wrow
+span.wd
+i
+span.wb
+em
+span.bad.pill
+div.wrow
+span.wd
+i
+span.wb
+em
+span.bad.pill
-div.wrow
-span.wd
-i
-span.wb
-em
-span.pill.run
-div.wrow
-span.wd
-i
-span.wb
-em
-span.pill.run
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
-span.b.ic
-span.tx
-span.t
-span.d
-span.go
-div.row
-span.a.ic
-span.tx
-span.t
-span.d
-span.go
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
+a.row
+span.b.ic
+span.tx
+span.t
+span.d
+span.go
+a.row
+span.a.ic
+span.tx
+span.t
+span.d
+span.go
+div.pager
+form
+button.btn.primary
+a.btn
-div.act
-span.ai
-span.at
-span.ad
-div.act
-span.ai
-span.at
-span.ad
-div.act
-span.ai
-span.at
-span.ad
-div.act
-span.ai
-span.at
-span.ad
-div.act
-span.ai
-span.at
-span.ad
-div.act
-span.ai
-span.at
-span.ad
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
... 另有 12 行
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

