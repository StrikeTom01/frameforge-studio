# 独立复核报告

评审日期：2026-12-02。范围：快捷创作的订单恢复、会话清理、项目隔离与导航竞态。本报告仅使用仓库相对路径和合成示例，不包含机器路径、账号、凭据或个人信息。

## 结论

此前两项具体复现已修复：未知订单／回执读取失败时不再允许清理会话；忙碌锁建立前发出的项目导航不能在锁建立或解除后提交旧响应。

**本报告发现的两项 P1 与一项 P2 均已关闭；在已检查范围内，没有其他已证实的交付阻断。** 追加的交付失败边界已按明确的远端终态／未发送证据分类，不再仅凭 `failed` 或不可重试判定可以清理。完整系统与真实供应商质量的验证范围见下文，不由本报告扩大推定。

快捷创作评审未修改业务实现。另按授权补齐逐镜浏览器测试的合成素材 setup，变更仅限测试文件及本报告；未执行付费调用或操作真实项目数据。

## 未知订单保护

已确认修复：

- `canStartNewSession` 拒绝 `preparing`、`submitting` 阶段清理。
- `task` 阶段要求任务 ID 和项目 ID 均匹配，且拒绝空回执、`reconciliation_required`、`retryable_failed`、运行中及未知状态。
- QuickCreation 的按钮可见性和 `reset` 操作均使用该判断，不能仅绕过按钮显示条件清理会话。
- 尚未提交订单的 `prepared`、`quoted` 等阶段仍允许正常放弃草稿。

### 已关闭 P1：可恢复交付失败的清理边界

证据位置：

- `frontend/src/features/quick/session.ts`：`failed` 首先要求不可重试，再要求最后错误为 `REMOTE_GENERATION_FAILED`，或 `submission_phase='not_started'` 且没有供应商订单号。
- `backend/app/p3/repository.py`：`task_payload` 对已有供应商订单号、遇到下载或交付错误的 `failed` 任务，可返回 `can_retry=true`。
- `backend/app/p3/service.py`：该类恢复操作继续查询／恢复原订单，而不是重新提交付费生成。
- `frontend/src/features/quick/QuickCreation.tsx`：按钮显示与 `reset` 操作共同使用更新后的判断；实现文件本身无需为此次分类修复再次改动。
- `frontend/src/api/client.ts`：仅补充已由后端返回的 `submission_phase` 类型声明，没有新增提交或审批接口。

独立内存复现使用以下合成状态：

```json
{
  "session": {
    "phase": "task",
    "projectId": "fixture-project",
    "taskId": "fixture-task"
  },
  "task": {
    "id": "fixture-task",
    "project_id": "fixture-project",
    "status": "failed",
    "can_retry": true,
    "provider_job_id": "fixture-accepted-job",
    "errors": [{"code": "DOWNLOAD_FAILED"}]
  }
}
```

修复前返回 `true`；本轮使用同一合成状态执行实际函数，返回 **`false`**。将 `can_retry` 改为 `false`、将重试次数设为耗尽，或将错误改为 `INVALID_VIDEO`，也均返回 `false`。

正向案例也通过：明确远端生成失败且不可重试、明确尚未发送且没有供应商订单号，以及已完成任务，可以开始新创作。若 `not_started` 同时存在供应商订单号，则仍拒绝清理；不认识的失败没有充分终态证据时也拒绝。

关闭依据：本轮独立执行的专项单测、实际函数的 14 个边界案例、类型检查，以及按钮与操作层使用相同判定的代码复核。追加分类修复没有在本轮独立重跑浏览器全组；这一覆盖范围如实记录，不作为没有具体复现依据的新阻断。

## 跨项目隔离

未发现可复现的跨项目回执串用：

- 订单回执同时按 `project_id` 与由该项目、quote ID 计算的幂等键查询。
- 任务详情读取按项目和任务 ID 共同查询。
- QuickCreate 的 request ID 重放校验原始请求摘要，内容变化不能复用同一请求标识。
- 前一轮独立执行的后端 receipt 专项为 3 项通过，覆盖回执查询不创建项目、跨项目订单拒绝及无有效报价／凭据时读取原回执。

当前前端清理判断同时比较任务 ID 与项目 ID；独立案例确认同任务 ID 但不同项目时拒绝清理。未发现能绕过后端项目约束的实际路径。

## 导航竞态

此前 P2 已修复：设置非空 `navigationGuard` 时递增项目导航序号，废弃在先的导航请求；`openProject` 在提交响应前同时检查请求序号和当前 guard。

新增单测验证：导航请求发出后建立忙碌锁，即使锁随后解除，旧响应仍不能覆盖当前项目。请求序号失效也阻止旧请求的失败分支覆盖当前错误状态。已有正常项目打开、页面导航和启动恢复测试继续通过。

浏览器报告覆盖忙碌期间主导航与创作模式切换；“先发请求、后建锁、再返回旧响应”的逆序竞态由上述单测覆盖，本轮没有独立重跑该逆序场景的浏览器测试。

## 刷新恢复

已确认：

- 提交状态保留原 quote 和恢复身份，查询失败不自动创建另一订单。
- `task` 阶段刷新后读取原回执失败时，空任务不能触发清理。
- 报价恢复后需要重新勾选费用确认，不沿用刷新前的授权勾选状态。
- 项目列表后台刷新不再通过启动加载状态卸载 QuickCreation。
- 启动过程先完成项目与页面恢复，再解除加载状态，避免中途挂载首页的恢复锁干扰导航。

刷新后的交付失败回执继续受上述失败分类约束；即使暂时无法恢复或次数耗尽，也不因 `can_retry=false` 自动允许清理。

