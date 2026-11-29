# #103 处理中控制与取消：离线真实浏览器结果

日期：2026-11-29，Asia/Shanghai。执行者：DSH（Codex 负责研究、派发与最终审核）。
本记录只支持离线识别替身下、真实播放器/路由/会话的控制行为，不授予长片正式连续性、真实识别质量或整票通过。

> 轮次说明：本文包含两轮记录。开头至“原始产物与复现”为**初轮**（2026-11-29 上午）原文，数值与结论未改写；文末“Review 后修订轮”是应 Codex Review 对两处断言强度与请求计数方式的修订，新增产物单独存放于 `logs/issue103-controls-20261129/review-fixes/`。两轮都不改变产品代码。

DSH 运行时：Orca 终端状态显示 `deepseek-flash · ● 1 · max`（按运行配置显示；未从配置文件另行核对强度标记含义，不推测）。会话 `4de42517-a9df-48a4-9010-215a468726fc`，profile `dsh-tui`。

## 结论摘要

- 复用并补齐 `tests/browser/e2e_original_controls.py`：处理中暂停不新启动识别、不增加音频投送；区间内跳转复用；区间外拒绝不新建识别；接受后只新建一个识别、从目标位置投送音频、旧识别关闭；30 秒长暂停后从暂停位置重建一个识别。
- 在 `tests/browser/e2e_original_lifecycle.py` 增加“识别已经工作时停止”的旅程 `stop-working-recognition`：取消前有 active 识别、可见字幕、未完成状态；点击真实停止按钮后得到对应 session 的 DELETE 200（`{"ok": true}`），旧引擎关闭，`active` 归零，状态反馈为“正在停止云端处理…”→“已停止”；随后 3 秒观察窗口内无新音频投送、无新识别、无自动恢复。
- 基线先跑已有 journeys 时出现两次可复现 RED，均定位为**测试陈旧**（字幕末尾标点、上传后需显式开始），不是产品缺陷；只改测试，未改产品代码。控制/取消行为本身全部通过，没有编造产品修复。
- 全前端回归：`node --test tests/frontend/*.test.cjs` 195 pass / 1 skip / 0 fail。
- 8002 已恢复普通服务；夹具、浏览器与测试任务已清理。

## 候选与输入身份

| 项 | 值 |
| --- | --- |
| 基线 HEAD | `4d7483778e8ceeb62a40773c4561e969d9587167` |
| 产品代码 diff 指纹（`git diff HEAD -- . ':(exclude)tests/browser'`） | `74b0f392b2ba38f0f3e4a2eb25ed70fb6420fe1abbaf0a9fecd07c403ac70fc3`（测试改动前后一致；本轮未改产品代码） |
| 测试运行时候选指纹（含测试改动，`git diff HEAD`） | controls run2：`2c196eb5…`；lifecycle run3：`d7d45c15…` |
| `e2e_original_controls.py` | `9486504baac1cf2265b4346a0f15ad6ac3fb489bbc93070a236c9dacc6148e9d` |
| `e2e_original_lifecycle.py` | `703e91d0200e110003a289102a9310d9362a4cee895f4ad56a87d50a329b760e` |
| 夹具输入 `controls.mp4`（40 s） | `8250fd6827511873ef642eca0994655b96bee75a26fbd8d23cb270eb1cd33e64` |
| 夹具输入 `normal.mp4`（8 s） | `490af4ca5b1db95cca2778f2443fae97b54123af755af5660438795b603c7c03` |
| 夹具输入 `long.mp4`（12 s） | `73a0b138e5857bbe524ebd4da181aa739adb1acd531faf14e6eb6e72ddd689b3` |

夹具进程输出 `simulated_recognition=true`（`/__fixture/state`）。夹具媒体与 `LISCA_DATA_DIR` 均放在 `logs/issue103-controls-20261129/` 下的隔离目录，未写入既有数据目录。

## 边界与授权

- 只使用离线识别夹具；真实播放器、HTTP 路由、WebSocket 会话和前端取消路径保留。未使用真实识别、账户探针、公网直播、春晚识别或采样性能实验。
- 每个测试在配置假 Key 前先断言 `/__fixture/state` 的 `simulated_recognition=true`。
- 累计故障等待 ≤2 秒门槛的撤销按 ADR-0010（2026-11-29 修订）执行；本切片不重测长片，不将 3 秒无复活观察窗口写成产品时限。
- 未提交、未推送、未创建 PR、未发布、未关闭 Issue。

