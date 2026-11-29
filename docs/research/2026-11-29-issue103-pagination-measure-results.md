# #103 修复：同次字幕分页复用文本测量（小切片）

日期：2026-11-29（Asia/Shanghai）。执行者：DSH worker（launch preamble 可见模型 `deepseek-flash`；effort 未在本 shell 暴露，未从静态 harness 字段推断）。本任务只改字幕分页的文本测量缓存并补回归：未启动浏览器/媒体解码/8002/真实 ASR，未生成录屏，未 push/PR/merge，父工作树只读。

## 输入身份与基线

- 隔离子树：`/home/wbb/orca/workspaces/stream-with-asr/issue103-pagination-measure`，基线 commit **51f258892c5ed3337d0ca60970ecd5a1c0f0cc95**（核对一致）；父树 `issue103-progress-replay` 未写。
- 证据来源（只读）：`docs/research/2026-11-29-issue103-trace-managed15-results.md` 与 `logs/issue103-recorded-replay-20261129/trace-managed15-20261129.*`。1518 s 长任务 114.525 ms，任务内 52/68 CPU 样本在 `measure`/`measureText`，GC 16.164 ms 为次级，Layout 0.181 ms。
- 固定输入：录制 `zh-local-managed15.recording.json`，sha256 `0ed7c51bb858cdc6ce5155273df026302230ae739444038cc5e2022376c2187f`；事件 `seq=21340 / sentence_id=77 / revision=5 / observed_after_ms=1518029`，text `学生聚集聊天，突然出现骚动，一名国三少年涉嫌`（22 码点），13 个真实 wire words。测试 fixture 记录原始 beg/end、wire words，以及按 `index.html` `captionSegments()` 规则算出的 `rawStart/rawEnd`（`tests/frontend/fixtures/issue103-seq21340.json`）。
- 候选：本提交，父 commit 为上述基线。

## 修复与入口选择

`lisca/web/static/caption_presenter.js`：

1. 新增 `memoizedMeasurement(measureText)`：一次同步分页内用 `Map<string, width>` 共享测量结果；Map 是函数局部变量，分页返回即释放，不跨调用、不跨字体。
2. `paginateText` 与 `paginateTimedWords` 在入口包一层，所有内部候选（`naturalGroups`、`balancedTextPages`、DP 的 `wrapTokens`、`splitWideToken`、页 `weight`）使用同一测量函数。
3. `createTextMeasurer` 的私有 Canvas 只设置一次 `context.font`；不缓存宽度，因此之后字体加载仍会影响新测量。

选共同入口的原因：热点是 DP 对重叠 token 前缀反复调用 `wrapTokens`，其内部经 `wrapTokenRows`/`splitWideToken` 到同一个 `measureText`；只改某一个 helper 会漏掉其他候选与 `weight` 求和，且 `paginateText` 的尾部平衡有同类重复。分页算法、候选 score、0.6 s 规则、词边界、页时长、准备等待、guard、`onSubtitle` 时序均未改。

## 成本对照（node canvas 替身，不是浏览器耗时）

替身宽度：Han=fontSize，其他=0.55×fontSize，字距由产品代码相加。计数为原生 `measureText` 调用与 `font` setter 次数：

| 输入 | 原生测量 baseline → candidate | 注释 |
| --- | --- | --- |
| seq21340 narrow-76（30px） | **127 → 21** | candidate 等于该次调用的不同字符串数 |
| seq21340 medium-140（30px） | **210 → 26** | |
| seq21340 large-64 + letterSpacing 2px | **149 → 22** | |
| seq21340 full-720（30px） | **728 → 58** | |
| seq21340 plain narrow-76 | **58 → 20** | `paginateText` 同入口 |
| seq21340 plain medium-140 | **47 → 19** | |
| 混合词边界（25℃/OpenAI's/GPT-4.1/3.5kg）+ letterSpacing 1.5px | **151 → 36** | |

字体 setter：四个 timed 配置 baseline 合计 1214 次；candidate 只在两个 font key 首次使用时各 1 次（合计 2）。

基线 RED（同一新测试放在基线树上跑）：新增 5 条中 4 条失败——`narrow-76: 127 native measurements, baseline 127`；volatile-measure 直接断言得到 `['a\nb']` 而非 `['ab']`。语义 golden 在基线与候选均通过，说明“页面文本/beg/end/weight 不变”的期望来自基线而不是候选自身。

## 语义回归与测试

- 基线/候选分页结果（text、beg、end、weight）在上述 7 组输入上逐字节一致（`JSON.stringify` 对比）；fixture 存的是 baseline 期望值。
- `node --test tests/frontend/caption_layout.test.cjs`：**15 pass / 0 fail**（原有 10 + 新增 5）。新增覆盖：seq21340 定时分页 4 组宽度/字号/字距、plain 入口、混合词边界、同次重复候选复用、跨调用/跨字体不污染、字体度量变化可见。
- `LISCA_ISSUE103_RECORDING=…/zh-local-managed14.recording.json node --test tests/frontend/caption_browser.test.cjs`：**123 pass / 0 fail**。
- 全前端 `node --test tests/frontend/*.test.cjs`：**200 pass / 1 skip / 0 fail**（skip 为未设录制环境变量的录制回放用例）。

## 缓存生命周期与字体边界

