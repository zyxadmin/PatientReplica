import type { Locator } from '@playwright/test'
import { failure } from './auth-api'
import {
  test,
  expect,
  btn,
  main,
  visibleWords,
  ok,
  manage,
  detail,
  disease,
  other,
  defaults,
  choose,
  patch,
  endpoints,
  submitted,
  results,
  run,
  count,
  standard,
  type S,
  type Literature,
} from './literature-search-api'

const creation = {
  name_zh: '冠心病',
  name_en: 'Coronary heart disease',
  aliases: { zh: ['冠状动脉粥样硬化性心脏病'], en: ['CHD'] },
  keywords: ['coronary heart disease', 'coronary artery disease'],
  enabled: true,
} satisfies S['DiseaseCreate']
const created: S['DiseaseDetail'] = { ...detail, ...creation, id: '95', version: 1 }
function publicRow(row: S['DiseaseDetail']): S['PublicDisease'] {
  const { id, version, name_zh, name_en, aliases, keywords } = row
  return { id, version, name_zh, name_en, aliases, keywords }
}
async function directory(lit: Literature, items = [detail], total = items.length) {
  lit.permissions.push(manage)
  await lit.ready()
  return openDrawer(lit, items, total)
}
async function openDrawer(lit: Literature, items = [detail], total = items.length) {
  const page = lit.page
  lit.diseases(items, 1, total)
  await btn(main(page), '病种管理').press('Enter')
  const d = page.getByRole('dialog', { name: '病种管理' })
  await expect(d).toContainText(items[0]!.name_zh)
  await expect(btn(d, '删除')).toHaveCount(0)
  return d
}
async function fill(d: Locator) {
  for (const [label, value] of [
    ['中文名', creation.name_zh],
    ['英文名', creation.name_en],
    ['中文别名', creation.aliases.zh[0]!],
    ['英文别名', 'CHD'],
    ['检索词', creation.keywords.join('\n')],
  ] as const) {
    await d.getByLabel(label, { exact: true }).fill(value)
  }
}
async function edit(lit: Literature) {
  const d = await directory(lit)
  await btn(d, '编辑').click()
  await expect(d.getByLabel('英文名')).toHaveValue(disease.name_en!)
  await expect(d.getByLabel('英文别名')).toHaveValue('COPD')
  await d.getByLabel('中文名').fill('本地名称')
  return d
}
test('病种普通页码分页含停用项，不能从检索选项代替管理列表', async ({ lit }) => {
  const rows = Array.from({ length: 20 }, (_, i) => ({
    ...detail,
    id: String(i + 100),
    name_zh: '示例病种' + String(i).padStart(2, '0'),
  }))
  const d = await directory(lit, rows, 21)
  lit.diseases([{ ...detail, enabled: false }], 2, 21)
  await btn(d, '下一页').click()
  await expect(d).toContainText(detail.name_zh)
  await expect(d).toContainText('已停用')
  await expect(btn(d, '启用')).toBeEnabled()
  await expect(d).not.toContainText('示例病种00')
})
test('新增必填与检索词预览，CSRF 写入 201 后从选项选中新病种', async ({ page, lit }) => {
  const d = await directory(lit)
  await btn(d, '新增病种').click()
  await expect(page.getByRole('dialog')).toHaveCount(1)
  await expect(btn(d, '保存')).toBeDisabled()
  await d.getByLabel('中文名').fill(creation.name_zh)
  await expect(btn(d, '保存')).toBeDisabled()
  lit.secrets.add('患者编号示例')
  await d.getByLabel('检索词').fill('患者编号示例')
  await expect(btn(d, '保存')).toBeDisabled()
  await lit.clean()
  await fill(d)
  await d.getByLabel('中文名').fill(' ')
  await expect(btn(d, '保存')).toBeDisabled()
  await d.getByLabel('中文名').fill(creation.name_zh)
  const preview = d.getByRole('group', { name: '实际外发词' })
  await visibleWords(d, creation.keywords)
  await expect(preview).not.toContainText(/CHD|冠心病/)
  lit.plan({ key: endpoints.create, body: creation, reply: (r) => ok(r, created, 201) })
  lit.diseases([created, detail])
  lit.options({ ...defaults, diseases: [publicRow(created), disease, other] })
  await btn(d, '保存').click()
  await expect(d.getByRole('row').filter({ hasText: '冠心病' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(btn(main(page), '病种管理')).toBeFocused()
  await choose(page, 'CHD', publicRow(created))
  expect(lit.seen.filter((k) => k === endpoints.create)).toHaveLength(1)
})
test('仅改显示名不改词，清空英文与中文别名使用 null 和空数组，保留英文别名', async ({
  page,
  lit,
}) => {
  lit.permissions.push(manage)
  await submitted(lit)
  const d = await openDrawer(lit)
  await btn(d, '编辑').click()
  await d.getByLabel('中文名').fill('慢性肺部疾病')
  await d.getByLabel('英文名').fill('')
  await d.getByLabel('中文别名').fill('')
  const preview = d.getByRole('group', { name: '实际外发词' })
  await visibleWords(d, disease.keywords)
  await expect(preview).not.toContainText('慢性肺部疾病')
  const body = { version: 4, name_zh: '慢性肺部疾病', name_en: null, aliases: { zh: [] } }
  const saved = { ...detail, ...body, aliases: { zh: [], en: ['COPD'] }, version: 5 }
  lit.plan({ key: patch, body, reply: (r) => ok(r, saved) })
  lit.diseases([saved])
  lit.options({ ...defaults, diseases: [publicRow(saved), other] })
  await btn(d, '保存').click()
  await expect(d.getByRole('row').filter({ hasText: saved.name_zh })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(results(page)).toBeHidden()
  await choose(page, 'COPD', publicRow(saved))
  lit.count({ ...count, disease_version: 5 }, { ...standard, disease_version: 5 })
  await run(page).click()
  await expect(results(page)).toContainText('63')
})
test('仅修改检索词重读新词和版本，不把简称混作外发词', async ({ page, lit }) => {
  const d = await directory(lit)
  await btn(d, '编辑').click()
  await d.getByLabel('检索词').fill('airflow obstruction')
  await visibleWords(d, ['airflow obstruction'])
  const saved = { ...detail, keywords: ['airflow obstruction'], version: 5 }
  lit.plan({
    key: patch,
    body: { version: 4, keywords: saved.keywords },
    reply: (r) => ok(r, saved),
  })
  lit.diseases([saved])
  lit.options({ ...defaults, diseases: [publicRow(saved), other] })
  await btn(d, '保存').click()
  await expect(btn(d, '编辑')).toBeVisible()
  await page.keyboard.press('Escape')
  await choose(page, 'COPD', publicRow(saved))
  await expect(main(page).getByRole('group', { name: '实际外发词' })).not.toContainText('COPD')
})
for (const enabled of [false, true]) {
  test(
    (enabled ? '重新启用' : '停用') + '仅提交版本和状态，检索选项同步，不重放检索',
    async ({ lit, page }) => {
      lit.permissions.push(manage)
      if (enabled) await lit.ready({ ...defaults, diseases: [other] })
      else await submitted(lit)
      const d = await openDrawer(lit, [{ ...detail, enabled: !enabled }])
      const saved = { ...detail, enabled, version: 5 }
      lit.plan({ key: patch, body: { version: 4, enabled }, reply: (r) => ok(r, saved) })
      lit.diseases([saved])
      lit.options({ ...defaults, diseases: enabled ? [publicRow(saved), other] : [other] })
      await btn(d, enabled ? '启用' : '停用').click()
      await btn(d, enabled ? '确认启用' : '确认停用').click()
      await expect(btn(d, enabled ? '停用' : '启用')).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(results(page)).toBeHidden()
      if (enabled) await choose(page, '慢阻肺', publicRow(saved))
      else {
        await expect(run(page)).toBeDisabled()
        await main(page).getByRole('combobox', { name: '病种', exact: true }).click()
        await expect(page.getByRole('option', { name: /心力衰竭/ })).toBeVisible()
        await expect(page.getByRole('option', { name: /慢性阻塞/ })).toHaveCount(0)
      }
      expect(lit.seen.filter((k) => k === endpoints.count)).toHaveLength(enabled ? 0 : 1)
    },
  )
}
test('窄屏未保存退出先确认，继续编辑保留草稿，放弃后还焦点', async ({ page, lit }) => {
  await page.setViewportSize({ width: 320, height: 640 })
  const d = await edit(lit)
  expect(await d.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
  await page.keyboard.press('Escape')
  await btn(d, '继续编辑').click()
  await expect(d.getByLabel('中文名')).toHaveValue('本地名称')
  await page.keyboard.press('Escape')
  await btn(d, '放弃修改').click()
  await expect(d).toBeHidden()
  await expect(btn(main(page), '病种管理')).toBeFocused()
  expect(lit.seen).toEqual([endpoints.options, endpoints.diseases])
})
test('重名不能覆盖或改发 PATCH，保留新增输入', async ({ lit }) => {
  const d = await directory(lit)
  await btn(d, '新增病种').click()
  await fill(d)
  lit.plan({
    key: endpoints.create,
    body: creation,
    reply: (r) => failure(r, 409, 'DISEASE_NAME_CONFLICT'),
  })
  await btn(d, '保存').click()
  await expect(d.getByRole('alert')).toContainText(/重名|名称已存在/)
  await expect(d.getByLabel('中文名')).toHaveValue('冠心病')
  expect(lit.seen).toEqual([endpoints.options, endpoints.diseases, endpoints.create])
})
test('冲突重读对照草稿与新值，禁止旧版本直接重交', async ({ lit }) => {
  const d = await edit(lit)
  lit.plan({
    key: patch,
    body: { version: 4, name_zh: '本地名称' },
    reply: (r) => failure(r, 409, 'VERSION_CONFLICT'),
  })
  const server = { ...detail, version: 5, name_zh: '服务器新名称' }
  lit.diseases([server])
  lit.options({ ...defaults, diseases: [publicRow(server), other] })
  await btn(d, '保存').click()
  await expect(d.getByRole('alert')).toContainText(/已更新|冲突/)
  await expect(d).toContainText(server.name_zh)
  await expect(d.getByLabel('中文名')).toHaveValue('本地名称')
  await expect(btn(d, '保存')).toBeDisabled()
  expect(lit.seen.filter((k) => k === patch)).toHaveLength(1)
})
test('新增响应丢失按唯一名称跨页重读，不能重复新增', async ({ lit }) => {
  const d = await directory(lit)
  await btn(d, '新增病种').click()
  await fill(d)
  lit.plan({ key: endpoints.create, body: creation, reply: (r) => r.abort('failed') })
  lit.diseases(
    Array.from({ length: 20 }, (_, i) => ({
      ...detail,
      id: String(i + 100),
      name_zh: '临床示例' + i,
    })),
    1,
    21,
  )
  lit.diseases([created], 2, 21)
  lit.options({ ...defaults, diseases: [publicRow(created), disease, other] })
  await btn(d, '保存').click()
  await expect(d.getByRole('alert')).toContainText(/核对|已存在/)
  await expect(d.getByRole('row').filter({ hasText: creation.name_zh })).toBeVisible()
  expect(lit.seen.filter((k) => k === endpoints.create)).toHaveLength(1)
})
test('网关丢失编辑响应且重读失败，只能重试读取', async ({ lit }) => {
  const d = await edit(lit)
  lit.plan({
    key: patch,
    body: { version: 4, name_zh: '本地名称' },
    reply: (r) => r.fulfill({ status: 504, body: 'private-server-detail' }),
  })
  lit.plan({
    key: endpoints.diseases,
    query: { page: 1, page_size: 20 },
    reply: (r) => failure(r, 503, 'DISEASE_UNAVAILABLE'),
  })
  await btn(d, '保存').click()
  await expect(d.getByRole('alert')).toContainText(/核对失败|无法核对/)
  await expect(btn(d, '保存')).toBeDisabled()
  const saved = { ...detail, name_zh: '本地名称', version: 5 }
  lit.diseases([saved])
  lit.options({ ...defaults, diseases: [publicRow(saved), other] })
  await btn(d, '重新核对').click()
  await expect(d.getByRole('row').filter({ hasText: '本地名称' })).toBeVisible()
  expect(lit.seen.filter((k) => k === patch)).toHaveLength(1)
})
test('保存时失去维护权限立即撤销编辑，刷新权限且不重放', async ({ lit, page }) => {
  const d = await edit(lit)
  const reads = lit.grantsRead
  lit.permissions.pop()
  lit.plan({
    key: patch,
    body: { version: 4, name_zh: '本地名称' },
    reply: (r) => failure(r, 403, 'AUTH_FORBIDDEN'),
  })
  lit.options()
  await btn(d, '保存').click()
  await expect(d).toBeHidden()
  await expect(main(page)).toContainText(defaults.sources[0]!.host)
  await expect(btn(main(page), '病种管理')).toHaveCount(0)
  await expect(main(page)).not.toContainText(/本地名称|保存成功/)
  expect(lit.grantsRead).toBe(reads + 1)
  expect(lit.seen.filter((k) => k === patch)).toHaveLength(1)
})
