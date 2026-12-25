# 多供应商箱单智能识别与3D装柜规划系统

> GlobalVertical · 箱单智能识别 → 统一箱单叠加汇总 → 20GP/40GP/40HQ 循环推荐 → 3D 装柜 → 多 Sheet Excel。
> 前后端分离：**React + Vite + Three.js** 前端，**Python FastAPI + SQLAlchemy/Alembic + Celery/Redis** 后端，所有文件解析、字段归一、供应商模板映射、统一货行、推荐、3D 求解、Excel 生成和任务状态都由后端完成并持久化，前端只做上传、展示、人工修正、3D 渲染与下载。

**在线地址（腾讯云）：** <https://settlement-cloud.taile5b846.ts.net:10000/> ｜ **接口文档：** `/docs` ｜ **README：** `/readme`
**源码仓库：** <https://github.com/RaymondLEE145/smart-packing-3d>

---

## 1. 最重要能力：识别不同供应商箱单 → 转录成“我的箱单格式” → 叠加汇总

1. 在第一步选择/新建供应商，可一次上传同一供应商的多份 **Excel / PDF / 图片**（混合类型）。
2. 后端解析器先用该供应商已保存的**字段别名映射**（TemplateMapping）匹配表头，再回退到内置中英文别名库；首次上传成功会自动保存该供应商本次的字段别名映射（含表头签名），下次优先复用；也可以在前端“模板映射”里手工新增/修改/删除。
3. 支持字段：产品名称或货号、每箱件数、箱数、总件数、单箱长/宽/高、单箱毛重、行总体积、行总重量、箱号、卸货港、是否可堆叠、是否允许水平旋转 90°、是否可倒置。**长度统一换算为 cm，再计算体积**：`mm/毫米` ×0.1、`cm/厘米/公分` ×1、`m/米/meter` ×100、`inch/英寸` ×2.54；重量 `g/kg/lb/t` → kg，体积 `CBM/L/ft³` → CBM。单位识别和内容提取分开处理，识别优先级为：**单元格值内单位（如 `1200mm`） > 单独“单位”列（每行可不同，如 MM / m / cm） > 表头显式单位（如 `单箱长(mm)`） > 表格说明/整页说明（如 `尺寸单位：MM`、`Unit of Measure: CM`、`All dimensions in mm`） > 默认 cm/kg/CBM**。支持每个维度各自带单位（如 `1200mm x 80cm x 0.6m`）、千分位/小数逗号；尺寸缺省单位时会明确给出“已按 cm 处理”的 `unit_assumed_cm` 警告，不会按数值大小猜 mm/m。单位说明行、脚注、重复表头、合计行、填写说明工作表不会变成货物行或产品名称。
4. 每个供应商的数据**严格隔离**（所有查询/合并都带 `supplier_id`）。同一供应商的多份文件，只要“货号/品名 + 箱号”合并键一致且尺寸、重量、约束标记一致，就在同一批次里**叠加汇总**：箱数、标注总体积、标注总重量相加，来源文件/行号全部保留，并在行上提示 `merged_sources`。
5. 统一后的货行就是“我的箱单格式”。前端「下载统一箱单 Excel」或 `GET /api/shipments/{id}/unified-excel` 生成：
   - `统一箱单汇总`：按供应商分组、叠加后的标准字段；
   - `供应商汇总`：每个供应商行数/总箱数/总体积/总重量/占比与合计；
   - `来源追溯`：来源文件、原始行号/页码/Sheet、置信度、低置信度字段、人工修正标记、箱数确认状态；
   - `填写说明`：格式说明。
   该格式也可以直接当模板（`GET /api/templates/unified`）再次上传，后端能把它当供应商箱单识别。
6. 没有人工确认的箱数、未解决的体积/重量冲突、缺尺寸的行，会明确标出并阻止进入 3D；**不会静默丢货**。
7. **数据由你录入和管理（页面直接操作）**：第一步「新建供应商」新增；「编辑 / 删除」修改供应商名称、编码/简称、联系人、识别颜色、备注，或删除该供应商及其名下文件、货行、字段别名模板和过期方案（同一批次其他供应商的数据保留）。供应商改名会同步到已保存货行/已装柜快照的供应商显示。
8. **文件、货行、批次、方案都可删**：上传文件行尾「删除」、统一货行行尾「删除」、顶部「删除批次」、3D 页「删除方案」。删除文件/货行/供应商会移除当前批次中已过期的方案（防止 3D 和 Excel 继续引用已删货物），需要重新推荐；删除方案只影响该方案。删除操作都有确认提示，删除上传文件同时从服务器磁盘删除原文件。
9. **线上环境业务数据已清空**：数据库只保留 20GP/40GP/40HQ 箱型基础参数与系统设置，没有任何演示供应商、批次、文件、货行、方案、模板或审计记录；界面不再预填参考数据。数据库升级后以 `alembic upgrade head` 重建，首次进入是空状态，由你上传自己的供应商箱单开始。

---

## 2. 功能清单

