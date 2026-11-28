# FrameForge Studio · UI Only

这是 FrameForge Studio 的纯前端包，包含 React + TypeScript + Vite + React Flow 界面源码和已构建的 `dist`。

## 运行开发界面

```powershell
cd frontend
npm install
npm run dev
```

如果只需要查看已经构建好的页面，可以运行：

```powershell
cd frontend
npm run preview
```

纯 UI 包不会启动 FastAPI，也不会连接数据库或调用模型。需要完整工作台时，请使用项目根目录的完整源码包。
