# 前端 · 多供应商箱单智能识别与3D装柜规划系统

技术栈：React 18 + Vite 5 + Three.js（原生 Three.js + OrbitControls，无重型 UI 库）。界面为简体中文，全部图标使用内联 SVG，字体使用系统本地字体栈，不依赖外网 CDN / 字体 / 图片。

## 本地开发

```powershell
# 在 frontend 目录下
npm.cmd install
npm.cmd run dev
```

- 开发地址：http://localhost:5173
- `vite.config.js` 已代理以下路径到后端 `http://127.0.0.1:8000`：
  - `/api`（包含 SSE `/api/tasks/{id}/events`、Excel 下载）
  - `/docs`、`/redoc`、`/openapi.json`、`/readme`、`/README.md`
- PowerShell 若禁止运行 `npm.ps1`，请统一使用 `npm.cmd`（例如 `& 'D:\Hypit\tools\node\npm.cmd' install`）。

## 生产构建

```powershell
npm.cmd run build
```

产物输出到 `frontend/dist/`（`index.html` + `assets/`）。FastAPI 在开启 `SERVE_FRONTEND=1`（默认）时会自动托管 `frontend/dist`：

- 应用入口：`/`
- 静态资源挂载：`/assets`
- API 仍为同源 `/api`

构建后可直接用后端根路径访问；也可用 `npm.cmd run preview` 本地预览（预览服务同样把 `/api` 等代理到 127.0.0.1:8000）。

> 如用 Docker 构建（`Dockerfile`），需要存在 `package-lock.json`（本仓库已提交），构建阶段执行 `npm ci`。

## 页面与状态

单页应用，不使用 react-router，也不使用 `localStorage` / `sessionStorage` 存业务数据；刷新后从后端恢复：

1. 首次加载读取 `GET /api/settings`、`/api/suppliers`、`/api/shipments`、`/api/container-types`。
2. URL 带 `?shipment=ID` 时加载该批次，否则加载最近批次；有最近方案时自动恢复到对应步骤。
3. 顶部批次切换会重置后续方案/3D 状态并重新加载该批次。
4. 四个步骤：
   - ① 上传箱单：供应商与批次选择、多文件拖拽上传、SSE 进度（失败回退轮询）、批次文件列表、供应商字段别名映射维护。
   - ② 统一货行：供应商汇总、问题行/不可装柜提示、低置信度字段、冲突选择、箱数确认、编辑全部可改字段、下载统一箱单 Excel。
   - ③ 推荐方案：LCL 阈值/堆码上限/可选价格、卸货港顺序、供应商分区、what-if 锁柜与按货行覆盖箱数、箱型基础数据编辑、A/B 方案对比、推演过程、粗略成本与重货 LCL 提醒。
   - ④ 3D 装柜：总箱单汇总表、Three.js 交互式 3D（等轴/俯视/尾视/门视/侧视/重置、播放顺序、点击选中高亮）、分层俯视图（SVG）、顺序表（当前柜/全部柜联动）、未装入/LCL 清单、求解日志、下载装柜 Excel 与统一箱单。

## 关键文件

| 文件 | 说明 |
| --- | --- |
| `src/App.jsx` | 顶部品牌/步骤导航/批次选择、初始化与全局状态、下载/错误提示入口 |
| `src/api.js` | 同源 `fetch` 封装、FastAPI `detail` 提取、下载与文件名解析 |
| `src/constants.js` | 字段元数据、状态字典、格式化与供应商颜色等纯函数 |
| `src/components/UploadStep.jsx` | 第一步：上传、SSE/轮询、文件列表 |
| `src/components/MappingPanel.jsx` | 供应商字段别名映射列表与编辑弹窗 |
| `src/components/LinesStep.jsx` / `LineEditModal.jsx` | 第二步：统一货行表格、冲突处理与编辑 |
| `src/components/RecommendStep.jsx` | 第三步：推荐参数、箱型数据、A/B 方案与装柜 |
| `src/components/ViewerStep.jsx` | 第四步：摘要、总箱单表格、视图切换、未装入/LCL、日志 |
| `src/components/ThreeViewer.jsx` | 原生 Three.js 场景、相机视角、播放、拾取高亮 |
| `src/components/TopView.jsx` | 分层俯视图（SVG） |
| `src/components/OrderTable.jsx` | 装柜顺序表 |
| `src/components/ui.jsx` / `Icons.jsx` | 弹窗、健康度、重货对比卡、内联图标 |

## 与后端的接口对应

- 上传：`POST /api/files/upload`（multipart：`files`、`supplier_id`、`shipment_id` 或 `shipment_name`）
- 任务：`GET /api/tasks/{id}/events`（SSE 事件名 `progress`）与降级 `GET /api/tasks/{id}`
- 货行：`PATCH /api/lines/{id}`，采用值用 `volume_basis` / `weight_basis`，确认箱数用 `carton_count_confirmed`
- 推荐：`POST /api/plans/recommend`
- 方案选择：`PATCH /api/plans/{id}`；装柜：`POST /api/plans/{id}/pack`
- 下载：`/api/shipments/{id}/unified-excel`、`/api/plans/{id}/excel`、`/api/templates/sample`、`/api/templates/unified`
- 箱型：`GET /api/container-types`、`PATCH /api/container-types/{id}`
- 映射：`GET/POST /api/template-mappings`、`PATCH/DELETE /api/template-mappings/{id}`

金额展示统一使用用户输入的币种，并标注“粗略估算”；后端 `cost.currency` 返回的固定说明文本不用于币种显示。
