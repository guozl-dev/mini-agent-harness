# MiniHarness 0.2.0

## 运行路径

```mermaid
flowchart LR
  Q[任务] --> L[AgentLoop]
  L --> P[Provider]
  L --> T[ToolRegistry]
  L --> S[(SQLite 会话)]
  L --> R[可选调用链报告]
  D[本机工作台] --> A[只读工具和订单草稿]
  A --> T
  D --> C[人工确认]
  C --> B[(独立业务库)]
  B --> K[本机备份]
  D --> F[状态计数与候选建议]
  F --> M[本机 Qwen 排序]
```

### 试用

在仓库根目录使用 Python 3.11 以上版本。依次运行以下命令，无需模型密钥。

```powershell
python -m pip install -e ".[dev]"
python -m pytest --cov --cov-fail-under=70
python -m scripts.trace_demo --out build/trace
python -m examples.after_sales_review --evaluate
```

打开 build/trace/trace.html 查看合成示例的模型轮次、工具失败与 Token 用量。调用链不保存对话、参数和返回正文，常规状态库仍可能包含敏感信息。查看[追踪说明](tracing.md)。

### 外部数据集复现

使用 [CLUE AFQMC 的公开压缩包](https://storage.googleapis.com/cluebenchmark/tasks/afqmc_public.zip)。在仓库外保存数据，运行以下命令。

```powershell
python -m scripts.eval_afqmc <AFQMC压缩包路径>
```

AFQMC 原任务是句对匹配。这里构造了单独的检索实验，不与官方分类榜单比较。只取 dev.json 的 4,316 对句子，第二句去重构成 4,313 个候选，第一句至少有一个正例才进入评测，共 1,338 个查询。同一查询的正例合并，未标注对可能包含相关答案。索引只读候选文本，不用答案训练。两种方法均按字符二元组检索，排序并列时保留语料顺序。

| 检索策略 | Hit@3 | MRR@3 |
|---|---:|---:|
| Jaccard 倒排索引 | 20.18% | 0.1492 |
| IDF 加权重叠 | 22.80% | 0.1660 |

加权在此评测中提高 2.62 个百分点，尚有较多查询未命中。该实验没有评估规划器或大模型。原来的七个手写规划案例只作为回归样例。压缩包 SHA-256 为 `5a4cb1556b833010c329fa2ad2207d9e98fc94071b7e474015e9dd7c385db4dc`。

### 本机工作台

将已构建的工作台与本仓库放在同级目录，运行以下命令。数据库需放在仓库外。

```powershell
python -m scripts.start_shop --web ../ai-ecommerce-workbench/vue3 --database "$env:LOCALAPPDATA/XianyuDesk/shop.sqlite3"
```

可以在命令最后追加支付宝月账单 ZIP 路径。可选参数 `--orders-file` 指定一份可信的本机订单 CSV 或 TSV。开启后文件变更将自动写入业务库，包含已付款状态，勿指向共享下载目录。按两秒间隔检查稳定性，建议由导出程序以原子替换方式交付。没有授权的在线连接器时不会向交易平台发起调用。

业务助手中的本机建议使用 127.0.0.1 的 11434 端口和本地 qwen2.5:3b。只把问题、数量摘要和经规则筛选的建议交给本机模型，验证候选编号后显示。连接失败或编号无效时只返回统计。该入口不使用外部 LLM 配置。请勿在问题中粘贴密码或密钥。

### 数据安全

- 服务用于可信单机，绑定回环地址，没有多用户鉴权，不可转发到公网。业务库与备份没有额外加密。
- 恢复前创建安全副本并验证结构、外键和完整性。恢复将使旧页面的写请求失效。为防止重复交付，会阻止丢失已有交付凭据的恢复操作。
- 本地脚本运行测试使用项目临时副本。它不提供操作系统级隔离，只适合可信代码。