## 服务切换与恢复

- 切换前核对：8002 由 PID 110782 持有，cwd 为本工作树，`LISCA_DATA_DIR=/home/wbb/orca/workspaces/stream-with-asr/acceptance-20261128`，命令为外部 dev venv 的 `python -m lisca --host 127.0.0.1 --port 8002`；首页 200、`/__fixture/state` 404、`configured=true/saved=false`；8002 无已建立连接，故无活动用户会话。
- 停止前把重启所需的非密钥变量（数据目录、`PYTHONPATH`、代理变量）写入权限 `0600` 的临时文件，只输出变量名；密钥在恢复后按[本机 ASR 凭据指南](../guides/local-asr-credentials.md)的 HTTP 方式只在内存中应用（`save=false`），未写入日志或报告。
- 身份核对后 TERM 停止原服务，200 ms 内端口释放；以隔离数据目录启动夹具，`simulated_recognition=true` 后再配置假 Key。
- 结束后先停夹具（端口 200 ms 释放），再以相同 cwd、数据目录、`PYTHONPATH` 和代理变量恢复普通服务（`setsid` 分离进程，与原“终端前台进程”托管方式不同，其余环境一致），并清理临时环境文件。恢复后：PID 262512，首页 200，`/__fixture/state` 404，`configured=true/saved=false`，`index.html`/`playback_guard.js`/`caption_presenter.js` 的 HTTP SHA-256 与工作树一致；无夹具进程、无 Playwright 浏览器、8002 仅一个监听。

## 基线 RED 与判断（测试陈旧，非产品缺陷）

### 1. controls：字幕文本断言带了句号（可复现 2 次）

- 原验收项：处理中暂停、区间内/外跳转必须在真实播放器上可观察。
- 假设：产品在 40 秒 `controls` 输入上不再把夹具句子原样显示为带句号的 `Prepared sentence 1.`。
- 预期观察：`#current` 出现 `Prepared sentence 1.` 且 `currentTime > 0.3`。
- 实际结果：`wait_for_function` 两次超时（10:55:43、10:57:50，`e2e_original_controls.py:73`），但夹具 ops 记录显示同一会话 `video_ok dur=40.0s`、`ready`、`play t=0.0`，并继续 `play t=3.8`、`t=5.8`；独立诊断的 DOM 样本为 `Prepared sentence 1`（无句号）。
- 决定：判定为测试对展示归一化的陈旧字面量，不是控制行为缺陷；把断言改为页面实际显示的 `Prepared sentence 1`，不修改产品。

### 2. lifecycle：上传后假定自动开始（1 次）

- 原验收项：迟到创建响应不得替换后来选择的内容。
- 假设：上传新文件会自动开始该文件。
- 预期观察：上传后 `currentTime > 0.3` 且出现夹具字幕。
- 实际结果：`wait_for_function` 超时（10:56:22，`e2e_original_lifecycle.py:52`）；上传 ops 会话没有 `ready/play`。当前页面在上传后先停止旧会话并提示“已选择…点击开始”，需要显式点击 `#start`。
- 决定：判定为测试流程陈旧；测试改为上传完成后显式点击 `#start`，不修改产品。

两次 RED 均先复现/取证再改断言；controls 问题在 2 次基线运行后确定原因，未超出同一问题 3 次上限。

## 控制旅程证据（controls，run2）

输入：40 秒 `controls` 夹具（`8250fd…`），真实浏览器。`post_count` 为该用例后的累计 `/api/cloud/sessions` POST 数；`started/active/audio_seconds` 来自 `/__fixture/state`。

