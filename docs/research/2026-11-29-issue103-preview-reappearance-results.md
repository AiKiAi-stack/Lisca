# #103：已读预览页在后续 preview 修订中重现（离线回归与修复）

日期：2026-11-29（Asia/Shanghai）。执行者：DSH worker（启动信息可见模型 `deepseek-flash`；effort 未在本 shell 暴露，记为 unknown）。Codex 负责研究、派发与最终 Review。本切片只处理一个已见像素的内容连续性缺陷：只驱动相关前端原文 preview 路径，未启动浏览器/真实媒体解码/真实 ASR，未改 8002，未 push/PR/merge。

## 结论

- 已建立快速、确定、只驱动真实页面的 RED：用 managed16 第 51 句真实的 preview/subtitle 事件与 50 ms 媒体采样，经 `index.html` 的 VM/public `onPreview`/`onSubtitle`/`syncSubtitle` 边界重放，基线会重现“已读页消失后再次显示同一页”，RED 失败点为 `919134 ms` 处该页重现；修复后同一命令 GREEN。
- 原因已确认（候选 2 的机制，候选 1 是其下游表现；候选 3 被事件证据排除）：preview 修订 `rev29 / commit 16`（`source [105,111)` = `上升是一定的`）拼出的累计文本在 `completeRange()` 处回退到 110，文本保留 `…一定`，但词过滤器丢弃了整个 provider word `一定的`（normalized 101 vs 99）。`cue.text` 与 `cue.words` 因此不一致，已读边界 remap 与分页都退回 `estimatedCaptionWords` 估算时间：旧页结束从 904.26 秒被推到 904.79 秒，已读页重新成为 candidate 并显示 904.48–904.83 秒。
- 修复只改 `lisca/web/static/index.html` 的 preview 范围收尾逻辑：当 `completeRange()` 停在 provider word 内部时，把 `cue.text` 与 `cue.words` 一起对齐到最后一个完整 provider word 的结尾，让后续 remap/分页继续使用真实词时间；没有改分页算法、wait/预算、采样、词时间/源文本、provider、collector 或 spec。
- 回归：目标用例 1/1，`caption_layout.test.cjs` 15/15，`caption_browser.test.cjs` 124/124，全前端 202/202 pass、0 skip（使用既有约定的 managed14 recording 身份）。本修复只支持该缺陷场景，不授予 #103 通过或全片可读性。

## 候选与输入身份

- 隔离子树：`/home/wbb/orca/workspaces/stream-with-asr/issue103-preview-reappearance`，起点 `b9f030397591ca22fb7023cb3cda83c349fdc808`，`git rev-parse HEAD` 核对一致；父工作树、8002 与 managed16 原件均只读。
- 只读输入：`/media/wbb/KEKE/LiscaAcceptance/caption-rd-20261129/zh-local-managed16/`。
  - recording `zh-local-managed16.recording.json` SHA-256 `1c35c24805202e387a8876ca36f1cf293d59c876b6b73fc891583279059a52f5`（与派发值一致）。
  - report `zh-local-managed16.report.json` SHA-256 `a7556038908e383ad597a0082bececb1a4a2ed9c292744d07cba39c6bd14fb69`（与派发值一致）。
  - 定位输入只读：`dom-segment-analysis.json`、`short-preview-events.json`；未覆盖或改写。
- 全前端录制回放沿用既有约定：`/media/wbb/KEKE/LiscaAcceptance/caption-rd-20261128/zh-local-managed14/zh-local-managed14.recording.json`，SHA-256 `822946e549c3da1d8bd159fd334ff7574d4d2b2caf4afedffbc9ec15f1cae996`。
- Node `v26.13.0`；未启动浏览器、无真实 Canvas 测量、无 ASR、无 8002 操作。

## 真实症状定位

真实 DOM 50 ms 采样与 Codex 独立查看原 WebM 的连续 25 fps crop 都显示：

- 媒体 898.18–904.33 秒，旧页 `你好，喝什么了？仔细询问客人点的饮料品项，从收\n钱到转身制作客人的手摇饮，` 可见约 6.2 秒。
- 904.38–904.43 秒清空；904.48–904.83 秒同一页重现；904.88 秒才切到下一页 `每个步骤都需要靠员工来完成。想维持饮料店门市正常\n运作，业者往往同时聘请兼职和正职人员`。

在 recording 中，第 51 句在窗口内只有 preview 与 `is_final:false` 的 subtitle partial，没有 final；该句 final 在更晚的 `observed_after_ms=927722`。窗口内 preview 触点为：

| observed_after_ms | 修订 | commit | source 范围 | 文本 |
| --- | --- | --- | --- | --- |
| 919125 | 29 | 14 | [100,103) | `压力。` |
| 919129 | 29 | 15 | [103,105) | `成本` |
| 919134 | 29 | 16 | [105,111) | `上升是一定的` |

## RED

新增单测与小型 fixture：

- `tests/frontend/caption_browser.test.cjs`：`a preview revision after a read page ended never replays that page`。复用现有 `browser()` 的真实 HTML VM 切片，逐步设置 `player.currentTime`、投递真实 preview/subtitle 消息并调用公开 `syncSubtitle` 边界，只断言 `currentEl.textContent` 的可见页序列。
- `tests/frontend/fixtures/issue103-preview-reappearance.json`：从 recording/report 抽取第 51 句 `preview rev3–rev29`（33 条）与同句 subtitle partial（rev20/rev28/rev29，3 条），所有公开字段保留；配 912800–920200 ms 的 50 ms 媒体采样，合并为 184 步。fixture 无 session/URL/key，也不含原件绝对路径。派生脚本为 `logs/issue103-preview-reappearance/extract-fixture.cjs`。
- 断言：旧页先在 898.13 秒可见；随后可见页只能出现一次，下一页必须是真实 DOM 的下一页；旧页 + 下一页的 normalized 文本必须是源文本前缀（不缺失、不重复）。基线在 919134 ms 重现旧页，序列为 `[旧页, 旧页, 下一页]`。

单条复跑命令：

