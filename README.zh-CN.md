# HopeWise Resume Copilot · 批量简历分析

## 运行

安装 Docker 与 Docker Compose。在项目目录复制环境配置，填入 OpenAI 兼容模型配置 `XAI_API_KEY`、`XAI_BASE_URL` 和 `MODEL_NAME`，再设置 `HOPEWISE_DB_PASSWORD`，使用随机的 32 位以上十六进制密码。Compose 会启动独立 PostgreSQL，岗位和分析历史存入持久卷，数据库端口只在容器网络内可达。模型需支持 JSON 输出。默认同时处理 5 份简历，可按模型供应商的额度调整 `MAX_CONCURRENCY`。

Windows PowerShell：

```powershell
Copy-Item .env.example .env
# 编辑 .env，填好模型参数和数据库密码后再启动。
docker compose -p hopewise-batch up --build -d
```

Linux：

```bash
cp .env.example .env
# 编辑 .env，填好模型参数和数据库密码后再启动。
docker compose -p hopewise-batch up --build -d
```

在浏览器打开 http://127.0.0.1:8088 。端口仅绑定本机。部署到服务器时，可通过 SSH 本地转发访问。处理真实简历前，请确认模型供应商符合组织的数据处理要求，模型会收到简历文字。已完成并保存到历史看板的批次可在重启后查看。正在分析的批次应先等待完成。

### Windows 本机运行（8193）

已有本机环境日常使用可双击项目根目录的“启动简历分析.cmd”，或桌面“启动简历分析”快捷方式。脚本会检查现有服务，必要时后台启动并打开浏览器。启动日志位于 `cache/local-service/launcher-stderr.log`。首次安装仍按下方步骤配置依赖。

在项目根目录启用 Python 虚拟环境，然后运行：

```powershell
python -m pip install -r requirements.txt embedded-postgres==18.6.3
Push-Location ui
npm ci
npm run build
Pop-Location
python -m scripts.run_local
```

浏览器打开 http://127.0.0.1:8193 ，进入「设置」配置模型。运行数据保存在 `cache/local-service`，备份时要保留整个目录，其中包括用于读取本机数据库的密钥。停止应用可以在启动窗口按 Ctrl+C。

扫描件识别需要在 PATH 中提供 Poppler（可运行 `pdftoppm`），并启用 Windows 简体中文 OCR 语言组件，或安装同时包含 `chi_sim`、`eng` 的 Tesseract。MCP 连接器可在独立的 `.venv-mcp` 环境中安装 `requirements-mcp.txt`，然后从设置页生成和检测连接配置。

从旧版升级时，先保留旧容器和数据卷，在不同项目名和端口启动新版。若旧版岗位保存在 JSON 中，把旧容器的岗位配置文件复制到新版后端容器，执行 `python -m tools.migrate_saved_jobs /tmp/legacy-saved-jobs.json`。该命令校验全部岗位后使用一个事务写入，已有的同名岗位保留。先核对岗位和评分标准，并用合成简历验证报告，再切换原端口。

## 使用

在「设置」页可测试并保存模型接口地址、模型名和 API 密钥。后台任务开始分析时读取当前模型配置。「MCP 连接」会查找本机连接器环境，生成可复制的 JSON，并检测 MCP 握手和岗位读取。

1. 输入或选择岗位描述，核对岗位评分维度，并可在岗位配置填写「岗位面试重点」。
2. 上传前可以填写「本轮重点」，用于生成追问。评分使用岗位评分标准。
3. 多选或拖入 PDF/DOCX。每批最多 60 份，单份最多 20 MiB，合计最多 200 MiB。全部有效简历进入分析，岗位门槛在报告中逐项核验。
4. 上传成功后可继续操作其他页面或提交下一批。页头「分析任务」显示队列进度，完成后可打开对应结果。默认优秀分档高于 80 分，60–80 分为备选，低于 60 分为岗位不匹配。分数线可在「设置」中按岗位调整。
5. 历史看板汇总同岗位的候选人，并显示匹配和面试进度分布。可按岗位、批次、分档、姓名或文件名、评分版本和跟进状态筛选。候选人行可预览原始 PDF，ZIP 可同时包含已保存的原始 PDF、HTML 和 Word。未保存原件的旧记录可在重试时补传单份文件。
6. 在「信息补充」中粘贴对话或选择 TXT，编辑自动识别的问答，再生成复评。先查看逐题调整和依据，确认后名单和新导出的报告使用复评分数。页眉分别显示系统运行和模型连接状态。

```text
┌────────────────────────┐
│ 选岗位并确认评分标准   │
└───────────┬────────────┘
            ▼
┌────────────────────────┐
│ 多选简历并一次上传     │
└───────────┬────────────┘
            ▼
┌────────────────────────┐
│ 去重、排队、逐份评估   │
└───────────┬────────────┘
            ▼
┌────────────────────────┐
│ 查看排序与个人报告     │
└────────────────────────┘
```

