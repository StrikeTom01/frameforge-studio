# FrameForge AI Studio · 系统设计（目标架构）

版本：0.1 / 2026-11-07  
本文保留 V0.1 时的目标设计，不能作为当前实现清单。2026-12-02 的实际模块、已交付范围与验证结果见 [当前制作架构](production-20261202/ARCHITECTURE.md)、[验收报告](production-20261202/REPORT.md) 和仓库 README。

## 1. 业务目标与系统边界

**输入**：一句话创意或已有脚本、角色照片、场景参考、产品图等合法素材。  
**输出**：项目、结构化剧本、角色设定、场景设定、镜头序列、视频任务与可导出的 MP4。  
**人机协作**：机器组织工作与起草内容；用户确认剧本、视觉设定、分镜、最终成片。  
**目标边界**：不训练大规模视频基座模型；连接具有合法授权的文/图/视频/音频模型服务。

官方参考链路：<https://www.oiioii.ai/zh/ai-animation-generator>；本站不复制官方品牌或内容。

## 2. 逻辑架构

```mermaid
flowchart TB
 U[创作者 Web / React] --> GW[FastAPI BFF/API]
 GW --> PR[项目 / 版本 / 权限 / 素材]
 GW --> SUP[LangGraph Supervisor]
 SUP --> R[Script Agent]
 SUP --> D[Art Director & Character/Scene]
 SUP --> B[Storyboard Agent]
 SUP --> Q[QA Agent]
 SUP --> G[Render Planner]
 SUP --> H{人工审批 HITL}
 H -->|批准| SUP
 H -->|修改/退回| R
 G --> JOB[异步生成任务 Service]
 JOB --> W[Workers / Redis Queue]
 W --> AD[模型 Provider Adapters]
 AD --> T2I[文生图]
 AD --> I2V[图生视频/文生视频]
 AD --> TTS[音频/配音/音乐]
 W --> FFMPEG[FFmpeg 合成]
 PR --> PG[(PostgreSQL)]
 PR --> S3[(S3 / MinIO)]
 SUP --> PG
 JOB --> PG
 SUP --> OBS[OpenTelemetry / Langfuse]
 W --> OBS
```

### 为什么不是所有环节都做 Agent

- **规则性步骤**（素材校验、参数组装、超时、签名、下载、编码）用确定性服务实现。
- **生成性步骤**（剧本、角色描述、镜头规划）由受限 Agent/LLM 执行。
- **高风险步骤**（版权/隐私检查、创意方向、支付、高成本批量生成、发布）须经过明确权限与人工门禁。
- 调用其他模型不意味着需要 10 个彼此通信的 Agent。优先少量职责清晰的节点，验证收益后再拆分。

## 3. 数据模型

| 实体 | 核心字段 | 约束 |
|---|---|---|
| Project | id, owner_id, concept, style, status, revision | 关键简报变化使下游产物失效 |
| ScriptVersion | project_id, version, content, approved_by | 版本可追溯，不能覆盖历史批准版本 |
| CharacterAsset | identity_id, name, reference_images, traits | 跨镜头引用同一身份版本 |
| SceneAsset | scene_id, environment, lighting, references | 跨镜头保证场景条件一致 |
| Shot | shot_id, order, prompt, camera, duration, refs | 镜头独立重生，不破坏其他镜头 |
| GenerationTask | job_id, provider, request_id, idempotency_key, status | 必须具备去重与恢复 |
| MediaAsset | owner_id, sha256, type, object_key, metadata | 存对象存储，隔离项目与租户 |
| Approval | project_id, target_type, revision, decision, reviewer | 明确审核对象的版本 |
| UsageLedger | job_id, model, input, output, estimated_cost, actual_cost | 支出预估与实际对账 |

**当前 V0.1 实际表**：projects, shots, assets, events；SQLite，无角色/用户体系。后续表为设计目标。

## 4. 业务状态机

```mermaid
stateDiagram-v2
 [*] --> draft
 draft --> script_review: 演示草案/写剧本
 script_review --> storyboard_review: 人工确认剧本
 storyboard_review --> ready_for_generation: 人工确认分镜
 storyboard_review --> script_review: 修改剧本
 ready_for_generation --> storyboard_review: 修改镜头
 ready_for_generation --> script_review: 修改剧本
 script_review --> draft: 修改创意 Brief
 storyboard_review --> draft: 修改创意 Brief
 ready_for_generation --> draft: 修改创意 Brief
 ready_for_generation --> queued: P3 生成任务创建
 queued --> running: Worker 获得执行权
 running --> succeeded: 所有镜头成功
 running --> failed: 不可恢复失败
 failed --> queued: 人工审批重试
 succeeded --> exported: FFmpeg 合成/导出
```