```sh
node --test --test-name-pattern="preview revision after a read page" tests/frontend/caption_browser.test.cjs
```

基线 RED（`index.html` blob `a3f1026d4415390ae12aab8ddba5abc883268bf0`，SHA-256 `c86364ea6254f58a7d77174cc3a00eac499d55ab205c7b62f26eeec07953fb29`）原文见 `logs/issue103-preview-reappearance/red-target.log`，退出码 1，失败信息为 `an already read page reappeared: [{"at":912801,...},{"at":919134,...},{"at":919501,...}]`。

## 原因候选与区分

| 候选 | 可区分预测 | 观察 | 判定 |
| --- | --- | --- | --- |
| 1. 已读文本边界 remap 在旧页消失后移动 | 若只是 remap 漂移，`cue.text`/`cue.words` 应不变，只有 `visibleThrough`/break 改变 | 919134 时 `cue.text` 103→110、`cue.words` 65→67 同时变化，且 normalized 词/文本不一致 | 不是初始原因；是候选 2 的下游表现 |
| 2. preview commit 重组/word timing 调整重新分页却未保留消费边界 | 若 commit 重组导致文本与词时间失配，分页应退回估算时间并把已读页结束推后 | 确认：`completeRange()` 把 `[0,111)` 回退到 110；词过滤器丢弃 `一定的`；`remapReadBoundary` 改用 `estimatedCaptionWords`，旧页结束 904.26→904.789；分页也走估算时间 | 确认原因 |
| 3. final 接替或迟到输入 | 若为 final 路径，窗口内应有该句 final 或 final 先于/伴随重现 | 窗口内第 51 句无 final（final 在 927722），重现由 919134 的 preview 触发 | 排除 |

机制链（已用离线探针逐步核对）：

1. `commit 16` 的 source 范围结束在 111，紧接下一个 commit 的 `嘛`；`captionTokens()` 把跨 commit 的 `的|嘛` 合成一个显示 token。
2. `CaptionLayout.completeRange()` 认为 111 落在 token 内部，回退 `safeEnd` 到 110。
3. 文本保留 `…一定`，但 provider word `一定的` 的 normalized 终点 102 超出 `through=101`，整词被丢弃（joining 后 99，文本 101）。
4. `onPreview` 中 `readWords` 因 `cue.words` 与 `cue.text` 不一致而改用 `estimatedCaptionWords()`；`remapReadBoundary` 返回估算的 904.789 秒，写入 `previewBreaks` 与 `visibleThrough`。
5. `captionSegments()` 同样因词/文本不一致退回估算时间，首段结束变为 904.789 秒；此时 904.48 秒的已读页重新满足 `beg <= t < end`，于是重现到 904.83 秒。

## 修复

`lisca/web/static/index.html` 的 `onPreview()` 内（约 1326–1360 行）：

- 计算 `safe` 后，先按 provider words 的 normalized 覆盖找出最后一个完整落入 `completeRange()` 范围的词终点 `wordThrough`。
- 若 `completeRange()` 的回退让范围尾部停在 provider word 内部（`wordThrough < safeThrough`），把文本尾部一起裁到该完整词终点（保留其后标点），而不是只保留半个词。
- `timedWords` 与 `cue.text` 从此共用同一边界；`remapReadBoundary()` 与分页继续使用真实 ASR word 时间。

修复没有改 `completeRange()`、`captionTokens()`、分页/词边界算法，也没有改 `caption_presenter.js`（已审的测宽优化保持原样）、wait/预算（6/10/15 秒、15 秒保护、2 秒运行时行为）、50/100 ms 采样、词时间/源文本、provider、collector 或 spec。被暂时留到下一个 commit 的尾词实测在 `observed_after_ms=920123` 的下一 preview 恢复（`tail-restoration.log`：`…成本上升是一定的嘛`，normalized 103=103，aligned true），早于该页计划显示的媒体 912.78 秒，观看上无丢失。

## GREEN 与回归

修复后 `index.html` blob `d83a7ec29c7d7baa9812f0634dad094a668fdb19`，SHA-256 `d616cccbc241b10c72bb23a93ecddf736409c96ff7243774deb12dd9fc48eefe`。

| 检查 | 命令 | 结果 | 原始日志 |
| --- | --- | --- | --- |
| 目标回归 | 上方单测命令 | 1/1 pass，exit 0 | `green-target.log` |
| 分页小测试 | `node --test tests/frontend/caption_layout.test.cjs` | 15/15 pass | `green-caption-layout.log` |
| 现有前端文件 | `LISCA_ISSUE103_RECORDING=<managed14> node --test tests/frontend/caption_browser.test.cjs` | 124/124 pass，0 skip | `green-caption-browser.log` |
| 全前端 | `LISCA_ISSUE103_RECORDING=<managed14> node --test tests/frontend/*.test.cjs` | 202/202 pass，0 skip | `green-all-frontend.log` |

RED 到 GREEN 的测试只新增这一条缺陷场景用例；未宽放 deadline/断言，未改既有 expected，未加固定 sleep。现有语义（活动页稳定、preview→final、撤回/源端修订、宽度/字距重排、跳转回看、后续新页/未读内容）由上述现有用例覆盖并通过。

## 产物、blob 与 hash

| 文件 | blob | SHA-256 |
| --- | --- | --- |
| 基线 `lisca/web/static/index.html` | `a3f1026d4415390ae12aab8ddba5abc883268bf0` | `c86364ea6254f58a7d77174cc3a00eac499d55ab205c7b62f26eeec07953fb29` |
| 修复后 `lisca/web/static/index.html` | `d83a7ec29c7d7baa9812f0634dad094a668fdb19` | `d616cccbc241b10c72bb23a93ecddf736409c96ff7243774deb12dd9fc48eefe` |
| `tests/frontend/caption_browser.test.cjs` | `66f2ad0c622d7d203957559758143629089417de` | `b82efaf06ae3a154b7247344ac9a2efadcd7649733b99c92dd02baea209165e5` |
| `tests/frontend/fixtures/issue103-preview-reappearance.json` | `23793799cd8e58d0292209ac7468aa33808e4712` | `369f0c334364b8fd9f2a01def3b9873bf2d5699034358bebc8f503e4428c859c` |

