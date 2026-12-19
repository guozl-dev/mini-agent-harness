# 离线售后复核

在仓库根目录安装开发依赖后运行。Windows 终端出现乱码时可用 python -X utf8。

```bash
python -m examples.after_sales_review --case A-107 --rules-only
python -m examples.after_sales_review --case A-107
python -m examples.after_sales_review --evaluate
```

A-107 同时缺少订单关联、金额从 231 分变为 221 分、成功状态回退为处理中。两组都展示三项证据并转人工。检索组使用 PlannedRetriever 在五条合成 SOP 中取前三条，再核对本地条款与异常类型，只展示匹配的建议。纯规则组给出通用建议。检索超时保留规则结果。示例不连接真实模型、业务接口或工具注册表，未开放写操作。

输入是结构固定的合成 JSON，金额以整数分表示，未知金额用 null。案件按店铺和案件号区分，同店同案同事件 ID 视为重放，优先跳过，假定事件 ID 对应不可变载荷。终态为 SUCCEEDED、CLOSED、REJECTED，终态变更为其他状态时均转人工。

## 评测口径

开发集 12 案，预留集 18 案。各案的预期异常、证据值、处置和条款单独存放，规则只接收 case。预留集随源码公开，未做第三方盲评。每组用相同案例，奇数案先跑纯规则，偶数案先跑检索组。

- evidence_accuracy 按整案计算，要求异常集合、证据字段和值、处置全部一致。omissions 统计漏掉的异常项。failures 记录错误案件号。
- clause_hits 单独衡量条款命中。纯规则不提供条款。两组共用规则，检索只补充依据和建议，不能从该对照推断异常发现率提高。
- program_median_ms 只计程序单次复核时间。默认 human_median_seconds 为空。模型标签代表离线确定性规划器，无模型提示词，查询模板版本 v1。

人工复核时按上述交叉顺序，从展示证据到确认处置计秒。用 `--evaluate --timings times.json` 导入完整配对记录。顶层分 dev 和 blind 两组，每组按店铺和案件号填入全部案例，如 `"A-107": {"rules": 23, "rules_sop": 19}`。示例数字仅说明格式。未采集人工数据前不能据此声称节省时间。

## 工作台冲突详情

运行 `python -m examples.after_sales_review.workbench examples/after_sales_review/workbench.json`。输入为单个店铺售后详情的脱敏 JSON，包含 record 和完整的非空 conflicts 数组。示例保留 800 分与 801 分两项证据，引用 SOP-04。脚本只读本地文件，不自动拉取店铺数据。历史时间与当前快照不一致时不推断旧金额和旧状态。所有冲突都交给人工，即使没有命中示例条款也保留原始冲突原因。