其中 `queued/running/succeeded/failed/exported` 仅在 P3–P4 才会实现；当前数据库不会假装存在这些结果。

### 持久化与失败恢复

- `task_id` 和 `provider_job_id` 分离，使用 `idempotency_key` 关联请求，不因 HTTP 超时重复提交计费任务。
- 先查本地任务状态，再查询 Provider 的已有任务；确认不存在时才按供应商规则重试。
- 任务设置租约/心跳/重入检查；失败状态和可恢复状态明确区分。
- Provider 超时与任务超时必须区别处理（远端仍可能执行成功）。
- 关键状态更改写数据库事务和 outbox 事件，消费侧幂等。

## 5. 角色一致性与分镜模型

创作一致性不是简单给所有镜头重复相同的文字提示。

- 每个角色生成**身份版本**：外观锚点、色彩、服饰、禁改属性、参考图、来源。
- 每个场景生成**环境版本**：地理/时间/天气/布光/道具。
- 每个镜头指定 `character_refs[]` 和 `scene_refs[]`，同时保留 prompt 与模型请求参数。
- 缺乏一致性约束的供应商，应先通过参考图、固定种子（若支持）、LoRA/身份条件（若支持）或后验审核缓解；**不能承诺跨镜头完全一致**。
- 各供应商支持的时长、分辨率、首尾帧、参考图数量不同，适配层必须协商能力，不能向所有模型传一套通用参数。

## 6. 模型 Provider Adapter 接口（P3）

规划接口：

```python
from typing import Protocol

class VideoProvider(Protocol):
    async def submit(self, shot_spec: dict, key: str) -> str: ...  # provider_job_id
    async def status(self, provider_job_id: str) -> dict: ...
    async def fetch(self, provider_job_id: str) -> bytes: ...
    async def cancel(self, provider_job_id: str) -> None: ...
```

**此片段是接口设计，不是当前仓库已集成的 Provider。**

### 预算与限流

- 项目级上限：生成前估算全部镜头预计成本；超阈值须用户确认。
- 模型级上限：每项目/日调用量、并行度、队列长度，防止重复重试失控。
- 记账：按 Provider 实际返回费用/用量结算；预估与真实消费分别展示。
- 遇到 429/限流按 Provider 文档退避；有真实外部任务 ID 的请求不能盲目重投。

## 7. API 契约（V0.1 已实现）

```text
GET    /api/health
GET    /api/projects
POST   /api/projects
GET    /api/projects/{id}
PATCH  /api/projects/{id}
DELETE /api/projects/{id}
POST   /api/projects/{id}/script/demo     # 非 AI 的规则模板
PUT    /api/projects/{id}/script
POST   /api/projects/{id}/script/approve
POST   /api/projects/{id}/storyboard/approve
POST   /api/projects/{id}/shots
PATCH  /api/projects/{id}/shots/{shot_id}
DELETE /api/projects/{id}/shots/{shot_id}
POST   /api/projects/{id}/assets
POST   /api/projects/{id}/notes
```

OpenAPI 自动文档：`http://127.0.0.1:8765/docs`。

## 8. 安全、权限与上线门禁

P1 只能本地使用，不应直接绑定 `0.0.0.0` 暴露公网。生产前必须完成：

1. 用户登录、RBAC、租户与资源权限检查，以及对象存储签名 URL。
2. 文件 MIME 魔数和扩展名联合校验、病毒/安全扫描、静态文件访问隔离。
3. Web 接口速率限制、生成配额、CSRF/CORS 策略、安全日志。
4. 视频/音频/图像输入的合法授权、肖像隐私、内容风险审核。
5. 生产中使用 PostgreSQL + 迁移工具；配置/密钥从环境或密钥服务读取。
6. Trace 中敏感 prompt、用户上传素材和访问 token 的脱敏策略。
7. 关键 API / 工作流测试、故障注入、任务恢复验证、备份恢复演练。