`logs/issue103-preview-reappearance/`（本机忽略目录）保存 RED/GREEN 原始日志、`fix-index.patch`、fixture 抽取脚本与尾词恢复探针：

- `red-target.log` SHA-256 `829a49f4c6ac6cf223f87998f2051e0dac67be43b39bb44e5ddd9877c3acbb8d`
- `green-target.log` SHA-256 `dc757454feb0fa3c222d2a4aec54087b70722c3b9f0a2b90e93c360c3938d50d`
- `green-caption-layout.log` SHA-256 `c1491c56e0f7ff701f588e8a93c161cee8f1a1439d0ace2f1fdb6db4bb9c2867`
- `green-caption-browser.log` SHA-256 `886282f5af22f8606e7be9da4dd01b1fc1a1648033434e158db08e0adadf823d`
- `green-all-frontend.log` SHA-256 `4f1dd581cdcb9f1ca5fe42a14eadae6ac775d6de7d8ad16d8630a8cba05396cb`
- `tail-restoration.log` SHA-256 `a7ece5ecc2110f165736dab712713a8ce541edd62b2c768d9abdaaebc400db1a`
- `fix-index.patch` SHA-256 `5abc0638058f20ab3ce5754ca8c99fd96320506d8ad6b23700a394bd488a7561`

## 保留未知与边界

- 只证明该输入、该句、该事件的离线 VM 行为；Node 文本替身没有真实 Canvas。该场景在 1216 px 播放器、30 px 字号、`24em` 最大宽度下复现了真实 DOM 的两行文本与换行（23/13 字），但未在真实 Chrome 重放验证修复后的像素时间；本轮未启动浏览器/媒体解码。
- 只覆盖 preview 路径的“已读页重现”缺陷；final 路径、跳转回看、宽度/字距变化等由现有回归覆盖，未新增真实观看证据。
- 修复杂志只处理尾部 provider word 对齐；preview 范围**起点**落在 provider word 内部时的既有行为未改、本任务未触发，保留为未知。
- 未修改 `dom-segment-analysis.json`、`short-preview-events.json` 或任何 managed16 原件；未操作 8002、PID 402361、真实 ASR。
- 本结果不支持全片可读性、其余 7 段短状态/60 秒空白或 #103 通过判定；这些由 Codex 继续审核。

## 补充：逐字复现、真实字段/采样顺序与兼容边界（2026-11-29，Codex 像素 Review 后）

Codex 已完成 managed16 全部 256 状态图、8 短段连续帧及 1589 范围的独立看图，确认重复页，原修复范围不变；本轮新增授权仍是同一离线定向回归，不是新的长诊断。本次补充不改产品/测试/fixture，只核对 RED 的逐字复现与真实输入保真，并核对 Codex 指出的兼容边界。

### RED 是否逐字复现旧页

是。基线探针逐步对照真实 DOM 文本（`baseline-boundaries.log`）：

- 媒体 898.13 秒显示真实旧页 `你好，喝什么了？仔细询问客人点的饮料品项，从收\n钱到转身制作客人的手摇饮，`（与 report 912851 ms 的 `visible_text` 逐字相同）。
- 媒体 904.48 秒再次显示**同一字符串**（`readPage` 与重现页 `JSON.stringify` 相等）；904.83 秒才切到真实下一页 `每个步骤都需要靠员工来完成。想维持饮料店门市正常\n运作，业者往往同时聘请兼职和正职人员`。
- `green-target.log` 的失败/通过断言都以真实 DOM 文本作 expected，而不是用实现自身输出当答案。

### 真实字段与采样顺序是否保留

`verify-evidence.cjs` / `verify-evidence.log` 逐项核对（exit 0）：

- 36/36 条消息与 recording 事件逐字节相同（`JSON.stringify(event)` 完全相等），包括 `type/beg/end/text/words/source_text/source_start/source_end/commit_reason/commit_id/revision/is_final/observed_after_ms/sentence_id` 等公开字段；没有裁剪或改写。
- 事件到达顺序按 `observed_after_ms` 单调不减；同一时刻的消息保持 recording 原顺序。RED/GREEN 的投递顺序与真实到达顺序一致。
- 148 个 tick 与 report `timeline_samples` 的 `observed_after_ms`/`media_time` 精确配对，未插值、未改采样点；期望文本等于 report 同一时刻的真实 `visible_text`。
- 与 RED 直接相关的采样 919051/919101 为空、919151–919501 为旧页、919551 为下一页，均来自真实 DOM。
- **明确边界**：fixture 是刻意子集，不是完整窗口。包含 sentence 51 的 `preview rev3–rev29` 全部 33 条与同句 subtitle partial 3/30 条（rev20/rev28/rev29），不含 `buffer`/`ready`/`end` 与其他句子。未投递的 subtitle partial 是非终稿原文，按现有代码不进视频叠层；buffer/ready/end 不参与该句普通原文的呈现路径。fixture 无 session/URL/key，也未写入原件绝对路径。

### Codex 指出的兼容边界：基线与修复 A/B

同一探针在基线与修复代码上跑真实事件窗口，`baseline-boundaries.log` 与 `fixed-boundaries.log` 只在 s51 窗口不同：

| 窗口 | 基线（blob `a3f1026`） | 修复（blob `d83a7ec`） | 结论 |
| --- | --- | --- | --- |
| s51 898–905 秒 | 旧页→旧页重现(904.48)→下一页(904.83) | 旧页→下一页(904.53) | 只消除已确认的重复；下一页落在其词起点 904.5 秒后 |
| s8 “明”尾字 25.13→25.68 秒 | `…涌现人潮明` → `…涌现人潮`（线→县修订） | 逐字相同 | 未改词语重组行为 |
| s57 “旗”撤回 1065.9–1069.2 秒 | `…新会期2` → `旗` → `…会期29号开议前…` | 逐字相同 | 空 commit 撤回语义未变，未复活“旗” |
| s59 “达到”尾词 1129.8–1130.5 秒 | `如何透过制度化达到` → `如何透过制度化` | 逐字相同 | 源文本仍保留“达到”的缩尾行为未变，未误判为撤回 |