## 飞书招聘助手

飞书接入默认关闭。启用时，机器人和工作台共用 PostgreSQL，Windows 本机启动器把现有数据库连接传给机器人进程，Docker 使用同一个数据库容器。

1. 在飞书创建企业自建应用，开启机器人，限定测试可用范围。授予应用私聊消息接收、消息发送及更新、资源下载与上传权限，并为网页授权申请用户基本信息权限。
2. 如使用 Windows 本机运行，先在项目 Python 环境安装 `requirements-feishu.txt`，再启动现有工作台。Docker 镜像已包含飞书依赖。
3. 从本机打开「系统设置 → 飞书连接」，填写 App ID、App Secret、租户和允许私聊的测试账号 Open ID。设置用户可以访问的工作台地址，测试应用凭证后保存，再启动监听。App Secret 及内部令牌加密存入 PostgreSQL，使用工作台已有密钥。备份数据库时一并保留该密钥或其环境配置。
4. 监听在线后，在飞书后台选择长连接接收事件和回调，订阅 `im.message.receive_v1` 和 `card.action.trigger`，发布到测试账号。使用网页审核时，从设置复制审核登录回调地址并登记到飞书后台。
5. 点「验证私聊」，从允许的账号向机器人发送所显示的口令。设置页收到匹配事件并确认回复已发送后显示「收发通过」。再用合成 JD 和 PDF/DOCX 走完整条流程。

已有环境变量配置仍可启动飞书连接。保存过设置页的配置后，工作台使用数据库保存的参数。

跨设备试点为审核页使用企业内授权的 HTTPS 入口。反向代理仅开放静态工作台与 `/api/job-drafts/`，其余本机旧接口不直接对外开放。关闭回调访问日志，避免 OAuth 授权码进入日志。进入审核的链接只能定位草稿，草稿接口另行校验飞书身份和归属。未配置飞书测试租户时，可以使用合成数据和模拟客户端执行自动化用例。

## WorkBuddy

在 WorkBuddy 的流程说明里放团队可访问的上传页链接，让面试官打开网页完成批量上传。若部署只监听本机，链接仅在运行服务或建立端口转发的电脑上有效。WorkBuddy 的[连接器文档](https://open.workbuddy.cn/docs/connector)公开了 MCP 的连接和鉴权配置，[附件文档](https://free-plat-test.qcloudcdn.com/docs/workbuddymini/features/Attachments-and-Skills)说明了如何添加附件。暂未验证自定义 MCP 能取得附件原件或可读取的附件引用。本版可交付入口为浏览器链接。

## 测试

```powershell
python -m pip install -r requirements-test.txt
python -m pytest -q
cd ui
npm ci
npm run build
```

批量测试用真实 PDF/DOCX 合成文件和固定的模型响应，检查 60 份上传、拒绝第 61 份、重复件、损坏件、岗位评分和临时重点、HTML 转义和 Word 读取。

需要验证历史数据库时，将 `HOPEWISE_TEST_DATABASE_URL` 指到空的隔离测试库，运行 `python -m pytest -q tests/test_history.py`。该测试会写入和删除合成岗位与报告。


## 简历分析反馈与版本对比

在历史候选人的“信息补充”中选择报告项目，记录漏读、结论过强或沟通补充。
纠错可填写人工期望判断或分数，保存后确认或不采用。沟通补充继续通过现有复评草稿和确认流程更新评分。

从同一批次导出纠错样本和分析结果，冻结样本后用新版本分析相同简历，再导出新批次分析结果。
保持岗位 JD 和评分标准一致，通过简历内容摘要匹配重新生成的候选人编号，通过要求名称匹配调整过顺序的报告项目。
运行以下命令生成对比报告。

```powershell
python -m scripts.compare_analysis_versions dataset.json baseline.json candidate.json --baseline-version v1 --candidate-version v2 --output comparison.json
```

报告包含数据摘要、有效标签数、排除数、输出覆盖、判断正确数、分数绝对误差和逐条差异。
仅采用人工确认且提供期望标签的纠错样本。缺失输出会使样本检查失败。
在独立留出样本上复测后，由负责人查看差异、决定发布并保存对应 Git 提交；需要回退时恢复前一提交。
对比通过代表该样本集上的结果，正式模型质量仍需足量独立标注资料验证。

WorkBuddy MCP 工具 `get_saved_analysis` 读取 Web 同一份报告，`submit_analysis_feedback` 保存顾问明确提供的反馈。
待审核反馈可在 Web 的同一候选人下确认。结构化期望字段为 `expected_status` 或 `expected_score`，二者依项目类型填写。