## 9. 评估体系

- 剧本：故事完整性、角色动机、指令遵循、结构可解析率，人工基准评价。
- 分镜：镜头覆盖、时间一致性、引用资产一致性、Prompt 结构校验。
- 视频：时序连贯、角色一致性、物理合理性、审美主观评分；自动指标只能辅助人工。
- 工程：每分钟任务数、排队时间、P95 处理耗时、重复扣费率、失败恢复率、单条成片成本。

所有指标需通过真实任务集测试后再定义目标值，不编造上线 SLA。

## 10. 智能辅助实现（2026-11-20）

`backend/app/assist` 是已接通的交互式辅助层，不替代既有 LangGraph 工作流。调用链为 AssistantPanel → assist API → service持久化草稿/版本 → catalog筛选后端可用模型 → provider调用宁客兼容chat接口。用户选择文字模型不涉及修改服务器连接配置。

assistant_drafts将请求UUID和输入摘要唯一绑定；同请求重放返回原结果，冲突返回409。模型运行不持有数据库写锁，成功结果经结构校验后才保存completed。重启把未决running标记interrupted，既不冒充成功，也不自动重新计费。错误只返回安全消息，按本次请求捕获凭据过滤意外回显。

草稿生成不写项目正文。采用操作通过SQLite事务校验生成时及当前project revision，保存新版本并重置后续审批。creative_documents分别保留角色/场景笔记版本，手动保存和模型采用共用版本约束；最新笔记作为后续辅助上下文。它不等价于已实现跨镜头图像一致性控制。

quick-projects服务将用户显式确认的单镜头描述原样写为剧本、设计和分镜并记录人工确认；不审批未知的AI输出，不提交视频订单。后续视频仍走原有报价、幂等任务、后台恢复、工件下载校验和入库流程。

视频表单按项目存浏览器草稿；视频版本来自后台任务记录，按创建时间稳定排序；恢复参数与引用只修改编辑区。真正的生成必须由用户另行提交。当前为单worker本地运行，跨进程调用恢复未验收，详见 `ASSIST_WORKBENCH_QA_20261120.md`。

## 11. 视觉资产与受控 DAG（2026-11-21）

详细规格见 `canvas-plan-20261121/03-domain-architecture.md` 和 `09-image-provider.md`。领域分为项目内容、视觉资产、图定义、图执行、生成订单；它们通过固定版本及摘要关联，不复制各自的正文或绕过审批。

`visual_assets` 保存角色／场景／风格身份、不可变版本、单视图资产和镜头绑定；采用和审批分别执行。`image_generation` 只承担图像契约、报价、准入、交付及采用，执行继续复用 P3 的 generation_tasks、任务租约、submission_phase 和账本，不建立第二队列。真实 pricing/invoke 分别使用已验证的 size/resolution 字段；上传存储 assets 与下载 cdn 分别执行精确地址策略。产物只有下载、完整解码和入库后才可用。未开始 invoke 的前置失败可显式恢复原任务；dispatching 无回执必须待核对。

`workflows` 将画布定义和布局分开 CAS，保存不可变定义历史。compiler 检查端口、循环、所有权和目标依赖闭包，冻结业务源版本、图片哈希、连线顺序和参数。runner 将节点身份映射为真实 LangGraph 节点，汇合依赖全部满足后推进；正文节点读取保存内容，视频节点调用现有 P3，不能把读取当作模型推理。镜头引用先形成候选，采用请求携原 snapshot 的 project/binding revision，不读取最新 CAS 值覆盖并发修改。

原生 SQLite saver 每次执行器租约使用独立 thread；只有持有当前 token 的执行器可以发布恢复点。接管复制已发布的完整 checkpoint，迟到写入留在旧 thread，不能污染新执行器。节点和视频意图回执处理 checkpoint 与业务库之间的提交间隙；双进程及进程退出用例已实际执行，不宣称跨库或外部服务 exactly-once。已受理订单优先关联原 task，并核对冻结参数、归属及实际传输顺序；失去回执时不补单。

浏览器命令保留稳定 UUID。明确4xx拒绝后先查询回执，只有确认不存在才解锁；网络及5xx保持原请求。审批、费用确认、重跑为分别明确的操作。用户未设置额外金额上限时仍要求有效报价和单次费用确认，不能把无上限误当成未授权。