因此本修复没有通过放宽 `completeRange()` 或绕过完整词保护来消除重复：`completeRange()` 与撤回/提交逻辑均未改；改动只在 `onPreview()` 收尾处，当 `completeRange()` 停在 provider word 内部时，把 `cue.text` 与 `cue.words` 一起对齐到最后一个完整 provider word（比原实现更严格地保留完整词），使已读边界和分页继续使用真实词时间。受保护词、活动页稳定、未读内容完整与真实源端撤回语义由既有前端回归（124/124、202/202）与本 A/B 探针共同核对；本 A/B 只是离线 VM 对照，不把“明”/“达到”等归因判定为通过，仍按 Codex 的 unknown 保留。

新增产物（均在 `logs/issue103-preview-reappearance/`）：

- `verify-evidence.cjs` SHA-256 `8326b04361293d8943044733920f6df831b90e7522debf06db6cbe4363e006b0`
- `verify-evidence.log` SHA-256 `e25e6b13359ad5886c1cafcdcac2b766c31c345dfce5e366b1695bbb60c91c8f`
- `baseline-boundaries.log` SHA-256 `15455591c193242eb21b0afeeefeb4e9f5ac84d4fa8da39cab3ceb0a1472ea7f`
- `fixed-boundaries.log` SHA-256 `2793bee8cd91bcf59f225c2a6c5e8bdb0be65a65238ffd4a58af0d13eb3b90d8`
- `probe-boundaries.cjs` SHA-256 `2dddeed9e188f77f8ec5f36fc7a2dcb6b6199942f80a7aa152b14e8c10468bc6`

## 追加：Codex Review 两项具体修订（ba3fff3 之后）

固定候选 `ba3fff3fdb508ff07db855b0de74cf6a844b0d1b`；Standards/Spec 并行只读审核未等待批准。按 Review 只做两项最小修订，未改 fixture，未启动浏览器/媒体/ASR/8002，未 git add/commit/push。新日志全部另名保存；`red-target.log`（`829a49f4…`）与 `green-target.log`（`dc757454…`）等原始日志哈希未变。

### 1. 兼容回归：有合法 source 范围但 words 缺失/无法对应的 preview 不得被裁空

Codex 用同一真实 HTML VM/public `onPreview` A/B 给出的消息为 `{sentence_id:'missing-timestamps',commit_id:0,revision:1,source_text:'Hello world.',source_start:0,source_end:12,text:'Hello world.',beg:0,end:2,words:[]}`（media=0.5）。`ba3fff3` 的 `wordThrough` 无条件生效：`allWords` 为空时 `wordThrough=before=0 < safeThrough`，于是 `cue.text` 被裁成空、`onPreview` 返回 null；b9 则保留完整文本并在 `captionSegments()` 走既有 `estimatedCaptionWords()` 回退。入口 `hasRange` 从未要求 words，把“词时间未齐”一律当作“范围尾部落在完整 provider word 中间”是本次修订要修的回归。

新增直接 spec 回归（`tests/frontend/caption_browser.test.cjs`）：

```js
test('a preview with a real source range but missing or unmatched word times keeps its text',()=>{
 // 每次新建 browser，media=0.5，同一 message；words 分别为 []、缺省、无法对应 [[0,1,'Goodbye']]
 // 断言 preview 返回 cue，且同步前后都可见 'Hello world'
});
```

RED/GREEN 与 A/B：

- 同一测试在 b9（`index.html` SHA-256 `c86364ea…`）通过：`compat-test-on-b9.log`，exit 0；说明断言编码的是 b9 的既有行为，不是实现自证。
- 在 ba3（SHA-256 `d616ccc…`）失败：`red-compat-optional-words.log`，exit 1，`actual:null`。
- 修订后通过：`green-compat-optional-words.log`，exit 0。

修复（`lisca/web/static/index.html`）：新增 `wordsMatchRange` 条件——仅当 provider words 的 normalized 拼接等于 `source[rangeStart,rangeEnd)` 的 normalized 文本（即 words 确实描述本段 committed range）时，才计算 `wordThrough` 并执行尾部对齐；否则保留 `safe.end`/`safeThrough` 与原词过滤，即 b9 的缺省/无法对应回退。未引入参数或抽象，未调整词时间。

### 2. 定向回归补齐 clear 断言

原新测试只收集非空文字转换，一个“旧页一直保留到下一页、从未清空”的错误修复也可能通过。现逐个真实采样记录 `currentEl.textContent` 并补充：

- 断言真实 clear 采样 `919051`/`919101` 为空；
- 断言第一个 clear 之后旧页不再出现；`replayWindowObservedAfterMs`（`919151`/`919501`）显式断言不是旧页，但不要求整个 replay 窗口为空——下一页可按真实词时间更早出现；
- 保留旧页先可见（首次出现不晚于 `readPageLastObservedAfterMs`）、下一页不丢失/不重复、旧页+下一页覆盖 source 前缀。

Node VM 边界：VM 的旧页结束在 904.26 秒，比真实 DOM 最后一个 readPage 采样 `919001`（904.33 秒）早一个 50 ms 样本；因此不要求 `919001` 在 VM 中必为旧页，只用真实 clear 采样与“清空后不得重现”。该边界原始失败探针保留为 `boundary-readpage-last-sample.log`。

### 回归与最终身份

| 检查 | 命令/身份 | 结果 | 日志 |
| --- | --- | --- | --- |
| 兼容回归 | 上方新增用例 | 1/1 pass | `green-compat-optional-words.log` |
| 定向回归（含 clear 断言） | `--test-name-pattern="preview revision after a read page"` | 1/1 pass | `green-target-clear-assert.log` |
| 分页小测试 | `node --test tests/frontend/caption_layout.test.cjs` | 15/15 pass | `green-caption-layout-followup.log` |
| 现有前端文件 | managed14 recording（SHA-256 `822946e549c3da1d8bd159fd334ff7574d4d2b2caf4afedffbc9ec15f1cae996`） | 125/125 pass，0 skip | `green-caption-browser-followup.log` |
| 全前端 | 同上 | 203/203 pass，0 skip | `green-all-frontend-followup.log` |

