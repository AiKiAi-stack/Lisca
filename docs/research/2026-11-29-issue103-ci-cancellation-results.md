# #103 新头 CI 的 Python 3.10 取消失败：根因、测试就绪修复与 CLI 清理修复

日期：2026-11-29（Asia/Shanghai）。基线：PR117 HEAD `825da14feb11a7109650dfdae706469dec3e0e8a`。
范围：定位该 CI 失败；修测试就绪边界，并修 `run_original_acceptance.py` 在 opening 窗口被 Python 3.10 SIGINT 打断时的真实清理路径。未改播放器、collector、采样、分页、100 ms 门槛、8002 服务或真实 ASR；未 git add/commit/push，未 rerun 任何 CI。

## 1. 原始失败（权威证据，未重新解释）

- PR Test run `46236815138`，job `141264561998`，Python 3.10.22：682 passed / 1 failed / 1 skipped，583.96 s；同 run 3.11、3.12 通过，Pylint 通过。同 SHA push Test `46236811750` 三版本全部 success。原始日志：
  `/home/wbb/orca/workspaces/stream-with-asr/issue103-progress-replay/logs/issue103-delivery-20261129/825da14/pr-test-3.10.log`
- 唯一失败：`tests/python/test_acceptance_score.py::test_recording_and_scoring_clis_mark_user_cancellation_as_incomplete[withheld-close]`。
- 日志事实：`service.connected.wait(5)`（服务端收到 Pong）通过后发送 SIGINT；`process.communicate(timeout=10)` 抛 `TimeoutExpired`；随后 `assert service.close_received.is_set()` 为 `False`（原文件第 456 行）；10 s 时子进程 stdout/stderr 为空；从测试开始到失败约 10.3 s。该签名同时说明：子进程 10 s 内未退出，且没有发出 WebSocket Close。CI 没有捕获子进程内部栈。

## 2. 两个候选原因的证据边界

### 2.1 Pong 早于正文：已由实现与实验证明

本地 3.10.22 环境与 CI 一致（`websockets 16.1.1`、`av 17.1.0`；venv `/home/wbb/.local/share/stream-with-asr/ci-python310-venv`）。该版本实现：

- `websockets/asyncio/connection.py` 的 `data_received()` 先喂 Sans-I/O 协议、调用 `send_data()` 写出自动控制帧响应，再对事件调用 `process_event()`；后者只把数据帧放入 `recv_messages`。
- `websockets/asyncio/client.py` 的 `ClientConnection.handshake()` 等到 `response_rcvd` 即返回；`connect.__await_impl__()` 握手成功后 `start_keepalive()` 并返回；`async with connect(...)` 的 `__aenter__` 返回后才进入正文。

因此服务端看到的 Pong 是 CONNECTING 阶段协议层对 Ping 的自动响应，可以且必然发生在 `connect()` 返回之前，更早于 runner 第一次 `socket.recv()`。原测试的 `connected.wait(5)` → SIGINT 边界不保证正文已进入。

### 2.2 3.10 的 SIGINT 语义：与 3.11 不同，且已被实验证实能打断 asyncio 内部

- 官方文档（Python 3.11，`asyncio.Runner`）明确：默认 `KeyboardInterrupt` 会打断 asyncio 内部并可能导致程序无法退出，所以 3.11 的 `Runner.run()` 安装自定义 SIGINT handler，把主 Task `cancel()`，使清理走 `try/except/finally`。<https://docs.python.org/3.11/library/asyncio-runner.html#handling-keyboard-interruption>
- 本机 3.10.22 的 `Lib/asyncio/runners.py` 仍是 `return loop.run_until_complete(main)`，只在 finally 里 `_cancel_all_tasks(loop)`；没有 3.11 的 SIGINT 主 Task cancel 机制。因此 3.10 的 SIGINT 可以在事件循环正在执行的回调/协程栈内直接转成 `KeyboardInterrupt`。
- 实验已证实这一条：pre-body 变体把 SIGINT 注入在握手协程返回后（正文前），3.10 下 runner 的 `except KeyboardInterrupt` 在 socket 未关闭时直接进入清理，复现了 CI 的 10 s 签名；同一 SIGINT 若在 loop 空闲时到达则快速取消，在正文内到达则先发 Close。

