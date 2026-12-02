# FrameForge Studio

本地 AI 视频创作工作台：React + TypeScript + Vite + React Flow、FastAPI、SQLite 与 LangGraph。

## 已实现

- 首页「即刻造梦」：默认参数、可选参考素材、内容/费用确认、原请求恢复、首页播放下载。
- 专业逐镜制作：精确镜头来源、候选预览、人工采用、上游变化失效提示。
- 本地基础剪辑：排序、入出点、原声/配乐音量、不可变时间线版本、可恢复的后台MP4导出。
- 项目与素材管理；剧本导入（TXT、Markdown、Fountain、FDX、JSON）、编辑与人工审批。
- 创意、剧本、角色/场景设定、分镜和提示词的智能生成、模型选择、预览与明确采用。
- 角色正/侧/背图、场景机位和风格参考；不可变版本、人工锁定、镜头精确引用。
- MiniMax H3 视频与图像网关适配；报价确认、幂等提交、任务查询/恢复、结果预览下载。
- 固定制作流程与自定义受控节点画布；类型化端口、撤销重做、JSON导入导出、并发保存保护。
- LangGraph工作流快照、人工处理、暂停恢复、局部重跑及历史比较。
- 深色首页、浅色专业工作台与可切换主题。

## 能力边界

这是单进程本地工作台版本。基础导出支持最多100片段、30分钟、H.264/AAC与30fps；不含转场、字幕、实时混音预览、任意ComfyUI插件执行和多租户公网服务。DAG正文节点读取已保存内容；需要新内容时进入对应编辑器使用智能生成。

真实H3图像和视频已有验收工件，但工程测试通过不等于模型质量合格。已有机器人三视图样本的侧图不满足严格90度要求，整组未批准；不保证人物一致性或模型输出质量。规则输出、本地样片和测试替身明确属于Mock。

## Windows 11启动

安装Python 3.11+、Node.js 20.19+或22.12+与npm，在仓库根目录运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_windows.ps1
```

首次运行会建立虚拟环境、安装依赖并构建前端；源码更新后会检查并重建旧页面，也可传入 `-Rebuild`。打开 [本地工作台](http://127.0.0.1:8765)。后端仅使用单进程，不要添加多个 workers。

也可手动运行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
cd frontend
npm ci
npm run build
cd ..
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8765
```

## 后端模型配置

复制 `.env.example` 为 `.env`，由运维人员在本机填写后端凭据。前端不提供API接入或密钥设置。不要将 `.env`、凭据、数据库或个人素材提交到Git。

`FRAMEFORGE_MINIMAX_BASE_URL` 是网关地址，`FRAMEFORGE_MINIMAX_API_KEY` 为后台凭据；图像、视频与网关文字目录由后台适配。实际能力与可用性以网关契约和当前配置为准，不代表MiniMax官方托管服务。未配置凭据时真实模型不可用。新真实订单需要报价和明确确认；远端受理情况未知时不得自动重新下单。

运行数据默认保存在 `data/`；可用 `FRAMEFORGE_DATA` 指定路径。仅绑定本机地址，公网部署前还需鉴权与安全加固。

## 自动化验证

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest backend/tests tests -q --tb=short
cd frontend
npm ci
npm run typecheck
npm run build
node --test tests/dag-commands.test.cjs tests/canvas-store.test.cjs tests/receipt-recovery.test.cjs
```

完整当前阶段验证入口：仓库根目录执行 `powershell -ExecutionPolicy Bypass -File .\scripts\qa_production.ps1`；加 `-FullBrowser` 可顺序运行既有画布/图像回归。需要已安装依赖与本机 Chrome。外部模型为隔离测试替身，不会产生付费订单。

隔离浏览器验收需要本机Chrome。先在frontend目录生成隔离构建，然后顺序执行各套件，避免端口冲突：

```powershell
node node_modules/vite/bin/vite.js build --outDir dist-qa
node node_modules/@playwright/test/cli.js test --config playwright.dag.config.ts
node node_modules/@playwright/test/cli.js test --config playwright.dag-execution.config.ts
node node_modules/@playwright/test/cli.js test --config playwright.image.config.ts
node node_modules/@playwright/test/cli.js test --config playwright.canvas-vertical.config.ts
```

2026-11-25源工作区复验：后端629项通过（1条依赖警告）、前端18项通过、以上浏览器42项通过、类型检查通过。这是历史验证记录，不代表每个克隆环境都已验证。隔离测试使用临时数据库和外部模型替身，不产生真实付费订单。

## 文档与目录

- [画布和视觉资产使用手册](docs/CANVAS_USER_GUIDE.md)
- [首页出片、逐镜采用与剪辑导出](docs/production-20261202/USER_GUIDE.md)
- [分级目标和验收门槛](docs/production-20261202/PLAN.md)
- [本阶段实际验证报告](docs/production-20261202/REPORT.md)
- [架构文档](docs/ARCHITECTURE.md)：同时包含目标设计；当前交付边界以本README为准。
- [第三方主题来源](docs/THEME_SOURCES_20261120.md)
- [第三方许可声明](frontend/THIRD_PARTY_NOTICES.txt)
- `backend/app`：API、领域模型、工作流、Provider与持久化。
- `frontend/src`：用户工作台、设计、画布、任务与视频界面。
- `backend/tests`、`tests`、`frontend/e2e`：隔离测试。

此公开快照排除真实运行数据、原始验收媒体、凭据、个人操作截图和专用实单验收脚本。第三方依赖遵守各自许可证。
