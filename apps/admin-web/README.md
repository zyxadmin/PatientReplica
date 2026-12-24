# PatientReplica 管理前端

管理前端提供公开的系统状态页、登录与账户操作、操作日志、管理员管理、医疗机构和原始数据管理页面。首次运行建议从[项目快速启动](../../README.md#快速启动)开始。前端验收环境为 Windows x64、PowerShell 7、Node.js 24.24.0、pnpm 11.25.0。

## 启动

根目录 [Compose](../../compose.yaml) 已包含前端。在项目根目录执行 `docker compose up -d --build`，访问 [localhost:8080/login](http://localhost:8080/login)，首次密码见[快速启动](../../README.md#快速启动)。[前端镜像](Dockerfile) 从项目根目录选取构建文件，在容器内按锁文件安装依赖、从共享契约生成类型并检查、执行类型检查和构建，再由 Nginx 提供静态页面和同源 API 转发。不会写回宿主机生成类型。修改源码后重新构建。

### 使用 Vite 热更新

以下两个终端均从 PatientReplica 根目录开始。联调时统一使用 `http://127.0.0.1:5173`，以便浏览器携带本地开发 Cookie。

**终端一，准备后端。** 已有后端运行在本机 8000 端口时跳过此步。首次使用本地容器时，按[部署说明](../../deploy/README.md#本地开发)准备 PowerShell 7.7+ 和 Docker Desktop，再执行以下命令。

```powershell
./deploy/start-local.ps1
./deploy/start-local.ps1 verify
```

也可按[后端说明](../backend/README.md)第 1 至 3 节运行本机 Python 服务。此方式需自行配置隔离 MySQL、Redis、JWT、CSRF 和可信来源，并准备已启用的测试账号。两种后端入口默认占用同一端口，选择其中一种即可。

**终端二，启动前端。** 准备 Node.js 24 和 pnpm 11.25.0，安装依赖并核对生成类型。

```powershell
Set-Location apps/admin-web
node -v
pnpm -v
pnpm install --frozen-lockfile
pnpm api:check
pnpm dev --host 127.0.0.1 --port 5173 --strictPort
```

打开[系统状态](http://127.0.0.1:5173/health)可匿名检查服务。从[登录页](http://127.0.0.1:5173/login)使用隔离测试账号登录，成功后进入[操作日志](http://127.0.0.1:5173/operation-logs)。已登录访问根路径或登录页时也进入操作日志，未登录访问根路径时进入登录页。

首次安装需要访问 npm 仓库，pnpm 存储和下载缓存位于本目录的 `.pnpm-store` 和 `.cache`。Windows x64 使用 @parcel/watcher 的预编译包，无需执行源码编译脚本。用 Ctrl+C 停止 Vite 或原生 Uvicorn。容器方式请在项目根目录运行 `./deploy/start-local.ps1 down` 停机并保留卷。

### 手动联调

在“管理员管理”页面点击“新增账号”。右上角账户菜单可修改本人密码或退出登录。初始密码仅在创建成功时展示，复制将写入系统剪贴板。请勿把真实凭据写入测试、日志和截图。开户或改密超时后先核实结果，勿重复提交。

登录后从导航进入[管理员管理](http://127.0.0.1:5173/admin-users)。使用隔离测试账号，核对列表、创建人选项和详情的 GET 请求。测试数据应包含禁用账号、空邮箱和不同页的账号。手机号和邮箱完整显示，避免记录请求参数、响应正文或真实联系方式。

- 用户名和姓名支持部分匹配，手机号和邮箱需完整输入。创建人可搜索用户名或姓名，点“加载更多”或按 Page Down 翻页。创建日期按浏览器本地时区包含起止两天，结束参数转换为次日零点。
- 点击“查询”应用条件。点击用户名或创建时间表头排序。翻页使用上次提交的条件，关闭详情保留当前页及输入。重置恢复每页 10 条、创建时间倒序。离开或刷新页面后重新开始查询。
- 会话失效应返回登录页。系统状态页仍可匿名使用。

在浏览器网络面板查看以下两个 GET。进入页面、直接刷新或点击“重新检查”均各发一次。核对页面和响应体的请求 ID 与响应头 X-Request-ID 一致。耗时为浏览器测量的请求往返时间，单位为毫秒。检查时间按浏览器本地时区显示。

| 地址                   | 预期                                                                                           |
| ---------------------- | ---------------------------------------------------------------------------------------------- |
| `/api/v1/health/live`  | HTTP 200，服务运行正常                                                                         |
| `/api/v1/health/ready` | 独立开发库可查询时为 200。未配置或不可用时为 503 和 DATABASE_UNAVAILABLE，页面显示数据库未就绪 |

后端未启动、代理返回错误或请求超时会显示检查失败。核对服务与地址后重新检查。页面不会自动重试，也不会回退到模拟数据。

### 环境与构建

默认使用同源路径。可在启动前通过当前终端环境变量或本目录的 `.env.local` 覆盖[示例](.env.example)中的选项，终端变量优先，修改后重启。地址不带 `/api/v1`，禁止包含密钥。

- `ADMIN_API_TARGET` 指定 Vite 开发与预览代理目标，默认为 `http://127.0.0.1:8000`。保留完整的 `/api/` 路径。
- `VITE_API_BASE_URL` 留空时请求同源。明确使用其他源时须由服务端允许跨域。该值进入客户端构建，修改后重新构建。
- `VITE_ODS_MOCK` 默认关闭。仅开发模式下设为 `true` 才启用[原始数据预览](#原始数据管理)，登录仍连接真实后端。
- `pnpm dev` 使用 development 模式。执行 `pnpm build` 以 production 模式生成 `dist/`，用 `pnpm preview --host 127.0.0.1 --port 4173 --strictPort` 验证 [构建预览](http://127.0.0.1:4173/health)。正式托管需单独配置同源 API 转发和前端历史路由回退到 index.html，预览服务器仅用于本机验证。

## 原始数据管理

有效管理员从「数据中心 → 原始数据管理」进入 `/ods`。导入批次、导入异常及其详情沿用当前登录会话。机构筛选包含历史机构。声明日期按相交筛选，上传日期按北京时间包含首尾两日。工作表内按原行号定位，宽表每次可选 32 列，可切换列组或按原列号、字段名搜索。点击单元格查看完整原文。

**构建开关。** [根目录 Compose](../../deploy/README.md#根目录一键启动) 默认开启下列四项，仍按账号权限和数据状态显示可用操作。独立运行 Vite 或单独构建前端 Dockerfile 时四项默认关闭，确认服务和数据库就绪后可在启动或构建前按需设为 `true`。

**重新导入。** 文件详情仅显示一个入口。服务端建议补录失败行时使用 `VITE_ODS_RETRY_FAILED_ROWS`，建议整文件重扫时使用 `VITE_ODS_RESCAN`。未开启对应能力时不会改用另一种方式。受理后可在文件详情查看进度和历史。提交结果未知时先核对历史，避免重复提交。

**作废。** 文件详情的「作废文件」和批次详情的「整批作废」分别由 `VITE_ODS_VOID_FILE` 和 `VITE_ODS_VOID_BATCH` 控制。操作前确认服务版本支持作废且存储目录可用。仅凭接口摘要无法判断服务是否就绪。

作废前填写原因并核对范围。等待或导入中的文件不能作废。整批仅处理当前有效文件，有任何目标未结束时整批暂停。作废不可撤销，文件退出有效统计，原件、历史任务、数据行和异常仍保留。可用新批次重新上传相同内容。结果不确定时先「重新核对」，只查询状态，确认后才能重新操作。

**真实接口。** 默认请求后端。根目录 Compose 没有配置原件存储，已登录且通过参数校验的正常查询会返回 `503 ODS_NOT_READY`。上传返回 202 仅表示受理。工作表、原始行和导入异常查询依赖隔离环境中实际完成的导入。详见[后端 ODS 隔离受理](../backend/README.md#ods-隔离受理)。

**开发预览。** 停止已有的 Vite 进程，在 `apps/admin-web` 目录另开 PowerShell 终端运行以下命令。登录仍使用隔离测试账号，关闭该终端即可清除本次临时开关。

```powershell
$env:VITE_ODS_MOCK = 'true'
pnpm dev --host 127.0.0.1 --port 5173 --strictPort
```

页面顶部会显示「开发预览」。此时 ODS 查询、机构选择和上传在浏览器内模拟。仅使用虚构文件。新上传仅支持 .xlsx，历史 XLS 仍可查看。开发预览停用重新导入。预览按机构和 SHA-256 查重，拒绝空文件和不支持的后缀。只保存内存中的元数据，不解析或持久化 Excel，新的模拟任务保持等待中。刷新页面或退出登录后恢复初始样例。

如要演练作废和重传，可在独立开发预览进程同时设置 `VITE_ODS_MOCK=true` 和 `VITE_ODS_MOCK_VOID=true`。仅此组合下，新上传的虚构任务会立即显示「无数据」以便作废，预置的运行中批次仍禁止作废。请只填写虚构原因。关闭该进程即可结束演练。

隔离浏览器测试要求端口 5178 空闲。在仅供测试的终端将 `ODS5A_PREVIEW` 分别设为 `0` 和 `1`，各执行一次 `pnpm test:e2e --config playwright.ods5a.config.ts --timeout=150000`。前者由测试拦截接口，后者使用开发预览。第四片回归继续使用默认 Playwright 配置。

关闭模拟后需重启开发服务器，接口不可用会明确提示。生产构建排除模拟模块。Playwright 测试使用独立的请求拦截，运行时请保持此变量未设置或为 `false`。不要使用真实患者资料测试。

## 接口与目录

- `src/router` 懒加载公开页面，`src/layouts` 提供外框。Pinia 中的布局状态包括侧栏折叠、主题和未读标记。仅明暗偏好保存在当前站点的 localStorage（`patient-replica.admin.theme`），默认亮色。通知与帮助暂为图标占位，将 `useLayoutStore().hasUnread` 设为 true 即可显示未读红点。
- `src/stores/useAuthStore.ts` 在内存中管理用户信息、CSRF 和到期时间。刷新后通过当前身份接口恢复，固定有效期不续期。仅非敏感的头像代号保存在 sessionStorage，退出时清理。`src/api/auth.ts` 使用同源代理，由浏览器携带 HttpOnly Cookie。
- `src/views/health` 维护探测结果和取消句柄，离开页面时中止请求。`src/api/health.ts` 按路径引用生成类型并验证数据。`src/utils/request.ts` 管理 Axios、10 秒超时、安全错误和请求标识。健康检查无需登录。
- `src/styles/tokens.css` 定义设计变量和本地字体栈。`index.scss` 在组件库样式之后加载全局样式和 `element-plus.scss` 主题。
- 由主窗口更新唯一契约 `../../packages/contracts/admin-api/openapi.json`。比对 SHA-256 后运行以下命令，仅生成前端类型。不得手改 `src/types/generated/openapi.ts`。输入摘要变化时停止同步并联系主窗口。

```powershell
Get-FileHash ../../packages/contracts/admin-api/openapi.json
pnpm api:generate
pnpm api:check
Get-FileHash ../../packages/contracts/admin-api/openapi.json
pnpm typecheck
```

## 检查

在 apps/admin-web 中执行。停止本项目已有的 Vite 开发进程，确保测试端口 5178 可用。浏览器测试使用 Playwright 拦截健康、认证、操作日志和管理员查询请求，真实联调另按上文进行。

```powershell
pnpm lint
pnpm format:check
pnpm typecheck
pnpm api:check
pnpm test:unit
pnpm build
# 本机已安装 Edge 时
$env:PW_CHANNEL = 'msedge'
pnpm test:e2e
```

没有 Edge 时，可在未设置 PW_CHANNEL 的终端使用 Playwright 配套 Chromium。

```powershell
$env:PLAYWRIGHT_BROWSERS_PATH = "$PWD\.cache\browsers"
pnpm exec playwright install chromium
pnpm test:e2e
```