| 用例 | 媒体位置 | POST | started | active | audio_seconds | 关键观察 |
| --- | --- | --- | --- | --- | --- | --- |
| completed-pause-3s | 2.61 | 1 | 15 | 0 | 91.3 | 完成态暂停 3 秒，无新识别 |
| completed-pause-30s | 2.611 | 1 | 15 | 0 | 91.3 | 完成态暂停 30 秒，无新识别 |
| eof-clear-and-cached-revisit | 0.5 | 1 | 15 | 0 | 91.3 | EOF 清空、缓存回看不新建识别 |
| processing-pause-without-progress | 0.321 | 2 | 16 | 1 | 93.6 | 处理中暂停：`status=字幕已就绪，继续播放`（非“已生成”），有可见字幕；3 秒内 `audio_seconds` 93.7→93.7，无新识别 |
| unfinished-prepared-seek | 1.2 | 2 | 16 | 1 | 93.7 | 区间内跳转复用，无确认框，保留 `Prepared sentence 1` |
| unfinished-outside-seek-dismiss | 1.2 | 2 | 16 | 1 | 93.7 | 1 次确认、拒绝；无新 POST，位置回到 1.2 |
| unfinished-outside-seek-accept | 20.836 | 3 | 17 | 1 | 96.6 | 2 次确认、接受；只新增 1 个 POST（`start_at=20`），`active=1`，旧引擎 `closed=true`，新引擎从目标位置已投送 2.9 秒音频 |
| unfinished-long-pause-resume-position | 21.122 | 4 | 18 | 1 | 98.9 | 30 秒暂停后恢复；在 20.845 处新建 1 个识别（与暂停位置误差 <0.2 秒），旧引擎关闭 |
| upload-switch-isolates-previous-session | 0.329 | 5 | 19 | 1 | 101.3 | 上传切换只启动 1 个新会话，历史区不含旧 `Prepared sentence` |

`post_count` 逐步 +1 的位置只在接受区间外跳转、长暂停恢复、上传切换处；暂停与拒绝不新增 POST。

## 处理中取消证据（lifecycle，run3，最终版）

用例 `stop-working-recognition`：

- 取消前：latest session 已 `started`、`active=1`，该引擎已投送 2.3 秒音频且 `closed=false`；`#current` 有可见字幕（`caption_visible=true`），状态为“字幕已就绪，继续播放”（不含“已生成”），40 秒输入在 0.316 秒处，处理未完成；当前用例只产生 1 个 POST。
- 点击真实 `#stop`：立即出现“正在停止云端处理…”；页面发出的 DELETE 与被测 POST 返回的 session token 一一匹配，响应 200 且 body=`{"ok": true}`。
- 关闭：旧引擎 `closed=true`（测试等待 2 ms），`active=0`，`started` 不增加，`#stop` 隐藏、`#start` 可见，最终状态“已停止”，视频暂停。

3 秒观察窗口（测试侧窗口，不是规格时限）：

```json
{"seconds": 3.0, "audio_seconds_start": 5.8, "audio_seconds_end": 5.8,
 "started_start": 2, "started_end": 2, "active_start": 0, "active_end": 0}
```

窗口内没有新的音频投送、没有新的 `/api/cloud/sessions` POST、没有自动恢复；页面错误为空。

旧代次迟到事件未在本次切片注入验证（该条件未触发）：没有调用私有业务函数，也没有把自然 EOF 当取消。若后续需要，“无复活”之外的迟到事件隔离仍应在测试传输边界注入并标注注入身份。

## 回归

| 命令 | 结果 |
| --- | --- |
| `dev-venv/bin/python tests/browser/e2e_original_controls.py` | 9/9 用例通过（run2；另有一次 run1 通过） |
| `dev-venv/bin/python tests/browser/e2e_original_lifecycle.py` | 3/3 用例通过（run3；run1、run2 亦通过） |
| `node --test tests/frontend/*.test.cjs` | 195 pass，1 skipped，0 fail |
| Python 业务回归 | 未跑：本轮未修改 Python 业务代码，夹具也未改动 |

## 分项结论

- 代码：只改两个允许的浏览器测试文件；产品代码与既有未提交修复、规格文件均未改动（产品 diff 指纹保持 `74b0f39…`）。
- CI：未运行、未推送；无新 CI 结论。
- 运行时：离线夹具 + 真实浏览器在 8002 完成 controls/lifecycle；`simulated_recognition=true`，非真实识别。
- 产品：#103 的“处理中暂停、未准备跳转、处理中取消”获得离线行为证据；长片正式连续性仍为 `measurement_invalid`，真实识别质量、整票通过均未获得。

