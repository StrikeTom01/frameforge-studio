# 本地基础剪辑导出验证记录

## 导出工作区主题适配复验

本轮仅调整 exports.css 与独立浏览器主题夹具/断言，未修改剪辑、保存、导出、后端执行或生命周期逻辑。经核对，当前 checkout 的实际 token 是 `--surface/--surface2/--surface3/--stroke/--stroke2/--text/--muted/--purple/--red`，主题由 `data-ui-theme`、`data-surface` 和 useAppearance 驱动。导出区已移除硬编码深色以及不存在的 bg-primary/text-primary token，背景、卡片、输入、边框、错误、焦点、进度条均复用既有 token。

独立QA页面现在导入实际 styles.css/themes.css，使用 useAppearance('workspace')，默认浅色。原4条浏览器操作链复验 **4 passed，43.0秒**；第一条额外执行 light→bright→dark→light 切换，断言实际计算后的背景、卡片、输入、文字和提示颜色等于当前主题token，并保留三套截图及 export-theme-colors 附件。已查看三套截图，均无深色块残留或不可读控件。证据位于 `frontend/src/features/exports/qa-results/`。

该样式改动不影响主线程准备新venv和重跑全backend；全量后端验收仍以主线程新环境结果为准。

## 全量回归暴露的生命周期污染修复（22:45 更新）

主线程全backend报告为657通过/25失败，其中10项exports在保存时返回422「导出服务正在停止」。此前局部45通过不足以发现这一顺序依赖；本次先新增 `test_standalone_fixture_after_main_lifespan_shutdown`，真实进入/退出 main lifespan 再启动原fixture，修复前稳定复现同一个422。

根因：原独立 FastAPI fixture 仅构造 TestClient，没有进入 lifespan；前面其他模块的 main TestClient 上下文退出调用 stop，进程级 shutdown 合理保留。修复只改变测试生命周期所有权：新增独立导出 lifespan，进入时 init/recover/start，退出时 await to_thread(stop)，fixture 使用 with TestClient 并 yield。没有修改 service.py、取消 shutdown 门禁、直接清空 Event 或跳过停止态检查。

新增串行测试覆盖：main关闭→真实fixture→保存并实际渲染；两个独立导出生命周期连续进入/退出；pool重新创建；关闭后 probe 必须拒绝；遗留队列只标记 interrupted，第二次启动不自动渲染，显式retry后才能成功。

QA server 已删除额外的 init_schema/include_router/recover/start/stop；统一由现有 main 负责。QA只增加离线夹具与专用检查接口。网络隔离改为可恢复的 context manager，封锁 HTTP/异步HTTP、外部 connect/connect_ex、无连接UDP sendto，以及 getaddrinfo/gethostbyname/gethostbyname_ex/gethostbyaddr；localhost仅映射环回，getaddrinfo加AI_NUMERICHOST避免实际DNS。两个新增测试通过spy证明外部请求未到达底层调用。

最新结果：**25 passed，18.35秒**（实际前置主应用生命周期用例1项 + 全部exports24项），**浏览器4 passed，17.9秒**。浏览器同时断言路由只注册一次、worker已由main启动。`test-results.xml`和浏览器results.json现对应本轮。全backend完整重跑由主线程执行，本轮不声称其余模块失败已解决。

复现本次全量顺序污染的命令（仓库根目录）：

```powershell
& 'D:\AI\AI_YF\web\frameforge-ai-studio-pro-handoff\.venv\Scripts\python.exe' -m pytest backend/tests/test_assist_quick.py::test_quick_concurrent_duplicate_creates_one_project backend/tests/test_exports.py backend/tests/test_exports_qa.py -q --junitxml=backend/app/exports/test-results.xml
```

本轮还修复两个QA检查自身的问题：FastAPI当前使用_IncludedRouter，不能假设app.routes每项有path，计数改为兼容original_router与旧式路径；网络spy测试不能在Windows事件循环建立唤醒socket时替换connect，异步拒绝断言改为直接推进立即抛错的协程，不创建事件循环。均未改变产品门禁或执行行为。

执行时间：2026-12-02，Asia/Taipei；基线 HEAD：`00ebfb4`，共享 checkout 含其他 worker 正在进行的改动，本 worker 未提交。核心实现约20分钟内完成，随后按主线程追加本机访问与历史采用快照语义复核。

环境：Windows，Python 3.13.9，FFmpeg 9.0.2（imageio-ffmpeg），Chrome/Playwright，Vite 7.3.7。Python 使用用户指定的原 repo venv。没有读取真实 data、配置凭据，没有付费/外部模型调用。

## 成功门槛与范围

硬门槛：真实媒体合成及完整解码成功；下载字节可用；跨项目/缺失/越界/网络播放列表被拒；CAS 和并发 worker 不重复执行；请求重传/显式恢复幂等；失败不返回成功；本机/Origin/Host 检查不放宽；浏览器实际编辑、保存、导出、重试、下载可用。所有门槛通过，不用加权平均掩盖单项失败。