最终工作树（相对 ba3，未提交）：

| 文件 | blob | SHA-256 |
| --- | --- | --- |
| `lisca/web/static/index.html` | `18a3807b2ba725a0d46c1d8180dc8b4f8b992747` | `8d07ed79a2f8c62c6418b266f134c342d605e0f148f5d394bfe05d93f496ea67` |
| `tests/frontend/caption_browser.test.cjs` | `a9b37d693d1ec9557be5ecf2bc09acd56064334b` | `e167dca6f25f61dc83ddec6aeb56d0fdd03127bc272dcfe1d17ab21846f8bb2b` |
| `tests/frontend/fixtures/issue103-preview-reappearance.json` | `23793799cd8e58d0292209ac7468aa33808e4712`（未改） | `369f0c334364b8fd9f2a01def3b9873bf2d5699034358bebc8f503e4428c859c` |

新增日志（`logs/issue103-preview-reappearance/`）：

- `red-compat-optional-words.log` SHA-256 `2363a6b7154638a4d104b20c36547cd2c02d85cb2c7056feb0a7a3e308b59ac7`
- `green-compat-optional-words.log` SHA-256 `2b1946ae94417dbfe43f5ea6e903b935b28f63e4ebaaed8b2c187ca44145bf3f`
- `green-target-clear-assert.log` SHA-256 `093221fd8b6c6d9987ced9ea4367b0f235112a715975dffcb04cd564c3b1b351`
- `green-caption-layout-followup.log` SHA-256 `4c442db446cd96fefd4ec54a0d6ba4e9958b581f4d972651b721d5677800d6ab`
- `green-caption-browser-followup.log` SHA-256 `67322e4e8403ecb2768840b9d145079a85b0193f25002968af14ba7aaa19a8f2`
- `green-all-frontend-followup.log` SHA-256 `39c24d1fd597c7f71898cfbf77fd40e3e01be3fd6d2b098e1d2c71ae50c3f197`
- `compat-test-on-b9.log` SHA-256 `7a67b6d6f3d77ec46a4c979710a5d65bac6eaeedaaa751191ff1a2806c2e6fec`
- `fixed-boundaries-followup.log` SHA-256 `2793bee8cd91bcf59f225c2a6c5e8bdb0be65a65238ffd4a58af0d13eb3b90d8`（与基线 A/B 仍只在 s51 有差异，s8/s57/s59 逐字相同）
- `boundary-readpage-last-sample.log` SHA-256 `83ee7ee2308e9b6f872ddcb07a24c802dcb966047d9d533a59b17c96b8fa255f`
- `fix-followup-index.patch` SHA-256 `612f11cf7cd311541f78f38f3da14ff55bbbcd18bd0c554d756609e4352ee126`

### 保留未知与边界

- 仍为离线 Node VM 单场景：无真实浏览器、媒体解码、像素或 ASR 证据；本修订不支持 #103 或全片可读性通过。
- `wordsMatchRange` 只覆盖“words 完整描述 committed range”的收紧场景；部分 words/起点落在 provider word 内部等既有回退行为保持不变，未新增实验。
- 兼容用例使用 Codex 给出的同一条消息与 media=0.5；三种 words 形态覆盖空、缺省、无法对应。fixture 与 recording 身份未改；recording 实际 SHA-256 为 `1c35c24805202e…`，首字符笔误已由 host Codex 在 ba3 固定，本报告不重复改写。
- `node_modules/`、`package.json`、`pnpm-lock.yaml` 为子树 setup 的未跟踪文件，不纳入交付。

## 追加：两处 preview 短尾早显重复（4aa79ff 之后）

基线 `4aa79ff59c40d0b59ae8d08905be99bd9eeb73e3`（保留前两个修复提交与全部失败原件）。本切片只处理 s8“明”、s59“达到”两处残留尾词可见重复：未启动浏览器/媒体解码/ASR/8002，未 commit/push；新日志全部另名，旧 `red-target.log`/`green-target.log`/`red-compat-optional-words.log` 哈希未变。

### 真实序列与 RED

同一真实 HTML VM/public `onPreview`/`onSubtitle` 入口重放真实事件。页面的 `setInterval(syncSubtitle, 100)` 与 DOM 50 ms 采样之间存在固定相位；用 `observed_after_ms % 100 === 51` 的 100 ms tick 后，VM 逐字复现真实 DOM 的媒体时间与页面文本（其余相位不匹配），故 fixture 采用该真实同步节奏，不是新门限。

新增 `tests/frontend/fixtures/issue103-tail-duplicates.json`（2 例）与两条测试：

- `a preview tail fragment does not appear early and then again inside its full word`（s8）
- `a short provisional preview tail does not show before its page`（s59）

fixture 保留所选 20/34 条真实 preview+final 事件的全部公开字段与到达顺序，tick 与 report `timeline_samples` 的 `observed_after_ms`/`media_time` 精确配对；`verify-tail-fixture.log` exit 0。fixture 无 session/URL/key。

| 症状 | 真实 DOM 序列 | 基线 RED（同一 VM） |
| --- | --- | --- |
| s8“明” | 39851 ms 页尾“明”；40351 移除；media 38.379 再以“明年最低工资…”出现 | 39851 ms 显示 `…涌现人潮明`（`red-tail-s8-ming.log`，exit 1） |
| s59“达到” | 1147051–.101 ms“如何透过制度化达到”；随后缩为“如何透过制度化”；media 1132.066“达到减税…” | 1147051 ms 显示“如何透过制度化达到”，早于该词 1131.95–1132.43 s（`red-tail-s59-dadao.log`，exit 1） |