## 剩余未知

- 旧代次迟到 WebSocket 事件未注入；本切片只覆盖取消后 3 秒内无新投送/新识别/自动恢复。
- 真实服务商下的暂停/取消（含计费与会话关闭时序）未验证；夹具引擎关闭仅代表本替身。
- `#current` 对英文句子末尾句号的展示归一化未单独判定为规格行为；按展示现状修改测试，不据此宣称规格通过。
- 长片连续性、正式采样与全片可读性不在本次范围。

## 原始产物与复现

原始产物目录：`logs/issue103-controls-20261129/`（`logs/` 为本地忽略目录）。

- `controls-final.log` / `controls-report-run2.json`：控制旅程最终运行。
- `lifecycle-final.log` / `lifecycle-report-run3.json`：取消旅程最终运行（含 `candidate`、输入哈希与逐用例证据）。
- `controls-baseline.log`、`controls-rerun.log`、`lifecycle-baseline.log`：两次基线 RED 原始日志。
- `diag-controls-play.json/.py`：首次 RED 的字幕文本/请求/控制台诊断。
- `controls-run1.log`、`lifecycle-run1.log`、`lifecycle-run2.log`：修复后向前验证。
- `frontend-tests.log`：全前端回归。
- `fixture/`：夹具媒体（含 `controls.mp4` 等）；`fixture-data/logs/ops-20261129.jsonl`：夹具服务的操作与会话记录（含 `session_end reason=cancelled`）。
- `host-diagnostics.txt`、`host/pre-stop-audit.txt`、`host/verify-service.status`、`host/cleanup-audit.txt`：8002 归属、切换与恢复证据；`host/` 下同有 `stop-service.sh`、`start-fixture.sh`、`restore-service.sh`、`stop-fixture.sh`、`verify-service.sh`。
- `worktree-before.diff`、`candidate-input-before.txt`：改动前候选与产品 diff 指纹。

复现命令（先按上文核对并停止普通 8002 服务、启动夹具）：

```sh
cd tests/browser && /home/wbb/.local/share/stream-with-asr/dev-venv/bin/python e2e_original_controls.py
cd tests/browser && /home/wbb/.local/share/stream-with-asr/dev-venv/bin/python e2e_original_lifecycle.py
node --test tests/frontend/*.test.cjs
```

测试报告默认写到 `logs/original-release-browser/`，最终副本已放入上述产物目录；夹具媒体目录由 `STREAM_ASR_FIXTURE_DIR`、夹具数据目录由 `LISCA_DATA_DIR` 指向本产物目录下的隔离路径。


---

## Review 后修订轮（2026-11-29 11:17–11:19）

本轮只修订两份浏览器测试与结果记录，不修改产品、夹具、规格或前端回归差异。修订点：

1. `tests/browser/e2e_original_controls.py`：处理中短暂停顿后**真实恢复播放**，在仍 `active`、尚未 `completed` 的 `controls` 输入上分别取暂停前、暂停后、恢复后的实际 session POST 请求数、`started`、`active`、`engine_id`、`feed_observations` 与 `audio_seconds`；随后重新暂停并执行原准备区间 seek，原有全部控制旅程保留。
2. `tests/browser/e2e_original_lifecycle.py`：取消完成且目标引擎 `closed` 后，3 秒观察窗口内累计 `audio_seconds` 用同一个浮点值**严格相等**比较（不再容许 `< .05` 的新 PCM），同时要求旧引擎 `feed_observations` 不增长、`started` 不变。
3. 同一请求证据修订：lifecycle 增加 `page.on("request")` 的 POST 请求账本，与 `page.on("response")` 返回的 session token 分开。报告同时给出 **session POST 请求数** 与 **recognizer_started 数**；不再用 response 回执冒充 POST 数量。late-created-session 用例明确为 **2 次 session POST、仅 1 个识别器启动**，迟到的 response 未被采用；不再混写为同一个 `new_recognition_requests`。

### 修改文件与候选身份

