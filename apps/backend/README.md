# PatientReplica 管理后端

**完整本地后台。** [根目录 Compose](../../README.md#快速启动) 将前端和后端一起启动。独立的[本地启动模块](app/quickstart.py) 在容器内准备凭据、检查数据库并仅对新空库执行 Alembic。首位管理员仍由 FastAPI 启动钩子创建。通过本机命令一次领取随机密码，限制见[部署说明](../../deploy/README.md#根目录一键启动)。

**分开开发。** 在 PatientReplica 根目录用 PowerShell 7.7+ 执行 `./deploy/start-local.ps1`。首次使用全新空库时，按提示隐藏输入密码，脚本运行 Alembic 后由 FastAPI 启动钩子创建 `zyx_admin`。再执行 `./deploy/start-local.ps1 verify` 检查数据库、验证码和普通 Worker。前端需在本机另行启动。详见[首次登录](../../deploy/README.md#首次登录)和[已有开发库和恢复](../../deploy/README.md#已有开发库和恢复)。

**依赖与运行方式。** [Dockerfile](Dockerfile) 使用 Python 3.12 和 uv 按 [pyproject.toml](pyproject.toml) 与 [uv.lock](uv.lock) 安装运行依赖，API、各类 Worker 与巡检共用同一镜像。Starlette 由 FastAPI 引入，Kombu 由 Celery 引入，均已锁定。镜像不安装开发依赖，也不包含测试和契约导出脚本。需要运行 pytest、Ruff、mypy 或导出接口时，按下文第 1 节准备本机环境。

当前提供健康检查、登录验证码、登录、查询当前身份、退出、开户验证码、内部开户、本人改密、本人资料、管理员查询、操作日志和医疗机构管理。开发及验收平台为 Windows x64、PowerShell 7、Python 3.12 和 uv。已验证 uv 0.13.17、Python 3.12.16 与 Docker Desktop Linux 引擎。开发时可在无 MySQL、Redis 的情况下启动应用和导出契约。认证、开户和查询见第 3.3 至 3.6 节。

## ODS 隔离受理

根目录 Compose 和 `deploy/start-local.ps1` 为各自的开发项目接入原件卷、导入 Worker 与巡检，见[本地 ODS 验证](../../deploy/README.md#本地-ods-验证)。生产 Compose 未接入这些角色。前端[开发预览](../admin-web/README.md#原始数据管理)只使用浏览器内的样例，不能据此判断后端已接通。

迁移 `20261218_03` 在 `20261218_02` 后新增六张 raw 表，复用医疗机构。迁移前备份并停止写入。MySQL DDL 会隐式提交，执行中断时先核对实际表、索引和版本，按已完成步骤前进修复。仅空表允许在线回退，存在数据时禁止降级删除。API 启动不执行迁移。

- 现阶段仅在隔离环境中配置 `ODS_STORAGE_ROOT`。依赖此目录的 18 个操作涵盖概览、批次、上传、文件、任务、工作表、字段字典、原始数据、异常查询、失败行重试、原件重扫及文件和整批作废。未配置时返回 `503 ODS_NOT_READY`。已有登录、账号状态、写入来源及 CSRF 校验始终生效。
- 管理员通过 `void_ods_file` 或 `void_ods_import_batch` 提交 JSON 字段 `void_reason`，去空白后须为 1 至 255 个字符。作废前检查 API 存储根目录为可读写、可进入的绝对目录，不可用时返回 503 ODS_NOT_READY。目标中存在等待或运行任务时返回 409，整批拒绝。重复作废或批内已无有效文件也返回 409。请求结果不确定时先重读详情，核对作废时间和有效文件数。
- 作废保留原件、原始行、字典、异常和任务历史，不再计入有效统计，也不能再补投、重试或重扫。批次作废仅处理仍有效的文件，最后一份退出后批次状态为 6。重新上传同一内容须用新幂等键，旧键仍指向原回执。操作日志只记录操作者和请求等公共信息，不携带作废原因。作废后可能已有新上传占用相同摘要，不能直接清除标记恢复。
- 存储根目录须提前创建，使用绝对路径，限制目录和备份的访问，不置于 Web 根目录或版本库。存储需支持同卷硬链接，Windows 用目录 ACL 限制读取，Linux 上 API 与ODS Worker 须能以同一受控身份读取。使用虚构文件验证共享访问、备份恢复和摘要一致后再安排联调。
- `ODS_MAX_UPLOAD_BYTES` 可设置为正整数，限制整个 multipart 请求字节数，包含表单和边界。未配置时应用不设固定总量。部署前结合可用空间、请求并发、反向代理和超时策略配置。按分块写盘，内存还会随文件项数和回执大小增长。重复文件须重新校验磁盘原件，验证期间持有本次上传的账号和机构锁。
- 认证后使用 python-multipart 接收 .xlsx，扩展名不区分大小写，并检查 ZIP 容器签名。多文件重复提交同名 files 字段。历史文件仍按原类型展示。完整性与业务表头由后续导入阶段判定。按 OOXML 关系流式读取，复用 OpenPyXL 日期和格式辅助函数。当前追溯起点是人工整理后的上传件，医院初始原件需另行留存。
- 每次上传使用一个 Idempotency-Key，同一管理员在超时后按原键、原参数和原文件顺序重放。202 表示批次、原件、等待任务已受理。两个本地 Compose 入口已启用投递。直接运行 Python 时默认关闭投递，隔离验证时按下文配置。页面等任务结束再查看数据。批次创建日志只记录操作者、动作及请求标识等公共元数据。
- 原件以服务端随机名保存，数据库仅记录相对路径。中断后应暂停受理，待在途事务结束，核对 raw_file 的路径、长度、SHA-256 和实际文件。缺失或不一致时从可信备份恢复，禁止用同名新文件替代。保留未认领的原件和 .intake- 临时目录，先核对批次与事务结果，再按授权隔离处理。禁止自动清空目录或删除历史。

### 导入、恢复与查看

- 仅在隔离环境，API 及专用 Worker 配置同一 MySQL、RabbitMQ 和共享原件目录。Worker 通过进程环境读取 MYSQL_*、PR_BROKER_*、ODS_STORAGE_ROOT，无需 HTTP 签名密钥或 Redis。原件目录对 Worker 只需读权限。现有普通和日志 Worker 应继续指定各自的队列。先在后端目录使用项目虚拟环境执行 `python -m celery -A app.workers.celery_app:app worker -Q ods_imports --pool=solo --concurrency=1`，确认注册 ods.import_file，再为 API 设置 `ODS_DISPATCH_ENABLED=true` 并启动。可按可用资源增加独立消费进程。
- 文件首次受理提交后按任务分别发布，回执重放不重复发送。Worker 领取等待中的首次、失败行重试或原件重扫任务，核验原件大小和摘要。同一消息可重复送达。重扫从头读取并核对表头、已有坐标、原值和单元格元信息，只补缺失行，保留首次写入者。若历史内容冲突，保留现场并核查原件和历史记录。
- 首次投递恢复和中断接管均需要 Alembic `20261221_01`。升级前暂停受理、巡检与消费，核对在途任务、备份、磁盘、元数据锁和超时。MySQL 8.4 对任务表一次增加五列与两个索引，可能重建表。断开后先查表定义和版本，完整匹配才可重入，冲突须人工核对。历史任务和关闭投递时的任务保留，不自动纳管。非空 ODS 禁止降级，回退程序时保留扩展列与原件。现有库的迁移和服务切换需单独安排。
- 在后端目录另启独立进程 `python -m app.modules.ods.recovery`，与 API、Worker 使用同一显式数据库和 Broker 环境，且配置 `ODS_DISPATCH_ENABLED=true`。巡检不读取 API dotenv 或原件。用 `--once` 运行单轮，可能实际发布和终止任务。关闭此开关时巡检直接退出，已入队消息仍可被 Worker 领取。Linux 使用 SIGTERM 停止，允许当前任务结束。保持系统时钟同步，时间判据以 MySQL UTC 为准。
- 每轮按到期时间和 ID 每页最多 100 个任务，结束后等待 15 秒。未确认时按 30、60、120、300、600 秒退避，随后每 900 秒复查，含初投最多 10 次。已确认仍等待时首次 5 分钟、随后每 15 分钟检查，不加发。第十次保留 15 分钟观察期，等待 24 小时的上限优先。任务列表和详情的 `next_dispatch_at` 表示下次投递或检查时间。未领取即终止时 `dispatch_error_code` 为 `DISPATCH_EXHAUSTED` 或 `WAITING_TIMEOUT`。
- 巡检也检查执行期限已到的首次、失败行重试和重扫任务。专用 Worker 的 `ODS_HEARTBEAT_SECONDS` 默认 30 秒，`ODS_LEASE_SECONDS` 默认 180 秒，期限须大于两倍心跳间隔。读取摘要、解析或写入有进展时续期，连续两个间隔无进展时暂停续期。超期后旧进程失去写入权。历史处理中任务没有执行期限时不会被自动接管。
- 巡检锁定并复核后终止过期任务，同事务按首次或重扫中断建立重扫任务，按失败行重试中断接续剩余未解决位置，再单独投递。已确认字典无效或所有业务表结构均无效时，只终止并记录 `ods_execution_blocked`，不创建后继。每轮最多自动接续 3 次，耗尽后记录 `EXECUTION_EXHAUSTED`。核对 `ods_heartbeat_failed`、`ods_execution_resumed`、`ods_execution_exhausted` 和 `ods_takeover_unconfirmed`，结果未知时先查任务历史。退出时暂停受理与巡检，核对执行权、子任务和在途消息。有重扫、失败行重试任务或执行期限生效后，禁止直接切回旧 Worker。
- 开启投递时，管理员可对因投递终止、读写中断、字典行写入失败阻断后续扫描或接续耗尽而未扫完的原件调用 `rescan_ods_file`。须无活跃任务且原件校验通过。受理返回 202 和新任务，人工重扫开启新一轮接续预算并记录“重新扫描原件”操作。超时先查文件任务列表。业务行的增量随每块提交同步计入文件、批次和概览，字典行不计入。已扫完、存在确定性冲突或仅需重试失败行的文件不适用。
- 文件详情的 `recommended_action` 为 `RETRY_FAILED_ROWS` 时调用 `retry_ods_failed_rows`（任务类型 1），为 `RESCAN` 时调用 `rescan_ods_file`（类型 2）。为空时查看 `action_block_reason`。两者均以 POST 调用，沿用会话、可信来源和 CSRF，无请求体。建议将 `latest_task_id` 原样作为可选查询参数 `expected_latest_task_id`，ID 保持十进制字符串。前序变化或操作不适用返回 409，刷新后重新判断。未启用投递返回 503。202 仅代表受理，超时先查历史，禁止无条件重发。
- 失败行重试仅针对已完整扫描的文件及其中有效业务表上仍开放的写入错误。保留原件和已成功的位置，逐表按物理行补录并关联原异常的解决任务。重复失败保留原异常。每次人工受理记录“重试失败行”，开启新一轮接续预算，自动接续不增加人工次数。任务统计仅表示本次目标，其他表结构错误仍可能导致文件部分成功。
- Linux 部署须使 API、ODS Worker 和巡检使用同一版后端、同一数据库及队列配置，API 与 Worker 还要能按同一目录访问原件。先更新消费者和巡检，再开放人工入口。回退前停止新受理、核对在途任务和未确认的投递，保留原件、任务历史及异常解决记录。
- 监测 `ods_recovery_scan` 心跳、`ods_recovery_scan_failed`、`ods_dispatch_unconfirmed`、`ods_waiting_overdue`（5 分钟）及提交后的 `ods_waiting_terminated`。看到 `ods_termination_unconfirmed` 时先核对数据库，不能认定已终止。单轮退出码 0 不保证消息已确认或已处理。服务重启后可重复发出超时告警。按批次、文件、任务 ID 对照数据库和队列，勿记录连接串、文件内容或患者信息。
- 每次发布独占连接，连接及单次套接字等待设为 2 秒。发布阶段 10 秒未完成时主动中断，未取得明确结果的发送按未知处理。发布结束后单独给关闭握手最多 2 秒，关闭超时保留已收到的确认、拒绝或无法路由结果。上述限制针对 AMQP 网络交互，不覆盖操作系统解析域名期间的阻塞。升级 Kombu、py-amqp 时，复测 Windows/Linux 超时单位、半帧停顿、持续慢传、发布后关闭慢传和退出信号，核实连接确实释放。
- 工作簿须有一张“字段字典”，首行至少列出数据域、类别、字段名称、所属工作表、列序号（从 1 开始）。其余表首行类别可横向合并，次行字段名须有唯一的脱敏患者编号列。按表名和列号关联，核对类别与字段名称。第三行开始原行逐条保留，跳过全空行。静态信息、缺少时间和多个时间按原列存储，患者编号缺值保留并提示。字典不计入业务行数。
- Worker 按 `ODS_BATCH_ROWS` 分块，默认 500 行。按部署资源设置 ZIP 解压总字节 `ODS_MAX_EXPANDED_BYTES` 和共享字符串 XML 字节 `ODS_MAX_SHARED_STRINGS_BYTES`，默认 2 GiB 和 64 MiB。共享字符串、表头及映射占用内存，控制并发并预留空间。禁用 DTD、外部资源和公式执行。保留公式及缓存，简单数字和日期按格式呈现，复杂格式保留底层值和元信息。导入后从批次进入文件详情，选择工作表浏览或单独查看字段字典。 专用 Worker 的 `DB_CONNECT_TIMEOUT` 默认 20 秒，现有引擎同时用于连接、池等待和读取批写响应，可按环境配置 1 至 60 秒。HTTP 服务默认值不变。

### 宿主 Python 与 Vite 联用

使用独立开发项目。先核实当前进程实际使用的库、Alembic 版本、Redis 和 RabbitMQ。不要从示例端口或 .env 推断目标，不要将不同库连接到同一 Broker。导入消息只含任务 ID。两个 Compose 项目均有私有 Broker，不对宿主开放。切换已有项目、迁移数据库和处理存量任务须另行安排。

在 `apps/backend` 的项目虚拟环境中按角色分别开终端，以进程环境显式传参。使用同一套受控的数据库与 Broker 配置。除 API 外不需要 Redis、JWT、验证码或 CSRF 密钥，切勿把 API 的整个 .env 注入各进程。

| 角色 | 进程环境 | 命令 |
| --- | --- | --- |
| 普通 Worker | 仅 Broker | `python -m celery -A app.workers.celery_app:app worker -Q backend -n ordinary@%h --pool=solo` |
| 日志 Worker | 数据库、Broker | `python -m celery -A app.modules.operation_logs.consumer:app worker -Q operation_logs -n logs@%h --pool=solo` |
| ODS Worker | 数据库、Broker、只读 ODS_STORAGE_ROOT | `python -m celery -A app.workers.celery_app:app worker -Q ods_imports -n ods@%h --pool=solo --concurrency=1` |
| 巡检 | 数据库、Broker、ODS_DISPATCH_ENABLED=true | `python -m app.modules.ods.recovery` |
| API | 数据库、Broker、本机登录配置、可写 ODS_STORAGE_ROOT、ODS_DISPATCH_ENABLED=true、ODS_MAX_UPLOAD_BYTES=268435456 | 见第 2 节 |

数据库组为 MYSQL_HOST、MYSQL_PORT、MYSQL_DATABASE、MYSQL_USER、MYSQL_PASSWORD 和本地固定公钥 MYSQL_SERVER_PUBLIC_KEY。Broker 组为 PR_BROKER_HOST=127.0.0.1、PR_BROKER_PORT 和 PR_BROKER_PASSWORD，使用专属的 backend 用户与本机回环映射。API 与导入进程使用同一份原件。Linux 用相同受控 UID 和只读挂载限制 Worker，Windows 设置私有目录 ACL。单一宿主用户运行多个进程时不能据此证明操作系统级权限隔离。

确认上述角色就绪、原件目录和同卷硬链接可用后再开放受理。API 信任实际使用的 5173 来源。另在 `apps/admin-web` 的独立终端设置 `ADMIN_API_TARGET=http://127.0.0.1:8000`、清空 `VITE_API_BASE_URL`、显式设置 `VITE_ODS_MOCK=false`，用 `pnpm dev --host 127.0.0.1 --port 5173 --strictPort` 启动。已占用端口请先核实归属，不接管原进程。按[本地 ODS 验证](../../deploy/README.md#本地-ods-验证)检查真实请求和读回。

## 1. 从项目根目录进入后端

```powershell
Set-Location .\apps\backend
# 仅对当前终端生效。优先复用本工作副本已准备的 uv。
if (Test-Path -LiteralPath .\.cache\bin\uv.exe) {
    $env:Path = "$PWD\.cache\bin;" + $env:Path
}
$env:UV_CACHE_DIR = "$PWD\.uv-cache"
$env:UV_PYTHON_INSTALL_DIR = "$PWD\.cache\python"
$env:UV_PYTHON_BIN_DIR = "$PWD\.cache\bin"
$env:UV_LINK_MODE = "copy"
$env:PYTHONUTF8 = "1"
uv --version
uv python install 3.12 --no-bin
uv sync --locked
```

首次克隆时需先准备 [uv 官方 Windows 独立程序](https://github.com/astral-sh/uv/releases/tag/0.13.17)。可将 x86_64 Windows MSVC 压缩包中的 `uv.exe` 放入后端的 `.cache/bin/`，再执行上面的终端设置。已在 PATH 中提供兼容 uv 时可以直接使用。`uv sync --locked` 根据 `uv.lock` 创建 `.venv`。工具、解释器、虚拟环境和缓存均不提交。

## 2. 启动服务

所有后端命令的工作目录均为 `apps/backend`。仅验证 API 可不配置 MySQL。使用项目专用开发库时，先按第 3 节启动数据库。不要沿用业务库环境。

```powershell
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers --reload --reload-dir app
```

在另一个终端执行以下命令。用 Ctrl+C 关闭服务。宿主限制 Windows 子进程通信时，可去掉 `--reload --reload-dir app`，修改代码后手动重启。

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health/live
Invoke-WebRequest http://127.0.0.1:8000/api/v1/health/ready -SkipHttpErrorCheck
```

| 入口 | 预期结果 |
| --- | --- |
| [存活](http://127.0.0.1:8000/api/v1/health/live) | 200，`data.status` 为 `ok` |
| [就绪](http://127.0.0.1:8000/api/v1/health/ready) | MySQL 可执行 `SELECT 1` 时为 200，未配置或连接失败时为 503，业务码 `DATABASE_UNAVAILABLE` |
| [接口文档](http://127.0.0.1:8000/docs) | Swagger UI 页面，浏览器加载其静态资源需要网络 |
| [在线契约](http://127.0.0.1:8000/openapi.json) | 当前服务的 OpenAPI JSON |

健康接口无需账号。就绪成功仅证明连接和查询可用。每次请求由服务生成 `request_id`，与 `X-Request-ID` 响应头、标准输出 JSON 日志关联。追踪问题时只分享脱敏信息。前端本地联调可通过 Vite 代理转发 `/api` 至本机服务，路径保留 `/api/v1`。

## 3. 配置独立开发库（可选）

仅使用专用开发库。使用当前进程环境变量，或自行在本目录根据 `.env.example` 准备不跟踪的 `.env`。环境变量优先，重启后生效。不要把真实凭据写入示例文件。若只要验证数据库能力，可直接执行第 4 节的隔离测试。

### 3.1 使用项目的本地 MySQL 8.4

[Compose 文件](../../deploy/compose.dev.yaml)由主窗口维护。适用于 Docker Desktop 的本机 Linux 引擎和 PowerShell 7.2+，只供虚构数据开发使用。容器内端口为 3306，仅发布在宿主 `127.0.0.1:13306`。专用库 `patient_replica_dev` 和账号 `patient_replica_app` 与 Compose 文件保持一致。应用使用 `MYSQL_PASSWORD`，Compose 另取 `PR_DEV_ROOT_PASSWORD` 在容器内初始化本地管理账号。两个值分别随机生成，均不得提交、截图或写进日志。不要向他人发送完整的 Compose 展开结果、容器环境或 `.env`。

**每次打开新终端**先从项目根进入 `apps/backend`，执行以下检查并定义本次命令参数。应用环境变量优先于文件，因此使用干净的开发终端。

```powershell
$ErrorActionPreference = 'Stop'
$dc = @('--context', 'desktop-linux', 'compose', '-p', 'patientreplica-dev',
        '--env-file', '.env', '-f', '../../deploy/compose.dev.yaml')
if ((docker context inspect desktop-linux --format '{{.Endpoints.docker.Host}}') -ne 'npipe:////./pipe/dockerDesktopLinuxEngine') {
    throw '请使用本机 Docker Desktop Linux 引擎'
}
if (Get-ChildItem Env: | Where-Object Name -Match '^(MYSQL_|DB_|PR_DEV_ROOT_PASSWORD$|APP_ENV$|COMPOSE_)') {
    throw '请换用未设置数据库、应用环境及 Compose 覆盖变量的开发终端'
}
```

**仅首次初始化**，在没有已有配置、同名容器、数据卷或端口冲突时创建被 Git 忽略的 `.env`。已有配置和开发库可直接跳到日常启停。如果本地没有镜像，先执行 `docker --context desktop-linux pull mysql:8.4`。

```powershell
if (Test-Path -LiteralPath .env) { throw '保留原有 .env，请先核实已有环境' }
git check-ignore --quiet -- .env
if ($LASTEXITCODE -ne 0) { throw '本机配置未受 Git 忽略规则保护' }
$containers = docker --context desktop-linux ps -aq --filter 'label=com.docker.compose.project=patientreplica-dev'
if ($LASTEXITCODE -ne 0 -or $containers) { throw '请检查 Docker 及已有开发容器' }
$volumes = docker --context desktop-linux volume ls -q --filter 'name=patientreplica-dev_mysql-data'
if ($LASTEXITCODE -ne 0 -or $volumes) { throw '发现已有卷或 Docker 不可用，请勿重新生成凭据' }
if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains 13306) {
    throw '13306 端口已占用'
}
$lines = @(
    'APP_ENV=development'
    'MYSQL_HOST=127.0.0.1'
    'MYSQL_PORT=13306'
    'MYSQL_DATABASE=patient_replica_dev'
    'MYSQL_USER=patient_replica_app'
    "MYSQL_PASSWORD=$([Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))"
    "PR_DEV_ROOT_PASSWORD=$([Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))"
)
$file = [IO.File]::Open("$PWD\.env", [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
try { $file.Write([Text.Encoding]::UTF8.GetBytes(($lines -join "`n") + "`n")) }
finally { $file.Dispose(); Remove-Variable lines }

docker @dc config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Compose 配置不完整' }
docker @dc up -d --wait --wait-timeout 120 mysql
if ($LASTEXITCODE -ne 0) { throw '检查容器健康状态，保留原卷和配置' }
```

首次容器就绪后，通过本机 Docker 控制通道取得该实例的认证公钥。将 PEM 换行转义后以双引号存入本地配置。若上一步失败，先检查 `docker @dc ps -a`，保留已创建的凭据与卷，恢复容器后再继续。仅在缺少公钥时执行以下命令。

```powershell
$id = docker @dc ps -q mysql
if ($LASTEXITCODE -ne 0 -or $id -notmatch '^[a-f0-9]{64}$') { throw '未找到开发容器' }
$binding = docker --context desktop-linux port $id 3306/tcp
if ($LASTEXITCODE -ne 0 -or $binding -ne '127.0.0.1:13306') { throw '容器端口不符' }
$key = docker --context desktop-linux exec $id cat /var/lib/mysql/public_key.pem
if ($LASTEXITCODE -ne 0) { throw '读取开发容器公钥失败' }
$pem = ($key -join "`n").TrimEnd([char]0).Trim()
if ($pem -cnotmatch '(?s)^-----BEGIN PUBLIC KEY-----\n[A-Za-z0-9+/=\n]+\n-----END PUBLIC KEY-----$') {
    throw '公钥格式异常'
}
if (Select-String -LiteralPath .env -Pattern '^MYSQL_SERVER_PUBLIC_KEY=') { throw '请先核实已有公钥' }
Add-Content -LiteralPath .env -Encoding utf8NoBOM -Value ('MYSQL_SERVER_PUBLIC_KEY="' + $pem.Replace("`n", '\n') + '"')
```

**日常启停**。已有配置和卷时，在定义好 `$dc` 的终端执行。服务使用 `unless-stopped`，Docker 引擎重新启动时会恢复此前运行的容器。手动停库后需主动启动。

```powershell
docker @dc up -d --wait --wait-timeout 120 mysql
docker @dc ps
# 需要暂停时执行下一行，保留数据
# docker @dc stop mysql
```

按第 2 节重启后端，使新增或更新的配置生效。前端 `/health` 点击“重新检查”应显示数据库已就绪。停库时 live 为 200、ready 为 503，启动后再次检查应恢复 200。用 `uv run --locked alembic current` 核对当前库的版本。健康检查不证明业务表已迁移。

**恢复和回退**。命名卷 `patientreplica-dev_mysql-data` 持有数据库与实例密钥。保管好对应的本机 `.env`，不要执行带 `-v` 的清理命令。MySQL 的初始化变量只在空卷时创建账号和数据库。已有卷时改写文件不能重置库内密码。连接失败先核对端口、环境覆盖、容器健康和卷归属，找回配套凭据。确认实例已更换后再更新公钥。要恢复无库模式，先用 `docker @dc stop mysql` 停库，安全备份本机配置到仓库之外，移除本次新增的连接设置和本机环境覆盖，再重启后端。保留数据卷和凭据便于恢复。

### 3.2 现有配置项与其他隔离实例

| 变量 | 缺省值与约束 |
| --- | --- |
| `APP_NAME`、`APP_ENV` | PatientReplica，development。环境可选 development、test、production |
| `LOG_LEVEL` | INFO，可选 DEBUG、INFO、WARNING、ERROR |
| `MYSQL_HOST`、`MYSQL_DATABASE`、`MYSQL_USER`、`MYSQL_PASSWORD` | 四项成组提供。开发和测试可全部省略，生产环境必须提供 |
| `MYSQL_PORT` | 3306。仅设置端口也会触发完整配置校验 |
| `DB_POOL_SIZE`、`DB_MAX_OVERFLOW` | 5 和 10。池大小至少为 1，额外连接数允许为 0 |
| `DB_CONNECT_TIMEOUT` | 3 秒，允许 1–60 秒。限制连接、取连接、驱动单次读取及就绪探测等待。迁移也使用该读取超时，执行较长的 DDL 前需先评估耗时 |
| `MYSQL_SERVER_PUBLIC_KEY` | 默认省略。仅限本地开发和测试使用回环地址时，提供可信来源的 RSA 公钥 PEM 文本 |

默认启用 TLS 并校验证书与主机名。若本机临时 MySQL 8.4 只有自签证书，可通过可信的本地控制通道从**自己的隔离容器**读取该实例的认证公钥，在启动服务的 PowerShell 中设置以下变量。端口、账号和库名也须指向同一个隔离实例。自动化测试会自行完成此步骤。

```powershell
# 将占位符替换为已核对的本地开发容器 ID，不要使用业务数据库
$key = docker --context desktop-linux exec "替换为本地开发容器ID" cat /var/lib/mysql/public_key.pem
if ($LASTEXITCODE -ne 0) { throw "读取开发库公钥失败" }
$env:MYSQL_SERVER_PUBLIC_KEY = ($key -join "`n").TrimEnd([char]0)
```

此选项仅保护本地认证口令，后续 SQL 流量不经 TLS。限 `127.0.0.1` 或 `::1`，禁止使用真实数据。不要传入私钥或从待验证的网络连接自动获取公钥。更换容器后重新核实公钥。关闭当前终端即可丢弃进程环境变量。

数据库连接经 SQLAlchemy 异步引擎和 asyncmy 建立。每个独立请求或并发任务创建各自的会话。服务层管理事务，数据访问层不自行提交。应用启动不建表、不执行迁移。MySQL 连接恢复后再次调用就绪接口即可验证，无须重启应用。

### 3.3 登录验证码和临时 Redis

使用 [配置示例](.env.example) 中的四项应用配置。开发和测试可全部省略，此时取图返回 503。部分配置会阻止启动。生产必须配置完整，Redis 使用带密码的 `rediss://`，页面使用 HTTPS。密钥和连接串都应保密。

1. 复用第 3.1 节的 `$dc` 和本机开发配置。Compose 解析时需要两项 MySQL 密码，单独启动 Redis 不会启动 MySQL。先确认本机 16379 端口空闲且没有同名 Redis 服务。
2. 在私有配置内分别用安全随机数生成器生成三份独立的 32 字节随机数，编码为十六进制，用于 `PR_REDIS_PASSWORD`、`CAPTCHA_SECRET` 和 `RATE_LIMIT_SECRET`。第一项仅供 Compose 使用。将同一 Redis 密码填入 `REDIS_URL=redis://:<密码>@127.0.0.1:16379/0`，不要保留尖括号。
3. 将 `TRUSTED_ORIGINS` 设为页面实际来源的 JSON 数组，如 `["http://127.0.0.1:5173"]`。必须匹配协议、主机与端口，不加尾斜线。仅开发模式允许本机回环页面使用 HTTP 和独立的开发 Cookie。生产代理须清除客户端伪造的转发头，且后端只信任指定代理。直接启动时保持 `--no-proxy-headers`，按直连地址计数。

```powershell
docker @dc --profile redis up -d --wait --no-deps redis
if ($LASTEXITCODE -ne 0) { throw '请核对 Redis 端口、凭据和健康状态' }
# 按第 2 节重启后端，然后在另一个终端使用已配置的页面来源
$response = Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/v1/login-captchas -Headers @{Origin='http://127.0.0.1:5173'} -SessionVariable browser
$response.data.expires_in
# 暂停开发 Redis 时执行下一行
# docker @dc --profile redis stop redis
```

成功返回 201 和临时 HttpOnly Cookie，`data` 含 `captcha_id`、无前缀的 PNG `image_base64`、`expires_in`（默认 120 秒）。刷新须带回同一 Cookie，旧图立即失效。来源不可信返回 403。默认每 60 秒按来源最多 60 次、按浏览器绑定最多 10 次，超限返回 429 和 `Retry-After` 秒数。Redis 不可用返回 503。开发 Redis 关闭持久化，重启会清空验证码和计数。恢复无 Redis 开发模式时停用这组配置并重启后端，保留已有数据库配置。

### 3.4 登录、查询当前用户和退出

联调需要已迁移的专用 MySQL 库、已有的启用账号和第 3.3 节的配置。直接启动不自动开户。只有本地 Docker 首次启动或确认 `init-admin` 才会请求开户。开发与测试可整组省略签名设置，这时登录返回 503。生产须完整配置。使用 [示例](.env.example) 中的六项设置，重启后端后生效。

- 使用独立的 RSA 密钥对（至少 2048 位）。将无口令 PEM 私钥放在仓库外、仅服务用户可读的路径 `JWT_PRIVATE_KEY_PATH`。公钥 PEM 路径映射 `JWT_PUBLIC_KEYS` 使用 JSON，`JWT_ACTIVE_KID` 对应的公钥必须与私钥匹配。不要复用数据库、TLS 或其他服务的密钥。使用绝对路径。启动时载入密钥，导出契约时无需读取。
- 为每个环境固定 `JWT_ISSUER` 和管理 API 专用的 `JWT_AUDIENCE`。`CSRF_SECRET` 使用另一份独立的 32 字节随机数的十六进制值。多实例需共享同一套有效配置。常规轮换先让验签端信任新公钥，再更换签发私钥和活动 kid。旧签名停止签发满 8 小时后再移除旧公钥。紧急停用需移除对应公钥并重启全部实例。

浏览器通过同源 HTTPS 调用，保留 Cookie。仅本地开发使用回环 HTTP 和单独的开发 Cookie 名。所有写操作传可信 Origin，缺失时仅允许同源 Referer。反向代理需保留外部主机、端口和协议，并限制转发头的信任来源。

| 操作 | 行为 |
| --- | --- |
| `POST /api/v1/sessions` | 登录取图后以 JSON 提交 username、password、captcha_id 和 captcha_code。成功返回 200 和身份信息，清除取图绑定并写入 HttpOnly、Secure、SameSite=Lax 的 `__Host-pr_session`。开发回环 HTTP 使用 `pr_session_dev`。登录失败后重新取图 |
| `GET /api/v1/sessions/current` | 返回 id 字符串、username、real_name、csrf_token、expires_at。固定 8 小时到期，查询不续期。校验账号状态、密码版本，Redis 停机仍可查询 |
| `DELETE /api/v1/sessions/current` | 有效凭证需同时提交 `X-CSRF-Token`，值来自该次登录或身份查询。成功 204，无正文。无凭证或过期仍可从可信来源退出，仅清当前 Cookie。未过期的复制件仍可能有效 |

登录按来源默认 60 秒最多 30 次。验证码正确后，用户名和来源组合 15 分钟内连续 5 次凭据错误会限速，成功会清除该组合的失败记录。超限返回 429 和 Retry-After。Redis 仅存短期挑战和计数。若需停用认证，先关闭相关入口并处理仍被信任的签名密钥，再回退服务。保留账号数据。

### 3.5 内部开户和本人改密

沿用第 3.4 节的登录配置。三个操作均需有效登录 Cookie、可信来源和当前凭证对应的 `X-CSRF-Token`。JSON 正文只接受下列字段。无需角色或首次强制改密。

| 操作 | 行为 |
| --- | --- |
| `POST /api/v1/registration-captchas` | 无正文。201 返回 captcha_id、image_base64 和 expires_in。默认 120 秒，仅当前登录凭证可用，刷新替换旧图，不能代替登录验证码 |
| `POST /api/v1/admin-users` | 提交 username、real_name、phone、captcha_id、captcha_code 和可选 email。用户名、手机号和非空邮箱分别唯一。201 返回 id、username 和 20 位 initial_password。创建人保持登录，新用户独立登录 |
| `PATCH /api/v1/admin-users/me/password` | 提交 current_password 和 new_password。新密码须不同，8 至 128 个字符，不含控制字符，ASCII 大写、小写、数字和标点至少三类。成功返回 204，清除本端 Cookie，所有设备旧凭证下次鉴权失效 |

开户验证码进入校验后只可用一次，答错或唯一字段冲突后重新取图。初始密码仅开户成功时显示一次，须安全交接。响应丢失后无法查回，不自动重试开户或改密。改密超时可用新密码重新登录确认。当前不提供找回或代改入口。回退服务时保留密码版本及数据，避免旧凭证恢复有效。

各操作独立按账号限流，跨设备共享。开户取图默认每 60 秒 10 次（`CAPTCHA_WINDOW_SECONDS`、`REGISTRATION_CAPTCHA_LIMIT`），开户默认每 60 秒 10 次（`REGISTRATION_WINDOW_SECONDS`、`REGISTRATION_LIMIT`），改密默认每 900 秒 5 次（`PASSWORD_CHANGE_WINDOW_SECONDS`、`PASSWORD_CHANGE_LIMIT`）。这些配置均为可选正整数，重启后生效。超限返回 429 和 Retry-After。Redis 不可用时三个操作均返回 503。

### 3.6 管理员查询

使用当前登录 Cookie，无需 CSRF 请求头。所有有效管理员都能查询全部账号，包括已禁用的账号。列表与详情返回完整手机号和邮箱。客户端和代理应避免记录查询字符串、响应正文或缓存联系方式。

| 请求示例 | 用途 |
| --- | --- |
| `GET /api/v1/admin-users?username=staff&status=1&page=1&page_size=10` | 查询启用的管理员，返回账号资料、创建人和创建时间 |
| `GET /api/v1/admin-users/me` | 个人中心使用，无需传 ID。仅返回本人 id（字符串）、username、real_name、phone、email（可为 null）、status、created_at、password_updated_at。时间为 UTC，带 Z。查询不续期，恢复登录状态仍用 `GET /api/v1/sessions/current` |
| `GET /api/v1/admin-users/10001` | 按字符串 ID 读取详情，另含更新时间和密码更新时间 |
| `GET /api/v1/admin-users/options?keyword=staff` | 用户名或姓名匹配的下拉选项，每项仅有 id、username、real_name |

列表和下拉均返回 `data.items`、`total`、`page`、`page_size`。页码从 1 起，默认每页 10 条，允许 1 至 20 条。超过末页时保留总数并返回空数组。可传 `status=0`（禁用）或 `status=1`（启用），省略时不限。默认按创建时间、ID 倒序。

列表按以下条件取交集，未使用的参数请省略。

- `username`（忽略大小写）与 `real_name` 做字面包含匹配。`phone`、`email` 按开户规则规范化后精确匹配。`created_by` 是创建人 ID 的十进制字符串。
- `created_at_start` 含起点，`created_at_end` 不含终点，使用带时区的 ISO 8601 时间。请对参数做 URL 编码，偏移量中的加号编码为 `%2B`。
- `sort_by` 支持 `created_at`、`username`，`sort_order` 支持 `asc`、`desc`，相同值按 ID 同向排序。

登录失效返回 401，详情不存在返回 404（`ADMIN_USER_NOT_FOUND`），参数错误返回 422，账号服务不可用返回 503。

## 4. 质量检查与独立数据库验证

```powershell
uv lock --check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy app
uv run --locked pytest
```

默认 pytest 跳过需要 Docker 的集成测试。完整验收需要本机 Docker Desktop 启动 Linux 引擎并提供 `desktop-linux` 上下文。

```powershell
docker --context desktop-linux pull mysql:8.4
docker --context desktop-linux pull redis:8.2-alpine@sha256:c2f846a0f0768d6b8049518442de3de14b71e07e12a1450fcb2573602ac0dcf3
$env:PR_TEST_REDIS = '1'
try { uv run --locked pytest --mysql }
finally { Remove-Item Env:PR_TEST_REDIS }
```

测试按模块创建名称带随机后缀的 `patient-replica-test-` 容器、独立用户和数据库，仅绑定回环端口。不会使用应用的数据库地址。验证范围包括独立账号冷启动认证、提交、回滚、会话隔离、临时 Alembic 版本的实际升级回退和同一 Uvicorn 服务跨数据库停启的恢复。回滚超时用例会暂停本次容器 8 秒。结束时按容器 ID 移除本次容器及匿名卷，镜像留在本机。若宿主强制终止测试，先按本轮 ID 核对资源归属再处理，避免批量清理。

`PR_TEST_REDIS=1` 另启独立 Redis 测试容器，检查取图、过期、一次性校验、限流、故障恢复及 HTTP 响应。同时使用 `--mysql` 才能运行完整登录、开户和改密测试。临时密钥和虚构账号由测试创建，无需开发凭据。

## 5. 导出接口契约

```powershell
uv run --locked python scripts/export_openapi.py
uv run --locked python scripts/export_openapi.py --check
Get-FileHash -Algorithm SHA256 -LiteralPath ..\..\packages\contracts\admin-api\openapi.json
```

脚本从实际应用生成 UTF-8、LF、无动态环境信息的 JSON。检查通过后原子替换唯一的 [管理端契约](../../packages/contracts/admin-api/openapi.json)。`--check` 不写文件，缺失、字节漂移或结构不满足约定均返回非零。若新检出的文件被 Git 转成 CRLF，先核对差异，再通过导出恢复标准字节。接口变化后检查差异和真实 HTTP 行为，并把操作、文件路径和 SHA-256 一起交给前端。两端均不得手工修改生成物。

## 6. 迁移和新增模块

`uv run --locked alembic heads` 可以离线查看版本头。首个版本 `20261217_01` 创建 `admin_users`，不插入账号。ORM 映射由 `migrations/env.py` 加载。登录和开户需要已有启用账号，不开放匿名初始化。

升级前确认目标库、当前版本、备份和恢复方式。若已有同名表，先核对实际结构和数据，禁止直接覆盖或跳过版本。应用启动不会自动执行迁移。

### 数据源配置与连接验证

根目录 Compose 的本机入口使用[独立出口](../../deploy/README.md#文献出口与分页密钥)。`quickstart api` 不接受外部传入的旧放行开关和分页密钥。API 使用只读挂载上的 `/run/literature/egress.sock`，出口只接受同一协议、保护网段和 API 身份的请求。出口无法核实时拒绝换址、测试、新启用和检索，仍可停用。健康检查只核对本地服务，不发送网站请求。下面的手动放行流程只适用于另行验证过隔离的非快速启动部署。

运行依赖包含锁定的 httpx，使用独立异步 HTTP 传输，按已核验的 IP 建连并校验原域名的证书。服务默认关闭文献出口。部署负责人在网络层核对内网、元数据服务与组织保护地址均已隔离后，才可设置 `LITERATURE_EGRESS_VERIFIED=true`。通过 `LITERATURE_PROTECTED_NETWORKS` 的 JSON 数组补充部署环境的受保护 CIDR，默认空数组。全部 API 实例必须使用相同的出口限制和同一隔离命名空间的 Redis。环境声明本身不能替代网络隔离验证。

管理员保存前核对接收方。官网和 API 仅接受 HTTPS 公网域名、443 端口及无参数的规范路径，保存时检查当前解析，官网不代取。API 改址后自动停用，每次版本变化使旧测试失效。只有明确点击连接测试才请求已保存的 API，在基础路径后追加 `/search`，仅发固定公开词 COPD 的最小计数查询。成功仅表示计数格式可用，不能证明站点身份、可信度或正文授权。自定义来源启用前另行确认其兼容 Europe PMC 记录标识。

测试、启停权限可分开。当前版本最后一次成功测试 15 分钟有效，新测试开始即替换原状态。Redis 异常时拒绝测试与启用，仍可停用和修复配置。每个来源每秒最多一次，429 遵守 Retry-After，超时不自动重试。故障时先停用，检查部署出口、Redis、来源协议及审计投递。切换版本前更新日志消费者，保留已有事件和配置，不打印出站 URL、请求头或返回正文。

### 文献检索与分页

根目录 Compose 自动生成并校验专卷中的分页密钥。分页凭据仍绑定账号、会话、条件、来源版本和每页数量。重建时保留配套卷即可延续未过期的凭据。其他部署按下述方式配置。

由密钥管理端用 cryptography 的 `Fernet.generate_key()` 生成独立密钥，以 `LITERATURE_CURSOR_KEY` 注入所有 API 实例。不得使用登录、CSRF、验证码或限流密钥，禁止写入源码和日志。缺失或无效时，数量和列表请求会在外发前返回 503。各实例须使用相同密钥并保持时钟同步，轮换后旧分页失效，需要重新查询。

管理员通过 `GET /api/v1/literature-options` 读取启用来源、实际接收域名、可用筛选项和病种词。数量和列表分别使用 `GET /api/v1/literature-counts` 与 `GET /api/v1/literature-results`。两者使用同一组条件，默认要求开放获取和站内全文，始终排除明确撤稿记录。年份需成对填写。语言、来源、文献类型和许可默认不限。尚未确认准确匹配的许可值不可作为筛选条件，返回的原始许可仅供核对。来源明确标注已撤稿时整页报错。非 MED 记录保留来源及编号，未确认的落地页留空。

临时词及附加词通过 `X-Literature-Terms` 传输，仅允许无填充 base64url 编码的 UTF-8 JSON。仅使用公开医学短语，禁止输入个人信息，自动拦截不能识别所有敏感内容。首屏不带分页头，后续只在同一会话、来源、版本、筛选和容量下传 `X-Literature-Cursor`。凭据有效期 15 分钟，页面只在内存持有。重复游标、空页或缺少下一页凭据时停止翻页。连接测试、计数和列表共用每源每秒一次的限额，429 按 Retry-After 等待后手动重试。

上线前验证 HTTPS、代理总时限、认证与两个自定义请求头合并后的容量、各实例出口隔离和日志脱敏。不得记录头值、查询串、响应正文或出站 URL。验证前保持出口关闭。检索仅读取元数据，不自动请求全文或保存查询历史。

### 文献检索表升级

当前迁移链尾部为 `20261222_01` → `20261222_02` → `20261224_01`。尚未完成 RBAC 的旧库先按[首次迁移说明](#rbac-首次迁移)处理。已经完成 `20261222_02` 的库无需再次指定管理员。获准后先停写、备份并验证恢复方式，记录账号、管理员、角色及授权，确认没有同名文献表，再执行 `uv run --locked alembic upgrade head`。本次迁移需要在线连接数据库。

用 `uv run --locked alembic current` 和 `uv run --locked alembic check` 验证版本与结构，确认原授权不变。首次升级应新增八列的 `literature_source` 和十列的 `literature_disease`，Europe PMC 默认停用，慢阻肺、心衰、冠心病启用。再次执行不得重置管理员的修改。先更新能识别新增审计事件的日志读取端和日志 Worker，再开放病种写入。所有角色编辑端和 API 完成兼容核对前，不授予新权限，防止混版保存丢失授权。

MySQL DDL 可能部分提交。失败后保持停写，核对版本、表、索引与初始行，按现场向前修复或获准后从已验证备份恢复。禁止强行标记版本或直接覆盖同名表。回退应用时保留两表、授权和审计记录，先核实旧版本可读取且不会丢弃新数据。只有已停写、用户与 RBAC 表均为空、文献表仍为原始种子的隔离环境才可考虑在线降级。禁止在业务库自动降级删表。

### RBAC 首次迁移

以下操作须获得目标库授权。当前管理接口已使用 RBAC。首次迁移会改变历史账号的权限，须在恢复写入前核对管理员身份。下方 `uv` 命令仅适用于已配置并确认目标库的后端环境。使用 `start-local.ps1` 的开发库请按[已有账号首次升级 RBAC](../../deploy/README.md#已有账号首次升级-rbac)操作。

- 全新空库使用 `uv run --locked alembic upgrade head`。迁移不代建账号，沿用本地显式初始化，首人拥有管理员身份。非空库不能用初始化入口补建管理员。
- 旧库先停止所有写入、验证备份可恢复、记录执行人、库名、当前版本、历史账号数和经确认的唯一启用账号 ID。S1 升级起点为 `20261221_01`，更早的库先单独评估前序迁移。用 `uv run --locked alembic -x rbac_admin_id=<已确认的十进制ID> upgrade head`，先把整个占位符替换成 ID。当前本地脚本的 migrate 没有传入 ID，不能用于已有账号的首次 RBAC 升级。缺少或重复指定、目标不存在或已停用时拒绝。禁止离线生成绕过预检的 RBAC SQL。
- `20261222_01` 在 RBAC DDL 前预检，再扩展 admin_users，新增部门、角色和三张关系表。MySQL DDL 隐式提交，可能持有元数据锁。若部分完成而版本未写入，保持停写，核对现场并恢复已验证备份后重试，禁止直接 stamp 或覆盖同名表。
- `20261222_02` 在事务中重新检查账号并授予管理员身份。若停在结构版本，保持服务关闭，核实状态后用同一指定 ID 重试。完成后重跑 head 不改变现有授权。只允许在用户与 RBAC 表均为空的隔离环境在线降级。非空库需保留数据向前修复或经授权从备份恢复。
- 用 `uv run --locked alembic current` 和 `uv run --locked alembic check` 核对。记录迁移结果、管理员数量和目标 ID，核对历史凭证、创建人、业务关联和日志完整，严禁输出凭证原值。首次非空升级仅指定账号为管理员，其他历史账号无角色。旧程序不识别此权限边界。

降级删除表，只允许在停写且确认空表的隔离库验证。迁移拒绝离线生成删表 SQL 或删除非空账号表。存在账号时保留数据并向前修复。`tests/integration/test_admin_users.py` 验证升级、降级、再次升级、约束竞争和查询。`test_account_collision.py` 另用临时容器检查同名表、数据和版本保护。

`app/api/router.py` 管理版本前缀。每个模块就近放置路由、输入输出模型和服务，出现持久化需求后再加入 Repository 与 Model。配置、日志和异常映射分别在 `app/core/` 维护。后续开发遵循 [后端规范](../../docs/conventions/backend.md) 和 [接口约定](../../docs/conventions/api.md)。

## 7. 管理员操作日志

迁移 20261218_01 在 20261217_01 后创建 operation_logs，不补历史记录，拒绝离线删表和在线删除非空表。上线顺序及队列故障处理见 [容器运行指南](../../deploy/README.md)。原生启动默认无 Broker 时仅告警，业务请求和契约导出可用，此时不会补投漏记的事件。

登录、有效身份主动退出、开户、本人改密及医疗机构变更由业务层显式记录成功事件。开户详情只有新账号 id、username、real_name。凭证失效时清 Cookie、验证码和查询不计入。无法核实退出身份时仍按原 HTTP 合同处理。created_at 为业务事件时间，异步落库后才可查。IP 为后端可信地址，开发代理、回环和无法识别来源时可能为 null。历史姓名取事件快照。

账号资料编辑、授予或撤销管理员身份、启用或停用账号成功后，日志详情的 `account` 包含被操作账号的 `id`，并按操作返回 `changed_fields`、`is_admin` 或 `status`。历史失败记录也可能带有 `account`。此时只能据此识别操作对象，不能把尝试修改的值当作已生效的状态。

医疗机构模块编码为 `medical_institutions`，登记 `.create` 新增、`.update` 编辑、`.enable` 启用和 `.disable` 停用。新增、资料变更或状态变化在事务提交后投递成功事件。同值编辑、重复设置相同状态、预览和查询不产生成功事件。成功日志详情的 `institution` 返回操作当时的 `id`、`institution_code`、`institution_name`，`details` 为 `null`。列表和汇总不包含机构快照。

对已核实操作人且能确定操作类型的机构写入，明确拒绝或事务回滚后会尝试投递失败事件。新失败记录的 `success` 为 `false`，`details` 包含 `error_code` 和 `error_message`。历史记录的 `details` 可能为 `null`。无法确认事务是否已提交时只记录 `operation_commit_unknown` 告警，需按请求 ID 核对实际结果。提交后发生响应错误也不会将成功操作改记为失败。

沿用原异步投递机制，日志故障不回滚已提交的机构操作，失败时可能漏记。切换版本时先更新识别新操作的日志读取端和独立日志 Worker，再开放机构写入。旧 Worker 会拒收新事件。已存在新事件时，回退须保留相应事件解析和历史查询能力。

所有有效管理员可读全部历史。正式接入医院数据前必须在 open_history 依据可信角色限定普通管理员仅本人、超级管理员全部，并验证列表、总数、汇总与排名、详情及关联查询均无旁路。现在没有角色分级。

| GET 路径 | 用法 |
| --- | --- |
| /api/v1/operation-logs/definitions | 模块和行为编码及中文名称，用于筛选和展示 |
| /api/v1/operation-logs | operator_id、module、action、success、created_at_start（含）、created_at_end（不含）组合筛选。时间带时区，响应 UTC。page 从 1 开始，page_size 默认 20，范围 1 到 100 |
| /api/v1/operation-logs/summary | 同列表筛选和权限，接受 snapshot_id，不接受分页。返回 total、success_count、failure_count、top_modules、recent_operators、snapshot_id、updated_at |
| /api/v1/operation-logs/{id} | 查看当时允许的详情及原操作 request_id。响应外层 request_id 属于本次查询 |

同屏展示时先查汇总或列表，另一请求带上相同筛选和前者返回的 snapshot_id。空结果上限为 null，直接展示空态。updated_at 是统计生成时间（UTC）。高频模块按次数降序、模块编码升序取前五。最近操作人按账号去重，按最近一次操作发生时间及日志 ID 倒序取前五，姓名取该条日志快照。两类 count 均为筛选范围内的操作次数。

首次查询省略 snapshot_id，后续翻页沿用返回的字符串上限。单写入 Worker 下，这可排除翻页间新落库的记录。改变筛选或手动刷新时回第一页并省略上限。按 created_at、id 同向倒序，操作人筛选用管理员 ID。无编辑、删除或推送功能。

完整队列测试另需 PowerShell 7.7+、本机 Docker Desktop Linux 引擎及所需镜像。仅在隔离验证时为测试进程设置 PR_TEST_LOG_STACK=1 并运行 tests/integration/test_operation_stack.py。该测试构建随机项目的镜像，使用临时凭据、随机端口及专属卷，结束后移除本次容器和卷。非交互测试须为 PR_LOCAL_ADMIN_PASSWORD_FILE 指定项目外的临时随机密码文件，结束时清理。其他真实数据库和缓存测试沿用 --mysql 与 PR_TEST_REDIS=1。

本地首启、重启与旧库保护请按[当前版本安装测试](#当前版本安装测试)复测。

## 8. 医疗机构

迁移 `20261218_02` 在 `20261218_01` 后新增 `medical_institution`。按第 6 节核对目标、备份、同名表和版本。业务写入使用 UTC，数据库列默认时间取会话时区，直接写库前须核对时区。回退应用可保留新表，降级仅允许在停写的隔离环境在线确认空表后执行，非空表保留并向前修复。正式接入医院数据前仍须完成第 7 节的日志访问限制。

所有有效管理员可管理全部机构。统一前缀为 `/api/v1/medical-institutions`，根路径不带末尾斜杠。写入要求 JSON、可信来源和当前会话的 `X-CSRF-Token`。ID 用十进制字符串，时间为 UTC。

| 方法和相对路径 | 使用说明 |
| --- | --- |
| GET /next-code | 预览 MI 加六位数字的编码，不占号，不回填到创建请求 |
| POST 根路径 | 必填 institution_name、institution_type，status 默认 1，返回 201 和正式编码。超时后按名称查详情核对，再决定是否重提 |
| GET 根路径 | 机构名称按字面包含筛选，编码、类型、等级、省、市和状态精确筛选，按 ID 降序。page 从 1 开始，page_size 默认 20、上限 100。含停用记录，电话脱敏，省略备注 |
| GET /summary | 一次返回全部机构的总数 `total`、启用数 `enabled_count` 和停用数 `disabled_count`。无机构时三项均为 0。传入筛选、分页等查询参数返回 422 |
| GET /{id} | 详情含完整电话和备注，编辑时从详情回填 |
| PATCH /{id} | 仅编辑启用中的机构。省略字段保持原值，可空字段传 null 清空。编码和状态不可在此修改 |
| PATCH /{id}/status | 仅接收 status，0 停用、1 启用，重复设置当前状态不改记录 |

名称去首尾空白后全局唯一，停用保留编码和名称，无删除接口。等级 null 代表未知或不适用，10 代表未定级。省市仅记录机构所在地，不校验行政隶属关系。后续导入必须重新校验启用状态，历史数据可查。联系人资料不得进入导入日志和训练数据。

409 的业务码包括 `INSTITUTION_NAME_CONFLICT`、`INSTITUTION_DISABLED`、`INSTITUTION_CODE_EXHAUSTED`。并发创建遇到编码冲突时重新计算，最多三次，仍未成功返回 503。全量字段和枚举见导出的管理端 OpenAPI。

## 当前版本安装测试

从完整 Git 工作副本的 `apps/backend` 目录执行。只核对版本链时执行 `uv run --locked pytest tests/integration/test_release_install.py::test_release_revision`。当前唯一迁移头为 `20261224_01`，直接前序为 `20261222_02`。

完整测试需要 Windows、PowerShell 7.7+、Git、uv 和 Docker Desktop 的 `desktop-linux` 本机上下文。先确认可以创建并清理临时容器、镜像和卷，在新终端执行以下命令。不要设置 `DOCKER_HOST`，无需提供数据库凭据或 Excel。

```powershell
$env:PR_TEST_RELEASE_INSTALL = '1'
try {
    uv run --locked pytest -v tests/integration/test_release_install.py
} finally {
    Remove-Item Env:PR_TEST_RELEASE_INSTALL
}
```

根 Compose 和本地开发脚本分别使用随机项目。先验证默认端口，在根 Compose 临时副本中只改为动态回环端口，保留原 Host 和 Origin。检查空库首启、管理员、服务健康和保卷重建。仅在临时项目停写后模拟结构已建但管理员身份尚未授予的版本，检查启动被拒且表结构、版本和账号保持原样。实际空库降级和非空拒绝由 tests/integration/rbac/test_schema_lifecycle.py 验证。根 Compose 还对比 API 在线契约与仓库 JSON，并通过 Nginx 检查页面、患者追溯脚本、验证码和未登录响应。

另在 `apps/admin-web` 使用已安装的依赖运行 `pnpm api:check` 和 `pnpm typecheck`，检查工作树中的生成类型。历史专项 `PR_TEST_FIRST_ADMIN=1` 对应 `test_local_first_admin.py`，`PR_TEST_QUICKSTART=1` 对应 `test_quickstart.py`，均包含将 `20261218_03` 作为首启目标的断言。前端 `tests/ods5b/run.ts` 固定旧契约 `8AD5798D…C1C0A7D`。这些入口仅适合在对应历史基线上复现，当前安装测试不覆盖其全部故障注入和大文件场景。

专项导入测试另需本地虚构样本。仓库不附带下列文件。缺少文件或摘要不符时无法原样复测，请勿以真实医疗数据替代。

| 样本 | 指定方式 | SHA-256 |
| --- | --- | --- |
| T9 | 后端 `PR_TEST_ODS_SAMPLE` 指向样本绝对路径，历史前端 5B 脚本使用其写定的仓库外路径 | `2C8500120D6CE735560434C492E1BB3BA211F32ADC7F008B5CC3B29E9C758B0D` |
| T28 | `ODS_TRACE_SAMPLE` 指向 5000 条虚构记录的样本绝对路径，供 `tests/integration/ods/ods_trace_sample.py` 使用 | `6BBD5FE1D5C2F2CAA2BC5599A163484A94A7F90F112590C1005373F9709E8DF5` |