所以“3.10 会不会打断内部”不是 unknown：会，且已复现；剩余不确定的是 CI 那条外部 SIGINT 的精确 OS 投递时刻（见 §6）。

## 3. 一个可区分原因的定向实验（同一 harness，修复前/后）

脚本（未纳入版本控制）：`.scratch/issue103-ci-cancellation/probe_window.py`；使用 `WithheldCloseService` 和同一 runner，只改进程内 SIGINT 注入点：

- **A（pre-body）**：`ClientConnection.handshake` 返回后（Pong 已发出、正文未进入）`os.kill(os.getpid(), SIGINT)`。
- **B（in-body 对照）**：第一次 `ClientConnection.recv()` 调用处注入同样的 SIGINT。

命令（Python 3.10.22 / websockets 16.1.1）：

```sh
cd /home/wbb/orca/workspaces/stream-with-asr/issue103-ci-cancellation
# 修复前：git show HEAD:tests/acceptance/run_original_acceptance.py 放入 .scratch 后经 ISSUE103_RUNNER 指定
ISSUE103_RUNNER=$PWD/.scratch/issue103-ci-cancellation/runner-prefix.py \
  /home/wbb/.local/share/stream-with-asr/ci-python310-venv/bin/python \
  .scratch/issue103-ci-cancellation/probe_window.py
# 修复后：同一命令，ISSUE103_RUNNER 缺省指向当前 runner
```

| 观测（3.10） | A pre-body，修复前 | A pre-body，修复后 | B in-body，修复前 | B in-body，修复后 |
| --- | --- | --- | --- | --- |
| Pong ready | true @ 0.149 s | true @ 0.098 s | true @ 0.122 s | true @ 0.100 s |
| 10 s 时子进程 | 仍存活（TimeoutExpired） | 已退出 | 已退出 | 已退出 |
| 10 s 时 `close_received` | **false** | **false** | **true** | **true** |
| 10 s 时 `tcp_closed` / `deleted` | false / false | true / true | true / true | true / true |
| 实际耗时 / 退出 | 20.186 s，rc=1 | 0.111 s，rc=1 | 1.194 s，rc=1 | 1.116 s，rc=1 |
| recording | `status=failed`，`[cancelled, cleanup_error: timed out]` | `status=cancelled`，`[cancelled]` | `status=cancelled`，`[cancelled]` | `status=cancelled`，`[cancelled]` |

修复后 3.12.14 / websockets 17.3 同一实验：A 0.111 s（`close_received=false`、TCP/DELETE 完成、`cancelled`），B 1.111 s（Close/TCP/DELETE、`cancelled`）。

**证据分别证明什么：**

- **已证明**：Pong 早于正文（源码 + 注入点语义）；3.10 的进程内 SIGINT 会让 runner 在 opening 窗口捕获到 `KeyboardInterrupt`，此时 socket 未关闭，DELETE 被单线程 `HTTPServer` 的 `do_GET` 阻塞到 `urlopen(timeout=20)` 超时，于是 20 s 后才写出 `cleanup_error`，并把取消记录降级为 `failed`。A 确定性地重现了与 CI 相同的 10 s 签名（仍存活、Close=false、空 stdout/stderr）。
- **是推断、不是 CI 直接 trace**：原 CI 没有捕获子进程内部栈，因此不能声称 CI 那次一定命中同一帧。已知路径中，若 SIGINT 在 loop 空闲时到达，`asyncio.run` 取消主 Task、websockets 走 `CancelledError` → abort，子进程会快速退出（不会 `TimeoutExpired`）；若在正文内到达，会先发 Close（`close_received=true`）。按签名，A 是目前唯一与 CI 一致的已知路径；本记录不把它写成已 trace，也不把 CI 失败写成 flake。
- **已证明并已修**：runner 在这条路径上没有清理 socket，是真实的共享路径缺陷，不是单纯测试观测误差；修复后 A 从 20.186 s/`failed` 变为 0.111 s/`cancelled`，B 的 active 语义不变。

## 4. 最小修复（测试就绪 + runner 真实路径）

### 4.1 测试就绪边界（`tests/python/test_acceptance_score.py`）

