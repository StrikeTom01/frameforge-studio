# 工作台源码参考与浅色主题实现

2026-11-20：公开参考项目的版本与采用范围记录。

## 已拉取的真实仓库

参考项目与FrameForge源码分开管理，不随应用仓库发布。

| 仓库 | 固定版本 SHA | 查看内容 | 采用方式 |
|---|---|---|---|
| [OpenMontage](https://github.com/charliewwdev/OpenMontage) | `481aeca47491b095274bb93ad96b9e82d1b8a19e` | `studio/src/components/StudioShell.jsx`、`steps/ScriptStep.jsx`、`studio/src/styles.css` | 参考步骤导航和专业工作区组织；AGPL-3.0 代码未复制进本项目 |
| [Toonflow](https://github.com/HBAI-Ltd/Toonflow-app) | `68ed1819eac7c9b87e67714ea08eae842c0b6104` | `apps/web/src/stores/workspace.ts`、`pages/workspace/panels/document/theme.ts`、`assets/main.scss` | 参考文档浅色面板、工作区与项目状态区分；未复制 Vue 实现 |
| [Radix Themes](https://github.com/radix-ui/themes) | `1faff10ac26ae17f09944d418c6949b93fc6b566` | `packages/radix-ui-themes/src/styles/tokens/colors/{slate,indigo,iris}.css`、LICENSE | 沿其现成色阶机制，实际安装 `@radix-ui/colors@3.0.0`，使用 Slate/Iris/Cyan CSS 色阶 |

Radix Colors 使用 MIT，随交付保留 [许可证全文](../frontend/THIRD_PARTY_NOTICES.txt)。不是把整个第三方工作台更名再交付。外部项目未执行安装脚本、模型调用或部署；源码检视不代表这些项目通过本机运行验收。

## 本轮实现

- 顶部导航提供「创作工作台」。没有打开项目时显示专业入口与项目选择，不再退回首页的生成面板。
- 工作台默认「浅色 · 雾白」：白色编辑面板、灰白底、紫色动作强调。
- 新增「亮色 · 晴空」：浅蓝背景、青蓝强调、白色编辑面板。
- 保留「深色 · 星夜」。「主题 · 自动」在首页为深色，其余工作区为浅色；两区偏好分别保存在 `frameforge:theme:home` 和 `frameforge:theme:workspace`。
- 切换主题不重新挂载编辑器，不提交模型请求；亮色/浅色不启动星空 GPU 动效。可读性覆盖顶部、侧栏、编辑器、生成面板、画布、视频页、审批栏、模态框。
- 制作步骤由装饰块改为可点击导航；角色场景跳转到已有设定编辑区，其他步骤进入对应编辑页。
- 普通项目默认打开剧本，已准备生成的项目保持打开视频页。流程画布仍可选择。
- 390px 屏幕使用顶部导航，保留可访问的新建按钮，步骤栏局部滚动。

文件：`frontend/src/state/appearance.ts`、`components/ThemeControl.tsx`、`themes.css`、`App.tsx`、`state/store.ts`、`main.tsx`、`package.json` 和锁文件。

## 验收边界

本轮是源码参考、主题与工作台入口改造，沿用原有后端业务。并未借主题改造声称已完成首页一键出片、完整专业多镜头合成、配音或自由可执行节点流程。这些仍按此前双模式目标继续推进。

真实浏览器截图取自本机服务及已保存验收项目；测试禁止 POST/PUT/DELETE，不创建新订单。内置浏览器接口仍返回 `Browser is not available: iab`；交互验证使用独立 Chrome/Playwright，不称为内置标签页实测。

启动沿用 `powershell -ExecutionPolicy Bypass -File scripts/start_windows.ps1`；本地地址为 <http://127.0.0.1:8765>。

## 实际验证结果

| 检查 | 命令 | 结果 |
|---|---|---|
| 类型与生产构建 | `npm --prefix frontend run build` | 通过；80 modules，最终 CSS `index-Cwmk7z7I.css`，JS `index-CyEK9qG7.js` |
| 原创作交互回归 | frontend 内 `node node_modules/@playwright/test/cli.js test --config playwright.productivity.config.ts` | 16 passed，33.8 秒；模拟 API，无外部生成 |
| 独立主题回归 | frontend 内 `node node_modules/@playwright/test/cli.js test --config playwright.themes.config.ts` | 最终 13 passed，25.9 秒；首次 9 passed / 4 failed |
| 实际服务只读交互 | 设置 `FRAMEFORGE_QA_PROJECT_ID=5d3e663c-f4f1-422e-a857-7d3297fd14a6`；frontend 内 `node node_modules/@playwright/test/cli.js test --config playwright.themes-live.config.ts` | 1 passed，3.7 秒；实际后端目录、剧本、画布、H3 模型读回；所有 API 写请求阻断 |
| 状态恢复与项目隔离 | `.venv/Scripts/python.exe -m pytest backend/tests/test_assist_usability.py -q` | 19 passed，1 warning，4.66 秒 |
| 最终服务 HTTP/BUNDLE | `powershell -ExecutionPolicy Bypass -File scripts/qa_ui.ps1` | 21 PASS；不等于真实生成验收 |

独立 QA 失败根因：浅色主题输入框边框覆盖原焦点样式，旧表单的 `outline:none` 导致键盘聚焦没有视觉变化。修复为显式 `:focus-visible` 三像素主题色轮廓；保留原断言后 4 项均通过。未放宽对比度或焦点标准。

截图复核另发现审批栏文字过淡、画布控件与缩略图残留黑底，已覆盖旧硬编码色值并复核最终截图。主题测试校验关键文字对比度至少 4.5:1，不代表对整站做完完整无障碍审计。测试证据及当前源码哈希见 `theme-evidence-20261120/`。

亮色工作台实际截图（本机历史截图不随公共源码发布）

浅色工作台实际截图（本机历史截图不随公共源码发布）
