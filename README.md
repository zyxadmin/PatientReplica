# PatientReplica

PatientReplica 的管理后台用于维护医疗机构和管理员账号、查询操作日志，并为原始数据接收提供入口。当前处于开发阶段，管理员尚未按角色划分数据访问范围。**请使用隔离的开发库和虚构数据，勿接入真实患者资料。**

[快速启动](#快速启动) · [项目结构](#项目结构) · [管理前端](apps/admin-web/README.md) · [管理后端](apps/backend/README.md) · [部署与恢复](deploy/README.md) · [接口契约](packages/contracts/admin-api/openapi.json)

## 快速启动

在 Windows x64 上启动 Docker Desktop，使用本机 Linux 引擎和随附的 Docker Compose。下载并解压完整源码，或用 Git 克隆后进入项目根目录。确认能看到 [compose.yaml](compose.yaml) 和 `apps` 目录。首次构建需要联网下载镜像和依赖，无需在宿主机安装 Node.js、pnpm、Python 或 uv。

```sh
docker compose up -d --build
```

用 `docker compose ps` 查看进度。等 `web` 显示 `healthy` 后，打开[管理后台](http://localhost:8080/login)或[系统状态](http://localhost:8080/health)。请使用 `localhost`，保留端口 8080。

### 第一次检索文献

根目录启动会为本项目生成并保存分页密钥，另用 `literature-egress` 容器访问文献来源。首次构建还需从 Debian 官方仓库获取防火墙工具。已有实例先看[升级和恢复](deploy/README.md#文献出口与分页密钥)，尤其是使用自定义项目名或多份 Compose 配置的实例。

1. 管理员登录后进入「知识库管理 → 数据源管理」。核对 Europe PMC 接收地址，点「测试连接」。成功后可立即启用，15 分钟是操作有效期，无需等待。
2. 进入「文献检索」，选慢阻肺等已有病种或填写公开医学短语，先查数量，再按需打开列表和详情。不要输入患者资料。
3. 重建时保留原项目和卷。无需手填密钥，也无需每次启动都重测。管理员换到兼容的公网 HTTPS 接口后，需对新地址重新测试和启用。网络代理若返回保留的测试地址，系统会拒绝访问。

快速启动只发布这一个本机入口，无需再启动 Vite。新项目的空卷会初始化数据库和管理员，不含演示机构、Excel 或导入记录。新建一家虚构医疗机构后，即可在「原始数据管理」上传自己的虚构工作簿。已有旧版数据库时，启动程序会拒绝自动升级，请先按[部署说明](deploy/README.md#根目录一键启动)核对版本和备份。

**首次登录**使用账号 `zyx_admin`。在本机私密终端执行以下命令，立即保存输出的随机密码。

```sh
docker compose run --rm --no-deps first-password
```

密码只能领取一次。不要在共享终端、录屏或收集输出的 CI 中执行。输入密码和图形验证码登录，确认进入操作日志页，建议立即修改密码。以后使用已保存或修改后的密码。重启不会重置密码。

在项目根目录运行 `docker compose down` 停机并保留卷，再用原启动命令恢复。**不要加 `-v`**，这会删除项目的数据和凭据。首次启动失败、密码丢失或提示数据库版本异常时，先查看[启动检查与恢复](deploy/README.md#根目录一键启动)。

## 前后端分开开发

以下是需要热更新时的另一种运行方式，使用独立数据库、凭据和端口。已按上方步骤启动的用户可跳过本节。

以下步骤适用于 Windows x64。后端和基础服务由 Docker Compose 启动，前端在本机运行。请准备 Git、PowerShell **7.7+**、Docker Desktop（本机 Linux 引擎，含 Compose）、Node.js **24.x** 和 pnpm **11.25.0**。使用容器运行后端时，宿主机无需安装 Python、uv、MySQL、Redis 或 RabbitMQ。

### 1. 获取代码并启动后端

启动 Docker Desktop，打开 PowerShell 终端。已有完整工作副本时，直接进入项目根目录，跳过克隆。

```powershell
git clone https://github.com/zyxadmin/PatientReplica.git
Set-Location PatientReplica
./deploy/start-local.ps1
./deploy/start-local.ps1 verify
```

首次使用全新空库时，按提示为本地管理员 `zyx_admin` 设置密码。使用 8 至 128 个字符，至少包含英文大写、小写、数字、标点中的三类。脚本会执行数据库迁移并启动 API。已有库不会自动升级或重置密码，遇到版本提示请先看[已有开发库和恢复](deploy/README.md#已有开发库和恢复)。

`verify` 检查数据库、登录验证码和普通 Celery Worker。登录和操作日志写入需要另行验证。

### 2. 启动管理前端

另开一个 PowerShell 终端，从项目根目录执行。

```powershell
Set-Location apps/admin-web
pnpm install --frozen-lockfile
pnpm api:check
pnpm dev --host 127.0.0.1 --port 5173 --strictPort
```

### 3. 登录并检查服务

打开[后台登录页](http://127.0.0.1:5173/login)，输入账号、密码和图形验证码。登录成功后进入操作日志页，稍后刷新可核对本次登录事件。联调时统一使用 `127.0.0.1`。

| 入口                                                                                            | 可以检查什么                 |
| --------------------------------------------------------------------------------------------- | ---------------------- |
| [系统状态](http://127.0.0.1:5173/health)                                                          | 无需登录，检查浏览器到后端的请求和数据库连接 |
| [API 存活](http://127.0.0.1:8000/api/v1/health/live)                                            | API 能否响应请求             |
| [数据库就绪](http://127.0.0.1:8000/api/v1/health/ready)                                            | MySQL 能否执行查询           |
| [Swagger UI](http://127.0.0.1:8000/docs) · [OpenAPI JSON](http://127.0.0.1:8000/openapi.json) | 浏览接口文档或查看运行中服务的接口定义    |

前端终端按 Ctrl+C 停止 Vite。回到项目根目录执行 `./deploy/start-local.ps1 down` 停止本地容器并保留数据卷。再次启动时沿用原来的项目名和凭据目录。

## 功能范围

| 模块              | 当前能力                                                   |
| --------------- | ------------------------------------------------------ |
| 管理员与会话          | 验证码登录、退出、查看本人资料、修改本人密码、内部开户、查询账号                       |
| 医疗机构            | 新增、编辑、启停、查询机构和查看汇总                                     |
| 操作日志            | 异步记录业务事件，支持筛选、汇总和详情查询                                  |
| 原始数据管理（ODS）     | 本地支持多工作表 Excel 导入、字段字典、原始行与异常查询。打开单个文件后，可按脱敏患者编号核对各表数量和原始行 |
| 知识库管理 | 维护数据源地址和病种词，测试及启停 Europe PMC，查询文献数量、列表和详情 |
| 数据清洗、数据集与模型 | 导航预留或占位页面，暂未提供完整业务功能 |

## 系统组成

根目录 Compose 通过 Nginx 在 `localhost:8080` 提供前端和同源 `/api/` 转发。下图是分开开发时的访问路径，两种方式使用相同的后端技术栈。

```text
浏览器 → Vue 管理前端 :5173 → Vite 转发 /api/ → FastAPI :8000
                                                 ├─ MySQL 8.4     业务数据
                                                 ├─ Redis 8.2     验证码与限流
                                                 └─ RabbitMQ 4
                                                     ├─ 普通 Worker
                                                     └─ 日志 Worker → MySQL
```

| 目录                                                                  | 职责与主要技术                                                                                                  |
| ------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| [apps/admin-web](apps/admin-web/)                                   | Vue 3、TypeScript、Vite、Element Plus、Pinia、Vue Router、Axios、SCSS                                           |
| [apps/backend](apps/backend/)                                       | Python 3.12、FastAPI、Uvicorn、Pydantic、SQLAlchemy、asyncmy、Alembic、Celery                                   |
| [packages/contracts/admin-api](packages/contracts/admin-api/)       | 后端导出 OpenAPI，前端用 openapi-typescript 生成请求和响应类型                                                            |
| [deploy](deploy/)                                                   | 开发与生产的 Compose 配置、本地启动脚本、迁移和恢复说明                                                                         |
| [docs/conventions](docs/conventions/)                               | [前端规范](docs/conventions/frontend.md)、[后端规范](docs/conventions/backend.md)、[接口规范](docs/conventions/api.md) |
| [apps/agent-api](apps/agent-api/)、[apps/inference](apps/inference/) | 预留目录，当前管理后台无需模型权重或 GPU 环境                                                                                |

## 项目结构

```text
PatientReplica/
├── compose.yaml                           # 本地一键启动，管理后台入口为 localhost:8080
├── apps/
│   ├── admin-web/                         # 管理前端（Vue 3）
│   │   ├── src/
│   │   │   ├── main.ts                    # 创建并挂载前端应用
│   │   │   ├── views/                     # 登录、账号管理、数据中心等业务页面
│   │   │   ├── components/                # 跨页面复用的组件
│   │   │   ├── layouts/                   # 管理后台布局、侧边栏和顶部菜单
│   │   │   ├── router/                    # 页面路由和访问控制
│   │   │   ├── stores/                    # 登录状态、权限和界面偏好
│   │   │   └── api/                       # 调用后端接口并校验响应
│   │   ├── tests/                         # 前端单元测试和浏览器测试
│   │   └── nginx.conf                     # 托管前端静态资源，转发 /api/ 请求
│   ├── backend/                           # 管理后端（FastAPI）
│   │   ├── app/
│   │   │   ├── main.py                    # 创建应用并管理服务生命周期
│   │   │   ├── quickstart.py              # 一键启动时准备凭据并检查数据库
│   │   │   ├── api/                       # 汇总路由，处理鉴权和写入审计
│   │   │   ├── core/                      # 配置、安全、日志和异常处理
│   │   │   ├── db/                        # 数据库连接与会话
│   │   │   ├── modules/
│   │   │   │   ├── auth/                  # 验证码、登录和会话
│   │   │   │   ├── admin_users/           # 账号资料、部门归属和角色分配
│   │   │   │   ├── rbac/                  # 部门、角色和权限管理
│   │   │   │   ├── medical_institutions/  # 医疗机构管理
│   │   │   │   ├── ods/                   # 原始文件上传、导入、追溯和作废
│   │   │   │   ├── operation_logs/        # 操作日志记录和查询
│   │   │   │   └── health/                # 服务存活和数据库就绪检查
│   │   │   └── workers/                   # Celery 配置和后台任务入口
│   │   ├── migrations/                    # 数据库版本迁移
│   │   ├── scripts/export_openapi.py      # 导出和检查管理接口契约
│   │   └── tests/                         # 后端单元、接口和集成测试
│   ├── agent-api/                         # 预留的 Agent 服务目录
│   └── inference/                         # 预留的模型推理服务目录
├── packages/contracts/admin-api/
│   └── openapi.json                       # 前后端共享的接口契约
├── deploy/
│   ├── start-local.ps1                    # 前后端分开开发时启动本地后端
│   └── README.md                          # 部署配置、升级和恢复说明
├── docs/conventions/                      # 前端、后端、界面和接口规范
└── AGENTS.md                              # 项目协作规则和开发指引
```

## 依赖与配置

- **前端**由 [package.json](apps/admin-web/package.json) 和 [pnpm-lock.yaml](apps/admin-web/pnpm-lock.yaml) 管理。首次安装需要访问 npm 包源。开发代理默认指向本机 8000 端口。可选设置见[前端环境变量示例](apps/admin-web/.env.example)，`VITE_*` 中不得包含凭据。
- **后端**的 [Dockerfile](apps/backend/Dockerfile) 按 [pyproject.toml](apps/backend/pyproject.toml) 和 [uv.lock](apps/backend/uv.lock) 安装运行依赖。冷启动需要从 Docker Hub 和 GHCR 拉取镜像，并从 PyPI 下载 Python 包。Swagger UI 和 ReDoc 默认从 CDN 加载静态资源，离线时可直接查看仓库内的接口契约。
- **本地凭据**在根目录 Compose 中保存在项目专属 Docker 卷内。分开开发的 PowerShell 脚本使用 `$HOME/.patientreplica/patientreplica-local`。请保管与数据卷配套的凭据和密钥。原生 Python 开发和生产部署的变量见[后端环境变量示例](apps/backend/.env.example)。请勿提交真实环境文件、私钥、数据库备份或上传原件。

## 开发、测试与部署

| 任务         | 入口                                                                                                                                           |
| ---------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| 前端开发、构建与检查 | 在 `apps/admin-web` 运行 `pnpm typecheck`、`pnpm test:unit`、`pnpm build`。浏览器测试另需 Edge 或 Playwright Chromium，见[前端检查](apps/admin-web/README.md#检查) |
| 后端原生开发与测试  | 在 `apps/backend` 使用 Python 3.12 和 uv，执行 `uv sync --locked`、`uv run --locked pytest`。真实数据库和队列测试需单独启用，见[后端说明](apps/backend/README.md)          |
| 接口同步       | 先由后端导出契约，前端再执行 `pnpm api:generate` 和 `pnpm api:check`。请勿手改生成文件，详见[接口规范](docs/conventions/api.md)                                             |
| 生产部署       | [单机 Compose](deploy/README.md#生产镜像和单机-compose) 管理 API、两个 Worker 和 RabbitMQ。另需外部 MySQL、Redis、前端静态托管和 HTTPS 反向代理                               |

## 常见问题

- **找不到启动文件或锁文件**。核对当前目录、分支和检出内容。应同时具备 `compose.yaml`、`deploy/start-local.ps1`、两端 Dockerfile、两端锁文件及 `packages/contracts/admin-api/openapi.json`。缺失时先确认取得了完整源码。
- **本机前端提示生成类型过期**。核实后端契约版本后按[前端同步说明](apps/admin-web/README.md#接口与目录)重新生成和检查类型。根目录 Compose 在镜像内执行这些步骤，不会修改本机文件。
- **8000 端口被占用**。按[日常运行](deploy/README.md#日常运行)调整后端端口，并同步修改前端的 `ADMIN_API_TARGET`。确认前端仍从受信任的 5173 端口访问。
- **登录成功但没有新日志**。检查 `operation-log-worker` 和 RabbitMQ，参见[操作日志故障处理](deploy/README.md#操作日志故障处理)。不要为补日志重复提交业务操作。
- **原始数据管理**。上传后请等待解析完成再核对记录。根目录 Compose 默认开启失败行重试、重新扫描、文件作废和批次作废的[前端开关](deploy/README.md#根目录一键启动)。可用操作仍取决于账号权限和数据状态。详见[本地 ODS 验证](deploy/README.md#本地-ods-验证)和[当前版本安装测试](apps/backend/README.md#当前版本安装测试)。
