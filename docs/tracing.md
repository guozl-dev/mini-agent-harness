# 离线查看 Agent 调用链

在仓库根目录使用已安装项目依赖的 Python 运行以下命令。示例仅使用 FakeProvider 和内存数据库，无需 API 密钥。

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
python scripts/trace_demo.py --out build/trace
```

直接打开 `build/trace/trace.html` 查看时间轴。`trace.json` 提供相同数据供程序分析。两份文件可单独使用，重复导出会覆盖同名文件。示例中工具第一次缺少参数，第二次成功，第三轮模型给出答案。3 次模型调用合计 537 个合成 Token，其中输入 474、输出 63。耗时取自本机执行。

## 接入已有 AgentLoop

```python
from mini_harness.core.loop import AgentLoop
from mini_harness.core.trace import TraceRecorder

trace = TraceRecorder()
loop = AgentLoop(provider, tools=tools, trace=trace)
try:
    result = loop.run(task)
finally:
    trace.export("build/trace")
```

默认关闭追踪。每次进入执行循环都会清空记录，按顺序记录本次执行。恢复未完成的运行时沿用原轮次编号，只统计恢复后的调用。恢复已结束的运行会直接返回，保留上一次记录。请为并发执行分别创建记录器。

- `duration_ms` 覆盖执行循环，包括上下文组装和步骤持久化，不含循环外的记忆加载和写入。`calls` 中每项的 `start_ms` 相对于循环起点。一次模型调用包括 provider 内部重试。工具失败后仍可由模型继续处理。
- 仅采集非负整数计数。输入读取 `prompt_tokens` 或 `input_tokens`，输出读取 `completion_tokens` 或 `output_tokens`。优先采用 `total_tokens`，缺失时仅在输入、输出都已知时相加。未知值用 JSON 的 `null` 和页面上的“—”表示。汇总只累加已知值，`*_reported` 表示该项有值的模型调用数，包括计算出的合计。
- 工具编号从 1 开始，按注册顺序排列。未注册的名称统一显示为“?”。追踪不保存任务、消息、工具名称、参数、返回内容、异常文本、模型名、密钥或原始 usage 对象。HTML 不含脚本或外部资源。
- 追踪范围仅限 TraceRecorder。原有 StateStore 仍按恢复运行的需要保留完整快照与工具记录，MemoryStore 也可能保存任务和结果。请单独保护这些数据。
