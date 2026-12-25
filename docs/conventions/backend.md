# 管理后端开发规范

适用目录 `apps/backend/`。与[后端入口](../../apps/backend/AGENTS.md)配合使用。路由和返回值的公共约定集中在[接口规范](api.md)。

## 技术选型与目录

| 职责 | 默认技术 |
| --- | --- |
| 语言与项目管理 | Python 3.12、uv，依赖声明在 `pyproject.toml`，用 `uv.lock` 复现环境 |
| HTTP 与校验 | FastAPI、Pydantic 2、pydantic-settings |
| ODS 上传与 Excel | 使用 python-multipart 在鉴权后流式解析上传表单。OpenPyXL 用于后续 .xlsx 读取验证，Polars 用于表格处理验证，均由后端 uv.lock 固定。受理阶段只保存上传字节，禁止据此认定工作簿已解析或自动转换原始值。 |
| 容器与异步任务 | [部署说明](../../deploy/README.md)。API、Celery Worker 共用同版本非 root 镜像。RabbitMQ 仅用于任务投递，公共入口为 `app/workers/celery_app.py`，业务任务归对应模块。HTTP 启动与契约导出不依赖 Broker 在线。 |
| 数据访问 | MySQL、asyncmy、SQLAlchemy 2.0 异步模式、Alembic |
| 管理账号 | `app/modules/admin_users/identity.py` 统一规范化登录名、姓名、手机号和邮箱。email-validator 仅检查地址格式，不查询 DNS |
| 密码处理 | `app/core/security.py` 使用 argon2-cffi 生成与验证 Argon2id 密码哈希。在异步请求中用有界工作线程执行，避免持有写事务等待哈希计算 |
| 身份认证 | `app/modules/auth/tokens.py` 通过 PyJWT 固定使用 RS256，验签仅接受本地受信密钥。HttpOnly Cookie 传递 JWT，固定 8 小时。受保护业务另核对 MySQL 账号状态和密码版本，写请求校验可信来源与绑定当前凭证的 CSRF 令牌 |
| 验证码与限流 | Pillow 使用随包字体绘制 PNG。通过 redis-py 异步客户端写入短期挑战标识、答案摘要及固定窗口计数，Lua 原子消费和计数。Redis 不存登录会话或黑名单 |
| 工程质量 | Ruff 检查与格式化、mypy、pytest |
| 日志 | Python logging，统一结构化输出 |

初始化时明确支持的环境与启动入口，锁定验证过的依赖组合。安装、修改环境与外部操作遵守个人规则。添加依赖前先核对标准库和已有实现。

按业务模块聚合代码。以下为相对后端根的目标位置，按实际需求建立，`patient` 只作示例。

```text
app/
├── main.py                   应用构造、路由注册、生命周期
├── api/
│   ├── router.py             聚合模块路由与版本前缀
│   └── dependencies.py       请求级资源、身份与服务装配
├── core/
│   ├── config.py             配置校验
│   ├── logging.py            日志与追踪
│   ├── security.py           认证基础能力
│   └── exceptions.py         异常与 HTTP 映射
├── db/
│   ├── base.py               ORM 基类与元数据
│   ├── mysql.py              引擎与连接池
│   └── session.py            会话工厂及释放
├── modules/patient/
│   ├── router.py
│   ├── schema.py
│   ├── service.py
│   ├── repository.py
│   └── model.py
├── common/                   已有消费者的响应、分页等通用定义
└── integrations/             外部服务客户端与协议适配
migrations/                   Alembic 版本与环境
scripts/export_openapi.py     契约导出入口
tests/{unit,integration,api}/ 分层测试
```

项目根还可包含 `alembic.ini`、`.env.example`、`pyproject.toml`、`uv.lock`。保持应用构造可供测试及契约导出复用。导入模块时禁止发起业务请求或连接真实数据源。

## 职责与调用

依赖方向为 Router → Service → Repository → Model / Database。Schema 在 HTTP 边界校验输入和限制输出。小模块可用函数实现职责，无实际消费者时不为每层增加接口和基类。

| 位置 | 负责 | 避免 |
| --- | --- | --- |
| Router | 路由、依赖注入、调用用例、声明响应模型与状态码 | 查询数据库、决定业务规则、直接暴露 ORM |
| Schema | 字段类型、格式、边界、跨字段输入约束、响应白名单 | 查库、代替资源权限检查 |
| Service | 权限与业务规则、编排、事务、明确返回数据 | 依赖原始 HTTP Request、拼接 SQL |
| Repository | 有范围限制的查询、写入、加载策略 | 自行提交、决定业务权限策略、返回 HTTP 错误 |
| Model | 表、字段类型、约束、索引与关系 | 混入请求协议、复用为公开响应 |

