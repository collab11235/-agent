# HopeWise Resume Copilot · 批量简历分析

基于 [ai-afs](https://github.com/pavantaneru/ai-afs) 的本地中文版本改造。保留上游 MIT 许可证和版权声明，见 [LICENSE](LICENSE) 与 [复用说明](NOTICE.md)。

## 运行

安装 Docker 与 Docker Compose。在项目目录复制环境配置，填入 OpenAI 兼容模型配置 `XAI_API_KEY`、`XAI_BASE_URL` 和 `MODEL_NAME`，再设置 `HOPEWISE_DB_PASSWORD`，使用随机的 32 位以上十六进制密码。Compose 会启动独立 PostgreSQL，岗位和分析主题存入持久卷，数据库端口只在容器网络内可达。模型需支持 JSON 输出。默认同时处理 5 份简历，可按模型供应商的额度调整 `MAX_CONCURRENCY`。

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

在浏览器打开 http://127.0.0.1:8088 。端口仅绑定本机。部署到服务器时，可通过 SSH 本地转发访问；团队试用使用企业内网或配置 HTTPS 和身份验证的反向代理。处理真实简历前，请确认模型供应商符合组织的数据处理要求，模型会收到简历文字。当前批次沿用 ai-afs 的进程内记录，重启前请下载报告。

从旧版升级时，先保留旧容器和数据卷，在不同项目名和端口启动新版。若旧版岗位保存在 JSON 中，把旧容器的岗位配置文件复制到新版后端容器，执行 `python -m tools.migrate_saved_jobs /tmp/legacy-saved-jobs.json`。该命令校验全部岗位后使用一个事务写入，已有的同名岗位保留。先核对岗位和评分标准、主题接口，并用合成简历验证报告，再切换原端口。

## 使用

1. 在「分析主题」页选择通用分析、独立交付、业务成果或自定义主题。保存后的主题写入 PostgreSQL。
2. 输入岗位描述并核对评分维度。通用主题沿用原岗位评分。专项主题保留所有岗位维度并分配 65 分，主题维度占 35 分。
3. 多选或拖入 PDF/DOCX。每批最多 60 份，单份最多 20 MiB，合计最多 200 MiB。内容重复和无法解析的文件分别提示。
4. 在结果页按简历证据分查看同批候选人。展开候选人后打开 HTML 报告、下载 Word，或在 HTML 报告里用浏览器的「打印 → 另存为 PDF」。不同主题的分数适用各自的标准。
5. 完成的批次自动写入 PostgreSQL。在「历史看板」可按岗位或主题查找，查看历史 HTML / Word 报告，编辑人工备注与复核状态，或删除历史。每个批次保留当时使用的岗位、主题和评分标准；当前会话关闭后，历史报告依然可打开。原始上传文件和当前会话的简历预览不会写进历史。

```text
┌────────────────────────┐
│ 选主题并确认岗位标准   │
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

批量测试用真实 PDF/DOCX 合成文件和固定的模型响应，检查 60 份上传、拒绝第 61 份、重复件、损坏件、主题切换与排序、HTML 转义和 Word 读取。

需要验证历史数据库时，将 `HOPEWISE_TEST_DATABASE_URL` 指到空的隔离测试库，运行 `python -m pytest -q tests/test_history.py`。该测试会写入和删除合成岗位与报告。
