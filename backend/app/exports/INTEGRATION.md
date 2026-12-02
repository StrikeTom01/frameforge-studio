# 第 3 阶段：本地基础剪辑导出集成

所有修改仅在 `backend/app/exports/`、`backend/tests/test_exports.py`、`frontend/src/features/exports/`、`frontend/e2e/export-workspace.spec.ts`。没有修改主入口、共享 API/types 或 README，没有提交/推送。

## 主线程后端挂载

复用现有 `FRAMEFORGE_DATA/studio.sqlite3` 与 `media`，没有自己的第二套数据库。必须先完成 projects/assets/P2/P3 表初始化；production 表可选，但正式工作台应先初始化 production。

在 main.py 现有 schema 初始化与 include_router 区域添加：

```python
from .exports.repository import init_schema as init_export_schema
from .exports.api import router as export_router
from .exports import service as export_service

init_export_schema()
app.include_router(export_router, prefix='/api')
```

把以下调用合并到**现有** lifespan，保留现有 monitor 等任务，不要覆盖或重复注册 lifespan：

```python
@asynccontextmanager
async def runtime_lifespan(application):
    # Existing startup tasks remain here.
    export_service.recover_interrupted()
    export_service.start()
    try:
        yield
    finally:
        await asyncio.to_thread(export_service.stop)
        # Existing monitor cancellation/shutdown remains here.
```

- `init_schema()`：幂等建表，无网络、无 worker、无业务数据扫描。
- `recover_interrupted()`：每次进程启动、接受请求前调用一次；把遗留 queued/running 改为 interrupted，撤销执行 token；**不自动重跑**。只应在没有另一个活跃导出服务时调用。
- `start()`：幂等启用单 worker；不回放 interrupted。API 的 schedule 也可延迟启动，但正式集成必须使用 lifespan。
- `stop()`：同步停止接收调度，终止本进程追踪的 FFmpeg 子进程，取消未执行的 future，等待 worker 退出并把遗留状态标为 interrupted。异步 lifespan 用 `asyncio.to_thread` 调用；不要和 start 并行调用。
- **单服务器进程**：沿用现有桌面后端单进程假设，使用 `uvicorn --workers 1`。不能多个服务器共享此 SQLite 并分别调用 startup recovery。
- 进程崩溃/断电后显式恢复：UI「恢复导出」或 POST retry；上限含首次共 3 次。已成功文件不自动重做。

## 主线程前端挂载

```tsx
import { ExportWorkspace } from './features/exports/ExportWorkspace';
// 在导出 tab 中：
<ExportWorkspace projectId={project?.id} />
```

组件自行加载素材、版本、任务及采用状态。切换项目通过 React key 隔离状态。已接 `useStudioStore.getState().setNavigationGuard`，未保存修改或正在保存/提交时阻止工作台导航；提供「放弃修改」解除 guard；浏览器关闭/刷新有 beforeunload。后台任务仍运行时允许正常离开，重新打开会读取持久化状态。

导出 tab 的路由/导航、会话恢复允许值（store.initialize 当前 tab allowlist）由主线程补充。手动选择的视频明确显示「手动选择素材（非镜头采用）」或「手动选择已完成任务（非镜头采用）」；不会自动冒充逐镜采用。

## 逐镜采用衔接

已只读接入 `production.application.project_state(db, project_id)`。`GET /exports/adopted` 给出可用性、每镜头缺失/失效原因。`POST /exports/versions/from-adoptions` 在 `BEGIN IMMEDIATE` 内重新读取采用有效性，仅当所有镜头均有 `valid=true` 的显式采用时按镜头顺序建版本，保存 adoption/shot/version/task/asset 来源记录；没有采用时不会猜测最近任务。

版本创建时核验素材类型、本项目归属、文件大小、实际媒体时长与 SHA256。保存后的导出只使用固定素材与裁切快照，不追随新的采用记录或上游审批变化。渲染前再次检查原素材，复制到私有工作目录并核对摘要；若文件变更/缺失则失败，要求另存版本。

## HTTP 合约

所有路径前缀：`/api/projects/{project_id}/exports`。