| 项 | 值 |
| --- | --- |
| 基线 HEAD | `4d7483778e8ceeb62a40773c4561e969d9587167` |
| 产品代码 diff 指纹（`git diff HEAD -- . ':(exclude)tests/browser'`） | `74b0f392b2ba38f0f3e4a2eb25ed70fb6420fe1abbaf0a9fecd07c403ac70fc3`（与初轮一致，本轮未改产品） |
| 运行时候选指纹（`git diff HEAD`） | `b38355b22007db938fccef7589d98be54208d74dd14619f4b87fab3d8b684b1c` |
| `tests/browser/e2e_original_controls.py` | `cae5884001114a20e612ea6e30db5f19ac193237bea4f8240ab4e9491b3eff62` |
| `tests/browser/e2e_original_lifecycle.py` | `443c1fd7c4421f64bf3067b0d88e143624867c84832a1a30a5e9cc547dfd8c2d` |
| 输入 `controls.mp4` / `normal.mp4` / `long.mp4` | `8250fd68…` / `490af4ca…` / `73a0b138…`（与初轮相同） |

### controls：短暂停顿后真实恢复（新增用例）

新增用例 **`short-pause-resume-reuses-recognition`**（运行 run1），在 `controls` 40 秒输入、处理尚未完成时采样：

| 阶段 | 媒体位置 (s) | session POST | started | active | engine_id | feed 次数 / through (s) | audio_seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 暂停前 | 0.310 | 2 | 2 | 1 | 2 | 23 / 2.3 | 10.3 |
| 暂停 3 s 后 | 0.318 | 2 | 2 | 1 | 2 | — | 10.4 |
| 恢复播放后 | 0.778 | 2 | 2 | 1 | 2 | 28 / 2.8 | 10.8 |

差值：POST `0`（暂停前 2 → 暂停后 2 → 恢复后 2），`started` `0`（2 → 2 → 2），同一 `engine_id=2` 且 `closed=false`，媒体前进 `0.46 s`，恢复后字幕仍为 `Prepared sentence 1`。暂停后 `audio_seconds` 的 `+0.1` 是暂停前仍在途的投送；恢复后 feed 观测从 23 增至 28、`through` 从 2.3 增至 2.8，证明恢复的是同一识别的音频投送，而不是新建连接。断言直接使用实际请求账本与 fixture 计数，没有硬编码 0，也没有沿用 hold 前的 `post_count`。

恢复后重新暂停，再执行原准备区间 `currentTime=1.2` seek：无确认框、无新 POST、`started` 不变、字幕仍为 `Prepared sentence 1`。完整 controls run1 共 **10/10** 用例通过，其余原始旅程（完成态暂停、EOF 回看、区间外拒绝/接受、30 秒长暂停、上传切换）与初轮语义一致；新增用例之外未放宽任何断言。

### lifecycle：请求账本与严格停止窗口

run1 的 `stop-working-recognition` 在取消前有 active 引擎、可见字幕、未完成状态；点击真实 `#stop` 后，对应 token 的 DELETE 返回 200 且 body=`{"ok": true}`，旧引擎 `closed=true`（测试等待 2 ms），`active=0`，`started` 不增加。

请求事件账本与 response token 分开后的结果：

| 用例 | session POST 请求 | session POST 响应 | recognizer_started | 说明 |
| --- | --- | --- | --- | --- |
| late-created-session-cannot-replace-new-file | 2 | 2 | 1 | 两次 POST 都发出；仅后选文件的一个识别器启动，迟到 response 未被采用 |
| stop-before-session-response | 1 | 1 | 0 | 取消先于 response；response 最终返回但未建引擎，请求本身已发出 |
| stop-working-recognition | 1 | 1 | 1 | 正常创建并启动一个识别器，随后 DELETE 匹配停止 |

`stop-working-recognition` 的 3 秒观察窗口（测试窗口，不是规格时限）：

```json
{"seconds": 3.0,
 "audio_seconds_start": 24.100000000000072,
 "audio_seconds_end": 24.100000000000072,
 "audio_seconds_delta": 0.0,
 "audio_seconds_identical": true,
 "feed_observations_start": 24,
 "feed_observations_end": 24,
 "started_start": 7,
 "started_end": 7,
 "active_start": 0,
 "active_end": 0,
 "session_post_requests_start": 4,
 "session_post_requests_end": 4,
 "session_post_responses_start": 4,
 "session_post_responses_end": 4}
```

