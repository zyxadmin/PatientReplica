import { test, expect, adminLeaves } from './auth-api'
import { btn, box, directory, dept, role, ok, tree, unit, job } from './directory-api'
import type { Page } from '@playwright/test'
for (const [path, name, id] of [
  ['/departments', '部门', dept],
  ['/roles', '角色', role],
] as const) {
  test(name + '普通用户直达及菜单均拒绝', async ({ page, api }) => {
    const s = await directory(page, api)
    api.reply.set('GET /api/v1/admin-users/me/permissions', (r) =>
      ok(r, { is_admin: false, permissions: [] }),
    )
    await page.goto(path)
    await expect(page).toHaveURL(/\/access$/)
    await expect(page.getByRole('link', { name: /部门管理|角色管理/ })).toHaveCount(0)
    await expect(page.getByRole('button', { name: '系统管理' })).toHaveCount(0)
    expect(s.reads).toEqual([])
  })
  test(name + '创建、刷新列表、编辑、启停恢复和带版本删除', async ({ page, api }) => {
    const s = await directory(page, api)
    await page.goto('/health')
    await page.getByRole('button', { name: '系统管理' }).click()
    const link = page.getByRole('link', { name: name + '管理' })
    await expect(link).toBeVisible()
    await link.click()
    await expect(page).toHaveURL(new RegExp(path + '$'))
    await expect(page.getByRole('table')).toContainText(name === '部门' ? '数据部' : '分析员')
    expect(s.reads).toContain(path + '?page=1&page_size=20')
    const d = page.getByRole('dialog')
    await btn(page, '新增' + name).click()
    await expect(d).toBeVisible()
    await expect
      .poll(() =>
        d.evaluate((el) => {
          const rect = el.getBoundingClientRect()
          return Math.max(
            Math.abs(rect.left + rect.right - innerWidth),
            Math.abs(rect.top + rect.bottom - innerHeight),
          )
        }),
      )
      .toBeLessThan(3)
    if (name === '角色') {
      await d.getByRole('combobox', { name: '所属部门' }).press('Enter')
      await page.getByRole('option', { name: '数据部' }).click()
    }
    await d.getByLabel(name + '名称').fill('新建' + name)
    await btn(d, '保存').click()
    await expect(page.getByRole('table')).toContainText('新建' + name)
    expect(s.writes).toEqual([
      {
        method: 'POST',
        path,
        body: {
          name: '新建' + name,
          status: 1,
          description: null,
          ...(name === '角色' ? { department_id: dept, permission_codes: [] } : {}),
        },
      },
    ])
    const row = page.getByRole('row').filter({ hasText: name === '部门' ? '数据部' : '分析员' })
    const detail = btn(row, '详情')
    await expect(detail.locator('svg')).toBeVisible()
    await expect(detail).toHaveCSS('border-radius', '6px')
    if (name === '角色') {
      await expect(btn(row, '查看成员')).toHaveClass(/is-link/)
    }
    await detail.click()
    await btn(d, '编辑').click()
    if (name === '角色') await expect(d.getByRole('combobox', { name: '所属部门' })).toHaveCount(0)
    await d.getByLabel(name + '名称').fill('改名')
    await btn(d, '保存').click()
    for (const action of ['停用', '启用', '删除']) {
      await btn(d, action).click()
      await expect(d).toContainText('改名')
      await btn(d, '取消').click()
      await btn(d, action).click()
      await btn(d, '确认' + action).click()
    }
    await expect(d).toHaveCount(0)
    await expect(page.getByRole('table')).not.toContainText('改名')
    expect(s.writes.slice(1)).toEqual([
      ...[
        { version: 4, name: '改名' },
        { version: 5, status: 0 },
        { version: 6, status: 1 },
      ].map((body) => ({ method: 'PATCH', path: path + '/' + id, body })),
      { method: 'DELETE', path: path + '/' + id + '?version=7', body: null },
    ])
  })
  test(name + '占用不可删除', async ({ page, api }) => {
    const s = await directory(page, api)
    s.occupied = true
    s.reject = [409, name === '部门' ? 'DEPARTMENT_IN_USE' : 'ROLE_IN_USE']
    await page.goto(path)
    await expect(btn(page, '详情')).toBeVisible()
    await btn(page, '详情').click()
    const d = page.getByRole('dialog')
    if (name === '部门') {
      await expect(btn(d, '删除')).toBeDisabled()
      expect(s.writes).toHaveLength(0)
    } else {
      await btn(d, '删除').click()
      await btn(d, '确认删除').click()
      await expect(d.getByRole('alert')).toContainText(/占用|成员/)
      expect(s.writes).toHaveLength(1)
    }
    await expect(page.getByRole('table')).toContainText(name === '部门' ? '数据部' : '分析员')
  })
}
async function openRole(page: Page) {
  await page.goto('/roles')
  await expect(btn(page, '详情')).toBeVisible()
  await btn(page, '详情').click()
  return page.getByRole('dialog')
}
test('授权补依赖、半选、取消连带、清理失效项、共享版本、显式全选与撤销', async ({
  page,
  api,
}, info) => {
  const s = await directory(page, api)
  const d = await openRole(page)
  await expect(d).toContainText('ods.old')
  await btn(d, '编辑').click()
  await d.getByLabel('角色名称').fill('质控员')
  await btn(d, '保存').click()
  await btn(d, '配置权限').click()
  await expect(d).toContainText(/清理/)
  await box(d, '编辑机构').check()
  await expect(box(d, '查看机构')).toBeChecked()
  await expect(box(d, '医疗机构')).toHaveJSProperty('indeterminate', true)
  await box(d, '上传文件').check()
  await expect(box(d, '查看概况')).toBeChecked()
  await page.screenshot({ path: info.outputPath('tree.png') })
  await box(d, '查看概况').click()
  await expect(d).toContainText(/连带|同时取消/)
  await btn(d, '保留权限').click()
  await expect(box(d, '上传文件')).toBeChecked()
  await box(d, '查看概况').click()
  await btn(d, '确认取消').click()
  await expect(box(d, '上传文件')).not.toBeChecked()
  await box(d, '医疗机构').check()
  await box(d, '原始数据管理').check()
  await expect(box(d, '数据中心')).toBeChecked()
  await btn(d, '保存授权').click()
  await expect(btn(d, '配置权限')).toBeVisible()
  await expect(d).not.toContainText('ods.old')
  const path = '/roles/' + role + '/permissions'
  expect(s.writes[1]).toEqual({
    method: 'PUT',
    path,
    body: { version: 5, permission_codes: expect.arrayContaining(adminLeaves) },
  })
  expect(s.grants).toHaveLength(9)
  await btn(d, '配置权限').click()
  await btn(d, '全部撤销').click()
  await btn(d, '保存授权').click()
  await expect(btn(d, '配置权限')).toBeVisible()
  expect(s.writes[2]).toEqual({ method: 'PUT', path, body: { version: 6, permission_codes: [] } })
  await btn(d, '编辑').click()
  await d.getByLabel('角色名称').fill('复核员')
  await btn(d, '保存').click()
  await expect(btn(d, '编辑')).toBeVisible()
  expect(s.writes[3]?.body).toEqual({ version: 7, name: '复核员' })
})
test('权限树加载失败不允许误撤销，重试、冲突重读后重新选择', async ({ page, api }) => {
  const s = await directory(page, api)
  s.failTree = true
  s.grants = ['ods.view']
  const d = await openRole(page)
  await btn(d, '配置权限').click()
  await expect(btn(d, '重试')).toBeVisible()
  await expect(btn(d, '保存授权')).toBeDisabled()
  s.failTree = false
  await btn(d, '重试').click()
  await expect(box(d, '查看概况')).toBeChecked()
  await box(d, '作废').check()
  s.reject = [409, 'VERSION_CONFLICT']
  await btn(d, '保存授权').click()
  await expect(btn(d, '保存授权')).toBeDisabled()
  await expect(d.getByRole('alert')).toContainText(/重新加载/)
  s.roles[0]!.version = 19
  s.grants = ['medical_institutions.create']
  s.reject = undefined
  await btn(d, '重新加载').click()
  await btn(d, '配置权限').click()
  await expect(box(d, '作废')).not.toBeChecked()
  await expect(box(d, '新增机构')).toBeChecked()
  expect(s.writes).toHaveLength(1)
  await box(d, '查看机构').check()
  await btn(d, '保存授权').click()
  await expect(btn(d, '配置权限')).toBeVisible()
  expect(s.writes[1]?.body).toEqual({
    version: 19,
    permission_codes: expect.arrayContaining([
      'medical_institutions.create',
      'medical_institutions.view',
    ]),
  })
  expect(s.grants).toHaveLength(2)
})
test('授权拒绝后清理管理数据，禁止重放', async ({ page, api }) => {
  const s = await directory(page, api)
  const d = await openRole(page)
  await btn(d, '配置权限').click()
  await box(d, '新增机构').check()
  api.reply.set('GET /api/v1/admin-users/me/permissions', (r) =>
    ok(r, { is_admin: false, permissions: [] }),
  )
  s.reject = [403, 'AUTH_FORBIDDEN']
  await btn(d, '保存授权').click()
  await expect(page.getByRole('heading', { name: '暂无访问权限' })).toBeVisible()
  await expect(page.getByRole('link', { name: /部门管理|角色管理|管理员管理/ })).toHaveCount(0)
  await expect(page.locator('body')).not.toContainText('分析员')
  expect(s.writes).toHaveLength(1)
})
test('角色按部门和停用状态联合筛选，重置恢复全部', async ({ page, api }) => {
  const s = await directory(page, api)
  s.departments.push({ ...unit, id: '2', name: '研发部' })
  s.roles.push(
    { ...job, id: '21', name: '老岗位', status: 0 },
    { ...job, id: '22', department_id: '2', name: '外部岗', status: 0 },
  )
  await page.goto('/roles')
  const table = page.getByRole('table')
  await expect(table).toContainText('外部岗')
  for (const [name, option] of [
    ['所属部门', '数据部'],
    ['角色状态', '停用'],
  ] as const) {
    await page.getByRole('combobox', { name }).press('Enter')
    await page.getByRole('option', { name: option, exact: true }).click()
  }
  await btn(page, '查询').click()
  await expect(table.getByRole('button', { name: '详情' })).toHaveCount(1)
  await expect(table).toContainText('老岗位')
  const query = () =>
    Object.fromEntries(
      new URL(s.reads.filter((x) => x.startsWith('/roles?')).at(-1)!, 'http://127.0.0.1:5178')
        .searchParams,
    )
  expect(query()).toEqual({ page: '1', page_size: '20', status: '0', department_id: dept })
  await btn(page, '重置').click()
  await expect(table.getByRole('button', { name: '详情' })).toHaveCount(3)
  expect(query()).toEqual({ page: '1', page_size: '20' })
})
test('依赖取自服务端 requires，级联补齐并仅提交所选叶子', async ({ page, api }) => {
  const s = await directory(page, api)
  const variant = structuredClone(tree)
  variant[0]!.children[1]!.children[4]!.requires = ['ods.upload']
  await page.route('**/api/v1/permissions/tree', (r) => ok(r, variant))
  const d = await openRole(page)
  await btn(d, '配置权限').click()
  await box(d, '作废').check()
  await expect(box(d, '上传文件')).toBeChecked()
  await expect(box(d, '查看概况')).toBeChecked()
  await btn(d, '保存授权').click()
  await expect(btn(d, '配置权限')).toBeVisible()
  expect(s.grants.slice().sort()).toEqual(['ods.upload', 'ods.view', 'ods.void'])
})

