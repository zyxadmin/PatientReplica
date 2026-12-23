import type { Page, Route } from '@playwright/test'
import { test, expect } from './auth-api'
import type { components } from '../../src/types/generated/openapi'

type Schema = components['schemas']
const root = '/api/v1/operation-logs'
const create = {
  module: 'admin_users',
  module_name: '管理员管理',
  action: 'admin_users.create',
  name: '创建管理员',
}
const update = {
  module: 'medical_institutions',
  module_name: '医疗机构',
  action: 'medical_institutions.update',
  name: '编辑医疗机构',
}
const voidFile = {
  module: 'ods',
  module_name: '原始数据管理',
  action: 'ods.void_file',
  name: '作废文件',
}
const created = { id: '137', username: 'sample_staff', real_name: '示例管理员' }
const refusal = { error_code: 'USERNAME_CONFLICT', error_message: '账号资料已被使用' }
const institution = { id: '88', institution_code: 'MI000088', institution_name: '示例医院' }
function ok(route: Route, data: unknown) {
  return route.fulfill({
    json: { code: 'SUCCESS', message: '请求成功', request_id: 'transport_test', data },
  })
}
test.beforeEach(async ({ api }) => {
  api.signedIn = true
})
async function openLog(
  page: Page,
  definition: Schema['OperationDefinition'],
  success: boolean,
  details: unknown,
  context: { institution?: Schema['LogDetail']['institution']; account?: unknown } = {},
) {
  const row = {
    id: '910',
    operator_id: '87',
    operator_name: '示例操作员',
    created_at: '2026-12-19T06:00:00Z',
    ip_address: null,
    module: definition.module,
    action: definition.action,
    success,
  } satisfies Schema['LogRow']
  await page.route('**/api/v1/admin-users/options**', (r) =>
    ok(r, { items: [], total: 0, page: 1, page_size: 10 }),
  )
  await page.route('**' + root + '**', (r) => {
    const url = new URL(r.request().url())
    expect(r.request().method()).toBe('GET')
    if (url.pathname === root + '/definitions') return ok(r, [definition])
    if (url.pathname === root + '/summary')
      return ok(r, {
        snapshot_id: row.id,
        updated_at: row.created_at,
        total: 1,
        success_count: Number(success),
        failure_count: Number(!success),
        top_modules: [{ module: row.module, module_name: definition.module_name, count: 1 }],
        recent_operators: [],
      } satisfies Schema['LogSummary'])
    if (url.pathname === root)
      return ok(r, {
        items: [row],
        total: 1,
        page: 1,
        page_size: 10,
        snapshot_id: row.id,
      } satisfies Schema['LogPage'])
    expect(url.pathname).toBe(root + '/' + row.id)
    return ok(r, { ...row, request_id: 'audit_example', details, ...context })
  })
  await page.goto('/operation-logs')
  await expect(page.getByRole('table')).toContainText(success ? '成功' : '失败')
  await page.getByRole('button', { name: '详情', exact: true }).click()
  return page.getByRole('dialog', { name: '操作详情' })
}
for (const { definition, details } of [
  { definition: create, details: refusal },
  {
    definition: update,
    details: { error_code: 'INSTITUTION_NAME_CONFLICT', error_message: '医疗机构名称已存在' },
  },
  {
    definition: voidFile,
    details: { error_code: 'ODS_ACTIVE_TASK', error_message: '存在等待或运行中的导入任务' },
  },
  { definition: create, details: null },
] satisfies {
  definition: Schema['OperationDefinition']
  details: Schema['FailureDetail'] | null
}[]) {
  test(
    '请求成功，日志失败 ' + definition.name + ' ' + (details ? '新记录' : '历史记录'),
    async ({ page }, info) => {
      if (definition === voidFile) {
        await page.setViewportSize({ width: 390, height: 844 })
      }
      const dialog = await openLog(
        page,
        definition,
        false,
        details,
        definition === update ? { institution } : {},
      )
      await expect(
        dialog.getByText(details?.error_message ?? '未记录失败原因', { exact: true }),
      ).toBeVisible()
      await expect(dialog.getByText('失败', { exact: true })).toBeVisible()
      for (const label of [definition.name, definition.module_name, '示例操作员', 'audit_example'])
        await expect(dialog).toContainText(label)
      await expect(dialog).not.toContainText(
        /新管理员信息|新账号信息|新管理员姓名|新账号姓名|请求成功|服务响应异常|error_code/,
      )
      if (details) {
        await expect(dialog).not.toContainText('未记录失败原因')
        expect(await dialog.evaluate((el) => el.outerHTML)).not.toContain(details.error_code)
      }
      if (definition === update)
        for (const field of Object.values(institution)) await expect(dialog).toContainText(field)
      await page.screenshot({ path: info.outputPath('log-detail.png'), animations: 'disabled' })
    },
  )
}
for (const [definition, details] of [
  [create, created],
  [voidFile, null],
] as const) {
  test('保留成功详情 ' + definition.name, async ({ page }) => {
    const dialog = await openLog(page, definition, true, details)
    await expect(dialog.getByText('成功', { exact: true })).toBeVisible()
    await expect(dialog).toContainText('audit_example')
    await expect(dialog).not.toContainText('失败原因')
    if (details)
      for (const field of Object.values(details)) await expect(dialog).toContainText(field)
    else await expect(dialog).not.toContainText(/新管理员信息|新账号信息/)
  })
}
for (const [name, success, details] of [
  ['缺少错误码', false, { error_message: refusal.error_message }],
  ['缺少原因', false, { error_code: refusal.error_code }],
  ['非字符串错误码', false, { ...refusal, error_code: 409 }],
  ['非字符串原因', false, { ...refusal, error_message: 409 }],
  ['附带额外字段', false, { ...refusal, debug: 'hidden_sample' }],
  ['失败冒用成功快照', false, created],
  ['成功携带失败原因', true, refusal],
  ['失败与成功快照混合', false, { ...created, ...refusal }],
  ['成功与失败原因混合', true, { ...created, ...refusal }],
  ['缺少详情字段', false, undefined],
] as const) {
  test('非法详情拒绝渲染并允许重试 ' + name, async ({ page }) => {
    const dialog = await openLog(page, create, success, details)
    await expect(dialog.getByRole('alert')).toContainText('服务响应异常')
    await expect(dialog).not.toContainText(
      /账号资料已被使用|USERNAME_CONFLICT|hidden_sample|新管理员信息|新账号信息|sample_staff|未记录失败原因/,
    )
    await expect(dialog.getByRole('button', { name: '重试' })).toBeEnabled()
  })
}
test('非开户成功不能携带开户快照', async ({ page }) => {
  const dialog = await openLog(page, voidFile, true, created)
  await expect(dialog.getByRole('alert')).toContainText('服务响应异常')
  await expect(dialog).not.toContainText(/新管理员信息|新账号信息|sample_staff/)
})

