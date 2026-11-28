# 全屏夜空背景 / Night Sky

当前版本采用全屏天球视野：细小星点覆盖整个视口，分层视差跟随鼠标，静止时缓慢向同一方向流转。没有球团或相互追逐的粒子。按最新审美确认，保留宽而淡的非对称蓝紫星云，并仅给约 0.6% 的亮星绘制细星芒，最多 8 颗。星云跟随幅度小于星点。

## 快速迁移（不需要 React）

运行：

```powershell
cd frontend
npm run build:starfield
```

将 `starfield-kit/starfield.umd.js` 和 `starfield-kit/starfield.css` 复制到网站，用普通 script 标签加载：

```html
<link rel="stylesheet" href="./starfield.css">
<div id="sky" class="frameforge-starfield" aria-hidden="true"></div>
<script src="./starfield.umd.js"></script>
<script>
  const sky = FrameForgeStarfield.mountStarfield(document.getElementById('sky'), {
    starCount: 1050,
    brightness: 0.95,
    followSeconds: 0.75,
    parallax: 0.065,
    driftSpeed: 0.00032,
    seed: 7319
  });
  // SPA 页面卸载时：sky.dispose();
</script>
```

背景层固定定位、z-index 为 0、pointer-events 为 none。网站内容容器设为 position:relative; z-index:1，移除内容最外层的不透明背景。不要给整个内容容器设置 opacity，否则文字也会变透明。

另有 ES module 版本 `starfield.js`。Three.js 已打包，不依赖外部 CDN。

## React 使用

复制 `frontend/src/effects/starfield/` 与 `frontend/src/components/AntigravityParticles.tsx`，安装 `three` 与 `@types/three`。组件名为 `NightSkyBackground`，原名称 `AntigravityParticles` 作为兼容别名保留。

```tsx
import { NightSkyBackground } from './components/AntigravityParticles';

<NightSkyBackground config={{ starCount: 1050, brightness: 0.95 }} />
```

组件通过 Portal 挂到 document.body，不占据页面 Grid/Flex 空间。React StrictMode 与异步加载结束后的卸载均清理资源。

## 参数

| 参数 | 默认值 | 含义 |
| --- | --- | --- |
| starCount | 1050 | 桌面星数；移动端最多 470 |
| brightness | 0.95 | 星点亮度倍率；实际范围 0.2–1.6 |
| followSeconds | 1.1 | 跟随缓动时间；不是鼠标到星团的吸引 |
| parallax | 0.035 | 最近星层的位移占屏幕比例，最远约为该值的 20% |
| driftSpeed | 0.00032 | 每秒横向漂移占屏幕比例 |
| seed | 7319 | 可复现的分布随机种子 |
| motion | system | system 尊重减少动态效果设置；on 显式开启跟随；off 静态 |

当前工作台使用 `followSeconds: 0.75, parallax: 0.065`，让全屏跟随更明显。库默认值仍保留原先的舒缓幅度。组件支持 `config.motion`；普通脚本调用传入相同的 `motion` 参数。工作台右上角可以切换动效并保存在本机。

旧 radius/gravity 参数保留在类型中供旧调用兼容；新夜空渲染不使用中心引力和球形边界。旧轨道类只用于兼容和历史回归，不在运行页面中使用。

## 面板透明度

FrameForge 的 `frontend/styles.css` 中 `--glass-opacity: .10`，表示背景填充的 10% 不透明度。文字没有被降低透明度。操作系统要求减少透明效果时，尊重其偏好，回退到 88% 填充。

## 渲染与兼容

- 首选 WebGL；初始化失败或上下文丢失后仅保留一个 Canvas 渲染层。
- `?starfieldRenderer=canvas` 可单独检查兼容路径。
- 两条渲染路径共用位置模型和指针输入。
- `motion: 'system'` 时遵循 `prefers-reduced-motion`，显示静态星空。用户显式选择 `on` 可开启跟随；页面隐藏时不推进运动。
- controller.snapshot() 可取得 renderer、stars、frames、flareStars、frameMs（平均帧间隔，非 GPU 耗时）。

## 验证

```powershell
npm run test:starfield
npm run build
npm run build:starfield
```

新增全屏覆盖、慢速流转、视差边界、10 分钟模拟、Canvas 生命周期与减少动效回归；历史轨道测试继续保留。18 项仿真和渲染测试之外，已在 Chrome 自动操作中验证 WebGL / Canvas 鼠标跟随、静态切换和表单不被背景阻挡。实际截图与结果见 WORKSPACE_REPAIR_20261113.md。
