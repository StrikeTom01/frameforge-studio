# 三阶段交付验收报告

日期：2026-12-02（Asia/Taipei）。基线 `00ebfb4`，开发分支 `feature/production-workbench-20261202`。

## 交付结果

| 目标 | 已交付与验收范围 |
|---|---|
| S1 首页出片 | 单镜头描述与默认参数、可选图片/视频/音频、内容/费用确认、生成状态、播放下载、原请求恢复 |
| S2 专业逐镜 | 当前镜头参数与引用载入、真实候选、人工追加采用、上游变更失效、保留旧版本 |
| S3 剪辑交付 | 从采用建立版本或手动选本项目视频、排序/裁切/配乐/音量、不可变快照、后台MP4导出、失败/重启恢复 |

首页到逐镜采用再到导出的同一项目链路已由独立QA通过浏览器实际点击完成，下载字节核验与FFmpeg解码通过。浏览器实际调用应用业务 API 和临时 SQLite；仅模型网络接口用明确的离线替身。此次没有新增真实付费模型生成，因此不把通过结果声称为当日模型画质验收。

## 实际测试

| 检查 | 命令/配置 | 结果 |
|---|---|---|
| 完整后端、公共测试与隔离运行器 | `.venv/Scripts/python.exe -m pytest backend/tests tests tools/test_qa_canvas_server.py -q --tb=short` | **698 passed，1 warning，347.70秒** |
| 前端单测 | frontend下 `node --test tests/*.test.cjs tests/*.test.mjs` | **57 passed** |
| 类型和生产构建 | frontend下 `npm run build`（包含tsc） | 通过 |
| 首页与跨模块浏览器链路 | `playwright.quick.config.ts` | **15 passed，零重试** |
| 专业逐镜组件浏览器 | `tests/production.playwright.config.ts` | **2 passed**，移走历史测试媒体后自动生成夹具再验证 |
| 导出组件浏览器 | `src/features/exports/qa.playwright.config.mjs` | **4 passed**，含三主题校验 |
| 既有画布浏览器 | `playwright.canvas.config.ts` | **22 passed** |
| DAG定义浏览器 | `playwright.dag.config.ts` | **20 passed** |
| DAG执行浏览器 | `playwright.dag-execution.config.ts` | **10 passed** |
| 图像版本浏览器 | `playwright.image.config.ts` | **11 passed** |
| 视觉引用纵向链路 | `playwright.canvas-vertical.config.ts` | **1 passed** |
| 真实本机运行页面，只读检查 | 8765首页、实际模型可用标识、项目→导出、浅色/亮色、刷新恢复 | 通过；页面错误0、被拦截写请求0 |
| Windows脚本 | PowerShell Parser 检查启动和QA脚本 | 通过；启动的新后端健康检查200 |

新虚拟环境：Python3.13.9、FastAPI0.165.0、HTTPX0.29.0、Pydantic2.14.4、LangGraph0.6.11、pytest9.2.0、imageio-ffmpeg0.8.2。Node24.12.0，Windows11。模型/数据隔离在应用导入之前设置，浏览器禁外域，Provider替身记录报价、订单、查询和下载摘要。

后端保留一条既有LangChain序列化弃用提示；Vite提示主chunk超过500kB。没有通过删除用例、放宽断言或测试自动重试消除失败。

浏览器共85个独立用例：Quick15＋既有64＋导出4＋逐镜2。最终store改动后另做17项受影响导航用例复验，它们是既有用例子集，不重复计数。最后Quick15在交付失败清理规则修复后重跑。独立评审发现的两项P1、一项P2均已关闭，详见 [独立复核](REVIEW.md)。

实际本机启动前已用SQLite backup生成备份并确认完整性。启动后核对：19项目、36镜头、20素材、14生成任务、42审批记录数量均与备份一致；无新增真实模型订单，数据库完整性检查为ok。

## 真实失败与修复

1. 全后端第一次回归 **657通过、25失败**。新镜头来源规则使旧DAG等待审核；修复为从已批准的冻结快照解析精确镜头，补来源与恢复契约测试。导出测试还复现了先前应用关闭后worker仍处于停止状态；修正测试生命周期并新增串行关闭/启动回归，未移除服务停机保护。
2. 首页项目准备成功、报价HTTP200，页面却不显示费用确认。根因为刷新项目列表触发全局loading，卸载等待中的组件。背景刷新现在保留组件；初次启动在恢复项目/页面后才结束loading，避免恢复时误挂首页又拦截工作台。
3. 快速创作过程中能切页丢失操作界面；接入全局导航保护、模式切换禁用和关闭提示。独立评审又复现旧导航响应越过新busy锁，补导航序号失效和响应提交前二次检查。
4. 受理不明或回执读取失败时可以清除恢复记录；增加明确终态和原任务/项目ID核验；下载交付失败即使重试资格消失也不能当作远端失败清理，只接受明确远端失败或持久化的尚未发送证明。未知状态保留原请求，浏览器回归核验不再提供开始新单按钮。
5. FFmpeg短片段累计时长曾截掉末段；改成统一30fps帧时长和PCM中间音轨，保留25段短片的末帧颜色与时长回归，完整解码后才成功。
6. 导出新增本机/Origin门禁；QA代理保持原Host，未放开生产门禁。独立隔离运行器测试改为子进程验证，避免与全库测试网络边界互相污染。
7. 既有浏览器测试修复缺失运行器/夹具，以及等待保存完成和选择准确可见控件的同步问题，保留失败与修复记录。

## 证据与复现

本机原始证据在本目录 `evidence/`：`backend-final.xml`、`environment.json`、各浏览器JSON、失败trace/截图、`quick-findings.json`、`quick-export-session-proof.json`、`live-review.json`。日志在本目录 `backend-regression.log`、`backend-final.log`、`frontend-unit-final.log`、`frontend-build-final.log`。这些被Git忽略，避免公开个人工程、截图和运行信息；公开保留本报告、需求、使用手册、模块契约和自动化用例。

用新环境安装 `backend/requirements-dev.txt`、frontend下 `npm ci`，安装Chrome后从仓库根目录运行 `scripts/qa_production.ps1 -FullBrowser`。测试使用临时数据，不需要真实模型密钥。原始MP4验收片是合成色块/标记与音频，不是新增AI作品。

## 残余范围

- 不包含转场、字幕、实时时间线预览、多轨专业混音、多租户或公网部署；导出只支持单后端进程。
- 未覆盖长视频压力、所有编码/HDR/旋转矩阵、断电文件系统异常和所有浏览器。失败媒体仍可能需要另选素材。
- 首页中断的文件上传不能自动续传丢失的浏览器文件对象；应进入专业工作台核对素材。
- 本机浏览器功能验收使用独立Chrome/Playwright；打开内置浏览器不等于已在其内完成自动控制验收。
- 既有机器人侧面图不满足严格90度要求的质量结论没有改变。人物一致性与模型画质需人工复核。