执行器为后台 FFmpeg；验证器由 pytest/TestClient、单独 FFmpeg 解码、颜色像素判断、SQLite 状态断言及真实 Chrome 操作组成。无独立模型评分，也未声称人工验证审美。生产导出最多3次执行；本次发现失败后先定位根因并增加回归，没有删除断言或放宽通过阈值。

## 首轮核心与安全复核结果（历史记录，非全backend验收）

| 检查 | 实际结果 | 证据 |
| --- | --- | --- |
| 导出 + production 联合后端回归 | **45 passed**，其中导出20项；当轮48.48秒 | 当时终端输出；当前XML已更新为上述生命周期回归 |
| 浏览器实际操作 | **4 passed**，16.0秒 | `frontend/src/features/exports/qa-results/results.json`、截图、实际下载MP4 |
| TypeScript | **通过** | `npm run typecheck`，exit 0 |
| 含主线程 App 挂载后的生产构建 | **通过**，109 modules，3.46秒 | 私有 QA build 目录，exit 0 |

仅有既有 LangChain 弃用提示与 Vite 大于500kB的 chunk 警告，不影响上述通过结果。

后端覆盖：不可变版本与 CAS、并发保存、重复导出请求/worker、严格剪辑范围、外项目视频/音频/任务/下载、任务状态与真实内容类型、缺失/改变媒体、路径穿越/网络 URL/伪装播放列表、H.264/AAC实际渲染和完整解码、画面顺序/时长/尺寸、短配乐与无声片段、真实子进程硬退出后手动恢复、start/stop终止 FFmpeg、逐镜有效采用生成快照、上游失效后旧快照独立导出、新快照拒绝、本机访问拒绝与无写入断言。

浏览器覆盖：拖动排序、裁切、配乐及音量、保存两个版本、切换旧版本、真实MP4下载与刷新读回；CAS冲突保留编辑；缺失源文件失败并恢复后显式重试；响应丢失后跨刷新复用 request_id、不新增重复任务；dirty store 导航 guard 与放弃修改。测试服务器记录生成订单数始终为0。

## 失败证据与定向修复

1. 初次运行必要测试，模块尚不存在：ModuleNotFoundError，确认测试先于实现。
2. QA 配置初次在 src 下使用 Node TypeScript 类型、默认 repo venv 缺 httpx：将 Playwright 配置改成 mjs，并显式使用给定的原 repo Python；不安装/修改共享依赖。
3. **25 × 0.22秒短片段，最后应为红色却解码为蓝色**：原先独立 MP4/AAC 中间文件的视频帧长度与请求秒数不一致，封装时长累积后末段被总时长截掉。修复为统一30fps帧时长、PCM音频中间文件，完整回归保留 `test_many_short_clips_do_not_lose_last_clip_to_container_padding`，最终末段像素正确。最终时长验证阈值同时收紧到0.15秒。
4. 主线程指出缺少 router 本机门禁，新增测试复现非本机 GET 返回200、恶意Origin修改进入业务逻辑返回422：router 添加与 production 完全相同的 Depends(local_access) → require_local。回归现均403，versions/jobs写入数保持0。
5. 门禁接入后，QA浏览器保存返回「不接受其它网站发起的模型操作」：Vite 字符串代理默认改写 Host，使测试源5198与后端8798不一致。仅把 QA proxy 改为 `changeOrigin:false`，保留真实来源Host；没有禁用依赖、放行任意Origin或改生产规则。四条浏览器链路全部恢复通过。

## 复现命令

仓库根目录 PowerShell：

```powershell
& 'D:\AI\AI_YF\web\frameforge-ai-studio-pro-handoff\.venv\Scripts\python.exe' -m pytest backend/tests/test_exports.py backend/tests/test_production.py backend/tests/test_production_source.py -q --junitxml=backend/app/exports/test-results.xml
```

frontend 目录 PowerShell：

```powershell
$env:EXPORT_QA_PYTHON='D:\AI\AI_YF\web\frameforge-ai-studio-pro-handoff\.venv\Scripts\python.exe'
node node_modules/@playwright/test/cli.js test --config src/features/exports/qa.playwright.config.mjs
npm run typecheck
node node_modules/vite/bin/vite.js build --outDir src/features/exports/qa-results/build
```

pytest 使用根 conftest 的临时库和网络隔离；浏览器 QA server 在应用导入前配置临时库、空凭据、禁用外部模型并封锁外部 HTTP/socket。素材为本地FFmpeg生成色块和正弦波，mode=real 的任务行也只是离线夹具，不调用任何服务。

## 未覆盖与残余限制

未做真实用户媒体长时/大规模压力测试、断电期间文件系统故障注入、所有视频容器/编码/HDR/旋转矩阵组合测试、音频主观听感评审或多进程部署验证。浏览器测试独立挂载组件，主线程 App 已读到挂载并通过当前生产构建，但产品全站流程由主线程最终验收。只支持单后端进程，正常 stop 中断任务需用户显式恢复；硬崩溃可能留下私有中间文件，历史成品无自动清理策略。