### 新增一个用例

1. 从需求和业务契约确定操作者、数据范围、成功与失败条件。检查已有公共能力以及类似操作的一致性。
2. 依[验证与交付](#验证与交付)确定测试顺序。声明稳定的 `operation_id`、请求与响应模型，遵守[数据表示](api.md#数据表示)。
3. 在 Service 计算允许的操作与范围。查询、更新、计数都要带入范围，避免先取出全部记录再用 Python 过滤。
4. 在同一业务事务内检查条件、写入与验证约束。响应显式构造或用受限的读取模型转换。路由只负责协议层。
5. 跨模块通过已约定的服务或查询接口调用。禁止循环导入、跨模块随意更改表、为同一规则维护两套实现。

### 类型与命名

- 文件、函数、变量使用 `snake_case`，类用 PascalCase，常量用 `UPPER_SNAKE_CASE`。例：`PatientService`、`PatientRepository`、`get_patient_detail`。
- 请求区分 `PatientCreate`、`PatientUpdate`，输出区分 `PatientSummary`、`PatientDetail`。创建和更新仅接受可写字段，用户身份、所属范围等由可信上下文确定。
- 公共函数和异步依赖注明参数和返回类型。用明确联合类型表示可空。对外部未验证数据先解析，不能用 `Any` 或草率的 cast 绕过校验。
- 新建写入模型默认拒绝未知字段，兼容旧调用时明确例外。PATCH 使用 `model_dump(exclude_unset=True)` 保留未传与显式清空的差别。
- 用 docstring 说明非显然的副作用、事务归属和单位。导入分组和格式由 Ruff 统一管理，避免重复说明语句本身。

```python
from pydantic import BaseModel, ConfigDict, Field


class PatientCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)


class PatientDetail(BaseModel):
    id: int
    name: str
```

上例仅演示输入与输出分离。字段长度与 ID 类型需由实际合同确定。新增响应字段需核对目标用户是否应当看到。

## 数据访问与演进

### 会话与事务

- 在应用生命周期内管理引擎及连接池，退出时释放。用 `async_sessionmaker` 建立工厂，每个请求或独立并发任务有自己的 `AsyncSession`，不可跨并发任务共享。
- Service 的最外层业务用例控制事务开始、提交与回滚。请求依赖若已开启事务，明确复用或调整边界，禁止在已有事务中盲目再次 `begin()`。
- Repository 接收本次会话，可按需 `flush()` 获取生成值，不擅自 commit。多次写入失败时回滚整个业务单元，不捕获后假装成功。
- 在需要数据的生命周期内显式加载关系，避免序列化时触发异步隐式查询。后台任务取得必要标识后自行打开会话，不能复用结束的请求资源。

下例展示事务归属，假设调用处已校验业务权限，`sessions` 是会话工厂，`repo` 已按实际项目定义。

```python
async def create_record(
    sessions: async_sessionmaker[AsyncSession],
    repo: PatientRepository,
    command: PatientCreate,
    scope: AccessScope,
) -> PatientDetail:
    async with sessions.begin() as session:
        row = await repo.add(session, command, scope)
        await session.flush()
        result = PatientDetail(id=row.id, name=row.name)
    return result
```

### 查询与约束

- 使用 SQLAlchemy 2.0 的 `select()` 等表达式及绑定参数。必要的原生 SQL 也绑定值，动态列和排序方向用允许列表。
- 对查询范围、唯一性、空值、精度、时区、字符集及排序规则作显式决定。表名、列名用小写下划线，索引和约束使用可追踪名称。
- 唯一性与并发写入不能只依赖先查后写。按实际冲突场景考虑唯一约束、条件更新、版本检查或恰当的锁，测试冲突分支。
- 根据真实筛选和排序设计索引，关注慢查询、执行计划与 N+1。列表投影必要列，批量任务分批读取。分页总数和结果范围必须一致。
- 对外部服务调用设置超时。避免长期持有数据库事务等待远端响应。跨系统写入明确提交顺序、失败恢复和去重条件。

### 迁移与回退

1. 通过 Alembic 管理结构演进，检查模型已注册到迁移元数据。禁止用应用启动时自动建表替代正式迁移。
2. 检查生成的差异、基线版本、空值与默认值、索引锁表成本、既有数据兼容和并行迁移分支。重命名须检查是否被误判为删列重建。
3. 在隔离环境验证从受支持旧版本升级及新库初始化。涉及数据转换时核对前后样本、数量、约束、失败恢复和重入行为。
4. 说明可逆范围。无法无损降级时记录恢复前提和前进修复方案，不能假设数据库 DDL 可以整体回滚。真实迁移、破坏性操作按风险与授权执行。

### 扩展其他数据库

账号持久化使用 MySQL，验证码及限流只使用临时 Redis。Redis 故障时取图返回 503，数据库就绪检查保持原有语义。新增存储先说明数据归属、读写路径、延迟要求、事务保证和失效处理。连接配置、池、生命周期、健康检查、迁移和集成测试分别维护。业务层通过具体能力使用存储，不假设多库共享事务。禁止预建未使用的驱动、缓存层或万能 Repository。

## 运行与边界

根 Compose 的文献请求统一经 LiteratureGateway 进入专用 Unix 套接字。API 保留账号权限、限频、版本复核与业务解析，出口独占目的地址复核、DNS 和 HTTPS 传输。两端使用同一版本和保护网段。不得在隔离失败时回退到 API 直连。独立镜像目标 `literature-egress` 额外依赖 Debian 的 nftables。仅该容器的启动进程安装并回读规则，降权后提供服务，禁止访问业务凭据和数据库网络。运行、备份和回退见[文献出口与分页密钥](../../deploy/README.md#文献出口与分页密钥)。

ODS 受理在隔离环境显式配置 `ODS_STORAGE_ROOT` 后开放。该目录必须为私有持久目录，支持同卷硬链接，使用服务端随机文件名和数据库相对路径。文件系统与 MySQL 各有提交边界，只有核实回滚后才可移除本次发布的原件。提交结果不明时保留原件并按上传者和幂等键核实。配置与恢复条件见[后端 ODS 说明](../../apps/backend/README.md#ods-隔离受理)。真实接入前须验证 API 与 Worker 对同一原件的可见性及摘要，确认任务消费与恢复可用。

### 配置与异步任务

- pydantic-settings 统一校验环境、数据库地址、服务入口和超时。必需配置缺失时给出字段级提示，避免打印原值。`.env.example` 仅放示意值。
- FastAPI 依赖承担会话、调用身份和服务装配，避免模块级可变请求状态。异步请求路径使用异步 I/O，阻塞工作按性质隔离，有界执行。
- 后台任务说明任务标识、状态、超时、取消、失败恢复和重试条件。非幂等操作禁止盲目重试。需要持久化或跨进程恢复时明确设计，避免默默依赖进程内任务。
- 与外部服务的请求、响应和错误转换集中在 `integrations/`。对外发送患者数据前确认允许的字段和目标，使用最少必要信息。未授权时使用虚构数据验证。

### 鉴权、异常与日志

- 先验证身份，再按操作、对象和字段验证权限。列表、详情、数量、导出、关联查询及批量写入使用一致的限制，防止通过其他入口旁路。
- 用具名业务异常表达不可见、状态冲突等条件，在公共处理器映射到[失败与追踪](api.md#失败与追踪)。仅将已识别的约束冲突转为业务错误，未知故障保留内部诊断。
- 结构化日志按需记录 `timestamp`、`level`、`request_id`、`module`、`operation`、`duration_ms` 和结果。追踪标识贯穿入口、服务调用和失败响应。
- 禁止直接输出令牌、Cookie、数据库连接串、原始患者标识、病历或完整请求响应。异常栈、SQL 参数、截图和测试报告也须检查。诊断与业务审计按用途区分。

## 验证与交付

| 测试 | 应覆盖的行为 |
| --- | --- |
| 单元 | 业务不变量、字段边界、状态变化、失败副作用、权限分支 |
| 集成 | 真实 MySQL 行为、事务回滚、唯一性、并发、迁移、分页范围 |
| HTTP | 路由和依赖、状态码、响应过滤、422、认证和授权、请求标识 |
| 契约 | 注册路由与导出一致、生成物无漂移、实际响应符合声明 |

- 普通任务按风险确定验证范围。缺陷先从受影响入口取得可信失败。受保护切片按外层规则先审查真实测试与运行证据，用户批准具体基线和实现后才编写生产逻辑。
- 测试使用隔离环境与虚构数据，核实目标库后再写入。不要用 SQLite 或 Mock 结论替代实际 MySQL 方言、事务或迁移验证。fixture 限定自有数据，清理不得波及其他窗口。
- 改动接口后主动执行[契约导出与检查](api.md#后端导出)。未生成、未实测、仅通过模拟或未完成独立审查时分别说明。

以下为初始化后在后端根目录采用的检查入口，按环境和影响范围执行，先核实对应配置与目标。

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy app
uv run pytest
```

交接时列出实际命令、环境、验证范围、契约摘要、数据迁移影响、未验证项及前端可用的联调条件。移交步骤见[项目窗口交接](../../AGENTS.md#窗口交接)。
