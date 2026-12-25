import type { Page } from '@playwright/test'
import { checkStorage, expect, failure } from './auth-api'
import { btn, ok, type S } from './directory-api'
import {
  gate,
  initial,
  openSource,
  original,
  other,
  row,
  sourcePath,
  success,
  test,
} from './literature-source-api'

async function editor(page: Page) {
  await btn(row(page), '编辑').click()
  const drawer = page.getByRole('dialog', { name: '编辑数据源' })
  await expect(drawer).toBeVisible()
  return drawer
}

test('只读会话加载真实结构后没有可提交、测试或启停的入口', async ({ page, api, source }) => {
  api.reply.set('GET /api/v1/admin-users/me/permissions', (r) =>
    ok(r, {
      is_admin: false,
      permissions: ['literature_sources.view'],
    } satisfies S['MyPermissions']),
  )
  source.current = { ...initial, test_state: 'success', last_test: success() }
  await openSource(page)
  await expect(row(page)).toContainText('已停用')
  await expect(
    page.getByRole('main').getByRole('button', { name: /编辑|保存|启用|停用|测试连接/ }),
  ).toHaveCount(0)
  expect(source.reads).toBe(1)
  expect(source.writes).toEqual([])
})

test('区分空数据和错误，手动刷新后才显示配置，官网显示真实域名且安全离站', async ({
  page,
  source,
}) => {
  source.readOnce = (r) => ok(r, { items: [] } satisfies S['Sources'])
  await page.goto(sourcePath)
  const main = page.getByRole('main')
  await expect(main.getByText(/暂无数据源/)).toBeVisible()
  await btn(main, '刷新').click()
  await expect(row(page)).toContainText('已停用')
  await expect(row(page)).toContainText(/10\s*秒/)
  await expect(row(page)).toContainText(/1\s*次\s*\/\s*秒/)
  await expect(row(page)).toContainText(/未测试/)
  await expect(row(page)).toContainText('www.ebi.ac.uk')
  const link = row(page).getByRole('link', { name: /europepmc\.org/ })
  await expect(link).toHaveAttribute('href', initial.config.website)
  await expect(link).toHaveAttribute('target', '_blank')
  await expect(link).toHaveAttribute('rel', /\bnoreferrer\b/)
  expect(source.reads).toBe(2)
  expect(source.writes).toEqual([])
})

test('窄屏键盘取消和放弃草稿，焦点回到编辑，未保存地址不可测试', async ({ page, source }) => {
  await page.setViewportSize({ width: 390, height: 720 })
  await openSource(page)
  const trigger = btn(row(page), '编辑')
  await trigger.press('Enter')
  const d = page.getByRole('dialog', { name: '编辑数据源' })
  await expect(d.getByText('基本信息', { exact: true })).toBeVisible()
  await expect(d.getByText('请求配置', { exact: true })).toBeVisible()
  const address = d.getByLabel('API 基址')
  await address.fill(other)
  await expect(d.getByRole('button', { name: '测试连接' })).toHaveCount(0)
  await address.press('Escape')
  const discard = page.getByRole('dialog', { name: /放弃修改/ })
  await btn(discard, '继续编辑').click()
  await expect(address).toHaveValue(other)
  await btn(d, '取消').click()
  await btn(discard, '放弃修改').click()
  await expect(d).toBeHidden()
  await expect(trigger).toBeFocused()
  await trigger.press('Enter')
  await expect(address).toHaveValue(original)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  await checkStorage(page, other, initial.config.remark)
  expect(source.writes).toEqual([])
})

test('只提交改动项，清空备注用空串；保存中不可重复提交，不暗改启停', async ({ page, source }) => {
  source.current = { ...initial, enabled: true }
  await openSource(page)
  const d = await editor(page)
  const website = 'https://portal.example.org/landing'
  await d.getByLabel('官网').fill(website)
  await d.getByLabel('备注').fill('')
  await d.getByLabel(/超时/).fill('20')
  const changed = { website, remark: '', timeout_seconds: 20 }
  const delay = gate()
  source.next({ kind: 'edit', body: { version: 7, config: changed } }, async (r) => {
    await delay.pending
    source.current = {
      ...initial,
      enabled: true,
      version: 8,
      config: { ...initial.config, ...changed },
    }
    return ok(r, source.current)
  })
  const save = btn(d, '保存')
  try {
    await save.click()
    await expect.poll(() => source.writes.length).toBe(1)
    await expect(save).toBeDisabled()
    await save.dispatchEvent('click')
  } finally {
    delay.release()
  }
  await expect(d).toBeHidden()
  await expect(row(page)).toContainText('已启用')
  await expect(row(page)).toContainText('portal.example.org')
  await expect(row(page)).toContainText(/20\s*秒/)
  const again = await editor(page)
  await expect(again.getByLabel('API 基址')).toHaveValue(original)
  await expect(again.getByLabel('备注')).toHaveValue('')
  expect(source.writes).toHaveLength(1)
})