- 新增 `SESSION_READY_WRAPPER`：仅在 `withheld-close`（active cancellation）子进程中临时包装 `ClientConnection.recv`，第一次 recv 时写 `ACCEPTANCE_SESSION_READY` 标记，然后调用原实现。
- 测试先等标记（≤5 s，明确报错“recorder did not enter the session body”），再确认服务端收到 Pong，然后才发 SIGINT：触发边界从协议层 Pong 改为 runner 已进入 `async with` 正文并调用 `recv()`。
- `opening-cancel` 的 `hold_handshake` + Pong 语义保持独立；10 s deadline、`close_received`/`tcp_closed`/`deleted` 断言、取消记录断言全部保留。

### 4.2 runner 的 opening 清理（`tests/acceptance/run_original_acceptance.py`）

- 入口显式用 `from websockets.asyncio.client import ClientConnection, connect`，调用该 `connect` 并移除顶层 `import websockets`。依据：asyncio 版的 `connect` 自 13.x 起支持 `create_connection`（<https://websockets.readthedocs.io/en/13.1/reference/asyncio/client.html>），而顶层 `websockets.connect` 直到 14.0 才切到新 asyncio（<https://websockets.readthedocs.io/en/14.0/project/changelog.html>）；显式绑定避免 13.x 把未知的 `create_connection` 透传给 loop，且不新增依赖。13.x 实跑仍未验证（本机只有 16.1.1/17.3），标为 unknown。
- 新增 `tracked_connection_factory`：通过上述 `create_connection` 工厂在握手前跟踪实际创建的 `ClientConnection`；不依赖 17.3 中尚未赋值的 `connect.connection`，也兼容可能因 redirect 建立多个连接的情况。
- 新增 `abort_interrupted_opening`：仅当 `KeyboardInterrupt` 在 `async with` 正文进入前发生（`socket is None`）时，对本次已跟踪的**所有**连接执行 `transport.abort()`（不提前 `return`），让 TCP 先关闭，后续 DELETE 不被仍打开的 WebSocket 阻塞；正常结束/active 取消路径不变（`async with` 仍负责 Close）。
- 新增回归用例 `test_recording_cli_closes_websocket_interrupted_during_opening`：在真实握手返回后、正文前确定性地投递 SIGINT，断言 10 s 内退出、无 session Close（opening 语义）、TCP 关闭、DELETE 完成、记录为 `cancelled` 且无 `cleanup_error`、输入未变。**RED→GREEN**：同一用例对 825da14 原 runner 运行 1 failed / 10.27 s（“opening cancellation exceeded the 10-second deadline”，`red-opening-regression-prefix.log`），对 candidate runner 运行 1 passed / 0.37 s（`green-opening-regression-candidate.log`）。

### 4.3 原始产物与覆盖说明

- 最初一次 probe 的 20.168 s RED 结果文件 `probe_window-results.json` 未单独备份，随后被 GREEN 重跑覆盖；协调者已读到旧值。为保留可复核的 baseline，随后把 825da14 原 runner 副本经 `ISSUE103_RUNNER` 重放同一 A/B，得到独立 20.186 s RED，另存为 `probe-before-fix-py310.log/json`；未重构或伪造原始 JSON。
- 修复后的最终 candidate 另存 `probe-after-fix-final-py310.*` 与 `probe-after-fix-final-py312.*`；RED/GREEN 回归日志也分开保存。

## 5. 本地验证（命令、版本、结果）

| 环境 | 命令 | 结果 |
| --- | --- | --- |
| Python 3.10.22，websockets 16.1.1，av 17.1.0（与 CI 3.10 一致） | 3 个 `test_recording_and_scoring_clis_mark_user_cancellation_as_incomplete` 参数 + `test_recording_cli_closes_websocket_interrupted_during_opening` | **4 passed**，2.32 s，exit 0 |
| 同上 | `python -m pytest tests/python/test_acceptance_score.py -v` | **32 passed**，8.42 s，exit 0 |
| Python 3.12.14，websockets 17.3，av 17.1.0（现有外部 dev venv；websockets 非当次 CI 版本） | 同上整文件 | **32 passed**，8.24 s，exit 0 |
| 3.10 venv | `pylint --errors-only --init-hook=... --ignored-modules=dashscope.audio.asr --disable=E0611,E1101,E0110 tests/python/test_acceptance_score.py tests/acceptance/run_original_acceptance.py` | exit 0 |
| 3.10 venv，825da14 原 runner | 新回归用例 | **1 failed**，10.27 s（10 s deadline 超时），exit 1 |
| 3.10 venv，candidate runner | 同一回归用例 | **1 passed**，0.37 s，exit 0 |