## 验证证据与范围

| 验证 | 结果 | 证据性质 |
| --- | --- | --- |
| Quick session 与 store 专项 | 19 通过，0 失败 | 本轮独立执行 |
| 新会话判断边界 | 14 个案例全部符合预期 | 本轮直接执行实际模块函数，包含交付失败、次数耗尽、明确失败、未发送、跨项目与空回执 |
| TypeScript 类型检查 | 通过 | 本轮独立执行 `tsc --noEmit` |
| 逐镜浏览器缺失素材恢复 | 2 通过，0 失败，11.8 秒 | 移走原有两份素材后，globalSetup 自动生成，再独立执行浏览器测试 |
| 合成素材可重复性／证据保留 | 两份文件重复生成 SHA-256 一致；其余 16 份既有证据哈希不变 | 本轮独立执行 |
| 前端汇总单测 | 56 通过，0 失败 | 前一轮已保存基线；不作为新增分类案例的覆盖数量 |
| 新环境后端全量 | 698 通过，0 失败 | 核对主线程已保存日志，本轮未重跑全量 |
| 快捷创作浏览器回归 | 15 通过，0 失败，无跳过或 flaky | 核对已完成结构化报告，本轮未独立重跑 |

本轮专项命令，在 `frontend` 目录执行：

```sh
node --test tests/quick-session.test.cjs tests/canvas-store.test.cjs
```

核对的浏览器报告为 `evidence/quick-results-2026-12-02T15-14-22-569Z.json`。其中 Q12 覆盖回执读取失败后反复刷新仍保留恢复记录；Q07 覆盖失败展示与不自动重复下单；Q09 覆盖忙碌导航；Q10 覆盖报价刷新和重新费用确认。该报告早于追加失败分类的复核，其结果与本轮 14 个函数边界案例分别计列。

这些结果验证本地状态管理、接口契约和离线测试行为，不代表已验证真实供应商的付费交付质量。原始执行日志可能包含环境信息，不在本脱敏报告中复制其内容。

## 已关闭：逐镜浏览器素材缺失

原问题：`production.browser.spec.ts` 读取被忽略的历史素材，但没有生成步骤，新克隆缺少文件时无法运行。

修复文件：

- `frontend/tests/production.playwright.config.ts`：自动注册 `globalSetup`，报告和浏览器产物使用每次运行独立的目录／名称，避免覆盖已有证据。
- `frontend/tests/production.setup.ts`：优先使用 `FRAMEFORGE_QA_PYTHON`，其次当前 `VIRTUAL_ENV`、仓库或 backend 的 `.venv`，最后使用 PATH 的 `python`。Python 需安装 Pillow 和 imageio-ffmpeg；依赖缺失会明确失败，不会联网安装。
- `frontend/tests/production_media.py`：使用 PIL 生成 320×320 纯色 PNG，使用 imageio-ffmpeg 自带 FFmpeg 生成 320×180、1 秒、12 fps 的合成测试视频。只替换指定的两份 fixture，不读取历史媒体或业务数据。
- `frontend/tests/production.browser.spec.ts`：截图写入当前测试的独立产物目录。

复现验收：将原 `offline-clip.mp4` 与 `offline-image.png` 移到 QA 目录内的备份，确认原路径均不存在，再执行以下命令（工作目录 `frontend`）：

```sh
node node_modules/@playwright/test/cli.js test --config tests/production.playwright.config.ts
```

本轮使用仓库新虚拟环境，通过 `FRAMEFORGE_QA_PYTHON` 指定解释器。输出先确认自动生成合成素材，再报告 **2 passed (11.8s)**。测试实际解码视频并验证宽度为 320。执行日志保留在 `backend/app/production/qa/fixture-backup-20261202-232549-588/fixture-rebuild-browser.log`；旧的两份媒体也保存在同一备份目录，其余 16 份既有证据逐一核对 SHA-256 均不变。

相同环境重复生成的 SHA-256 一致：

| 合成素材 | SHA-256 |
| --- | --- |
| `offline-image.png` | `3ee3cbd4ad965dedd81aafa8abf5a10d0c1f80642be01347ea985a0654093c4f` |
| `offline-clip.mp4` | `de15ef780c6007f715ab83309417d56f37c1d1569a85e44787613baa9306d7a5` |

合成结果与历史备份均仍位于 gitignore 排除的 QA 目录；交付内容只需生成器与测试配置，不发布历史媒体。字节级重复性仅在本轮相同 Pillow／FFmpeg 环境验证，未宣称不同编码器版本产物哈希相同。此次验收验证缺失素材可自动恢复，没有另建完整新克隆或重装浏览器依赖。

## 评审快照

实现复核基于以下文件内容；后续修改应重新核验相应结论。

| 仓库相对路径 | SHA-256 |
| --- | --- |
| `frontend/src/features/quick/session.ts` | `a8a31c8515f5f31eb25cb3f8db49edcf0bd6c9ba934c3281211802ed2d401c3b` |
| `frontend/src/features/quick/QuickCreation.tsx` | `a61b007f8ec1c76eb7d6bde91d7c8942683ef6da3e81fd405d75013eaa3936c3` |
| `frontend/src/state/store.ts` | `0ec5d633b82ad9d1ae467d2203a803254a2a303b599e9a72e7c082fa3f88e4b7` |
| `backend/app/p3/repository.py` | `39ae56d8a16358c058670e28089f610db5d37e029541323ac000507ce0dd6eb5` |
| `frontend/src/api/client.ts` | `e2168f0d22ae0d21584f6f37ad2f02a6e8c763856ac6219cf13a1bc0ce7d4769` |