test('同址仅修改超时升版后旧成功失效，手动重测只使用新版本', async ({ page, source }) => {
  source.current = { ...initial, enabled: false, test_state: 'success', last_test: success() }
  await openSource(page)
  const item = row(page)
  const enable = btn(item, '启用')
  await expect(item).toContainText('已停用')
  await expect(item).toContainText(/测试成功|连接成功/)
  await expect(enable).toBeEnabled()
  const d = await editor(page)
  await expect(d.getByLabel('API 基址')).toHaveValue(original)
  await d.getByLabel(/超时/).fill('15')
  source.next({ kind: 'edit', body: { version: 7, config: { timeout_seconds: 15 } } }, (r) => {
    source.current = {
      ...source.current,
      version: 8,
      config: { ...source.current.config, timeout_seconds: 15 },
      test_state: 'untested',
      last_test: null,
    }
    return ok(r, source.current)
  })
  await btn(d, '保存').click()
  await expect(d).toBeHidden()
  await expect(item).toContainText(/15\s*秒/)
  await expect(item).toContainText('已停用')
  await expect(item).toContainText('未测试')
  await expect(item).not.toContainText(/测试成功|连接成功|317\s*(毫秒|ms)/i)
  await expect(enable).toBeDisabled()
  expect(source.writes).toHaveLength(1)

  source.next({ kind: 'test', body: { version: 8 } }, (r) => {
    const result = { ...success(), elapsed_ms: 426 }
    source.current = { ...source.current, test_state: 'success', last_test: result }
    return ok(r, result)
  })
  await btn(item, '测试连接').click()
  await expect(item).toContainText(/426\s*(毫秒|ms)/i)
  await expect(item).toContainText(/测试成功|连接成功/)
  await expect(enable).toBeEnabled()
  await expect(item).toContainText('已停用')
  expect(source.writes).toHaveLength(2)
})

for (const before of [original, 'https://mirror.example.org/epmc/v1']) {
  test('更换 API 基址须确认并原子停用，旧成功不可用，原址 ' + before, async ({ page, source }) => {
    source.current = {
      ...initial,
      enabled: true,
      config: { ...initial.config, api_base_url: before },
      test_state: 'success',
      last_test: success(),
    }
    await openSource(page)
    const d = await editor(page)
    await d.getByLabel('API 基址').fill(other)
    const save = btn(d, '保存')
    await save.click()
    const confirm = page.getByRole('dialog', { name: /更换.*API|确认换址/ })
    await expect(confirm).toContainText('mirror.example.org/epmc/v2')
    await expect(confirm).toContainText(/停用/)
    await expect(confirm).toContainText(/重新测试/)
    await btn(confirm, '取消').click()
    await expect(d.getByLabel('API 基址')).toHaveValue(other)
    expect(source.writes).toEqual([])
    await save.click()
    source.next({ kind: 'edit', body: { version: 7, config: { api_base_url: other } } }, (r) => {
      source.current = {
        ...initial,
        version: 8,
        config: { ...initial.config, api_base_url: other },
      }
      return ok(r, source.current)
    })
    await btn(confirm, '确认保存').click()
    await expect(d).toBeHidden()
    await expect(row(page)).toContainText('已停用')
    await expect(row(page)).toContainText('非默认来源')
    await expect(row(page)).toContainText('mirror.example.org')
    await expect(row(page)).toContainText('未测试')
    await expect(btn(row(page), '启用')).toBeDisabled()
    expect(source.writes).toHaveLength(1)
    source.next({ kind: 'test', body: { version: 8 } }, (r) => {
      const result = success()
      source.current = { ...source.current, last_test: result, test_state: 'success' }
      return ok(r, result)
    })
    await btn(row(page), '测试连接').click()
    await expect(btn(row(page), '启用')).toBeEnabled()
    await expect(row(page)).toContainText('已停用')
    expect(source.writes).toHaveLength(2)
  })
}