两条 RED 各自明确断言“已有可见前缀被拆出早显→消失→后续同一内容再现”；修复后分别 GREEN（`green-tail-s8-ming.log`/`green-tail-s59-dadao.log`，exit 0）。

### 原因与区分实验

三次短区分实验（本任务累计；每次观察都改变修复决定）：

1. 同步节奏校准：50 ms tick 或其它 100 ms 相位不能复现真实页；`phase=51` 精确复现 s8/s59 全部真实页面与时间戳。决定：fixture 用它作为“真实可见采样”的驱动节奏。
2. 页间大间隔分页（gap ≥1.5 s）：能拆开 s8 的“明”，但把真实句子停顿（29.75→31.47 s）也拆开，改变了原本正确的两行页。决定：放弃通用 gap 规则，避免误伤自然分句。
3. 短尾 commit 不向后合并：只对“最后一个 commit 的 words 总时长 <0.6 s 且 cue 还有前文”加页边；s59 另发现 `<0.6 s` 合并保护只读 `previewBreaks`，会把该页边重新合并且以空格拼接，故保护改用本次实际 `breakTimes`。两例均不再早显，既有 125 条前端测试全绿。

确认机制（两例同源）：非终稿 preview 的最后一个 commit 是短尾（s8“明”0.36 s；s59“达到”0.48 s）时，`paginateTimedWords` 为避免 <0.6 s 短页把它向后并入已显示的上一页；该词的实际语音时间远在其后，观众先看到它，下一 commit 到达后又重新分页把它移到后面的页，形成可见重复。s59 的后续源端逗号编辑使 commit 范围暂时失配，进一步触发页面缩短/重现；本次修复只保证短尾 commit 不向后合并，不改该源端改写语义。

### 修复

只改 `lisca/web/static/index.html`（10 行）：

1. `onPreview()` 为 preview cue 记录 `pageBreakBeforeTail`：最后 contiguous commit 的 words 总时长 <0.6 s 且尚有前文时，取其第一个 word 起点。
2. `captionSegments()` 对 preview cue 把该页边并入 `breakTimes`，并用同一 `breakTimes` 作为 <0.6 s 短页合并保护的判断，避免把刚保住的短尾重新合并。

未改 `caption_presenter.js`/`caption_preview.py`、词时间、源文本、分页评分、等待预算、50/100 ms 采样或 collector；已审 Canvas 测宽优化保持。

### GREEN 与兼容

| 检查 | 结果 | 日志 |
| --- | --- | --- |
| 两条尾词回归 | 2/2 pass | `green-tail-s8-ming.log`/`green-tail-s59-dadao.log` |
| s51 已读页重现、words 空/缺省/无法对应回退 | 2/2 pass | 既有 `green-target.log` 系列未改；本轮复跑通过 |
| `caption_layout.test.cjs` | 15/15 pass | `green-caption-layout-tail.log` |
| `caption_browser.test.cjs`（managed14 `822946e5…`） | 127/127 pass，0 skip | `green-caption-browser-tail.log` |
| 全前端（同上身份） | 205/205 pass，0 skip | `green-all-frontend-tail.log` |

兼容探针：s57“旗”空 commit 撤回窗口与基线逐字相同（`fixed-boundaries-tail.log`）；s51 仍不重现；现有撤回/替换、preview→final、resize/字距、seek 回看用例全绿。修复后真实序列：s8 早页不含“明”，media 38.379 只出现一次“明年最低工资…”；s59 `更要讨论`→`如何透过制度化`→空→`达到减税…` 各一次（`tail-duplicates-replay.log`）。

### 最终身份

| 文件 | blob | SHA-256 |
| --- | --- | --- |
| `lisca/web/static/index.html` | `484ca170f1d1f5c266ac8a63d799d5b56429a701` | `ba7edb44040d8efcb6a62d57cbfb49b1511f260e3df48056d8319a1f323933c1` |
| `tests/frontend/caption_browser.test.cjs` | `a9a23ab359f102297d9d12b5649ed0222b7da038` | `7d4aaf16b5915d7f6db4d565a6b0088d60493ba50498a924b34d48c2fe96c4f8` |
| `tests/frontend/fixtures/issue103-tail-duplicates.json` | `97215369df4ab46d700813267594440e14e568de` | `c9485eb5713c8228542faf18c33e44741f626a3823600dc3a019f18d059744da` |

新日志（`logs/issue103-preview-reappearance/`）：

- `red-tail-s8-ming.log` `e7c2f448…`；`red-tail-s59-dadao.log` `570d1125…`
- `green-tail-s8-ming.log` `3005d252…`；`green-tail-s59-dadao.log` `0347afae…`
- `green-caption-layout-tail.log` `eac8a64a…`；`green-caption-browser-tail.log` `6e85bba1…`；`green-all-frontend-tail.log` `fb09289f…`
- `fixed-boundaries-tail.log` `bccb10cb…`；`tail-duplicates-replay.log` `d182276b…`；`fix-tail-duplicates-index.patch` `1f84783d…`
- fixture 抽取/核对：`extract-tail-fixture.cjs` `5666a16d…`、`verify-tail-fixture.cjs` `6915ec9c…`、`verify-tail-fixture.log` `c69253b5…`

### 保留未知与边界

- 仍为离线 Node VM：没有真实 Chrome/像素复核；100 ms 相位 51 是对真实 DOM 序列的校准，不是产品参数。修复后的显示时刻由真实词时间与既有分页决定，未新增秒数门槛。
- 修复只覆盖“最后 commit 为 <0.6 s 短尾”的非终稿 preview；更长的 provisional 尾、其他句子的类似重组未审计。`<0.6 s` 沿用分页现有常量，未改其含义。
- s8 的“线→县”、s59 的“，”插入都是真实源端改写；本修复不伪装为撤回，也不改变其显示语义。
- 不授予全片可读性、同步/覆盖或 #103 通过；`node_modules/`、`package.json`、`pnpm-lock.yaml` 为子树 setup 未跟踪文件，不纳入交付。

## 追加：4aa 起点跨 provider word 兼容回归（Codex Review 补充）