test('三级树与导航顺序一致，回显半选、分支反选、折叠后全选保存九项', async ({
  page,
  api,
}, info) => {
  const s = await directory(page, api)
  s.invalid = []
  s.grants = ['medical_institutions.create', 'ods.view', 'ods.upload']
  await page.goto('/roles')
  await btn(page, '数据中心').click()
  await expect(page.getByRole('link', { name: /^(医疗机构|原始数据管理)$/ })).toHaveText([
    '医疗机构',
    '原始数据管理',
  ])
  await btn(page, '详情').click()
  const d = page.getByRole('dialog')
  await btn(d, '配置权限').click()
  const root = box(d, '数据中心'),
    medical = box(d, '医疗机构'),
    ods = box(d, '原始数据管理')
  const labels = [
    '数据中心',
    '医疗机构',
    '查看机构',
    '新增机构',
    '编辑机构',
    '变更机构状态',
    '原始数据管理',
    '查看概况',
    '查看原始数据',
    '上传文件',
    '重新处理',
    '作废',
  ]
  const boxes = d.getByRole('checkbox')
  await expect(boxes).toHaveCount(labels.length)
  for (const [index, label] of labels.entries())
    await expect(boxes.nth(index)).toHaveAccessibleName(label)
  for (const branch of [root, medical, ods])
    await expect(branch).toHaveJSProperty('indeterminate', true)
  await expect(box(d, '新增机构')).toBeChecked()
  await expect(box(d, '上传文件')).toBeChecked()
  await expect(box(d, '查看机构')).not.toBeChecked()
  await expect(d).toContainText('已选 3 / 9 项')
  await page.screenshot({ path: info.outputPath('partial.png'), animations: 'disabled' })
  await btn(d, '折叠医疗机构').click()
  await expect(box(d, '新增机构')).toBeHidden()
  await expect(box(d, '上传文件')).toBeVisible()
  await btn(d, '折叠数据中心').click()
  await expect(medical).toBeHidden()
  await expect(ods).toBeHidden()
  await expect(d).toContainText('已选 3 / 9 项')
  await btn(d, '展开数据中心').click()
  await btn(d, '展开医疗机构').click()
  await expect(box(d, '新增机构')).toBeChecked()
  await root.click()
  await expect(d).toContainText('已选 9 / 9 项')
  for (const label of labels) await expect(box(d, label)).toBeChecked()
  await ods.uncheck()
  await expect(d).toContainText('已选 4 / 9 项')
  await expect(medical).toBeChecked()
  await expect(root).toHaveJSProperty('indeterminate', true)
  await medical.uncheck()
  await expect(d).toContainText('已选 0 / 9 项')
  await expect(root).toHaveJSProperty('indeterminate', false)
  await ods.check()
  await expect(d).toContainText('已选 5 / 9 项')
  await expect(medical).not.toBeChecked()
  await root.click()
  await root.uncheck()
  await expect(d).toContainText('已选 0 / 9 项')
  await btn(d, '折叠数据中心').click()
  await root.check()
  await expect(d).toContainText('已选 9 / 9 项')
  await btn(d, '保存授权').click()
  await expect(btn(d, '配置权限')).toBeVisible()
  expect(s.writes).toEqual([
    {
      method: 'PUT',
      path: '/roles/' + role + '/permissions',
      body: { version: 4, permission_codes: expect.arrayContaining(adminLeaves) },
    },
  ])
  expect(s.grants.slice().sort()).toEqual(adminLeaves)
})
test('窄屏折叠模块，单独新增机构不补查看，保留完整授权提交', async ({ page, api }, info) => {
  const s = await directory(page, api)
  s.invalid = []
  await page.setViewportSize({ width: 390, height: 844 })
  const d = await openRole(page)
  await btn(d, '配置权限').click()
  await box(d, '新增机构').check()
  await expect(box(d, '查看机构')).not.toBeChecked()
  await btn(d, '折叠医疗机构').click()
  await expect(box(d, '查看机构')).toBeHidden()
  await expect(box(d, '医疗机构')).toHaveJSProperty('indeterminate', true)
  await expect(box(d, '数据中心')).toHaveJSProperty('indeterminate', true)
  await page.evaluate(() => document.documentElement.classList.add('dark'))
  await page.screenshot({ path: info.outputPath('mobile.png'), animations: 'disabled' })
  await btn(d, '保存授权').click()
  await expect(btn(d, '配置权限')).toBeVisible()
  expect(s.writes[0]?.body).toEqual({
    version: 4,
    permission_codes: ['medical_institutions.create'],
  })
})
test('多菜单按返回顺序独立选择，跨分支依赖需确认且可恢复', async ({ page, api }) => {
  const s = await directory(page, api)
  s.invalid = []
  const other = {
    key: 'extra',
    name: '示例中心',
    children: [
      {
        key: 'sample',
        name: '示例模块',
        children: [{ code: 'sample.read', name: '示例查看', requires: ['ods.upload'] }],
      },
    ],
  }
  await page.route('**/api/v1/permissions/tree', (r) => ok(r, [other, ...tree]))
  const d = await openRole(page)
  await btn(d, '配置权限').click()
  await expect(d.getByRole('checkbox').first()).toHaveAccessibleName('示例中心')
  await box(d, '示例中心').check()
  await expect(box(d, '示例模块')).toBeChecked()
  await expect(box(d, '查看概况')).toBeChecked()
  await expect(box(d, '上传文件')).toBeChecked()
  await expect(box(d, '医疗机构')).not.toBeChecked()
  await expect(box(d, '数据中心')).toHaveJSProperty('indeterminate', true)
  await box(d, '原始数据管理').click()
  await btn(d, '折叠示例中心').click()
  await box(d, '原始数据管理').click()
  await expect(d.getByRole('alert')).toContainText('示例查看')
  await expect(btn(d, '保存授权')).toBeDisabled()
  await btn(d, '保留权限').click()
  await expect(box(d, '示例中心')).toBeChecked()
  await expect(box(d, '原始数据管理')).toBeChecked()
  await box(d, '原始数据管理').click()
  await btn(d, '确认取消').click()
  await expect(d).toContainText('已选 0 / 10 项')
  await expect(box(d, '示例中心')).not.toBeChecked()
  await expect(box(d, '原始数据管理')).not.toBeChecked()
  await box(d, '数据中心').check()
  await expect(box(d, '示例中心')).not.toBeChecked()
  await box(d, '示例中心').check()
  await box(d, '数据中心').click()
  await btn(d, '确认取消').click()
  await expect(d).toContainText('已选 0 / 10 项')
  await expect(box(d, '示例中心')).not.toBeChecked()
  await expect(box(d, '原始数据管理')).not.toBeChecked()
  await box(d, '示例中心').check()
  await btn(d, '保存授权').click()
  await expect(btn(d, '配置权限')).toBeVisible()
  expect(s.grants.slice().sort()).toEqual(['ods.upload', 'ods.view', 'sample.read'])
})
test('目录结构错误、重复标识、依赖缺失或循环均阻止保存，重新读取后恢复', async ({ page, api }) => {
  const s = await directory(page, api)
  s.grants = ['ods.view']
  const menu = tree[0]!,
    group = menu.children[0]!,
    ods = menu.children[1]!,
    leaf = group.children[0]!
  const invalid = [
    menu.children,
    [
      { ...menu, children: [group] },
      { ...menu, name: '示例中心', children: [ods] },
    ],
    [{ ...menu, children: [group, { ...ods, key: group.key }] }],
    [{ ...menu, children: [] }],
    [{ ...menu, children: [{ ...group, children: [] }] }],
    ...[
      [leaf, leaf],
      [{ ...leaf, code: menu.key }],
      [{ ...leaf, code: group.key }],
      [{ ...leaf, requires: ['missing'] }],
      [{ ...leaf, requires: [leaf.code] }],
    ].map((children) => [{ ...menu, children: [{ ...group, children }] }]),
  ]
  let response: unknown = invalid[0]
  await page.route('**/api/v1/permissions/tree', (r) => ok(r, response))
  const d = await openRole(page)
  await btn(d, '配置权限').click()
  for (const next of [...invalid.slice(1), tree]) {
    await expect(d.getByRole('alert')).toContainText('服务响应异常')
    await expect(btn(d, '保存授权')).toBeDisabled()
    response = next
    await btn(d, '重试').click()
  }
  await expect(box(d, '查看概况')).toBeChecked()
  await expect(btn(d, '保存授权')).toBeEnabled()
  expect(s.writes).toEqual([])
})
