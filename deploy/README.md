# 管理后端容器运行指南

首次运行完整后台请从[项目快速启动](../README.md#快速启动)开始。根目录 Compose 包含管理前端。需要热更新时可在宿主机启动 Vite，生产环境单独托管构建产物。

| 场景 | 配置入口 | Compose 管理的服务 |
| --- | --- | --- |
| 本机快速体验 | [根目录 compose.yaml](../compose.yaml) | Nginx 管理前端、MySQL、Redis、RabbitMQ、API、文献出口、普通 Worker、操作日志 Worker、ODS Worker 和巡检 |
| 本地容器开发 | [start-local.ps1](start-local.ps1) 合并 [compose.backend.yaml](compose.backend.yaml) 和 [compose.local.yaml](compose.local.yaml) | MySQL、Redis、RabbitMQ、API、普通 Worker、操作日志 Worker、ODS Worker 和巡检 |
| 本机 Python 开发 | [compose.dev.yaml](compose.dev.yaml)，按[后端说明](../apps/backend/README.md)第 3 节使用 | MySQL，另可通过 `redis` profile 启动 Redis。API 在宿主机运行，日志投递需另备 Broker 和日志 Worker |
| 生产单机 | [compose.backend.yaml](compose.backend.yaml) 和 [compose.prod.yaml](compose.prod.yaml) | RabbitMQ、API、普通 Worker、操作日志 Worker。MySQL 和 Redis 由外部提供 |

三种本地方式使用不同的数据库卷及凭据。分开开发时容器 API 和本机 Python API 默认都使用 8000 端口。两套本地 Compose 各有独立原件卷和 Broker。宿主 Python 的[进程配置](../apps/backend/README.md#宿主-python-与-vite-联用)另行准备。生产 Compose 不自动启用 ODS。

本机开发库通过 `127.0.0.1` 执行 Alembic 迁移时，数据库连接和单次读取的默认超时为 60 秒，避免磁盘繁忙时建表中断。显式设置的 `DB_CONNECT_TIMEOUT` 优先。此调整只用于迁移，API、Worker 和生产环境沿用原设置。

## 根目录一键启动

适用于个人开发机上的 Docker Desktop Linux 引擎。使用本机上下文，避免设置 `DOCKER_HOST`、`COMPOSE_FILE`、`COMPOSE_PROJECT_NAME` 或 `COMPOSE_PROFILES` 覆盖默认行为。默认项目名为 `patientreplica-quickstart`，同一台机器的多个检出目录会共用这个项目名。请勿与其他副本同时执行启动、停机或迁移。首次构建需访问 Docker Hub、GHCR、PyPI、npm 和 Debian 官方仓库。

从项目根目录执行以下命令。

```sh
docker compose up -d --build
docker compose ps -a
```

首次启动会先由 `seed` 生成各服务的随机凭据和独立签名密钥。MySQL 健康后，`prepare` 核对公钥和数据库版本，仅对该项目的全新空库运行 Alembic 迁移。API 启动时创建本地管理员。两个准备服务正常完成后显示 `Exited (0)`。其余十个服务应处于 `healthy` 状态。前端使用容器内 Node.js 24 和 pnpm 11.25.0 构建，Nginx 同源转发 `/api/`。只发布本机回环端口 8080，浏览器使用 [localhost:8080](http://localhost:8080/login)，请勿替换主机名或端口。

根目录 Compose 构建前端时，默认将 `VITE_ODS_RETRY_FAILED_ROWS`、`VITE_ODS_RESCAN`、`VITE_ODS_VOID_FILE` 和 `VITE_ODS_VOID_BATCH` 设为 `true`，无需手动设置。失败行重试和重新扫描需要 `ods.reprocess`，文件和批次作废需要 `ods.void`。开关不会授予账号权限，也不会自动执行操作。

如需单独关闭整批作废，可在项目根目录的本地 `.env` 中设置 `VITE_ODS_VOID_BATCH=false`，再执行 `docker compose up -d --build web`。如终端已设置同名变量，终端值优先。删除覆盖值并重新构建即可恢复默认。仅重启容器不会改变已构建的页面。不要将开发 Mock 接入镜像。核对代理支持下文的整包大小后再验证大文件。

在私密终端执行一次以下命令，使用输出的密码、`zyx_admin` 和图形验证码登录。

```sh
docker compose run --rm --no-deps first-password
```

密码领取服务只在显式调用时启动。领取前，独立连接核实数据库中已提交的启用账号及其初始密码哈希。密码暂存于项目专属 Docker 卷，领取时先删除再输出。具有 Docker 管理权限的人可读取未领取的密码。请避免共享主机、重定向、终端录制和截图。领取中断可能导致密码无法取回。修改密码或停用账号后不能再用此命令恢复访问。

| 现象 | 处理 |
| --- | --- |
| 8080 已被占用 | 核对占用服务后释放该端口，或改用下方分开开发的方式。仅修改宿主端口会影响来源与 Cookie 校验 |
| `FIRST_PASSWORD_UNAVAILABLE` | 检查 API 和数据库是否健康、是否已领取。若已丢失，请联系数据库维护者。无需重复重启，重启不会补发 |
| `QUICKSTART_OUTDATED` | 已有库需要独立升级。先备份并核实版本、兼容性和迁移方案。PowerShell 的 `migrate` 针对另一个项目 |
| `QUICKSTART_NO_ADMIN` 或 `QUICKSTART_UNKNOWN` | 已迁移的库无账号、结构异常或初始化中断。保留卷并核对实际表、版本和账号，勿擅自补建或降级 |
| `QUICKSTART_CREDENTIALS` 或 `QUICKSTART_DATABASE` | 核对项目名、密钥卷、数据库卷和 MySQL 公钥是否来自同一套备份。不要单独重建凭据 |

用 `docker compose logs --tail 50 seed prepare api` 定位启动错误。只分享脱敏信息。运行 `docker compose down` 停止项目并保留卷。重建时使用原项目名、整套密钥卷和数据卷。不要在有数据的项目执行 `down -v`。此入口不替代生产部署。

### 文献出口与分页密钥

仅适用于根 Compose 快速启动。构建时从 Debian Bookworm 官方 HTTPS 仓库按发行版签名安装 nftables，实际版本见构建记录。启动后，`literature-egress` 单独联网，无宿主端口，只有 API 与它共享通信卷。仅在这个容器内建立出站规则，随后以 10001 身份运行。它没有数据库、登录或分页密钥卷。Docker 管理员及宿主机仍需可信。联机操作需遵守目标站点的使用条款。

**新装和日常使用**　按上方命令启动即可。检查 `docker compose ps -a` 里的 API、出口及日志消费者。出口就绪只表明本地通道可用。用有权限的账号在数据源管理中确认接收方，手动测试连接，在 15 分钟内启用。再用公开词查数量并查看列表。重启不触发外发或自动启用。网络不支持隔离时，登录和病种维护仍可用。文献请求不会切换到不受控的出口。

**自定义公网地址**　只支持符合现有 Europe PMC 查询和返回格式的 HTTPS 基址。无需维护站点白名单。如存在组织自用公网网段，在项目环境中给 `LITERATURE_PROTECTED_NETWORKS` 设置 JSON 格式 CIDR 数组，个人电脑无额外保护要求时保持默认 `[]`。变更后同步重建 API 与出口，验证拒绝样例并重新测试。DNS 如返回内网、保留或代理测试地址，应先核查实际网络解析。请勿关闭校验、强行放行或把密钥贴到配置文件中。

**已有安装**　先核对正在运行的 Compose 项目名、原配置文件顺序、服务镜像 ID、卷归属、数据库版本、数据源状态及未完成写入。使用原项目名和完整的配置链。旧实例引用历史构建目录时，单独追加覆盖文件，明确指向同一候选的 API 和出口镜像、专属网络、通信卷与密钥卷。通过 `config` 在私有终端确认合并结果，勿把展开的环境变量输出到共享日志。禁止以默认项目接管旧卷。

1. 确认已有文献表且迁移版本为 `20261224_01`。本次出口增量不改表。若尚未升级数据库，另按[后端迁移说明](../apps/backend/README.md#文献检索表升级)操作。
2. 先验证临时环境、匹配备份及恢复，再按授权停写，记录保留的镜像和卷。首装后端与出口目标可用 `docker compose build seed literature-egress` 构建。下列命令仅是默认项目示例。自定义实例须逐条带上原项目参数及完整文件链，并在切换前核对服务名与镜像。
3. 在已有依赖健康的前提下，先运行 `docker compose up -d --no-deps --no-build literature-egress`，确认就绪，再运行 `docker compose up -d --no-deps --no-build api`。检查 API 就绪、原账号访问、授权、原地址、日志消费及应用入口。正常后恢复写入。不得为切换出口重建 MySQL。
4. 出现异常先关闭新出口，保留日志与原卷。切回已记录的上一组配置和 API 镜像，按原项目仅重建受影响服务。核对原有入口和数据，保留已发生的审计。回退至旧版本后文献外发仍应关闭。

**密钥和恢复**　API 启动时只在文献专卷及关联标记都为空的情况下首次生成密钥。将 `literature-key` 和原 `api-keys` 作为一组随数据和其他凭据做私有备份，保留所有者与权限。通信卷 `literature-ipc` 只承载运行时套接字，不能从备份恢复旧套接字。丢失单卷、关联不匹配或中断时保持原件，排查 `PAGINATION_UNAVAILABLE`，从同一时点恢复两卷，再核对旧登录及分页。不要只删除标记或密钥。确需轮换时先停写、备份，另备空白分页卷与包含全部原登录材料且移除旧文献标记的配套副本，经授权后整组切换。新密钥使旧翻页凭据失效，需重新查首页。失败则整组回退。

## 本地开发

从 PatientReplica 根目录使用 PowerShell 7.7+ 和 Docker Desktop Linux 引擎。只使用本机 Docker 上下文，首次构建需要联网。以下命令使用独立项目 patientreplica-local，默认发布 127.0.0.1:8000。原来的 compose.dev.yaml、宿主机 Python 和已存在的数据库仍可单独使用。

```powershell
./deploy/start-local.ps1
./deploy/start-local.ps1 verify
```

首次下载请确认有 `apps/backend/uv.lock`、`deploy/start-local.ps1`、`apps/admin-web/pnpm-lock.yaml` 和 `packages/contracts/admin-api/openapi.json`。宿主机无需安装 Python、uv 或单独准备后端 .env。无缓存时需访问 Docker Hub（Python、MySQL、Redis、RabbitMQ）、GHCR（uv）、PyPI（后端依赖）和 npm 仓库（前端依赖）。使用本机 Docker Desktop Linux 上下文，取消终端中的 DOCKER_HOST 覆盖。

### 首次登录

启动脚本先构建镜像并等待 MySQL 8.4 就绪。只有确认开发库没有表和视图时，才要求提供初始密码并运行 Alembic 全部迁移。FastAPI 在启动钩子中创建唯一的启用账号 `zyx_admin`，姓名为“系统管理员”，本地测试手机号为 `13900000000`，邮箱和创建人为空。该号码会占用一个唯一值。Redis、RabbitMQ、API、三个 Celery Worker 和独立巡检均由 Compose 管理。第二条命令检查数据库、验证码、普通队列探针、各 Worker 与巡检健康状态及原件目录权限。

默认在终端隐藏输入初始密码。使用 8 至 128 个字符，至少包含 ASCII 大写、小写、数字、标点中的三类。自动化可提前在项目外的私有状态目录放置 `first-admin.password`，默认位置为 `$HOME/.patientreplica/patientreplica-local/first-admin.password`。也可在调用脚本的终端中用 `PR_LOCAL_ADMIN_PASSWORD_FILE` 指定私有文件绝对路径，优先于默认位置。使用单行 UTF-8 文本，仅允许当前用户读取，远离仓库、挂载目录和日志。使用后自行移除私密文件。不要把密码放进命令行、Compose、.env 或版本库。

密码文件请使用真实路径，脚本会拒绝链接路径以及密钥目录、部署目录或后端构建目录下的文件。非交互验证后也要清除测试终端中的 `PR_LOCAL_ADMIN_PASSWORD_FILE`。本地脚本通过标准输入交给临时容器校验并计算 Argon2id 哈希。API 通过 `LOCAL_ADMIN_REQUEST` 取得临时文件编号，每个启动请求只能尝试开户一次。脚本正常退出或报错时移除临时哈希。无需手工设置该编号。只在本机开发 Compose 上使用。生产和直接运行 Uvicorn 均无默认管理员。

前端另开终端，使用 Node.js 24 和 pnpm 11.25.0，从项目根目录执行以下命令。默认代理到本机 8000，无需设置前端 .env。

```powershell
Set-Location apps/admin-web
pnpm install --frozen-lockfile
pnpm api:check
pnpm dev --host 127.0.0.1 --port 5173 --strictPort
```

打开 [后台登录页](http://127.0.0.1:5173/login)，用初始账号、刚提供的密码和图形验证码登录。建议立即从右上角修改本人密码，重新登录后在“管理员管理”中新增账号。现阶段所有有效管理员都能开户，请仅使用隔离开发数据。

### 已有开发库和恢复

- 已有账号时普通启动不增改账号，不重置密码，禁用状态保持。丢失密码或全部账号被禁用时请联系数据库维护者，不能用初始化命令恢复。
- 旧版本库不会自动升级。先停止 API、Worker、巡检和其他写入，保留 MySQL，确认项目、卷、库名、版本和账号数，验证备份可恢复。下列步骤只适用于 `start-local.ps1` 管理的开发库。[根 Compose 快速启动](#根目录一键启动)和生产库各自使用独立配置，不能混用。
- **已有账号首次升级 RBAC** 会改变账号权限。普通 `migrate` 不传管理员 ID，必须走下方的显式升级步骤。仅指定的启用账号成为管理员，其他历史账号初始无角色。不得按账号顺序自动选择。
- **没有账号的旧库** 经核实迁移路径后，可在脚本已构建目标镜像并提示版本落后时运行 `./deploy/start-local.ps1 migrate`，不传管理员 ID。全新空库仍按首次启动流程处理。
- 已迁移到最新版本且管理员表完全为空时，普通启动提示 `init-admin`。核实目标库确实应初始化后，执行 `./deploy/start-local.ps1 init-admin`，按相同方式提供初始密码。该操作通过启动 FastAPI 完成开户，不支持已有账号的库。若开户失败，先检查实际账号及迁移结果，再决定是否重新授权。回退旧程序时保留表和账号，不降级或删除数据。
- 同一项目的启动、迁移和停机一次只运行一个。使用自定义 `-Project`、`-State` 或 `-Port` 时，每次操作均使用同一组参数。

#### 已有账号首次升级 RBAC

从项目根目录操作。以下示例沿用启动脚本的 Compose 配置，适用于启动提示版本落后、目标镜像已构建且 MySQL 公钥已核对的项目。确认没有其他窗口操作同一项目。先核对版本，默认项目使用空参数表，自定义项目须在 `$localArgs` 中填入原来的 Project、State 和 Port。

```powershell
$localArgs = @{}
& {
    . ./deploy/start-local.ps1 -Action status @localArgs
    Invoke-LocalStack run --rm --no-deps -T api alembic current
}
```

首次升级 RBAC 的起点是 `20261221_01`。更早的库先评估前序迁移。若停在 `20261222_01`，先核实结构迁移完成，再沿用原先批准的 ID。遇到未知版本、缺表或部分 DDL 已提交时保持停写，按[后端迁移说明](../apps/backend/README.md#rbac-首次迁移)核对和恢复，禁止强行标记版本或删除卷。

已完成 `20261222_02` 的数据库跳过下方首次指定管理员的步骤。按[文献检索表升级说明](../apps/backend/README.md#文献检索表升级)先停写、核验授权与备份，再使用目标镜像执行 `alembic upgrade head`、`alembic current` 和 `alembic check`。核对原有管理员、角色和授权不变，两张文献表与初始数据正确。失败时保留现场，按授权恢复或向前修复，禁止自动降级删表。

经授权确认一个已启用的现有账号后，在同一 PowerShell 会话中执行。账号 ID 由迁移程序再次校验。

```powershell
& {
    if ($null -eq $localArgs) { throw '请先核对原项目和当前版本' }
    . ./deploy/start-local.ps1 -Action status @localArgs
    $adminId = Read-Host '已确认的启用账号 ID'
    if ($adminId -notmatch '^[1-9][0-9]{0,18}$') { throw '账号 ID 必须为正整数' }
    Invoke-LocalStack run --rm --no-deps -T api alembic -x "rbac_admin_id=$adminId" upgrade head
    Invoke-LocalStack run --rm --no-deps -T api alembic current
    Invoke-LocalStack run --rm --no-deps -T api alembic check
}
```

确认版本为目标镜像的 head，本次为 `20261224_01`。首次升级 RBAC 须核对账号总数未变且仅指定账号取得管理员身份。核对文献表和授权后再运行 `./deploy/start-local.ps1 up @localArgs`。验证管理员登录和普通账号权限。确认日志 Worker 已兼容后再开放病种写入，避免混版编辑角色授权。失败时保持停写，先核对版本、表结构和账号状态，勿用旧版服务接入已升级的库。

### 日常运行

- 端口占用时先停本机 API，或给各命令附加 `-Port 18000`，同步调整前端代理地址。切换端口前先 down。Compose 状态中 API 发布端口显示在 mysql 行，实际指向共享网络空间内的 Uvicorn。通过 [数据库就绪接口](http://127.0.0.1:8000/api/v1/health/ready) 检查。
- API、Redis 在开发环境借用 mysql 的网络空间，沿用本地 Redis 和 MySQL 公钥固定的回环限制。没有向主机发布 MySQL、Redis、RabbitMQ 端口。重建 mysql 时先停止整组再启动，保留卷。
- 脚本首次在用户目录 `.patientreplica/patientreplica-local` 创建随机开发凭据、独立 JWT 密钥及 MySQL 公钥记录。妥善保护该目录，不能与其他项目共用。若公钥变化，先检查 Docker 项目与原卷，再核实新库来源；只在确实重置开发库后重新固定公钥。凭据丢失应恢复匹配备份。启动不会更改原有 .env。
- 开发镜像名随项目名变化。API 使用只读源码挂载和 Uvicorn 重载。保存已有 Python 文件通常自动生效。只新增模块未触发重载时可重新启动 API。修改 Worker 源码运行 `./deploy/start-local.ps1 restart-worker`。修改锁文件、Dockerfile 或迁移脚本后重新运行启动命令。更新依赖沿用后端 uv.lock。
- `./deploy/start-local.ps1 status` 查看容器，`./deploy/start-local.ps1 probe` 仅投递探针并打印 ID，`./deploy/start-local.ps1 logs` 查看近期日志，`./deploy/start-local.ps1 down` 停机并保留卷。不要公开环境变量、密钥或完整 Compose 展开结果。
- RabbitMQ 使用固定主机名和独立持久卷，未启用管理插件。首次创建 Broker 时初始化账号，之后修改环境变量不会自动更新卷内密码。使用 JSON 消息，无结果存储或 Beat。各 Worker 和巡检均不挂载 API 签名密钥。开发日志 Worker、ODS Worker 与巡检使用 mysql 网络空间和本地公钥固定。restart-worker 同时重启三个 Worker 和巡检。

## 本地 ODS 验证

1. 确认使用本次开发项目、独立 MySQL、Redis、RabbitMQ 和虚构资料。数据库须包含 Alembic `20261221_01`。不同数据库不可复用同一消息队列。三个 Worker 分别只消费 `backend`、`operation_logs`、`ods_imports`。日志和健康探针不能代替实际登录、导入与读回。
2. 项目专属 `ods-originals` 卷挂载到 `/var/lib/patient-replica/ods`。Linux 空卷首次挂载继承镜像目录的 UID 10001 和 0700 权限。API 可写，ODS Worker 同 UID 只读，巡检无此挂载。原件目录必须支持同卷硬链接。若已有库缺原卷或权限不符，停止受理并核对匹配备份，不要把同名新空卷当成恢复。重建须保留原件、数据库、Broker 和凭据卷。

   `start-local.ps1` 的库状态检查和根 Compose 的 `prepare` 会在启动 API、ODS Worker 和巡检前核对已登记原件，包括已作废文件。准备进程降权后只读检查路径、普通文件类型、可读性和大小，随文件数增长，不遍历工作簿内容。遇到 `ODS_STORAGE_UNAVAILABLE` 时保持停写，核实库与原件卷对应关系和备份摘要，接回正确的卷后重试启动。不要重传、清空记录或重置任务。消费时仍须校验内容摘要。

3. 从 5173 的真实代理或 8080 登录，确认 live、ready、在线 API 契约和存储。用虚构机构上传有效 .xlsx。API 限制整个 multipart 请求体 256 MiB（268435456 字节），字段、分隔符和文件共同计入，超限返回 413。202 只代表受理。按回执核对任务终态、工作表、记录、字典、操作日志与原件摘要，保卷重建后再读回。
4. `ods-recovery` 独立巡检已纳管的等待任务与租约过期的执行任务。健康检查只读最近一次健康扫描标记，超过 90 秒不更新时探针失败。检查日志中的 ods_recovery_scan、ods_recovery_scan_failed 和任务投递次数。Broker 断开时 HTTP 存活和数据库就绪语义不变，恢复后等待自动补投，勿重复上传或手工重发。停写后先检查在途任务再做恢复，保留历史和原件。不要用会实际投递的 `--once` 做健康探针。

## 生产镜像和单机 Compose

### 前端托管与同源访问

在构建机准备 Node.js 24 和 pnpm 11.25.0，从项目根目录执行以下命令。默认同源部署时保持 `VITE_API_BASE_URL` 为空，构建环境不放入任何客户端可见的密钥。

```sh
cd apps/admin-web
pnpm install --frozen-lockfile
pnpm api:check
pnpm build
cd ../..
```

将 `apps/admin-web/dist/` 的内容发布到站点根目录。由外部 Web 服务器提供静态文件和 HTTPS，优先将 `/api/` 请求原样转发到本机 API 发布端口（默认 `127.0.0.1:8000`），保留 `/api/v1` 前缀。仅对前端页面路由回退到 `index.html`，避免 API 错误被替换成 HTML。`ADMIN_API_TARGET` 只用于 Vite 开发和预览，生产转发由服务器配置。

将对外 HTTPS 来源加入 API 的 `TRUSTED_ORIGINS`。发布后直接打开并刷新 `/login` 和 `/health`，确认页面可用、同源 `/api/v1/health/ready` 返回 JSON，再用隔离账号检查登录和退出。生产环境没有默认管理员。代理信任边界和外部服务要求见下文。

### 后端镜像与配置

从项目根构建带版本标签的镜像，使用与目标架构匹配的 Linux 引擎。生产机预先通过受控方式加载镜像，或者从私有仓库拉取同一版本。示例不推送任何镜像。

```sh
docker build -t patient-replica-backend:1.0.0 apps/backend
```

生产使用 compose.backend.yaml 叠加 compose.prod.yaml，管理 api、worker、operation-log-worker 和 rabbitmq。生产 MySQL 和 Redis 由外部提供，须已有可验证的 TLS 连接和备份策略。这里不创建生产数据库和缓存。容器须能通过 DNS 访问对应主机，不能使用宿主机回环地址。不要使用开发公钥固定模式。只给 API 发布本机端口，入口由服务器反向代理终止 HTTPS。镜像默认不信任转发头，代理部署前应按后端 README 核实来源限制、真实 IP 和限流策略。

在服务器项目外准备仅部署用户可读的 /etc/patient-replica/compose.env，设置下列值。

| 变量 | 内容 |
| --- | --- |
| BACKEND_IMAGE | 版本镜像名或仓库摘要，API 与 Worker 共用 |
| PR_BROKER_PASSWORD | 独立随机长密码，建议 32 字节随机数的十六进制文本 |
| PR_API_ENV | 只含 API 设置的环境文件绝对路径 |
| PR_KEY_DIR | JWT 密钥专用目录的绝对路径，容器 UID 10001 需有只读权限 |
| PR_TRUSTED_PROXY_IP | Uvicorn 实际看到的唯一可信代理对端 IP，须实测，拒绝通配符和网段 |
| API_PORT | 可选，默认 8000 |
| PR_LOG_MYSQL_HOST、PR_LOG_MYSQL_PORT | 与 API 同库的外部 MySQL DNS 名和端口（默认 3306），证书和主机名须通过系统信任链验证 |
| PR_LOG_MYSQL_DATABASE、PR_LOG_MYSQL_USER、PR_LOG_MYSQL_PASSWORD | 同一管理库，专用写入账号仅授予 operation_logs 的 INSERT 权限，不向日志 Worker 传递 API 环境文件或 JWT 密钥 |

日志上线前在受控部署配置中补齐上述变量。`20261218_01` 是引入操作日志表的版本，后续 `20261218_02` 增加医疗机构，`20261218_03` 增加 ODS 表。部署时以目标镜像的 Alembic `head` 为准。核对目标库、版本、备份和停写安排后，由有迁移权限的账号完成升级，再授权日志账号写入，依次启动日志 Worker 和发布方。保留原表、队列和兼容消费者直至积压清空。生产不能用开发公钥固定，也不能依赖本地回环端口。

生产 Compose 显式覆盖镜像启动命令。仅在其他调用方无法绕过代理、无法共用该受信源地址时启用。若 Docker 端口映射把所有本机进程都显示为网关，须先隔离访问或限制服务端口仅允许代理进程连接，再核实对端 IP。代理应拒绝未知 Host，保留验证后的外部 Host，清除传入的 Forwarded 和 X-Forwarded-*，用实际 TLS 协议和客户端地址覆盖 X-Forwarded-Proto 和 X-Forwarded-For，不追加外部提供的地址。上线前确认 HTTPS 同源 Referer 可用、两名客户端按各自地址限流、伪造头无效。开发和镜像默认入口仍禁用代理头。

API 环境文件按 [后端配置](../apps/backend/.env.example) 和 [认证说明](../apps/backend/README.md) 填写完整 MySQL、rediss://、独立验证码和限流密钥、HTTPS 可信来源、签名和 CSRF 配置。设置 APP_ENV=production，JWT_PRIVATE_KEY_PATH 和 JWT_PUBLIC_KEYS 的文件路径指向 /run/keys 内的文件。避免把密钥放到构建上下文中。RabbitMQ 仅限同机受控 Compose 网络，默认 AMQP 不跨主机使用。

```sh
dc() {
  docker compose --env-file /etc/patient-replica/compose.env \
    -f deploy/compose.backend.yaml -f deploy/compose.prod.yaml "$@"
}
dc config --quiet
dc run --rm --no-deps api alembic current
```

停写并确认目标库、备份可恢复、迁移权限和账号数。按[首次迁移要求](../apps/backend/README.md#rbac-首次迁移)选择一条路径，命令失败立即停止。

- 已有账号首次升级 RBAC 时，先将 `RBAC_ADMIN_ID` 设置为经确认的一个启用账号 ID，执行 `dc run --rm --no-deps api alembic -x "rbac_admin_id=${RBAC_ADMIN_ID:?请先确认管理员ID}" upgrade head`。核对账号数和管理员身份，勿自动选人。
- 空库或已完成 RBAC 初始化且仍有后续迁移时，执行 `dc run --rm --no-deps api alembic upgrade head`。全新库还需按授权完成首个管理员初始化。

用 `dc run --rm --no-deps api alembic current` 和 `dc run --rm --no-deps api alembic check` 验证版本和结构，确认账号权限符合预期后再启动。

```sh
dc up -d --wait
curl -fsS http://127.0.0.1:8000/api/v1/health/ready
dc exec -T api python -c 'from app.workers.celery_app import probe; print(probe.delay().id)'
dc logs --tail 50 worker
```

确认 Worker 日志出现同一 ID 的 succeeded。升级前保留上一镜像及配置，检查任务兼容性和待处理消息。回退时仅在原版本兼容当前库表和消息的前提下恢复上一镜像配置，再运行 dc up -d --wait 和就绪、探针检查。数据库不兼容时先走独立恢复流程，禁止直接删除卷或自动降级。

## 操作日志故障处理

每个 API 进程有 128 个待发名额和 1 个发布线程。发布最多两次，连接、读写和确认各设 2 秒超时，退出时最多等待 3 秒。发布失败、队列满或确认前进程退出会丢失事件。用 operation_log_unavailable 的 stage 和关联 ID 定位，不要重做业务。原生启动无需 Broker，若要记录，请在进程环境设置 PR_BROKER_PASSWORD、PR_BROKER_HOST（rabbitmq 或 127.0.0.1）和 PR_BROKER_PORT（默认 5672），使用同一受控 Broker 及连接同一业务库的日志 Worker。默认本机 Compose 不发布 Broker 端口。

operation_logs 为持久化 quorum 队列，单机保留单节点故障风险。Worker 每条消息独立开启和释放异步数据库引擎和事务，单次尝试限 10 秒。数据库异常按 1、3、6 秒退避，耗尽或校验失败拒绝消息。异常终止前未确认的投递由 Broker 恢复，投递失败上限为 4。按 operation_log_retry、operation_log_dead 和队列深度检查。可运行 dc exec -T rabbitmq rabbitmqctl list_queues name messages_ready messages_unacknowledged，只看数量，不打印消息体。检查故障期间的业务量与落库量，不能从 request_id 恢复原消息。

死信进入 operation_logs.dead，不自动重放或清理。运维先恢复库、权限与版本，核对来源，受控读取死信并按 Event 校验，使用 publisher.publish 发布原事件，确认后再确认原死信。保留 event_id 和原发生时间，禁止直接执行死信中的任务、记录载荷或重新提交业务请求。无效消息隔离处理。死信转移、磁盘损坏及单节点丢失不提供零丢失保证。