即窗口内累计 PCM 浮点值严格不变、旧引擎 feed 不增长、`started` 不变、实际发出的 session POST 数不变（包括尚未回应的请求也算入账本）。lifecycle run1 共 **3/3** 用例通过。

### 运行次数与范围

| 命令 | 本轮运行 | 结果 |
| --- | --- | --- |
| `dev-venv/bin/python tests/browser/e2e_original_controls.py` | 1 次（run1） | 10/10 通过 |
| `dev-venv/bin/python tests/browser/e2e_original_lifecycle.py` | 1 次（run1） | 3/3 通过 |

两次都一次通过，没有重试，没有放宽断言。本轮未修改 Python 产品代码或夹具，因此没有重跑 Python 业务测试；产品未变，初轮 `node --test tests/frontend/*.test.cjs` 的 195 pass / 1 skip / 0 fail 保留其原有范围，本轮不重复。真实 ASR、账户探针、公网直播、春晚识别、采样性能实验均未执行。

### 服务切换与恢复

- 切换前核对：8002 由 **PID 262512** 持有，cwd 为本工作树，`LISCA_DATA_DIR=/home/wbb/orca/workspaces/stream-with-asr/acceptance-20261128`，命令为外部 dev venv 的 `python -m lisca --host 127.0.0.1 --port 8002`；首页 200、`/__fixture/state` 404、`configured=true/saved=false`；8002 无已建立连接（`established=0`），故无用户活动会话；`index.html`/`playback_guard.js`/`caption_presenter.js` 的 HTTP SHA-256 与工作树一致。
- 停止原服务后 200 ms 端口释放；首次夹具启动因旧媒体源路径写错被脚本拒绝（未监听 8002，也没有测试运行），修正后以 `review-fixes/fixture` 与 `review-fixes/fixture-data` 启动，`simulated_recognition=true`，fixture PID 271583。
- 结束后停夹具（2×250 ms 释放端口），以相同 cwd、数据目录、`PYTHONPATH` 和代理变量恢复普通服务（**PID 273104**，`setsid` 分离），并按本机 ASR 凭据指南只在内存应用 Key（`save=false`）。恢复后：首页 200，`/__fixture/state` 404，`configured=true/saved=false`，`index.html`/`playback_guard.js`/`caption_presenter.js` 的 HTTP SHA-256 与工作树一致，8002 仅一个监听，无夹具进程、无 Playwright 浏览器残留，临时环境文件已删除（`env_file_exists=no`）。恢复后进程环境核对：`LISCA_DATA_DIR`、`PYTHONPATH` 与代理变量均存在，代理凭据计数 0（只记录存在性，未输出值）。

### 本轮原始产物

目录：`logs/issue103-controls-20261129/review-fixes/`

- `controls-run1.log` / `controls-final.log`、`controls-report-run1.json`
- `lifecycle-run1.log` / `lifecycle-final.log`、`lifecycle-report-run1.json`
- `fixture/`（本轮媒体副本）、`fixture-data/logs/ops-20261129.jsonl`（本轮夹具操作记录）
- `host/pre-stop-audit.txt`、`host/capture-env.txt`、`host/stop-service.status`、`host/start-fixture.status`、`host/stop-fixture.status`、`host/restore-service.status`、`host/restored-env.txt`、`host/apply-key.status`、`host/verify-service.status`、`host/cleanup-audit.txt`
- `host/` 下同有本轮使用的 `pre-stop-audit.sh`、`capture-env.sh`、`stop-service.sh`、`start-fixture.sh`、`stop-fixture.sh`、`restore-service.sh`、`verify-service.sh`、`cleanup-audit.sh`、`apply-memory-key.py`
- `candidate-before.txt`、`hashes-after.txt`（后者含本轮报告与两份测试的最终 SHA-256）

### 未变的限制

初轮已明确的限制保持不变：本轮未注入取消后旧代次的迟到 WebSocket 事件；未申请或调用真实 ASR；该竞态、真实服务商控制、长片连续性与可读性仍未验证。严格相等只证明本离线夹具下引擎关闭后的累计值不变，不据此宣称真实服务商计费时序或整票通过。复核建议不当作产品已确定失败；本轮没有发现需要修复的产品缺陷。