这是新代码兼容 Review 的独立问题，不与 s8/s59 的像素重复混同；不据此声称真实 provider 发送过该形状，也不扩为新的 provider/全片实验。`4aa79ff` 固定对象未改，未 commit/push/部署，仍不浏览器/媒体/ASR/8002。

### 反例与 b9 契约

Codex 给出的合法消息（media=0.5）：

```json
{"type":"preview","sentence_id":1,"commit_id":0,"revision":1,
 "source_text":"abc def ghi","source_start":1,"source_end":10,"text":"bc def gh",
 "words":[[0,1,"bc def"],[1,2,"gh"]],"beg":0,"end":2}
```

满足 `hasRange`、`wordsMatchRange`；`completeRange` 为 `safe.start=3`/`safe.end=8`，`before=2`、`safeThrough=5`。4aa 的新尾部对齐把 `wordThrough` 算成 2，进而把 `cue.text` 裁到只剩空格并返回 null；b9 则保留 `cue.text=" def "`、`words=[]` 并走既有 `estimatedCaptionWords` 回退，可见完整 token `def`（`probe-start-boundary.cjs` A/B 实测，媒体 0.5 s）。

新增直接 spec 回归（`tests/frontend/caption_browser.test.cjs`）：

```js
test('a preview range crossing a provider word start keeps the visible complete token',()=>{ ... });
```

- 4aa RED：`red-start-boundary-token.log`，exit 1，`cue=null`、不可见。
- 修订后 GREEN：`green-start-boundary-token.log`，exit 0，`cue` 非空且可见 `def`。

### 修复

只改 `lisca/web/static/index.html` 的既有 `onPreview()` 尾部对齐：扫描 provider words 的 normalized 累积区间时记录 `startStraddles`（`safe.start` 是否落在某个 provider word 内部）。仅当 `wordsMatchRange && !startStraddles` 时才收紧尾部；否则沿用 b9 的 `safe.end`/`safeThrough` 与原词过滤，保留该形状的估算回退。未改源文本、词时间、预算、采样、provider 或分页评分；起点侧底层估算问题未重写。

s51 尾部对齐用例、s8/s59 短尾用例与 words 空/缺省/无法对应回退均保持通过；组合复跑 5/5 pass。

### 最终身份与回归

| 检查 | 结果 | 日志 |
| --- | --- | --- |
| 起点兼容回归 | 1/1 pass | `green-start-boundary-token.log` |
| 组合定向（s51、words 回退、s8、s59、起点） | 5/5 pass | 见各 RED/GREEN 日志 |
| `caption_layout.test.cjs` | 15/15 pass | `green-caption-layout-final.log` |
| `caption_browser.test.cjs`（managed14 `822946e5…`） | 128/128 pass，0 skip | `green-caption-browser-final.log` |
| 全前端（同上身份） | 206/206 pass，0 skip | `green-all-frontend-final.log` |

当前最终工作树（相对 4aa，未提交）身份；上一节表格为加入本兼容修订前的历史身份：

| 文件 | blob | SHA-256 |
| --- | --- | --- |
| `lisca/web/static/index.html` | `e8ef32e662d2e9c56bfa0dba3b43207b4fa3c03b` | `cee8704f42a570c28d2347a2ee413a52c434ac850a99cba1cd4531bfda2b5732` |
| `tests/frontend/caption_browser.test.cjs` | `c216ffb47451bd0214de3d68055e061b1679684c` | `dadd06e3ec100cf7ba720bf466906758987ce8b769745f4eeea7dfff8ec92d0c` |
| `tests/frontend/fixtures/issue103-tail-duplicates.json` | `97215369df4ab46d700813267594440e14e568de`（未改） | `c9485eb5713c8228542faf18c33e44741f626a3823600dc3a019f18d059744da` |

新增日志与组合补丁（`logs/issue103-preview-reappearance/`）：

- `red-start-boundary-token.log` `1359364f…`；`green-start-boundary-token.log` `508f80b3…`
- `green-caption-layout-final.log` `e50ff959…`；`green-caption-browser-final.log` `54daf5db…`；`green-all-frontend-final.log` `f2796126…`
- `probe-start-boundary.cjs` SHA-256 `81a4d65d552c6053216d6eef108d38c7b7537b5a29d13d7c5cd60653af646c3c`（b9/4aa A/B 探针）
- `fix-all-three-index.patch` `8388d9c0…`（相对 4aa 的最终 69 行补丁；上一节 `fix-tail-duplicates-index.patch` 保留为 s8/s59 阶段历史）
- s8/s59 原有 RED/GREEN 日志未覆盖（`red-tail-*`/`green-tail-*` 哈希与上一节一致）

### 保留未知

- 该形状在真实 provider 的出现频率没有证据；本次只固定 b9 已可显示的契约，不改变 provider 行为判断。
- 起点侧未被 `completeRange` 覆盖的其它估算/对齐问题未修复；本修订只避免新尾部对齐在 `safe.start` 跨 provider word 时吞掉既有完整文本。
- 仍为离线 Node VM；不授予全片可读性、同步/覆盖或 #103 通过。

## 追加：2a98a90 提前准备短句兼容（Codex Review）

基线 `2a98a9079f6e0684235e96adf0437541a06f49c3`。Codex 独立 VM/public `onPreview` A/B 发现：两条正常公开 preview 在 media=0 全部提前到达、之后无输入变动时，候选把本可整页呈现的短句拆出 0.4 s 末页（首 `Hello` 页为 2 s）；b9 保持一页。未启动浏览器/媒体/ASR/8002，未 commit/push；此前 s8/s59、起点兼容的 RED/GREEN 日志未覆盖。

### 反例与 b9 契约

```json
{"type":"preview","sentence_id":1,"commit_id":0,"revision":1,"source_text":"Hello world.","source_start":0,"source_end":5,"text":"Hello","beg":10,"end":12,"words":[[10,12,"Hello"]]}
{"type":"preview","sentence_id":1,"commit_id":1,"revision":2,"source_text":"Hello world.","source_start":5,"source_end":12,"text":" world.","beg":12,"end":12.4,"words":[[12,12.4,"world"]]}
```