- 生命周期 = 单次 `paginateTimedWords`/`paginateText` 调用：第二次调用会重新测量（测试断言两次调用次数相同且 >0），不读取上一次的宽度。
- 不同 font/letterSpacing 由 `createTextMeasurer` 的既有 key 区分；测试用 30px 与 64px+2px 两个 measurer 对照各自 baseline weight，确认无串用。
- 字体加载边界：measurer 不缓存宽度，同一次加载前后两次分页会重新走 `measureText`；测试用“同 measurer、度量尺度变化”断言第三次分页输出随新度量改变。
- 已知边界：`context.font` 只设置一次依赖私有 Canvas 无外部写入；未新增全局缓存监听，也未做跨页面宽度缓存。

## Unknown / 未验收

- node Canvas 替身不证明真实浏览器时间；本切片**没有**重测 114.5 ms 任务，不能声称该长任务已降到某个毫秒数，也没有证明原 99 ms 或其余 11 个 gap。
- 正式连续性验收、真实浏览器/媒体、录制回放性能验证均未在本任务执行；修复验证与正式验收需在 Codex Review 后分别另行记录。
- 仍 unknown：字体加载后 Canvas 度量变化在真实 Chrome 的幅度；缓存对极端长句的峰值内存（Map 只按不同候选字符串增长，函数返回释放）。

## 追加：真实 Chrome Canvas 修复验证（2026-11-29，后续授权运行）

> 上文“未启动浏览器/未做真实浏览器验证”描述的是此前的小切片；本节是
> Coordinator 在 Codex Review 后另派发的**一次**真实 Chrome 运行，不改变上文
> 任何原始事实。运行脚本冻结 SHA-256
> `b61fc6aada2f4913ddfc67a94ac43f2b7f2cd1076182b1169710f33133a79bee`，运行
> 前后一致；输入 candidate 仍 `2e374ac954345b719409d28d1c673f29b145e363`，
> HEAD `b12b5d75a95a9ba12cf4a96dda2eec3ead045510`（仅新增字距测试），基线
> `51f258892c5ed3337d0ca60970ecd5a1c0f0cc95`。

命令（只执行一次，未重试；GNU timeout 57 s + kill-after 3 s）：

```bash
timeout --signal=TERM --kill-after=3s 57s \
  /home/wbb/.local/share/stream-with-asr/dev-venv/bin/python \
  logs/issue103-canvas-pagination-20261129/verify_real_canvas_pagination.py \
  --run --label real-canvas-b12b5d7-20261129 --browser-budget 45
```

- exit `0`，`status=passed`，94/94 checks 通过；Chrome `156.0.8078.47`
  (`/usr/bin/google-chrome`)，viewport 1280x800，baseline 后 candidate 两个
  独立 context；浏览器观察 `0.958 s`。
- 真实 Chrome 原生计数（每配置 4 次调用）：full-720 `728→58`、narrow-76
  `127→21`、large-64+spacing2 `149→22`、plain medium-140 `47→19`；总计
  `4204→480`。原生 font setter `4204→2`（两个新 font key 各 1 次，复用 key
  0 次）。candidate 每次 native 次数等于该次不同字符串数，warm 仍重新测量。
- 每个配置 baseline/candidate 完整页 `text/beg/end/weight` 逐字节相同；native
  宽度与 wrapper 返回宽度逐样本相等（`max_abs_diff=0`），30px vs 64px 同文本
  宽度不同；`document.fonts` loaded；`#current` computed font 为
  `600 30px / 43.5px "Segoe UI", "Microsoft YaHei", sans-serif`。
- 隔离：两 variant 各 12 HTTP（11 forwarded page/static、1 mock cloud config、
  0 reject），WS attempts 0，媒体请求 0，control writes 0；每 variant 仅 1 次
  page 级 `/caption_presenter.js` override；未点击 start、媒体元素
  `currentSrc=''`/`readyState=0`、真实 session/provider=0。
- ownership：marker `LISCA_ISSUE103_CANVAS_RUN=620d93b2d6f24eff93812caa9dffcc26`
  启动后未匹配到新 Chrome（`new_chrome_pids=0`、`marker_matched_pids=0`），
  ownership **unknown**，cleanup `attempted=false`，未按裸 PID 杀进程；运行后
  沙箱可见 `/proc` 中 marker 0、无可见 Chrome-like/Playwright profile，但由于
  unknown，不声明全主机无残留。
- 8002 运行后仍只有 `127.0.0.1:8002` 一个 listener；`/` 200
  `c86364…`、`/player.css` 200 `3bb4d3…`、`/caption_presenter.js` 200
  `f8c746…` 与运行前一致；`/fixture` 与 `/__fixture/scenario` 均 404；未停止/
  切换/写入 8002。
- 原始报告 SHA-256
  `82a67d3764d770c683337a5e11e965877b7adb049629ea0c5217d62492a48e43`；
  细节与原始 stdout/stderr/started 见
  `logs/issue103-canvas-pagination-20261129/run-results.md`。

**范围结论**：仅该真实 Canvas 修复场景授予“native 测量调用减少、完整分页输出
相同、字体/字距行为一致”。baseline 先/candidate 后的耗时为观察值，不构成严格
A/B 加速比；正式 50 ms/100 ms 连续性、全片可读性、原 114.5 ms 任务仍 unknown，
真实 ASR 未运行。未 commit/push。