### 5.1 cooperative 一次性超时（未决风险，保留，不用后续通过覆盖）

- 在 candidate 代码上，把 probe 与整文件**并行**运行的一次中，`test_recording_and_scoring_clis_mark_user_cancellation_as_incomplete[cooperative]` 在 `communicate(timeout=10)` 超时：整文件 `1 failed, 31 passed in 18.28 s`，10 s 时 stdout/stderr 为空，子进程被测试 `finally` kill 后 `returncode=-9`。
- 该次原始 tee 日志随后被同名的通过运行覆盖；当场读取到的失败输出转录在 `.scratch/issue103-ci-cancellation/logs/cooperative-timeout-transcript-2026-11-29.txt`（明确标注为非原始日志、未补写未见行）。失败时未捕获子进程内部栈，cooperative 的 `except TimeoutExpired` 分支也不记录 close/tcp/deleted 状态。
- 之后单独运行该参数 `1 passed in 0.63 s`（当时未单独 tee），单独运行整文件 `32 passed in 8.42 s`（`py310-full-file-final.log`）；该失败未复现。
- **不能**证明原因只是并行竞争；子进程卡点未知。cooperative 的就绪仍是服务端 accept（与 Pong 同类的 pre-body 风险面），本轮没有把它的就绪边界改成 runner 正文标记；runner 的 opening abort 只覆盖已确认的 KeyboardInterrupt 路径。故将它保留为**未决风险 / unknown**，不宣称所有取消场景已通过，也不据此新增原因实验。

原始日志与实验产物（本地，未提交）：`.scratch/issue103-ci-cancellation/logs/`（`probe-before-fix-py310.log/json`、`probe-after-fix-final-py310.log/json`、`probe-after-fix-final-py312.log/json`、`red-opening-regression-prefix.log`、`green-opening-regression-candidate.log`、`py310-cancellation-plus-opening-final.log`、`py310-full-file-final.log`、`py312-full-file-final.log`）。

3.11：本机只有 uv 管理的裸解释器（`/home/wbb/.local/share/uv/python/cpython-3.11.18-linux-x86_64-gnu/bin/python3.11`，3.11.18），没有带项目依赖的既有 venv；按约束未安装依赖/未建环境，故 3.11 本地未运行。远端 3.10/3.11/3.12 由最终 SHA 的 CI 验证（本任务不触发 rerun）。

## 6. 剩余 unknown / 风险

- CI 那次外部 SIGINT 的精确 OS 投递时刻没有被子进程内部栈直接记录；A 只是确定性重现了同一 10 s 签名。归因仍是“签名 + 路径排除 + 复现”的推断，不写成已 trace；原 CI 失败保留。
- websockets 13.x 的实跑未验证（本机无 13.x）；入口显式 `connect` 的兼容性依据是官方文档，实际运行仍为 unknown。
- 远端 3.11/3.12 对本次改动的结果未取得；本机只验证了 3.10（精确版本）与 3.12（websockets 17.3，非当次 CI 版本）。
- 未重跑 CI、未改 8002、未触碰真实识别/浏览器/长片；8002 仍为 PID 402361 的候选 `825da14` 服务。
- cooperative 在 candidate 代码上的一次并行整文件运行中 10 s 超时未复现（§5.1）；原始日志被覆盖，卡点未捕获，作为未决风险保留，不能写成已解决或已排除。
- 模型/effort 可见来源：本会话系统提示标注实现代理为 `deepseek-flash`；reasoning effort 在当前环境（无 `DSH_MODEL`/effort 变量）未暴露，记为 **unknown**，不猜测。

## 7. 冻结状态

改动三个文件：`tests/python/test_acceptance_score.py`、`tests/acceptance/run_original_acceptance.py`、本文件。冻结时 blob：测试 `66116c6231c691d3bf784ea064a7966812ef9f75`，runner `3c09e4fdcc1fbeb64478a1cfa8c35030284d23a6`。文件已冻结，等待 Codex 固定 SHA、Review 并决定远端 CI/PR 处理。
