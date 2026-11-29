# #103 取消后旧代次 WebSocket 帧：实现与验证

日期：2026-11-29，Asia/Shanghai。范围：补最后未执行的“取消后旧代次消息竞态”浏览器旅程，并在固定候选上取得可复核证据。本文只支持本次离线夹具、该输入和该观察窗口；#103 仍开放。

## 结论

- 在现有真实页面、真实 STOP/DELETE/WS 路由上新增通过旅程：从活动会话取得一条真实 `subtitle` 帧，在 WebSocket 传输边界暂扣其 `onmessage` 交付；真实 STOP 后明确交付给保留的旧 handler，再开新内容后再次交付，均未复活或污染当前状态。
- 该帧确实交付到了旧 handler：页面记录到旧 socket 的 handler id 1 被调用；新内容的新 socket handler id 为 2，交付仍走 id 1。旧 handler 源码为 `(e) => receiveMessage(JSON.parse(e.data))`，未调用私有 `receiveMessage`，未直接修改 generation 或业务状态。
- 现有代次守卫（`lisca/web/static/index.html` 的 `receiveMessage` 顶部 `generation !== connectionGeneration` 检查）在本场景下足够，因此本切片没有确定的产品 RED：未改产品代码，未新增前端窄回归。
- `tests/browser/e2e_original_lifecycle.py` 4/4 通过（原三项旅程保持通过）；全前端 `node --test tests/frontend/*.test.cjs` 在 `LISCA_ISSUE103_RECORDING` 指向的记录上为 196 pass / 0 fail / 0 skip。

## 候选、输入与环境

- 基线提交：`4d7483778e8ceeb62a40773c4561e969d9587167`；测试运行时工作树差异指纹 `b98ad0a2203a1ee626eca42bccefc86ede69dd1c825c4eaadf3dde08d51019a4`。
- 被测旅程文件 SHA-256：`19b0a6abb0ec31a1f0a76bf8f1f76247f111f8a4deab3fe75e61e041728f15b9`。
- 离线夹具进程 `294047`，`simulated_recognition=true`；数据目录与生成媒体位于 `logs/issue103-late-ws-20261129/fixture-data/`、`logs/issue103-late-ws-20261129/fixture/`。没有真实 ASR、账户探针或公网 WebSocket。
- 输入媒体 `controls.mp4` SHA-256：`8250fd6827511873ef642eca0994655b96bee75a26fbd8d23cb270eb1cd33e64`。
- 全前端录制回放输入：`/media/wbb/KEKE/LiscaAcceptance/caption-rd-20261128/zh-local-managed14/zh-local-managed14.recording.json`，SHA-256 `822946e549c3da1d8bd159fd334ff7574d4d2b2caf4afedffbc9ec15f1cae996`（与同目录 `artifacts.sha256` 一致）。

## 方法

1. `page.add_init_script` 包装原生 `WebSocket` 构造函数与 `WebSocket.prototype.onmessage` 访问器，只改变消息交付时机，不改变 server 创建/发送事件、页面 generation 或字幕业务函数。
2. 页面可见首句后，武装只扣一条 `subtitle`/`preview` 的规则（`sentence_id >= 4`）。第 4 句真实帧在进入页面 handler 前被持有；后续帧正常交付。记录 socket id/URL、handler id、handler 源码、原始 payload 与时间。
3. 实际点击页面 STOP，等待 DELETE 200、引擎关闭、`active=0` 且状态为 `已停止`；确认该帧原文不在停止后的历史里，然后把它（文本追加唯一标记）作为 `MessageEvent` 显式交付给旧 socket 的同一 handler。
4. 在同一页面填回控件媒体并点 START 开新内容；等新会话可见首句后，再向同一旧 handler 交付同一帧，并检查新会话状态、历史、媒体与控制计数。
5. 每条注入都记录标记、注入 payload SHA-256、交付的 handler id；页面侧同时报告 handler 调用结果和 socket/handler 分配表。

固定运行标识：`20261129T121323-114287`。标记分别为 `[LATE-WS:20261129T121323-114287:after-stop]` 与 `[LATE-WS:20261129T121323-114287:new-content]`。

## 持有帧身份

| 项 | 值 |
| --- | --- |
| 类型 | `subtitle` |
| 句子/修订 | `sentence_id=4`，`revision=0` |
| 时间 | `beg=6`，`end=7.8` |
| 原文 | `Prepared sentence 4.` |
| 原始 payload SHA-256 | `e5f116766d0bc15e8bf104ea3edebaf5a829a8503a6be844d65e8be7441bc904` |
| socket / handler | socket id 1，handler id 1 |
| handler 源码 | `(e) => receiveMessage(JSON.parse(e.data))` |
| 旧会话 token SHA-256 | `05016099ac26eca8869c5dd85d24db930ce87ffe9cf84382f5293b2ffff7d2c6` |
| 扣留时刻 | 页面 `performance.now()≈6134 ms` |
| 停止前已交付？ | 否；其原文不在停止前、停止后的历史中 |

## 停止后交付

真实 STOP 对应 DELETE 200（`{"ok": true}`），旧引擎 `id=11` 已关闭，`started=11`、`active=0`。把持有帧注入旧 handler 后：

