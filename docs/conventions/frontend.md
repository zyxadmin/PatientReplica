# 管理前端开发规范

适用目录 `apps/admin-web/`。从[前端入口](../../apps/admin-web/AGENTS.md)按任务选读。控件外观统一查[视觉规范](frontend-style-guide.md)，传输约定统一查[接口规范](api.md)。

## 工具与目录

| 领域 | 项目选型 |
| --- | --- |
| 应用与构建 | Vue 3、TypeScript 严格模式、Vite、pnpm |
| UI 与样式 | Element Plus、SCSS、CSS 自定义属性 |
| 路由与状态 | Vue Router、Pinia |
| 数据访问 | Axios、openapi-typescript |
| 可视化 | ECharts，首次有实际图表需求时再安装 |
| 静态检查 | ESLint、Prettier、vue-tsc |
| 测试 | Vitest、Playwright |

使用 pnpm 统一管理依赖与锁文件，不混用包管理器。初始化时记录实际 Node 和 pnpm 版本、启动入口及构建模式。新增依赖先检查现有实现、维护成本、包体与实际使用范围。引入新的核心技术须核对授权并更新本表。

推荐目录按需创建，单页专用资源就近放置。

```text
src/
├── api/                     按资源组织请求函数
├── assets/                  图片、图标与获准的本地字体
├── components/              已有跨页面用途的公共组件
├── composables/             可复用的组合式逻辑
├── constants/               稳定常量、显示映射
├── directives/              需要直接处理 DOM 的通用行为
├── layouts/                 导航、顶栏与内容框架
├── router/                  路由与守卫
├── stores/                  Pinia 共享状态
├── styles/                  设计变量、主题与全局样式入口
├── types/
│   ├── generated/openapi.ts 自动生成，只读
│   └── business/            前端展示模型与业务类型
├── utils/request.ts         公共 HTTP 客户端
├── views/patient/
│   ├── index.vue            页面入口示例
│   ├── components/          当前模块专用组件
│   └── composables/         当前模块专用逻辑
├── App.vue
└── main.ts
tests/                       单元与端到端测试
```

根目录按需提供 `package.json`、`pnpm-lock.yaml`、`tsconfig.json`、`vite.config.ts` 和无密钥的 `.env.example`。示例中的患者模块不代表已确认业务范围。

### 命名与类型

| 对象 | 示例与规则 |
| --- | --- |
| 页面、路由片段 | `patient-management/index.vue`，多词目录用 kebab-case |
| 组件、类型 | `PatientForm.vue`、`PatientDetail`，PascalCase |
| 函数、变量 | `getPatientList`、`patientList`，camelCase |
| 布尔值 | `isLoading`、`hasAccess`、`canEdit` |
| 常量 | `DEFAULT_PAGE_SIZE`，仅用于稳定常量 |
| Composable、Store | `usePatientList.ts`、`useUserStore` |

- 明确 props、事件、公开函数与异步结果的类型。外部未知数据使用 `unknown` 并收窄。禁止用随意断言、`any` 或关闭严格检查来掩盖错误。
- 生成类型反映静态约定。对不可信输入、缓存恢复和未知错误结构执行必要的运行时检查。显示模型可映射日期和枚举，保持原始传输语义可追溯。

## 页面与组件

使用 Composition API 和 `<script setup lang="ts">`。页面协调路由、数据、权限与业务动作，组件接收显式输入并通过事件输出。按职责、复用和测试边界拆分，不按固定行数切割。

```vue
<template>
  <el-button type="primary" :loading="saving" :disabled="!canSave" @click="emit('save')">
    保存
  </el-button>
</template>

<script setup lang="ts">
defineProps<{ saving: boolean; canSave: boolean }>()
const emit = defineEmits<{ save: [] }>()
</script>
```

示例展示类型与事件约定。普通按钮直接使用 Element Plus，无须为了改名再包一层。

- 不直接修改 props 或父级对象。双向绑定明确值类型和更新事件，表单编辑独立草稿，取消时原记录保持不变。
- 计算值用 computed，涉及外部副作用的同步才用 watch。避免深层侦听整张表单造成重复请求。
- 复用有状态逻辑时用 Composable，纯数据转换用普通函数。清理计时器、监听器、订阅、图表实例和未完成的请求。
- 样式优先使用主题和公共布局，局部差异用 `<style scoped lang="scss">`。弹层挂载位置与作用域单独验证。

### 路由与状态归属

| 数据 | 位置 |
| --- | --- |
| 账号摘要、当前权限、跨路由应用配置 | Pinia，退出或切换身份时清理 |
| 可分享且不敏感的筛选、分页 | 路由查询参数，转换并校验后使用 |
| 当前列表、勾选项、表单草稿、弹窗状态 | 页面或专用 Composable |
| 请求层状态和取消句柄 | 发起请求的作用域，按实例隔离 |

- 路由按模块组织，按需懒加载。明确标题、菜单归属、访问前提与直接访问时的处理。区分加载用户权限、未登录、明确拒绝和页面不存在。
- 菜单、路由与操作按钮使用同一权限语义。前端隐藏控件不能替代后端授权。切换身份后清理旧数据和未完成请求。
- 禁止将患者信息、访问凭据或病历内容放进 URL、持久化 Store、埋点或控制台。环境变量中进入浏览器构建产物的值均按公开数据处理。