- **上传**：`POST /api/files/upload`（多文件混合，校验扩展名 + 文件头/真实内容）；按 `供应商+批次+内容 SHA-256` 去重；单文件默认 ≤25MB、单次 ≤20 个（`MAX_UPLOAD_MB` / `MAX_FILES_PER_UPLOAD`）；返回 `task_id`（每个新文件一个任务，`task_ids` 全部返回；纯重复文件也返回一个已完成的 `task_id`）。
- **异步任务 + SSE**：Celery worker 解析，`GET /api/tasks/{id}` 查询状态/错误详情/结果，`GET /api/tasks/{id}/events` SSE 推送 `pending → parsing → normalizing → done / failed`（失败自动重试 2 次，错误信息与 traceback 返回）；3D 装柜也把 `packing → done / failed` 状态登记进 Task 表（`pack_task_id`）。
- **解析**：Excel（openpyxl；旧版 .xls 用 xlrd）；文本 PDF（PyMuPDF 表格/文字坐标重建）；扫描 PDF/图片（RapidOCR，缺失时回退 Tesseract，OCR 字段保存单元格置信度，低于阈值标灰要求人工修正）。解析器将“单位识别”与“数据行提取”作为两个独立步骤：单位表头/单位列/单位说明/单元格后缀优先用于换算；只有同时具备产品名或货号 + 货物数量/尺寸等指标的行才作为货行；单位说明行、备注/制表/日期/页码等脚注和重复表头自动跳过；识别到的单位信息写入 `extra.unit_info` 与解析元数据 `unit_hints/header_declared_units` 以便审计。
- **推断与冲突**：只有总件数时按 `ceil(总件数 ÷ 每箱件数)` 推断箱数并标记“待确认”，**确认前不能进入推荐/3D**；标注总体积/总重量与“箱数×单箱尺寸/毛重”推算值超出容差（体积 2%/0.01CBM，重量 2%/0.05kg）时判为冲突，必须在 `PATCH /api/lines/{id}` 选择 `declared`（标注值）或 `derived`（推算值）。
- **统一货行人工修正**：`PATCH /api/lines/{id}` 可改全部字段、确认箱数、选择采用值、设置可堆叠/旋转/倒置/卸货港；人工修正字段置信度记 1.0，并记录 `manual_fields` 与审计日志。
- **箱型基础数据**：初始内置 20GP / 40GP / 40HQ，前端/接口可改内长宽高、公称容积、最大配货方数（CBM）、最大载重、有效装载率（默认 0.78/0.80/0.80）。**有效容积 = min(公称容积, 最大配货方数) × 有效装载率**。
- **循环推荐（严格按业务规则）**：
  - 方案 A“小柜优先”：先看剩余是否低于 LCL 阈值 → 低于则 `建议剩余货物走 LCL`；否则依次试 20GP → 40GP → 40HQ（先过体积/重量门限，再做 3D 试装）；20GP/40GP 装不下全部则升级下一箱型；40HQ 也装不下全部剩余时，分配 1×40HQ 并从剩余中扣除其**3D 实际装入部分**，回到 20GP 重新循环，直到剩余 < LCL 阈值（默认 20CBM）或无法再装入。
  - 方案 B“最少箱数/成本优先”：优先一柜装完全部剩余（有各箱型价格时选价格最低的可行单柜，否则选容积最贴近的可行单柜）；多柜时优先 40HQ 等大柜；若所有候选箱型都填了包箱价，则按“每 CBM 装载成本”选下一柜，否则按最少箱数；剩余同样按 LCL 阈值建议走 LCL。推演过程逐步记录在 `trace`。
  - 两方案同时返回推荐容器、实际装入体积/重量/箱数、剩余/LCL、装箱与成本估算、推演过程、对比；`what-if` 可**锁定箱型数量**、**按货行覆盖 what-if 箱数**后重新求解（不修改原货行）。手动锁定的柜优先强制使用，然后剩余再按规则滚动。
  - **重量修正分支**：当剩余体积 < LCL 阈值，但密度 ≥ 500kg/CBM 或剩余重量 ≥ 任一箱型载重的 60%（可配置）时，同时输出“LCL 估算”和“1×20GP 整柜”对比（装不下时说明装不下），并提示重货 LCL 按体积重择大（默认 1CBM=1000kg）可能不经济。LCL 每 CBM 单价、20GP/40GP/40HQ 包箱价均为用户选填，不填就不估算金额、不编造运价。