整个 router 通过 `Depends(local_access)` 复用 `p3.connection.require_local`，与 production 相同：限制本机客户端与 Host，拒绝不受信任 Origin 和 Sec-Fetch-Site: cross-site；读写、重试、下载均覆盖。

版本响应明确区分 `source_mode: adoption_snapshot | manual_selection`，并固定返回 `current_adoption_status: not_asserted`。adoptions 字段仅为创建时的历史来源，不含当前有效声明。前端显示「历史采用快照：不代表当前镜头采用仍然有效」。上游 revision/审批/采用发生变化后，旧版本保持原样且媒体仍完整时允许导出；`GET /adopted` 独立返回当前 ready/blockers，新建采用快照仍需通过当前状态校验。

| 方法/后缀 | 用途/请求 |
| --- | --- |
| GET `/sources` | 本项目视频/音频及 available/error/duration/task_ids |
| GET `/adopted` | available/ready/shot_count/blockers |
| GET `/versions` | head_version 与倒序不可变版本 |
| POST `/versions` | expected_version, clips, music?, aspect_ratio?；CAS 409 |
| POST `/versions/from-adoptions` | expected_version, aspect_ratio?；不完整/失效采用 409 |
| GET `/jobs` | 当前项目持久化导出任务列表 |
| POST `/jobs` | version, request_id；202；同键同版本返回原任务，异版本409 |
| GET `/jobs/{id}` | status/progress/attempt/error/can_retry/download_url |
| POST `/jobs/{id}/retry` | expected_attempt；CAS 与重传幂等，最多3次 |
| GET `/jobs/{id}/download` | 成功且文件存在才返回 FileResponse；未完成409、缺失410、外项目404 |

clips 每项：`{asset_id OR task_id, in_sec, out_sec, volume?:1}`，两种来源只能选一个。task_id 只接受本项目 completed/succeeded 视频并要求已登记本地 asset。music：`{asset_id, volume:0..2}` 或 null。客户端不能提交路径、URL、FFmpeg 参数或额外字段。

画幅：16:9→1280×720，9:16→720×1280，1:1→720×720。统一 H.264/yuv420p/30fps、AAC/48kHz/双声道、MP4 faststart；等比缩放留边。每段时长就近对齐30fps帧格，音视频使用同一长度；中间片段 PCM 音频防止编码填充累积。短配乐循环，原声和配乐均可调音量，无声片段补静音。输出经过时长检查与完整音视频解码后才成功。

## 运维与范围

- 依赖现有 imageio-ffmpeg；不下载模型、不发起生成请求、不写 usage_ledger/generation_tasks、不新增外部订单。
- 支持本地 MP4/MOV、Matroska/WebM、AVI 视频，以及 WAV/MP3/FLAC/OGG/AAC 音频；实际由 FFmpeg 检验。限制协议 file/pipe 及输入 demuxer，拒绝网络、播放列表、路径穿越、根目录外符号链接。
- 最多100片段、总源裁切时长30分钟、3次执行。基础版不含转场、字幕、波形编辑、实时预览、取消按钮、多进程调度或大规模批量优化。
- 状态进度按素材验证/完成片段/拼接/解码阶段更新，不是逐帧精确 ETA。
- 成功文件位于 `FRAMEFORGE_DATA/exports/{job_id}/attempt-N/output.mp4`，不置于公开 /media；下载通过项目作用域路由。正常结束清理中间文件；硬崩溃遗留的私有中间文件可能需后续清理，当前不自动删除历史成品。
- QA 文件 `qa_server.py`、`qa.html/tsx`、`qa.*config` 仅作独立离线测试，勿挂到产品路由。测试不会读真实 data 或凭据。
- main 已完成挂载后，QA server 只导入 main.app，不再重复 include_router、init、start、recover 或 stop。浏览器夹具验证注册数为1且worker由main lifespan启动。
- 独立导出测试必须拥有完整生命周期：`with TestClient(api)` 配合 exports-only lifespan（init/recover/start → yield → stop）；不能只实例化 TestClient后假定全局shutdown仍为初始值。现有 test_exports fixture已按此修改，且使用yield确保每项退出后清理。不要为测试移除 shutdown 门禁；用真实start进入新生命周期。