### 列表、表单与弹层

1. 列表区分输入中的筛选条件与已提交条件。查询或改变每页数量回到第 1 页，重置同时清理排序、勾选等关联状态。
2. 同时发起多次搜索时取消旧请求或用序号丢弃旧结果，仅最新请求能结束本轮加载。分页、排序与后端字段对应，删除末条记录后重新确认当前页。
3. 区分首次加载、刷新、无记录、无匹配、无权限和失败，保留可恢复的输入。网络失败不得渲染为正常空列表。
4. 表单先做输入校验，服务端字段错误回到对应控件。提交期间防重，失败保留用户输入。明确空值、清空与未修改语义。
5. 弹窗和抽屉打开时初始化，切换记录时避免旧请求覆盖。关闭前处理未保存变更，关闭后清理校验和异步状态，焦点回到发起位置。
6. 写入确认后更新对应记录或刷新列表。写入成功但刷新失败时仅重试查询，避免重复写入。不可逆操作说明对象与后果，按确认过的交互执行。

## 请求与类型

调用方向为页面或 Composable → `src/api/<resource>.ts` → `src/utils/request.ts` → 管理后端。页面不直接使用 Axios。新增接口先按[前端同步](api.md#前端同步)核对契约与生成类型。

### 请求层约定

- 统一 Axios 实例从环境配置获取服务源地址。推荐 `baseURL` 只含源地址或代理挂载点，业务路径沿用契约中的完整 `/api/v1/...`，禁止重复拼接版本前缀。
- 统一处理超时、取消、授权信息、请求标识、失效登录与安全错误提示。请求凭据只发送至预定服务。禁止对写入操作无条件重试。
- 普通 JSON 请求方法 `request.get<T>()` 中的 `T` 表示**完整成功响应体**。公共层去除 Axios 响应外壳，返回 `Promise<T>`。资源函数负责按需返回业务 `data`。204、文件和流使用单独约定。
- 失败统一为带 HTTP 状态、业务码、可展示消息、请求标识和可选字段错误的对象。取消不弹错误。全局与页面明确提示归属，避免双重通知。
- 接口类型直接从 `paths`、`operations` 或 `components` 索引。传输字段保持 `snake_case`。禁止手写另一份同名接口模型或修改生成文件来兼容错误响应。

假设契约包含对应 GET 操作及 200 JSON 响应，资源函数可按以下方式绑定参数与结果。`@` 须由构建工具和 TS 同步映射至 `src`。

```typescript
import { request } from '@/utils/request'
import type { paths } from '@/types/generated/openapi'

type ListOperation = paths['/api/v1/patients']['get']
type Query = NonNullable<ListOperation['parameters']['query']>
type ListResponse = ListOperation['responses'][200]['content']['application/json']

export async function getPatientList(params: Query, signal?: AbortSignal) {
  const body = await request.get<ListResponse>('/api/v1/patients', { params, signal })
  return body.data
}
```

调用方直接读取返回结果的 `items` 和 `total`。数值或日期格式化只改变展示内容，保留原始值用于排序、比较和后续提交。

### Mock 与真实联调

- 仅使用已确认的契约和虚构数据。Mock 覆盖有结果、空列表、参数错误、权限失败、超时和冲突等相关场景，区分启用环境，禁止在生产构建静默兜底。
- 缺少操作、字段或权限语义时，指出受阻的页面、期望场景和具体差异，交主窗口处理。无接口依赖的布局和交互可继续。
- 切换到真实后端时确认关闭 Mock，核对网络请求、查询参数、响应状态、权限及实际副作用。仅模拟通过不得标记已联调。

## 验证与交付

初始化时提供下列 pnpm 脚本。检查实际 `package.json` 与可用环境后按影响范围运行，记录缺失命令或未验证部分。

| 入口 | 验证目标 |
| --- | --- |
| `pnpm lint`、`pnpm format:check` | ESLint 与 Prettier 只读检查 |
| `pnpm typecheck` | vue-tsc 检查 TS 与 Vue 模板 |
| `pnpm api:check` | 对照当前 OpenAPI 检查生成类型 |
| `pnpm test:unit` | Vitest，转换、状态、组件事件、请求竞态和失败恢复 |
| `pnpm build` | Vite 生产构建及必要资源 |
| `pnpm test:e2e` | Playwright，从实际页面执行关键流程 |

- 修改样式或交互后按[视觉验收](frontend-style-guide.md#视觉验收)验证。对用户动作检查可见反馈与实际结果，覆盖真实入口、直接刷新和相关异常。
- 端到端写入测试先核实环境、账号和数据归属。使用隔离数据，不得以真实患者资料构造样本或截图。
- 回传受影响路径、契约摘要、实际执行的检查、测试环境、已验证结果、限制与待协调项。详见[交回主窗口](../../apps/admin-web/AGENTS.md#交回主窗口)。