test('地址本地校验，服务端 422 保留草稿与安全提示', async ({ page, source }) => {
  await openSource(page)
  const d = await editor(page)
  const site = d.getByLabel('官网')
  await d.getByLabel('备注').fill('草稿不丢')
  for (const invalid of [
    'http://portal.example.org',
    'https://portal.example.org/?token=fixture-only',
  ]) {
    await site.fill(invalid)
    await btn(d, '保存').click()
    await expect(d.getByRole('alert')).toContainText(/HTTPS|地址|参数/)
  }
  expect(source.writes).toEqual([])
  const website = 'https://portal.example.org/new'
  await site.fill(website)
  source.next(
    { kind: 'edit', body: { version: 7, config: { website, remark: '草稿不丢' } } },
    (r) => failure(r, 422, 'SOURCE_ADDRESS_INVALID'),
  )
  await btn(d, '保存').click()
  await expect(d.getByRole('alert')).toContainText(/公网|地址/)
  await expect(d.getByLabel('备注')).toHaveValue('草稿不丢')
  await expect(site).toHaveValue(website)
  await expect(page.locator('body')).not.toContainText('private-server-detail')
  expect(source.writes).toHaveLength(1)
})

test('版本冲突后重读并对比，重读失败只重试查询，旧草稿不能覆盖新地址', async ({ page, source }) => {
  await openSource(page)
  const d = await editor(page)
  const name = '原窗口草稿'
  await d.getByLabel('名称').fill(name)
  source.next({ kind: 'edit', body: { version: 7, config: { name } } }, (r) => {
    source.current = {
      ...initial,
      version: 8,
      config: { ...initial.config, name: '他人保存的名称', api_base_url: other },
    }
    source.readOnce = (read) => read.abort('failed')
    return failure(r, 409, 'VERSION_CONFLICT')
  })
  await btn(d, '保存').click()
  await expect(d).toContainText(/冲突|已变化|已更新/)
  await expect.poll(() => source.reads).toBe(2)
  await expect(btn(d, '保存')).toBeDisabled()
  await d.getByRole('button', { name: /重试|重新加载/ }).click()
  await expect(d).toContainText('他人保存的名称')
  await expect(d).toContainText('mirror.example.org/epmc/v2')
  await expect(d.getByLabel('名称')).toHaveValue(name)
  await expect(btn(d, '保存')).toBeDisabled()
  await d.getByRole('button', { name: /放弃草稿|使用最新配置/ }).click()
  await expect(d.getByLabel('名称')).toHaveValue('他人保存的名称')
  await expect(d.getByLabel('API 基址')).toHaveValue(other)
  expect(source.reads).toBe(3)
  expect(source.writes).toHaveLength(1)
})

test('编辑响应丢失时重读确认，不重发 PATCH', async ({ page, source }) => {
  await openSource(page)
  const d = await editor(page)
  await d.getByLabel(/超时/).fill('3')
  source.next({ kind: 'edit', body: { version: 7, config: { timeout_seconds: 3 } } }, (r) => {
    source.current = { ...initial, version: 8, config: { ...initial.config, timeout_seconds: 3 } }
    return r.abort('failed')
  })
  await btn(d, '保存').click()
  await expect(page.getByText(/无法确认|核对.*结果|结果.*不确定/).first()).toBeVisible()
  await expect.poll(() => source.reads).toBe(2)
  await expect(row(page)).toContainText(/3\s*秒/)
  expect(source.writes).toHaveLength(1)
})

test('名称、超时与限频范围在提交前校验，错误不发请求', async ({ page, source }) => {
  await openSource(page)
  const d = await editor(page)
  const name = d.getByLabel('名称')
  const seconds = d.getByLabel(/超时/)
  const rate = d.getByLabel(/限频/)
  await expect(rate).toHaveValue('1')
  await expect(rate).not.toBeEditable()
  await d.getByLabel('备注').fill('校验后保留')
  await name.fill('  ')
  await btn(d, '保存').click()
  await expect(d.getByRole('alert')).toContainText(/名称|不能为空/)
  await name.fill(initial.config.name)
  for (const value of ['2', '21', '3.5']) {
    await seconds.fill(value)
    await btn(d, '保存').click()
    await expect(d.getByRole('alert')).toContainText(/超时|整数|3.*20/)
  }
  await expect(d.getByLabel('备注')).toHaveValue('校验后保留')
  expect(source.writes).toEqual([])
})
