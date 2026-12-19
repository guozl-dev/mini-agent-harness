# 经营日报

在仓库根目录使用已安装本项目依赖的 Python 运行。默认走本地规则。

```powershell
python -m examples.daily_report examples/daily_report/sample.json
```

省略路径时从标准输入读取 UTF-8 JSON。输入见 [sample.json](sample.json)。六个字段均必填，禁止额外字段。

- `date` 为有效日历日期 YYYY-MM-DD，`source` 取 `workbench` 或 `import`。
- `orderCount` 统计所有状态订单，`nonCancelledFen` 为非取消订单金额，单位分。两者均为非负整数。该金额不代表实收，两个指标口径不同，不计算客单价。
- `previousOrderCount`、`previousNonCancelledFen` 为前一日同口径汇总，缺失时分别传 null。环比按增减量除以前日值计算。两日均为零显示持平，前日为零且当日大于零时不计算增幅。

Python 调用 `from examples.daily_report import generate_report`，再执行 `generate_report(payload, provider=None)`。输入不符合约定时抛出 ValueError。返回字典含 date、source、summary（中文正文）、orderChange、amountChange、suggestion 和 mode。

如需模型建议，按仓库 .env.example 配置 LLM_* 环境变量，在命令末尾加 `--provider env`，或在 Python 中显式传入 LLMProvider。仅将四项数值汇总及其缺失标记与固定提示词发给模型。模型仅生成建议，正文及环比始终在本地计算。mode 为 rules（本地）、model（模型建议）或 fallback（配置缺失、调用异常、空回复或工具调用时回退至本地建议）。模型建议供人工核查。

## 工作台联调

在仓库根目录运行 `python -m scripts.serve_daily_report`，监听 127.0.0.1 的 6150 端口。默认使用本地规则。如需模型建议，先配置 LLM_BASE_URL、LLM_API_KEY、LLM_MODEL，再用 `python -m scripts.serve_daily_report --model` 启动。配置错误可能阻止启动，运行中鉴权失败或超时则返回本地建议。

在电商工作台运行 Vite 开发或预览服务，打开 127.0.0.1 的 5175 端口，登录后进入经营分析。导入合成 CSV，再点击“发送给 MiniHarness 分析”。Vite 将 POST /harness/daily-report 转给本机服务。服务只接受指定本机页面来源、X-Workbench-Report 请求头和至多 4096 字节的 JSON。该入口限本机开发使用，未实现公网部署所需的身份认证。

```csv
date,orderCount,nonCancelledFen
2026-05-31,10,10000
2026-06-01,12,9012
```

预期订单量增长 20.00%，非取消订单金额下降 9.88%。未运行服务时，工作台仍可下载 JSON 供 CLI 读取。