- **3D 装柜（纯装柜逻辑防跌落，不依赖绑带/绳索等外部加固）**：每箱独立长方体；极值点/角点搜索 + 六种排序策略（重货大箱优先、体积降序、最大底面积、高度降序、重货+高度、堆叠友好）取最优；支持三种摆放模式：`balanced`（默认，层铺稳定 + 紧凑立柱多方案取优）、`layer_first`（先铺满底层再逐层向上，更接近真实装柜、重心更低）、`compact`（靠柜尾集中向上堆叠）；默认从柜尾（车头端）向柜门（X 轴）、从下往上（Z 轴）；支持水平旋转 90°、可倒置（六个方向）、重量/有效容积上限；**每一步放置都是硬约束检验，不合格就不放**：箱体不得超出内长/内宽/内高、箱间不得重叠、离地箱底部支撑率 ≥ `min_support_ratio`（默认 80%）、重心投影必须落在直接支撑顶面内、上方箱不得重于下方支撑箱（重不压轻）、下方有不可堆叠箱时不得承压、堆码不得超过层数上限（默认 8 层）；摆不下就换排序/换摆放策略/换更大箱型，仍摆不下则列入未装入清单；不再采用“先放上去再标记确认堆码强度”的做法。另支持卸货港顺序（后卸港靠柜尾）、供应商分区（柜尾→柜门），备注写明调整原因。返回每箱 x/y/z、放置后长宽高、旋转方向、全局装柜步骤序号、层号、柜号、供应商/分区/备注、底部支撑率、重心是否受支撑、上方承载箱数；柜级 `stability` 返回尺寸/重叠/悬空/重心不达标/重压轻/堆码确认数量、稳定性评分和摆放模式，3D 页面用三张校验卡展示“尺寸边界 / 纯逻辑防跌落 / 空间利用率”。
- **装柜校验**：重心（偏离纵向中心线 >10% 或纵向位置不在 40%–60% 区间、高位重心 → 黄色警告）；实际装入体积/重量校验；健康度绿/黄/红及原因；**若存在未装入且不属于 LCL/尺寸超限的货物或利用率接近 100% 的异常柜，自动追加箱型重新求解，最多 5 次**（`pack_log` 记录每次追加与前后剩余）。因单箱尺寸/重量装不进任何箱型的货物永远不会被静默丢弃，直接进未装入清单并写明如“**单箱尺寸超过内宽235cm无法装入，建议侧装/拆装/特殊柜**”。
- **3D 前端**：Three.js 真实卡车场景——半透明柜体 + 车头/牵引车（驾驶室、挡风玻璃、大灯、后视镜、铜色腰线、排气管）+ 车板/护栏/多轴轮胎/路面/阴影；**X=0 为车头/柜头端（远离柜门），X=L 为铜色双开门（车尾）**，铜色门框、锁杆和 3D/2D “车头 / 柜头（X=0）”“柜门（车尾）”标牌共同标明前后；默认等轴视角从车头侧看，箱顶步骤号正向可读，标准视角（等轴（车头侧）/俯视/车头视/柜门视/侧视/重置）、OrbitControls 旋转/缩放/平移、顺序播放/单步/速度、3D 与顺序表双向点击联动、选中详情（坐标/旋转/备注/堆码/底部支撑率/上方承载，附“X=0 车头端、X=L 柜门”提示）、分层俯视图（SVG，标出步骤号）、柜型汇总健康度表、重心/堆码/超尺寸/LCL 警告、未装入清单。**3D 页新增三张纯装柜逻辑校验卡**：①尺寸边界与重叠硬校验；②防跌落稳定（重心投影、支撑率、重压轻、不可堆叠承压、层数上限，不依赖绑带等外部加固）；③空间利用率与当前摆放策略。装柜求解与展示均不假设任何外部绑扎；摆不下的货物进入未装入清单，绝不靠“先放上去再绑扎”解释。 
- **Excel**：`GET /api/plans/{id}/excel` 由后端实时生成多 Sheet `.xlsx`（见第 6 节）；其中“装柜大白话总则”“装柜顺序指令（大白话）”使用仓库/工厂装柜人员可直接照做的中文口令，写明每箱正放/横着侧放/竖着放、原箱长宽高分别朝柜子的前后/左右/上下、压在第几步箱子上、放好后检查什么；不要求装柜人员理解旋转码/坐标轴术语或靠绑带加固。
- **工程能力**：CORS、请求日志（`X-Request-ID`、耗时）、审计日志（`/api/audit-logs` 或前端查看）、文件内容/类型/大小校验、Celery Beat 每 30 分钟清理过期临时文件/无引用上传/旧导出、失败重试与错误详情；前端不使用 localStorage 存业务数据。
- **数据模型**（SQLAlchemy）：`Supplier`、`UploadFile`（文件哈希、供应商、原始文件名、解析状态、置信度）、`Shipment`、`CargoLine`（产品/货号、每箱件数、箱数、单箱长宽高 cm、单箱毛重 kg、行总体积、行总重量、来源供应商、来源文件 `source_refs`、原始行号、人工修正标记及置信度/冲突信息）、`ContainerType`、`Plan`、`PlanContainer`、`PackedItem`、`UnpackedItem`、`TemplateMapping`、`AuditLog`，另有任务表 `Task` 与系统设置表 `AppSetting`。

---

## 3. 目录结构

```
smart-packing-3d/
├─ backend/
│  ├─ app/
│  │  ├─ main.py            # FastAPI 路由、CORS、请求日志、SSE、静态前端托管
│  │  ├─ models.py          # 全部数据模型
│  │  ├─ schemas.py         # 请求体校验
│  │  ├─ config.py          # 环境变量配置
│  │  ├─ database.py / bootstrap.py
│  │  ├─ tasks.py / celery_app.py   # 异步解析任务、重试、定时清理
│  │  └─ services/
│  │     ├─ parsing.py      # Excel/PDF/图片识别、单位换算、推断/冲突、置信度
│  │     ├─ ingest.py       # 解析→模板映射→同一供应商合并→货行落库
│  │     ├─ line_logic.py   # 统一货行重算、冲突/阻断原因
│  │     ├─ packing.py      # 3D 极值点求解、堆码/重心校验、分区
│  │     ├─ recommendation.py # 方案A/B 循环滚动、重量分支、成本对比
│  │     ├─ plan_service.py # 推荐/装柜落库、自动追加重算
│  │     ├─ unified.py      # 我的统一箱单格式、模板、示例
│  │     ├─ export_excel.py # 装柜方案多 Sheet Excel
│  │     └─ serializers.py / excel_common.py
│  ├─ alembic/ + alembic.ini # 数据库迁移
│  ├─ tests/                # pytest
│  ├─ requirements.txt
│  ├─ Dockerfile
│  └─ .env.example
├─ frontend/                # React + Vite + Three.js 源码与 Dockerfile/nginx.conf
├─ deploy/tencent/          # 腾讯云 Windows 服务器启动脚本（cmd）
├─ docker-compose.yml       # web / api / worker / redis / postgres 五服务
├─ scripts/                 # 开发/冒烟/OCR 样例/生成脚本（不进入生产镜像）
├─ README.md
└─ .dockerignore
```

---