media 10.5/11.9/12.01/12.39/12.41 的 A/B（`probe-prepared-short-phrase.cjs`）：

| 候选 | 10.5/11.9 | 12.01/12.39 | 12.41 |
| --- | --- | --- | --- |
| b9 | `Hello world` | `Hello world` | 空 |
| 2a98 | `Hello` | `world` | 空 |

2a98 的 `pageBreakBeforeTail` 在最后一个 commit（`world`）总时长 0.4 s <0.6 s 时把 commit 边界 `12` 变成强制页边；两页分别为 `[10,12]`、`[12,12.4]`。两条消息都提前到达、字/词/时间精确对应、正常宽度可整页容纳，且没有积压/迟到/源端改写，属于应该保留的原行为。

### RED 与修复

新增测试（`tests/frontend/caption_browser.test.cjs`）：

```js
test('a fully prepared short phrase keeps its single page instead of splitting at the last commit',()=>{ ... });
```

- 2a98 RED：`red-prepared-short-phrase.log`，exit 1，media 10.5 实测 `Hello` 而非 `Hello world`。
- 修订后 GREEN：`green-prepared-short-phrase.log`，exit 0；10.5/11.9/12.01/12.39 均为 `Hello world`，12.41 为空。

修复只收紧 `pageBreakBeforeTail` 的成立条件（`lisca/web/static/index.html`，5 行 diff）：新增 `rangeEnd < sourceChars.length`。含义是“已提交范围停在已知 source 文本末尾之前”，即尾部 commit 是**句中暂定尾段**；若提交范围已经到达已知 source 末尾，尾部可能是已准备完整的短句，应保留 b9 的单页行为。修复不是针对 `Hello` 文本的特例，也没有新增字数/时长阈值；`<0.6 s` 仍是原分页常量，只作为结构条件的一部分。

### `<0.6 s` 短尾规则的真实适用边界

`pageBreakBeforeTail` 仅在以下条件全部满足时成立：

1. 消息走非终稿 preview cue（`onPreview`，`previewSubs.includes(s)`），不作用于 final；
2. 已有前文（`contiguous.length > 1`）；
3. 最后一个 contiguous commit 的 words 总时长 <0.6 s（沿用分页既有短页常量）；
4. 已提交范围 `rangeEnd` 小于 `source_text` 长度，即 source 已有后续已知文本、该 commit 是句中暂定尾段。

因此它不是“所有短词/短促语音都要独立翻页”的规则：提前准备好的完整短句、终稿、words 为空/无法对应走估算回退的形状均不触发。本次只证明该结构条件对应两条真实重复与这条反例；不据此授予其它句子或全片可读性。

### 回归与最终身份

| 检查 | 结果 | 日志 |
| --- | --- | --- |
| 提前短句兼容 | 1/1 pass | `green-prepared-short-phrase.log` |
| 组合定向（提前短句、s51、words 回退、s8、s59、起点） | 6/6 pass | 见各日志 |
| `caption_layout.test.cjs` | 15/15 pass | `green-caption-layout-prepared.log` |
| `caption_browser.test.cjs`（managed14 `822946e5…`） | 129/129 pass，0 skip | `green-caption-browser-prepared.log` |
| 全前端（同上身份） | 207/207 pass，0 skip | `green-all-frontend-prepared.log` |

| 文件 | blob | SHA-256 |
| --- | --- | --- |
| `lisca/web/static/index.html` | `117021067bf36edd973b1b583f76a780d06efe13` | `4ff20854a5b4968cfd2a9276280174d568e7013b22b5460eef4f798faa511faa` |
| `tests/frontend/caption_browser.test.cjs` | `0875a4f34c7ab9678c8f00eaf88bac4609d3f965` | `259385e78130510def090baab38224c5245ba51e9775a43d12b56d9de76d8fce` |
| `tests/frontend/fixtures/issue103-tail-duplicates.json` | `97215369df4ab46d700813267594440e14e568de`（未改） | `c9485eb5713c8228542faf18c33e44741f626a3823600dc3a019f18d059744da` |

新增日志与增量补丁（`logs/issue103-preview-reappearance/`）：

- `red-prepared-short-phrase.log` `9cb38654…`；`green-prepared-short-phrase.log` `5d0e1b66…`
- `green-caption-layout-prepared.log` `62f7d1da…`；`green-caption-browser-prepared.log` `03a77403…`；`green-all-frontend-prepared.log` `bb764840…`
- `probe-prepared-short-phrase.cjs` `4d86e22c…`（b9/2a98 A/B 探针）
- `fix-prepared-short-phrase-index.patch` `10426c94…`（相对 2a98 的 5 行条件收紧；此前的 `fix-all-three-index.patch` 与 s8/s59 日志保留为历史）

### 保留未知

- 仍为离线 Node VM；无真实 Chrome/像素复核，未做真实浏览器短窗验证。
- 规则的新结构条件只覆盖“已知 source 后仍有文本的短尾 commit”；source 末尾的暂定短句、其它句子、真实 provider 形状分布与本片其它时段未审计。
- 不授予全片可读性、同步/覆盖或 #103 通过；`node_modules/`、`package.json`、`pnpm-lock.yaml` 为子树 setup 未跟踪文件，不纳入交付。

## 最终状态四层（2026-11-29，收束）

- **代码**：本地前端回归 207/207 pass；使用既有真实输入录制身份（managed14 `822946e5…`、managed16 事件 fixture），未改词时间或源文本。
- **CI**：最新 preview 候选尚未 push，未运行远端 CI；历史 b9 的 CI 绿只属于 b9，不能支持本候选。
- **运行时**：该 preview 修订尚未在真实 Chrome/媒体/8002 验证；本任务未启动浏览器、媒体解码或真实 ASR。
- **产品**：全片可读性及 #103 仍未通过；新增 ASR 额度已用于 managed16，不再启动 ASR。

对应 Standards 发现 AGENTS.md:33：代码、CI、运行时与产品验收分别报告。
