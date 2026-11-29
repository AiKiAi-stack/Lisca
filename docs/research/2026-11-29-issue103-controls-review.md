# #103 控制与取消切片：Codex 最终审核

日期：2026-11-29，Asia/Shanghai。结论：本轮离线控制切片通过审核，当前范围内无剩余阻断发现。#103 继续开放。

## 审核对象

基线 `4d7483778e8ceeb62a40773c4561e969d9587167`，工作树 `issue103-progress-replay`。本切片由 DSH 修改两份浏览器测试及[结果记录](2026-11-29-issue103-controls-results.md)，Codex 研究、派发并审核。产品代码与此前规格修订保持原样。

- `tests/browser/e2e_original_controls.py` SHA-256：`cae5884001114a20e612ea6e30db5f19ac193237bea4f8240ab4e9491b3eff62`。
- `tests/browser/e2e_original_lifecycle.py` SHA-256：`443c1fd7c4421f64bf3067b0d88e143624867c84832a1a30a5e9cc547dfd8c2d`。
- 当前已跟踪差异指纹 `git diff HEAD`：`b38355b22007db938fccef7589d98be54208d74dd14619f4b87fab3d8b684b1c`。
- 浏览器测试以外的已跟踪差异指纹：`74b0f392b2ba38f0f3e4a2eb25ed70fb6420fe1abbaf0a9fecd07c403ac70fc3`，与派发前备份相同。该指纹包括既有产品、前端回归及文档差异；未跟踪研究文档不包含在 `git diff` 中。

## 两轴结果

| 审核轴 | 初轮发现 | 最终判断 |
| --- | --- | --- |
| Standards | 独立 Codex Reviewer 未发现实质违规或需要处理的代码异味 | 最终修订仍复用既有浏览器旅程与夹具，范围符合仓库约定；无阻断发现 |
| Spec | 短暂停顿只验证暂停，没有实际恢复；停止后的音频断言容许少量增量 | DSH 已补真实恢复并严格比较停止窗口；Codex 逐段复核代码和新原始 JSON，两个发现已解决 |

协调者同时修正请求证据口径：session POST 从 `request` 事件计数，返回 token 从 `response` 事件记录。迟到创建响应的用例明确产生 2 次 POST、仅启动 1 个识别器，避免把 HTTP 请求数和识别器数混记。此项已落实并复核。

独立两轴 Reviewer 的 Orca 启动配置为 Codex / `gpt-6-luna` / `max`。最终修订由当前 Codex 协调者审核；未再次派发同一问题的整套平行审核。

## 修订后证据

原始产物位于 `logs/issue103-controls-20261129/review-fixes/`，`simulated_recognition=true`。两份旅程各运行一次，退出码均为 0：controls 10/10、lifecycle 3/3。Codex 未重复已通过的旅程，独立核对测试与输入哈希、原始报告、断言、候选指纹和当前服务状态。

短暂停顿恢复见 `e2e_original_controls.py` 第 150–207 行附近：真正执行 `video.play()`，要求媒体前进、字幕仍属于当前句、同一引擎继续投送音频、POST 和启动数不增加。本轮记录为 POST 2→2→2、started 2→2→2、engine_id 2→2；恢复后媒体 0.318→0.778 秒，feed 23→28、through 2.3→2.8 秒。暂停传播前有一个 0.1 秒在途投送，报告未把暂停动作前后合计量冒充严格零增长。

停止窗口见 `e2e_original_lifecycle.py` 第 198–235 行附近：取消前已 active、已有可见字幕且处理未完成；真实 STOP 后对应 DELETE 200、引擎关闭、active=0。关闭后的 3 秒观察窗口要求累计 PCM 浮点值严格相等、目标引擎 feed 条数不变、启动数与实际 POST 数不变。本轮 audio_seconds 为 `24.100000000000072`→同值，feed 24→24、started 7→7、POST 请求 4→4。该窗口是测试观察范围。

报告 SHA-256：

- `controls-report-run1.json`：`53173e97c3f373dac29ec3328351496022d1f33bffc575ca0871c3fda353b4d6`。
- `lifecycle-report-run1.json`：`cea13a1ed9103d47e363c6ccc5c2c6c205618a6ed0f5e0985f0cb3b24504ccce`。
- DSH 结果文档：`309febb26013dc33601de60c8df5ebd65fb6d7b4f0a41974f689128e59a02229`。

初轮全前端 195 pass / 1 skip / 0 fail 继续支持当时未变的产品和前端测试。最后一轮只修改 Python 浏览器旅程及记录，没有重跑该已通过检查。`git diff --check` 通过。

## 当前服务与交付状态

Codex 实时复核普通 8002：唯一监听 PID 273104，归属本工作树；首页 200、`/__fixture/state` 404、内存配置 configured=true/saved=false；HTTP `playback_guard.js`、`caption_presenter.js` 均与工作树哈希相同。DSH 清理记录确认夹具和 Playwright 浏览器已退出、临时环境文件已删除。没有新增真实识别调用。

| 层面 | 本轮结论 |
| --- | --- |
| 代码 | 两份控制测试修订已审核；已有产品修复和规格差异保持。所有修改仍在本地工作树 |
| CI / 远端 | 未提交、未推送，无新增 PR 或 CI 结论 |
| 运行时 | 离线识别替身与真实浏览器、路由、会话下控制旅程通过；普通服务恢复并核对 |
| 产品 | 相应离线输入下的暂停恢复、区间内外跳转和处理中停止有行为证据；整票继续开放 |

## 剩余范围

取消后旧代次迟到 WebSocket 消息未注入，仍未验证该竞态。真实服务商控制、原长片正式连续性和全片可读性继续保留原结论；长片既有最大 140 ms 采样间隔仍为 `measurement_invalid`。同步与覆盖仍由 #63 跟踪。现行故障等待采用 ADR-0010 的实测记录口径，累计 ≤2 秒已撤销为验收门槛。

本轮关闭的是这次离线控制切片及其审核反馈，尚不足以关闭 #103 或授予长片、真实服务商或发布验收通过。
