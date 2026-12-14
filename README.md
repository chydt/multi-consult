# Multi-Consult · 多模型实验工作台

把三方方案评议、候选代码审查、配对图像评价和结果归档串在一起。每次评议有一份任务卡、三份独立提案和六份交叉评分。实验结论依据独立评分结果。

**当前版本 0.1**　单机部署，默认离线。可用合成样例检查流程，用手动评议接入现有聊天窗口，或在本机配置三方接口。模型提出的代码只保存为文本，未提供任意程序执行、训练集群或相机控制。

## 快速启动

Windows 安装 Python 3.11 或更高版本，下载仓库 ZIP 并解压，双击 **start.cmd**。它会在项目目录准备虚拟环境，若本机缺少 NumPy 会尝试从包源安装。随后运行第一组演示并打开默认浏览器。保持终端开启，按 Ctrl+C 停止。启动脚本使用系统已装的 Python 包，端口由本机自动分配。

需要独立环境或固定端口时，在仓库根目录用 PowerShell 运行下列命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe lab.py doctor
.\.venv\Scripts\python.exe lab.py demo
.\.venv\Scripts\python.exe lab.py serve --port 8765 --open
```

固定端口地址为 [http://127.0.0.1:8765](http://127.0.0.1:8765)。只监听回环地址。Linux 与 macOS 用 `.venv/bin/python`。下文的 `python` 指已经安装依赖的解释器。

### 在页面上做两件事

1. **运行离线验证**。试试正则系数 0.04 和 0.005。两者使用同一随机种子时处理相同的 12 景合成 RGB 图像。页面提供逐景增益、受损景数、细节误差比、光度匹配诊断及 CSV（逗号分隔表）下载。评审分数为固定样例，反卷积和评分实际执行。
2. **新建评议**。输入脱敏任务，分别把三份任务复制到 Claude、Codex、Gemini 的新会话中，粘贴各自返回的 JSON（结构化数据）。平台收齐后为每位评委生成只含另外两份提案的评审任务，再使用新的会话评审。导入后可查看两两胜负、分歧与测试建议。手动模式不向外发送数据，不验证模型身份，范围到评审结束。

## 自动评议和候选代码

先阅读并修改一份本机的脱敏任务卡，例如 [合成数据示例](docs/brief.md)。联网命令需要显式传入 `--allow-network`，会向相应服务提供方发送任务、候选或评审材料，可能计费。先确认各自账号的配额与费用。不要在任务卡内写密钥、私有实验记录或身份信息。

### 方式一　直接使用三个官方接口

只从当前进程环境读取下列变量，默认不读取任何密钥文件。使用各自控制台中当前账号可用的文本模型标识。OpenAI 接口提供 Codex 角色，具体模型由 OPENAI_MODEL 指定。

| 角色 | 凭据变量 | 模型变量 | 接口 |
|---|---|---|---|
| Claude | ANTHROPIC_API_KEY | CLAUDE_MODEL | [Messages](https://platform.claude.com/docs/en/api/messages/create) |
| Codex | OPENAI_API_KEY | OPENAI_MODEL | [Responses](https://developers.openai.com/api/reference/resources/responses/methods/create/) |
| Gemini | GEMINI_API_KEY | GEMINI_MODEL | [generateContent](https://ai.google.dev/api/generate-content) |

```powershell
python lab.py doctor
python lab.py plan --brief docs/brief.md --mode api --limit 16 --allow-network
python lab.py list
```

首次评议需六次请求，其中三次提案、三次各评两份。调用上限按作业累计，包含代码生成、审查、分析及失败请求。模型配置检查只验证变量存在，不会向外发送试探请求。

### 方式二　用本机编程助手转交

按 [peer-consult](https://github.com/arjunthilak05/peer-consult) 说明安装官方命令行工具并登录。确认 `claude`、`codex`、`agy` 与 `peer-consult` 可用。此模式只使用只读问答，要求返回的 recommendation（建议）字段中包含完整 JSON。若格式不符，任务会明确失败，不会换用离线分数。

```powershell
python -m pip install peer-consult
peer-consult doctor
python lab.py plan --brief docs/brief.md --mode peer --limit 16 --allow-network
```

### 人工选择与受控修复

将以下命令的 RUN_ID 替换为评议编号。没有明确胜者或选择其他候选时要填写核验理由。负责人需要确认未解决的问题确已核查。

```powershell
python lab.py show RUN_ID
python lab.py draft RUN_ID --choice claude --reason "已检查对照和可行性" --approve --allow-network
```

Claude 输出候选文本，Codex 角色审查，未通过时只允许两轮修复。检查本机 `.local/runs/RUN_ID/candidate-0.py.txt` 等文件和对应审核记录。通过模型审查后仍需独立测试。请勿在含凭据或接入设备的环境直接执行未经审查的代码。

## 独立评价已有的开发集预测

准备三份 UTF-8 清单，分别标明基线、候选和参考图。每一行必须提供文件实际 SHA-256 小写十六进制校验值。路径相对清单文件，支持绝对路径。示例中的大写占位符需替换。

```csv
sample_id,path,sha256,split
scene_01,arrays/scene_01.npy,ACTUAL_SHA256,dev
```

数据必须是浮点、高×宽×3、RGB 顺序的 NumPy 数组。参考值范围为 [0,1]。三份清单不能含重复编号、重复文件或其他划分。命令中的 12 应改为预登记场景数。请保证清单只指向允许使用的开发数据。

```powershell
python lab.py evaluate --base data/base.csv --candidate data/candidate.csv --reference data/reference.csv --count 12 --approve
```

也可用演示任务下的 `synthetic/base.csv`、`candidate.csv` 和 `reference.csv` 演练上述命令。完成后得到独立评价编号 MEASUREMENT_ID。下列命令将评议问题和汇总指标交给 Gemini 分析，再由 Codex 角色复核。它不会上传图像和清单。核对两项任务确实对应同一个假设后再发起。

```powershell
python lab.py analyze RUN_ID --measurement MEASUREMENT_ID --allow-network
python lab.py plan --brief next.md --parent RUN_ID --mode api --allow-network
```

下一轮由负责人把核实过的结论和新假设写入 next.md。父编号用于追踪关系，不会自动外发历史资料。详见 [评议、执行与验收协议](docs/protocol.md)。

## 运行记录与恢复

- 本地默认目录为 `.local/`，可以在首次启动前用 LENSLAB_HOME 指向独立的可写目录。SQLite 保存作业状态，运行目录保存输入参数、结构化回复、审查结果、逐景表、指标及错误记录。
- 相同参数、代码和输入指纹复用验收结果。更改代码应开启新实验。模型调用中断可用 `python lab.py resume RUN_ID --allow-network` 继续未完成的评议，代码步骤用原 draft 命令重试。失败调用计入次数。
- 如果评价状态仍在运行，先确认原进程是否结束。只有在确认停止后才运行 `python lab.py recover RUN_ID --stopped`。已完成任务会核对产物摘要。
- 本地服务没有多用户权限控制。仅在可信的个人环境运行，不要暴露端口或共享本地运行目录。答复、任务和编号可能含研究信息，提交前检查 Git 暂存区。

## 可选扩展

核心功能只要求 NumPy。以下依赖按需安装，各扩展单独验证后再用于重要作业。

```powershell
python -m pip install -r requirements-optional.txt
python lab.py demo --engine langgraph
python lab.py track MEASUREMENT_ID
python lab.py sweep --trials 5
```

LangGraph 负责可选的演示流程编排，运行状态仍由 SQLite 管理。MLflow 记录本地指标。Optuna 限定在合成数据上搜索正则参数，最多 20 次。扩展未配置时核心命令仍可用。

## 测试

```powershell
python -m unittest discover -s tests -v
```

测试使用临时目录、合成数据和模拟接口，不消耗真实模型额度。评测真实模型前应以非敏感任务验证服务端响应、模型身份和预算。
