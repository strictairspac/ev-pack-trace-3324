# 变更发布

导入采用按记录单调递增的序列号。同序列重放只允许内容完全相同。撤回使用 withdrawn=true。
把一页的 ceiling 和返回的 after 带到下一页，可以稳定遍历一次相同的草稿输入区间。

线上返回 generation、revision 和 snapshot，可复核实际使用的发布、策略和文档快照。
预览在同一事务上读取草稿输入和策略。发布可以比较 expected_high_water、expected_checksum 或 expected_preview_checksum。
同时指定 examples 和 require_match=true 时，发布要求每条业务样例命中预期首条结果。
发生写竞争时，先读当前发布，再由操作人决定是否重新提交。

回滚使用目标历史版本的成员范围，在里面使用现行记录和现行策略。已撤回的数据继续保持撤回。

可观察查询把命中结果挂到当时的 generation。回执只接受实际曝光的条目及同一身份，重复事件计一次。

## 当班试车汇总与交班

`GET /v1/shift-summary` 按 UTC 自然日汇总，跨越当天所有发布代次：换版或回退筛选规则都不会让
当天已发生的曝光和试用从汇总中消失。计数口径：

- 曝光（impressions）为当天全部观察查询；item_exposures 为曝光内的车次数，同一曝光内去重。
- selected/completed/rejected/opened 只统计实际出现在该曝光中的车次；同一曝光的重复回执计一次，
  未在本次曝光中出现的车、其他身份冒领的回执在写入时即被拒收。
- 汇总与 feedback 表都带服务端派生的 shift_day，查询走 `(shift_day, event)` 覆盖索引，
  计数全部在 SQLite 内完成，应用进程不持有几十万行明细。

`POST /v1/handover`（editor/publisher，需 Idempotency-Key）把当天计数冻结进 shift_summaries 并记录
校验和。冻结之后：再次交班只回读同一快照、绝不重算覆盖；换版、回退和新反馈都不能改写四项计数。
交班后才到达的同班次反馈进入 late_feedback 栏，不回流冻结值。读取已交班日期时返回冻结快照，
未交班日期返回实时汇总。换版、回退、反馈与汇总读取都在各自事务内完成，规则切换事务失败时
整体回滚，旧版汇总保持完整。20 万曝光、60 万反馈规模下的实测见 `tools/benchmark_shifts.py`。

如果导入草稿或回滚后的在线成员范围与输入不一致，业务操作返回版本冲突。发布员明确发布后，业务操作才会继续。