| 观察项 | 注入前 | 注入后 |
| --- | --- | --- |
| 交付 handler | 旧 socket handler id 1 | 同一 id 1，`handler_called=true`，无异常 |
| 注入 payload SHA-256 | — | `dd320eadd35b08cd739734e6f0f0509c0a71b24022bb64fdbe6d965167ea4416` |
| 当前字幕 | `""` | `""` |
| 状态 | `已停止` | `已停止` |
| 历史 | 3 句（1–3） | 逐字相同，无标记 |
| 视频 | `time=0`，`paused=true` | 逐项相同 |
| 媒体事实 | currentSrc 相同，`duration=null`，`readyState=0` | 逐项相同 |
| `audio_seconds` | `49.30000000000043` | `49.30000000000043` |
| 旧引擎 feed 条数 | 79 | 79 |
| `started` / `active` | 11 / 0 | 11 / 0 |
| POST / 创建响应 | 5 / 5 | 5 / 5 |
| 引擎条目数 | 11 | 11 |

该阶段是“真实 STOP 已完成后，明确交付一条旧代次帧”的观察；注入的标记没有出现在字幕、历史或状态中。

## 新内容阶段

停止后在同一页面重新填入同一夹具并 START：新会话 `started=12`、`active=1`、POST/响应 `6/6`，新 socket id 2，新 handler id 2。新内容首句已可见（`Prepared sentence 1`），旧句 4 原文尚不在新历史中（新连接重置 `captionRevisions` 后该句仍新鲜）。

| 观察项 | 注入前 | 注入后 |
| --- | --- | --- |
| 实际交付 handler | — | 旧 socket handler id 1（不是新 handler id 2） |
| 注入 payload SHA-256 | — | `9a6b56c813d7182258f15a01b417f0300fee08705e5371d4919f08bedac5f8d8` |
| 当前字幕 | `Prepared sentence 1` | `Prepared sentence 1`，无标记 |
| 状态 | `字幕已就绪，继续播放` | 相同，无标记；未回到停止态 |
| 历史 | 首句一行 | 相同，无标记；旧句 4 未混入 |
| 视频 | `time=0.316016`，`paused=false` | `time=0.624170`，`paused=false`；未回退或重载 |
| 媒体 src / duration / readyState | `/video?...controls.mp4` / 40 / 4 | 相同 |
| `started` / `active` | 12 / 1 | 12 / 1 |
| 引擎 | id 12，未关闭 | 同一 id 12，未关闭；条目数 12 |
| POST / 创建响应 | 6 / 6 | 6 / 6 |

`audio_seconds` 与 feed 条数在该阶段自然前进（51.6→52.0、23→27），属于新会话仍在接收音频的预期，不作为“复活”指标；新会话的 started/active/引擎/POST 计数保持不变。

## 判定与边界

- 本旅程在现有产品代码上通过，没有确定 RED，因此未做最小产品修复。通过只说明该夹具、该输入和该观察窗口下旧代次消息未复活/污染；不证明其他消息类型或所有时序。
- 本次只实际扣留并重放了 `subtitle`；`controls` 场景没有 `preview` 帧，`preview` 分支仍为未覆盖的 unknown，不能据本结果宣告通过。
- 夹具是离线识别替身，不包含真实识别、账户或公网输入；本文不授予真实服务商、长片或发布验收。
- 停止后 300 ms 与旧引擎关闭等待是测试观察范围，不是产品规格时限。
- 原三项 lifecycle 旅程和 controls 旅程的既有范围不变；本切片没有重复运行 controls 全旅程。
- #103 仍开放；关闭审计中的正式采样连续性、全片可读性、远端交付等未完成项不由本切片改变。

## 复跑与产物

```sh
# 仅离线夹具占用 8002 时运行；脚本自身校验 simulated_recognition=true。
python tests/browser/e2e_original_lifecycle.py

LISCA_ISSUE103_RECORDING=/media/wbb/KEKE/LiscaAcceptance/caption-rd-20261128/zh-local-managed14/zh-local-managed14.recording.json \
  node --test tests/frontend/*.test.cjs
```

原始产物位于 `logs/issue103-late-ws-20261129/`：

- `lifecycle-report-run2.json` SHA-256 `73d615ae73a9cd20fecfe2f6b74f0525c22d197e75aad21bcbbb2c553e174c6b`。
- `lifecycle-run2.log` SHA-256 `ad1a178360e26acb0da14e2f201aa536934cf8a7987de7192fa31d6b9906f782`。
- `frontend-tests.log` SHA-256 `716e4e7babddc914b729d4cde8411b618fe10e62533b2da9fc5f969a0318b668`。
- `host/prep.txt`、`host/start-fixture.status`、`host/restore-service.status`、`host/verify-service.status`、`host/cleanup-audit.txt` 记录服务身份、夹具启动、恢复和清理。

## 服务恢复

测试前核对普通 8002 为 PID 273104（本工作树、数据目录 `acceptance-20261128`、无 WS 连接），停止后启动唯一离线夹具；完成后停止夹具并恢复同一普通服务 PID 297808。恢复后：

- 首页 200，`/__fixture/state` 404，`/api/cloud` 为 `configured=true, saved=false`。
- 唯一 8002 监听，PID 297808；数据目录 `acceptance-20261128`；relaunch 环境 12 项与捕获文件逐项相同；0 条 WS 连接。
- `index.html` HTTP/文件均为 `c86364ea6254f58a7d77174cc3a00eac499d55ab205c7b62f26eeec07953fb29`；`playback_guard.js` 均为 `6419fa356e8847c751824744050eb14406944edc9ecd3f2cc3ee058eff1e42bd`；`caption_presenter.js` 均为 `f8c7466d9ca7b7adf229c872307cc4947db9a38c6ca4ead1c326860c45687860`。
- 无夹具/Playwright/无头 Chrome 残留；临时 relaunch 环境文件与 stale `fixture.pid` 已删除。
