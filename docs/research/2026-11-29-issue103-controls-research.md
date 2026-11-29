# #103 接续研究：处理中控制与取消

日期：2026-11-29，Asia/Shanghai。Codex 负责研究、派发和最终审核，DSH 负责实现与自测。

## 当前候选与验收缺口

基线为 `4d7483778e8ceeb62a40773c4561e969d9587167`。工作树已有未提交的字幕/静音进展水位修复、两份前端回归及等待规格修订；本轮启动时共 7 个已修改文件和 1 个未跟踪文档，均须保留。历史代码 diff 指纹为 `cb1fe75a633d93a9e8e88c785ef1e072857935e38f067bf419fb87c5f5a6fe0d`。

[Issue #103](https://github.com/AiKiAi-stack/Lisca/issues/103) 及[本地长片记录](2026-11-29-local-long-wait-observations.md)说明：同一 1802 秒输入已到 EOF，四次完成后缓存跳转没有新增识别；正式连续性仍为 `measurement_invalid`（12 个超过 100 ms 的间隔，最大 140 ms）。用户暂停、未准备跳转和处理中取消尚无该长片的观察证据。代码尚未提交、推送或产生新 CI。

父 [#99](https://github.com/AiKiAi-stack/Lisca/issues/99) 的剩余产品责任分别为 #103 本地观看与控制、#43 字幕质量、#44 两语直播与增长、#63 同步和有声覆盖。实现依赖 #100/#101/#102 及报告切片 #116 已完成。独立控制旅程可以推进，采样和声学未知不构成其前置；这些责任见[接续计划](../plans/2026-11-26-human-use-issue-plan.md)。

[ADR-0010](../adr/0010-sentence-caption-preparation-budgets.md) 的 2026-11-29 修订已撤销累计故障等待 ≤2 秒的验收门槛。现有累计 2 秒降级实现、15 秒无真实进展保护、50 ms 采样和 100 ms 最大间隔继续保留其原范围。等待实测为两段、合计 1.9–2.1 秒，继续按观察界限记录。

历史本地真实追加额度均已执行，本轮通用修复请求不扩展真实识别次数。本切片使用可控离线识别；长片正式连续性、全片可读性和真实识别控制的结论继续单列。

## 源码与现有反馈入口

1. [原文字幕规格](../plans/2026-10-23-original-caption-release-spec.md)第 60、68、74、78 行附近要求会话代次隔离、区间外跳转先确认、暂停不冒充识别进展、取消后停止新请求和投送。第 99–110 行规定主要边界为公开 HTTP/WebSocket 到真实浏览器，可替换识别服务；长文件必须在处理完成前验证控制。
2. [现有控制旅程](../../tests/browser/e2e_original_controls.py)已有 40 秒 `controls` 输入，覆盖处理中短暂停顿、准备区间内跳转、区间外拒绝/接受和 30 秒暂停后恢复。它断言媒体位置、识别次数、音频投送量与恢复位置，可直接复用。
3. [现有生命周期旅程](../../tests/browser/e2e_original_lifecycle.py)覆盖迟到创建响应及创建响应前停止。其中 `stop-before-session-response` 要求识别启动增量为零，不能证明正在工作的识别已释放。
4. [离线夹具](../../tests/acceptance/original_release_fixture.py)保留真实路由、解码和页面，仅替换 `create_engine`。`RecognitionFixture` 已记录 `started`、`active`、`audio_seconds`、每个引擎的投送观察及 `closed_at`，无需另建通用框架。
5. [页面取消路径](../../lisca/web/static/index.html)的 `cancelCaptionProcessing` 和 `stopBtn.onclick` 推进代次、关闭 WebSocket 并 DELETE 原会话；[后端](../../lisca/web/app.py)的 `stop_cloud_session` 设置 stop 信号。DELETE 成功本身不足以证明识别器实际关闭。
6. [采集器](../../tests/acceptance/run_real_browser_acceptance.py)的 DOM 采样在浏览器以 50 ms 定时器执行。先前隔离探针没有恢复原长片全部预览/历史、解码与采集状态；该局限及原因 unknown 见本机 `~/.local/share/stream-with-asr/notes/deepseek-coop-20261129/codex-final-review.md`。本切片不继续同一采样诊断实验。

## 给 DSH 的最小切片

复用已有控制/生命周期脚本，先执行现有反馈入口，再增加“已有识别工作进行中取消”的真实页面旅程。用例必须先证明该会话已经启动、仍 active、已有可见字幕且尚未 completed；然后从用户界面停止，记录对应 DELETE 回执和识别器关闭，确认投送、识别启动计数及页面状态不再复活。旧代次的迟到消息如需要注入，应在测试传输边界注入，并报告其注入身份。

| 原验收项 | 本切片的问题与预期观察 | 结果决定 |
| --- | --- | --- |
| 用户暂停与恢复 | 已有 40 秒输入在处理未完成时暂停；媒体和音频投送停止增长，短暂停顿复用会话，长暂停按当前位置恢复 | 失败时先固定实际失败链路，再修复对应行为 |
| 未准备区间跳转 | 拒绝确认时不启动新识别并恢复原位置；接受后只新建一个识别，从目标位置工作且旧识别释放 | 请求账本、媒体位置与引擎状态共同支持该场景结论 |
| 处理中取消 | 停止前已 active；停止后收到对应 DELETE，旧引擎关闭，后续无投送/自动新会话，迟到结果不污染页面 | 失败则提供 RED 和最小修复；通过则交付行为证据 |

目前没有证据证明新的控制缺陷。只在上述具体要求出现可重复 RED 后修改产品代码；按同一问题跨轮最多 3 次的规则记录假设、观察和决定。已有用例通过仅支持其离线输入和环境。

允许修改 `tests/browser/e2e_original_controls.py`、`tests/browser/e2e_original_lifecycle.py`；仅在观测确有缺口时小幅扩展 `tests/acceptance/original_release_fixture.py`。产品修复仅限确定 RED 所涉及的现有页面或会话取消代码。不得覆盖启动前的改动。结果写入独立的带日期文档，并附原始产物路径、命令、输入和候选身份。

## 运行与审核约束

启动时普通 8002 为 PID 110782，cwd 为本工作树，命令为外部 dev venv 的 `python -m lisca --host 127.0.0.1 --port 8002`；首页 200、`/__fixture/state` 404、`/api/cloud` configured=true/saved=false。该状态仅支持本次核对时间。

替换夹具前检查活动会话和进程归属，准备原服务、数据目录、代理环境及内存配置的恢复方法；凭据读取方式见[本机凭据指南](../guides/local-asr-credentials.md)。敏感值不得出现在报告中。仅使用 8002，夹具须有 `simulated_recognition=true`，不得向普通服务写测试凭据。结束时恢复一个普通服务，复核首页 200、夹具端点 404、内存配置和实际静态文件哈希；不得启动真实 ASR 或账户探针。

DSH 交付后由 Codex 检查 diff 的 Standards/Spec、失败能否直接对应具体要求、证据链和服务恢复。按代码、CI、运行时与产品验收分别报告；#103 保持开放，直到其剩余范围有相应证据。当前会话标题已核对为 `[26-11-29][Fix] 修复 Issue 103 并复核`。