const accountEdit = { ...create, action: 'admin_users.update', name: '编辑账号' }
for (const [action, name, account, label, value] of [
  [
    'admin_users.update',
    '编辑账号',
    { id: '137', changed_fields: ['real_name', 'phone', 'email'], is_admin: null, status: null },
    '修改字段',
    '真实姓名、手机号、邮箱',
  ],
  ['admin_users.grant_admin', '授予管理员身份', { id: '137', is_admin: true }, '管理员身份', '是'],
  [
    'admin_users.revoke_admin',
    '撤销管理员身份',
    { id: '137', is_admin: false },
    '管理员身份',
    '否',
  ],
  ['admin_users.enable', '启用账号', { id: '137', status: 1 }, '账号状态', '启用'],
  ['admin_users.disable', '停用账号', { id: '137', status: 0 }, '账号状态', '停用'],
] satisfies [string, string, Schema['AccountChange'], string, string][]) {
  test('账号快照 ' + action, async ({ page }, info) => {
    const reads: string[] = []
    page.on('request', (r) => {
      if (/^\/api\/v1\/admin-users\/\d+$/.test(new URL(r.url()).pathname)) reads.push(r.url())
    })
    const dialog = await openLog(page, { ...create, action, name }, true, null, { account })
    await expect(dialog).toContainText(name)
    await expect(dialog.getByText('被操作账号 ID', { exact: true })).toBeVisible()
    await expect(dialog.getByText('137', { exact: true })).toBeVisible()
    const section = dialog.locator('section').filter({ hasText: '被操作账号 ID' })
    await expect(section.locator('dt')).toHaveText(['被操作账号 ID', label])
    await expect(section.locator('dd')).toHaveText(['137', value])
    await expect(dialog).not.toContainText(/无额外业务详情|新账号信息|real_name|phone|email/)
    expect(reads).toEqual([])
    if (action === 'admin_users.update')
      await page.screenshot({ path: info.outputPath('account-change.png'), animations: 'disabled' })
  })
}
for (const [label, context] of [
  ['缺失', {}],
  ['空值', { account: null }],
] as const) {
  test('历史账号日志 ' + label, async ({ page }) => {
    const dialog = await openLog(page, accountEdit, true, null, context)
    await expect(dialog).toContainText('本次操作无额外业务详情')
    await expect(dialog).not.toContainText(/被操作账号 ID|账号状态|管理员身份|修改字段/)
  })
}
for (const [action, name, details, account] of [
  ['admin_users.disable', '停用账号', null, { id: '11', status: 0 }],
  ['admin_users.update', '编辑账号', refusal, { id: '11', changed_fields: ['phone'] }],
  ['admin_users.grant_admin', '授予管理员身份', refusal, { id: '11', is_admin: true }],
] satisfies [string, string, typeof refusal | null, Schema['AccountChange']][]) {
  test('失败账号快照仅展示对象和原因 ' + action, async ({ page }) => {
    const dialog = await openLog(page, { ...create, action, name }, false, details, { account })
    await expect(dialog).toContainText(details?.error_message ?? '未记录失败原因')
    const section = dialog.locator('section').filter({ hasText: '被操作账号 ID' })
    await expect(section.locator('dd').first()).toHaveText('11')
    await expect(section).not.toContainText(/账号状态|停用|修改字段|手机号|管理员身份|账号变更/)
    await expect(section.locator('dt')).toHaveText(['被操作账号 ID'])
    await expect(section.locator('dd')).toHaveText(['11'])
  })
}
test('编辑账号失败保留失败原因，不推断变更', async ({ page }) => {
  const dialog = await openLog(page, accountEdit, false, refusal, { account: null })
  await expect(dialog).toContainText(refusal.error_message)
  await expect(dialog).not.toContainText(/被操作账号 ID|无额外业务详情|新账号信息/)
})
for (const [name, account] of [
  ['无效 ID', { id: '0' }],
  ['修改字段非数组', { id: '137', changed_fields: 'phone' }],
  ['未知修改字段', { id: '137', changed_fields: ['password'] }],
  ['身份非布尔值', { id: '137', is_admin: 0 }],
  ['账号状态越界', { id: '137', status: 2 }],
  ['状态非数字', { id: '137', status: '0' }],
  ['额外字段', { id: '137', phone: 'hidden_sample' }],
] as const) {
  test('非法账号快照 ' + name, async ({ page }) => {
    const dialog = await openLog(page, accountEdit, true, null, { account })
    await expect(dialog.getByRole('alert')).toContainText('服务响应异常')
    await expect(dialog.getByRole('button', { name: '重试' })).toBeEnabled()
    await expect(dialog).not.toContainText(/hidden_sample|被操作账号 ID|无额外业务详情/)
  })
}