## 4. 启动方式

### 方式 A：Docker Compose（推荐，完整五服务）

需要 Docker Engine + Compose v2：

```bash
docker compose up -d --build
# Web 入口（nginx 托管前端并反代 /api、/docs、/readme）：http://localhost:8080
# API 直连与 /docs：http://localhost:8000/docs
# 服务：web、api、worker、redis、postgres（数据持久化在 pgdata / redisdata / packing_data 卷）
docker compose logs -f api worker
```

- `api` 容器启动时先执行 `alembic upgrade head`，再起 uvicorn；`worker` 执行 `celery -A app.celery_app:celery_app worker --pool ... -B`（同时跑 Beat 定时清理临时文件）。
- 如需改数据库账号，在项目根目录 `.env` 设置 `POSTGRES_USER/POSTGRES_PASSWORD/POSTGRES_DB`。
- 生产建议前面加一层 HTTPS 反向代理/鉴权（本系统内置无登录鉴权，见第 9 节）。

### 方式 B：venv + uvicorn + 本地 Redis（本机 / Windows 无 Docker）

要求 Python 3.12、Node 20+、**Redis 7+（推荐 Redis 8；本项目线上与本地实测使用 Redis 8.12.2）**。Windows 可直接使用 [redis-windows/redis-windows](https://github.com/redis-windows/redis-windows/releases) 的 Redis 8 构建。注意：Celery 5.7 / Kombu 5.7 在 Redis 5.0 上会因 Lua 脚本语法不兼容启动失败；旧版 Redis 5.0.14.1 仅作备用，不要与当前依赖搭配。

```powershell
# 1) 后端虚拟环境与依赖
cd smart-packing-3d
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -i https://mirrors.aliyun.com/pypi/simple/ -r backend\requirements.txt

# 2) 启动 Redis（本地下载解压的 Windows Redis，默认 127.0.0.1:6379；如设了密码同步写进 backend\.env 的 REDIS_URL）
Start-Process .\.local\redis\redis-server.exe

# 3) 数据库迁移（默认 SQLite：backend\data\app.db；也可用 backend\.env 的 DATABASE_URL 指向 PostgreSQL）
cd backend
..\.venv\Scripts\python.exe -m alembic upgrade head

# 4) 启动 API（单进程，建议 --workers 1，任务由 worker 处理）
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 5a) 另开一个终端启动 Celery worker（Windows 必须 --pool=solo；Windows 不支持 -B 内嵌 beat）
..\.venv\Scripts\python.exe -m celery -A app.celery_app:celery_app worker --loglevel=INFO --pool=solo

# 5b) 再开一个终端启动 Celery Beat（定时清理临时文件；不启动也不影响上传/装柜，只是不自动清理）
..\.venv\Scripts\python.exe -m celery -A app.celery_app:celery_app beat --loglevel=INFO -s ..\data\celerybeat-schedule

# 6) 前端构建与开发（另开终端）
cd ..\frontend
npm install
npm run dev        # 开发：http://localhost:5173，/api 代理到 8000
npm run build      # 生产构建到 frontend/dist，由 FastAPI 在 / 托管
```

- 构建 `frontend/dist` 后重启 API，访问 <http://127.0.0.1:8000/> 即完整网页；`/docs`、`/readme`、`/api/templates/sample`、`/api/templates/unified` 一并可用。
- 不启动 worker 的演示兜底：在 `backend/.env` 设置 `CELERY_ALWAYS_EAGER=1`，上传会在 API 进程内同步解析（不推荐生产）。
- **重要依赖说明**：`onnxruntime==1.20.1` 已在 `requirements.txt` 中固定。测试发现 onnxruntime 1.32 + 当前 opencv/numpy 在 Windows/Python 3.12 导入时会访问冲突崩溃，降级后 RapidOCR 识别图片/扫描 PDF 正常（样例 6 行全对）。

### 方式 C：腾讯云 Windows 服务器部署（本项目的线上实例）

线上实例为腾讯云 CVM（Windows Server 2019，2C2G，上海二区，Python 3.12、Redis-x64、Tailscale Funnel），采用 **venv + uvicorn + 本地 Redis + Celery worker + beat + SQLite**，不使用 Docker；服务器的 `docker-compose.yml` 仍保留用于其他环境。

- 应用目录：`C:\apps\packing-3d`（`backend/`、`frontend/dist/`、`.venv/`、`redis/`、`data/`、`logs/`、`deploy/`、`requirements.txt`、`README.md`）
- 进程与自启（任务计划，SYSTEM 身份开机启动）：
  - `Packing3DRedis` → `deploy\start-redis.cmd`（127.0.0.1:6379，密码在服务器 `redis.conf`）
  - `Packing3DAPI` → `deploy\start-api.cmd`（127.0.0.1:8000，uvicorn）
  - `Packing3DWorker` → `deploy\start-worker.cmd`（Celery `--pool=solo`；Windows 不能把 Beat 内嵌在 worker 里，所以拆成单独任务）
  - `Packing3DBeat` → `deploy\start-beat.cmd`（Celery Beat：每 30 分钟清理过期临时文件/无引用上传/旧导出）
- 公网入口：Tailscale Funnel `https://settlement-cloud.taile5b846.ts.net:10000/` → `127.0.0.1:8000`（443 与 8443 端口已有其他系统，勿动；本机只监听回环）。
- 修改配置：服务器 `C:\apps\packing-3d\backend\.env`（已填 `DATA_DIR`、`REDIS_URL` 等）；修改后重启 `Packing3DAPI` / `Packing3DWorker`。
- 部署包更新步骤：本地重新 `npm run build`，打包 `backend/app`、`backend/alembic`、`backend/alembic.ini`、`backend/requirements.txt`、`backend/.env.example`、`frontend/dist`、`README.md`；上传解压到 `C:\apps\packing-3d`，执行 `.venv\Scripts\python.exe -m alembic upgrade head`，重启 API/Worker。
- 服务器凭据不写入仓库/README；交接信息仅保存在本机安全目录。

---

## 5. 运行参数在哪里修改

| 想改什么 | 界面位置 | 接口 | 默认值与代码位置 |
|---|---|---|---|
| 三种箱型内尺寸、公称容积、最大配货方数、最大载重、有效装载率 | 推荐页「箱型基础数据」→ 修改参数 | `PATCH /api/container-types/{id}` | `backend/app/bootstrap.py` 的 `DEFAULT_CONTAINER_TYPES`（仅首次建库种子数据）；已建库后改接口/界面 |
| LCL 阈值 | 推荐页参数 / 系统设置 | `PATCH /api/settings {"lcl_threshold_cbm":20}`；推荐请求也可单独传 `options.lcl_threshold_cbm` | 默认 20CBM；`config.py` 的 `LCL_THRESHOLD_CBM` 是启动默认，`plan_service.py` 的 `DEFAULT_SETTING_VALUES` 是设置表默认 |
| 堆码层数上限 | 推荐页高级参数 / 系统设置 | `PATCH /api/settings {"stack_max_layers":8}` 或推荐请求 `options.stack_max_layers` | 默认 8（业务默认区间 7–9 可调）；`config.py STACK_MAX_LAYERS=8` |
| 有效装载率默认区间 0.78–0.85 | 箱型参数弹窗 | 同上 | 初始 20GP=0.78、40GP=0.80、40HQ=0.80；接口允许 0.50–1.00，建议保持在 0.78–0.85 |
| 底部支撑面积比例（防跌落硬下限）/ LCL 体积重折算 / 高密度阈值 / 接近载重比例 / 最大模拟柜数 / 摆放策略 | 推荐页「装柜约束」或设置 | `options.min_support_ratio`、`options.packing_mode`、`lcl_weight_ratio_kg_per_cbm`、`heavy_density_kg_per_cbm`、`weight_close_ratio`、`max_containers`；系统设置接口仅支持前几个全局项 | 0.80 / `balanced`（可选 `layer_first`、`compact`）/ 1000kg per CBM / 500kg per CBM / 0.60 / 20 柜；`backend/app/config.py` |
| 上传大小、单次文件数、临时文件保留时长、OCR 低置信度阈值、单次求解箱数上限 | 环境变量/`backend/.env` | — | `MAX_UPLOAD_MB=25`、`MAX_FILES_PER_UPLOAD=20`、`TEMP_TTL_HOURS=24`、`OCR_MIN_CONFIDENCE=0.85`、`BOX_LIMIT=1500` |
| 默认 CORS / 端口 / 数据库 / Redis 地址 | 环境变量/`backend/.env` | — | `.env.example`；Docker Compose 在 `docker-compose.yml` |
| 前端端口/nginx | `frontend/nginx.conf`、`docker-compose.yml` | — | web 8080 → 80；nginx 反代 `/api` 到 `api:8000`（SSE 已关闭 `proxy_buffering`） |

> 系统设置（`GET/PATCH /api/settings`）存储于 `app_settings` 表；推荐时的 `options` 覆写只作用于该次方案并存入 `plans.options`，不改变全局设置。

参数边界：`lcl_threshold_cbm > 0`、`stack_max_layers` 2–50、`min_support_ratio` (0,1]、`max_containers` 1–100、`max_cartons` 1–10000（`BOX_LIMIT` 默认 1500；超过会返回 422 并提示拆批），防止 OOM/超时。

---

## 6. Excel 每个 Sheet 的用途

`GET /api/plans/{id}/excel` 输出 `装柜方案_<批次名>_plan<id>.xlsx`。所有 Sheet 首行是表头、**冻结首行**、**带筛选器**、设置列宽并自动换行。

| Sheet | 用途与内容 |
|---|---|
| **装柜总方案** | 大白话结论：一句话结论、方案A/方案B推荐结论与规则、方案对比、实际执行方案、总装入体积/重量/箱数、转 LCL 情况、重量修正分支（LCL vs 1×20GP）、成本估算（用户输入单价）、健康度/提醒、自动追加日志、生成时间。项目/内容两列。 |
| **柜型汇总** | 每个实装柜一行：箱型、数量（1）、公称容积、有效容积、实际装入体积、体积利用率（对公称）、实际装入重量、重量利用率、装入箱数、未装入箱数（单柜目标外为0，合计行列总未装入）、健康度（绿/黄/红）、柜号、有效容积利用率、重心校验、健康度说明；最后一行“合计 / 未装入”。 |
| **装柜大白话总则**（新增） | **给仓库/工厂装柜师傅先看的通用规则**：先看柜号、从最里面（车头/柜头）往柜门装、从柜底第1层往上装；左右以“人站柜门面向柜里”为准；正放/横着侧放/竖着放的判断；箱面箭头优先；防跌落不靠绑带而是靠摆法（支撑率/重心/重不压轻/不可堆叠/层数）；每箱检查；封柜前检查；遇到方向冲突怎么处理。全部用短句白话，避免术语。 |
| **装柜顺序指令（大白话）** | 操作工按步骤装柜：装柜步骤序号（全局）、集装箱编号（含箱型）、箱号或货号、供应商、产品名称、单箱尺寸cm、单箱毛重kg、本步装入数量（1）、柜内位置距柜尾/距左侧/距底面cm、旋转方向（专业参考）、堆码说明、备注（策略或卸货港/供应商分区的原因）、箱型、装柜分区；**新增：第几层（1=柜底）、摆法简称（正放/横放/竖放）、大白话摆放指令（第N步搬1箱…进C1柜…先照摆法摆正…）、包装朝向详细说明（原长/原宽/原高分别朝柜子前后/左右/上下，带原尺寸与放置后尺寸核对）、下方支撑（压在第几步箱子上+支撑率）、放好后检查（四边不出柜/不悬空/不压旁箱/箱面箭头）**。逐行照着做即可；每一行都有可执行的仓库语言版本，同时保留原有参数列供复核。防跌落由摆放逻辑保证，若某箱无法通过硬约束则不会出现，而是作为未装入项列出。 |
| **分层俯视图** | 按柜和层，从柜尾→柜门（X 轴）与左侧→右侧（Y 轴）按 50cm 分格，格内数字为该位置/高度上的装柜步骤序号，一格多个序号用 `/` 分隔；前四列为柜号、层号、本层高度区间、距左侧区间。用于现场快速找位置。 |
| **装载明细** | 逐箱精确明细：集装箱编号、箱型、层号、装柜步骤序号、距柜尾/距左侧/距底面cm、放置后长宽高、供应商、产品名称、货号、箱号、旋转方向、堆码说明、装柜分区、备注。 |
| **未装入或LCL货物清单** | LCL 汇总行（剩余体积/重量/箱数/计费依据，黄色）、重量修正提示、逐行未装入项（类别：LCL剩余/未装入/尺寸或重量超限未装入/待确认或冲突未进入装柜）、供应商、产品、箱号、数量、尺寸、重量、原因代码与完整说明（如“单箱尺寸超过内宽235cm无法装入，建议侧装/拆装/特殊柜”）。没有则显示“无”。 |
| **箱单识别结果与来源追溯** | 批次里所有货行（不限于装柜）：每箱件数、箱数、箱数确认（已确认/推断待确认/待确认）、单箱尺寸/毛重、行总体积/总重量、备注的“采用标注值/推算值/冲突/缺失”、来源供应商、来源文件、原始行号/Sheet/页/表、置信度、人工修正标记、低置信度字段、全部警告文案。低置信度行灰底、人工修正蓝底。 |
| **统一箱单汇总** | “我的统一箱单格式”：同一批次所有供应商叠加汇总后的标准格式（与 `/api/shipments/{id}/unified-excel` 的主表一致），含来源文件与识别状态列。 |
| **推荐推演过程** | 方案A与方案B每一步循环的大白话推演（尝试/门限不通过/3D试装/选择/扣除/转LCL/重量分支），用于复核推荐理由。 |

其他导出：
- `GET /api/shipments/{id}/unified-excel`：`统一箱单_<批次>.xlsx`，4 个 Sheet：`统一箱单汇总`、`供应商汇总`、`来源追溯`、`填写说明`。
- `GET /api/templates/blank`：`空白供应商箱单模板.xlsx`（只有表头与填写说明，**不含任何示例业务数据**；网页上传页与顶部模板入口使用此文件）。
- `GET /api/templates/sample`：`示例供应商箱单模板.xlsx`（开发/自动化测试用；6 行 104 箱约 31.762CBM/2492kg，表头故意采用多种常见别名，并带填写说明；网页不再展示或预填此模板的数据）。
- `GET /api/templates/unified`：`统一箱单模板_GlobalVertical格式.xlsx`（我的格式空白模板）。

---

## 7. API 速览

交互式文档：`/docs`（Swagger）、`/redoc`；OpenAPI JSON `/openapi.json`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查（数据库、Redis 状态、是否 eager） |
| GET/PATCH | `/api/settings` | 运行参数（LCL 阈值、堆码层数上限等） |
| GET | `/api/audit-logs` | 审计日志（支持 `limit`、`action`） |
| GET/POST/PATCH/DELETE | `/api/suppliers`, `/api/suppliers/{id}` | 供应商新增、改名/改资料/改颜色、删除（级联删除其模板、上传文件、货行与过期方案；共享批次中其他供应商保留） |
| GET/POST/PATCH/DELETE | `/api/template-mappings`, `/api/template-mappings/{id}` | 供应商字段别名映射（自动/手工） |
| GET/PATCH | `/api/container-types`, `/api/container-types/{id}` | 箱型基础数据 |
| POST | `/api/files/upload` | 多文件上传（multipart：`files`、`supplier_id` 或 `supplier_name`、`shipment_id` 或 `shipment_name`、`save_mapping`）→ `task_id/task_ids/shipment_id` |
| GET | `/api/tasks/{id}`, `/api/tasks/{id}/events` | 任务状态/结果/错误详情；SSE 进度 |
| GET/POST/PATCH/DELETE | `/api/shipments`, `/api/shipments/{id}` | 批次列表/详情（文件、货行、供应商汇总、方案）/改名/整批删除（含文件、货行、方案、任务和磁盘原文件） |
| DELETE | `/api/files/{id}` | 删除上传文件，同时移除其识别/合并货行与旧方案（原文件从磁盘删除） |
| DELETE | `/api/lines/{id}` | 删除单条货行，同时移除该批次旧方案 |
| DELETE | `/api/plans/{id}` | 删除单个方案（不影响批次与货行） |
| GET | `/api/shipments/{id}/unified-excel` | 下载统一箱单 Excel |
| GET | `/api/lines/{id}`, PATCH `/api/lines/{id}` | 单行详情/人工修正、确认箱数、选择采用值 |
| POST | `/api/plans/recommend` | 推荐（方案A/B、what-if、价格、LCL 阈值等） |
| GET | `/api/plans`, `/api/plans/{id}` | 方案列表/详情（含 A/B、实际装柜、3D 坐标、未装入） |
| PATCH | `/api/plans/{id}` | 选择方案 A/B |
| POST | `/api/plans/{id}/pack` | 执行 3D 装柜（body 可选 `{"strategy":"A"|"B"}`；同步返回完整结果，同时把求解过程登记为 `type="pack"` 的 Task：`packing→done/failed`，任务ID在响应 `pack_task_id` 中，可用 `/api/tasks/{id}` 或 SSE 查询；重算会替换该方案旧装柜结果） |
| GET | `/api/plans/{id}/excel` | 下载装柜方案多 Sheet Excel |
| GET | `/api/templates/blank`, `/api/templates/sample`, `/api/templates/unified` | 下载空白供应商模板（网页使用）/ 开发用示例模板 / 我的统一模板 |
| GET | `/readme`, `/README.md` | README 网页 / 原文；构建后的前端在 `/` |

上传返回示例：

```json
{
  "task_id": "3b6d0b972649415095c5ae51f2d53d51",
  "task_ids": ["3b6d0b972649415095c5ae51f2d53d51"],
  "shipment_id": 1,
  "supplier_id": 1,
  "files": [{"filename": "示例箱单.xlsx", "upload_file_id": 1, "task_id": "…", "duplicate": false, "sha256": "…", "size_bytes": 7868}],
  "duplicates": [],
  "message": "文件已提交后端异步解析，请通过 task_id 查询进度/SSE推送。"
}
```

`PATCH /api/lines/{id}` 示例：

```json
{"volume_basis": "declared", "weight_basis": "derived"}   // 体积用标注值，重量用推算值
{"carton_count": 12, "carton_count_confirmed": true}        // 人工补录并确认箱数
{"length_cm": 60, "width_cm": 40, "height_cm": 30}          // 修正尺寸，自动重算推算值/冲突
```

`POST /api/plans/recommend` 示例：

```json
{
  "shipment_id": 1,
  "selected_strategy": "A",
  "options": {
    "lcl_threshold_cbm": 20,
    "stack_max_layers": 8,
    "lcl_price_per_cbm": 95,
    "container20_price": 1800,
    "container_prices": {"40GP": 2800, "40HQ": 3300},
    "unload_order": true,
    "port_order": ["悉尼", "墨尔本", "布里斯班"],
    "supplier_zoning": true,
    "supplier_zone_order": ["明辉家具厂", "海蓝家居"]
  },
  "what_if": {
    "locked_containers": [{"code": "20GP", "count": 1}],
    "carton_overrides": [{"cargo_line_id": 3, "cartons": 6}]
  }
}
```

---

## 8. 测试

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest -q tests
```

- `tests/test_api_flow.py`：默认箱型/模板/参数校验；示例箱单上传→SSE/eager 任务完成→模板自动保存→内容哈希去重→统一箱单 Excel（Sheet/冻结/筛选/汇总）→推荐 A/B→3D 装柜（无重叠/不越界/步骤号/源标签）→重选方案 B→装柜 Excel 全部 Sheet、表头、冻结与筛选项；同供应商模板复用与多文件合并、不同供应商严格隔离、统一箱单叠加总数。
- `tests/test_recognize_plan.py`：总件数推断箱数未确认→推荐被拒→PATCH 确认后可装；标注值与推算值冲突→必须显式选择→PATCH 生效；低置信度/人工修正语义；超尺寸不静默丢弃+未装入清单+Excel 文案；重货 LCL 分支与 LCL vs 1×20GP 成本对比；what-if 锁定柜型/覆盖箱数且不修改原货行；自动追加箱型重算（≤5 次）；旋转/倒置约束、重量上限、重心警告、卸货港/供应商分区顺序与备注；**纯装柜逻辑稳定硬约束**：支撑率/重心投影/重不压轻/不可堆叠不承压/层数上限违规时直接拒绝放置（不出现“先放上去再确认堆码”）。
- `tests/test_stability_crud.py`：稳定性字段/评分与 `layer_first`/`compact` 摆放模式；全部箱体不越界/不重叠/离地箱支撑率 ≥80%/重心受支撑/无重压轻；Excel 稳定性列与“不依赖外部加固”说明；供应商改名后的货行/装柜快照同步；以及供应商、文件、货行、批次、方案的新增/修改/删除与级联清理（含共享批次中仅删目标供应商的数据、过期方案同步移除、最后数据删除后空批次自动清理）。
- `tests/test_parsing_units.py`：多单位识别专项——mm/m/cm 表头、单位说明行（尺寸单位：MM / Unit of Measure: CM / All dimensions in mm）、每行“单位”列（MM/m/cm 混用）、单元格后缀（1200mm/0.8m/600mm、1.2m）、行总体积 L、毛重 g、组合尺寸各维度各自单位、千分位/小数逗号；确认统一换算为 cm 后再计算 CBM；无单位时按 cm 但给出 `unit_assumed_cm` 警告；单位说明/脚注/重复表头/合计行/填写说明不会进入货行。
- 开发辅助脚本（不进生产）：`scripts/make_ocr_samples.py` 生成中文图片与扫描 PDF；`scripts/smoke_full.py` 在 `CELERY_ALWAYS_EAGER=1` 下用 TestClient 跑完整链路；`scripts/debug_ocr.py` 验证 RapidOCR。

测试配置（`backend/tests/conftest.py`）自动使用临时 SQLite、`CELERY_ALWAYS_EAGER=1`，不依赖 Redis 或 worker；测试中不会访问互联网。

---

## 9. 生产与安全说明

- **鉴权**：本项目按需求未内置登录/权限；线上入口是公网 Tailscale Funnel HTTPS。生产给多人使用前，请在反向代理加认证（如 Cloudflare Access、oauth2-proxy、Nginx Basic Auth 或自行增加用户体系），并限制上传大小；服务器上的原始文件按保留规则清理。
- **秘密管理**：服务器密码、Redis 密码、GitHub Token 不写入仓库/README；`.env` 在服务器本机。GitHub 推送使用本地安全凭据。
- **文件**：上传文件按真实内容校验类型（zip/openpyxl、OLE、%PDF、Pillow）；保存在 `DATA_DIR/uploads`，以哈希+供应商+批次去重；原始文件名会清洗为 basename；仅提供 `GET /api/files/{id}/download` 读取已入库文件；`DELETE /api/files/{id}` 时同步删除磁盘原文件。
- **数据生命周期**：删除供应商会删除其字段别名模板、文件、货行与过期方案（共享批次其他供应商保留）；删除文件/货行会让该批次旧方案失效并同步移除；删除最后一份文件/货行后空批次自动清理；所有删除动作写入 `AuditLog`。线上部署已清空业务数据，只保留箱型与系统设置。
- **SSE**：`/api/tasks/{id}/events` 从数据库读取任务状态每 350ms 推送，不依赖 Redis pub/sub；代理/nginx 已关闭缓冲并设置 600s 超时。
- **数据一致性**：解析在一个数据库事务中完成；失败回滚后自动重试 2 次（间隔 3 秒），最终失败记录错误并返回；同一上传重复处理不会重复写行（行按 merge_key 与文件来源幂等合并，模板映射按签名 upsert）。更换方案重新 `pack` 会替换旧的 `PlanContainer/PackedItem/UnpackedItem`。
- **限制**：3D 求解是极值点启发式（六策略取优），不是数学全局最优；单次求解默认最多 1500 箱，超出请拆批；1×20GP 与 LCL 对比是用户输入单价的粗略估算，不含目的港杂费、最低计费与船司附加费；LCL 体积重折算默认 1CBM=1000kg 可改。
- **LCL 阈值语义**：循环在每轮开始检查剩余体积，首次即低于阈值就直接建议 LCL（不硬凑整柜）；若配置了手动锁定柜，锁定柜强制优先使用，之后剩余再按阈值判断。高于阈值且无法再装入任何箱型时，剩余进入“未装入”而非 LCL，并在健康度/提醒中说明。
- **OCR**：RapidOCR 首次加载约 0.5s、单张图片数秒（2C2G 服务器上会慢一些）；OCR 单元格置信度低于 `OCR_MIN_CONFIDENCE` 的字段会在前端标灰并要求人工修正；没有有效 OCR 引擎时明确失败并返回原因，不会伪造数据。
- **依赖锁定提示**：`onnxruntime==1.20.1` 固定，避免 Windows 上 1.32 导入崩溃。

---

## 10. 已验证样例（本地 + 腾讯云）

- 示例供应商模板（仅用于开发者自测，不在线上页面展示）：6 行 / 104 箱 / 31.762 CBM / 2492 kg；识别→统一箱单→方案A/方案B 均推荐 **1×40GP**（有效容积 54.16CBM），在纯装柜逻辑稳定约束（支撑率 ≥80%、重心投影受支撑、重不压轻等）下仍能 104 箱全部装入，1 柜，0 未装入；健康度黄色（重心纵向位置约 35%，尾部偏重提示）；导出 10 个 Sheet（新增“装柜大白话总则”），冻结/筛选/顺序 104 行/分层俯视图序号/来源追溯齐全，并含稳定性评分、纯逻辑校验说明和逐箱大白话装法/朝向/支撑/检查列。
- 重货样例：6.25CBM / 20,000kg 低于 20CBM 阈值 → 建议 LCL，同时给出重量修正分支：LCL 计费体积 20CBM × 单价 80 = 1600，1×20GP 包箱价 1500，可选且更便宜；1×20GP 可装下（6.25CBM≤25.896，20,000kg≤28,000）。
- 超尺寸样例：300×250×250cm 箱 → 不进入装柜，未装入清单与提醒明确“单箱尺寸超过内宽235cm无法装入，建议侧装/拆装/特殊柜”。
- 图片/扫描 PDF（RapidOCR）样例 6 行全字段识别正确（置信度约 0.97+）；文本 PDF 表格 0.3s 解析 6 行全对。
- 3D 展示优化（仅前端展示层）：新增车头牵引车、车板、轮胎、路面、铜色柜门（门框/锁杆/把手）和 X=0 车头端 / X=L 柜门端 3D+2D 标牌；默认等轴视角改到车头侧，箱顶步骤号不再镜像倒置；坐标、装柜顺序、推荐算法与 Excel 均未改动。
- 线上真实链路（腾讯云 CVM：API + Celery worker + Redis 8 + SQLite）上传示例箱单→SSE 进度→识别 6 行 104 箱→推荐 A/B 均 1×40GP→3D 装柜 104 箱 0 未装入→装柜 Excel 36691 字节 / 统一箱单 10640 字节均 200。
