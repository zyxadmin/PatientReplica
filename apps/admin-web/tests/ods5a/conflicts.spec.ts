import type { Request } from '@playwright/test'
import { test, expect } from '../e2e/ods-api'
import { failure, checkStorage } from '../e2e/auth-api'
import {
  batchPath,
  filePath,
  filesPath,
  button,
  confirm,
  finish,
  first,
  initial,
  label,
  open,
  other,
  reason,
  scenario,
  success,
  hasReads,
  marked,
  empty,
} from './cases'

for (const scope of ['file', 'batch'] as const) {
  for (const code of ['ODS_ACTIVE_TASK', 'ODS_ALREADY_VOIDED']) {
    test(scope + ' 409 ' + code + ' 重新核对且旧确认失效', async ({ page }) => {
      const s = await scenario(page)
      let after = -1
      s.post = async (r) => {
        after = s.reads.length
        if (code === 'ODS_ALREADY_VOIDED') finish(s, scope)
        else {
          s.files = [
            {
              ...first,
              status: 1,
              latest_task_id: null,
              recommended_action: null,
              action_block_reason: 'ACTIVE_TASK',
            },
            other,
          ]
          s.batch = { ...initial, status: 1 }
        }
        await failure(r, 409, code)
      }
      await open(page, scope)
      const send = await confirm(page, scope)
      await send.click()
      await expect.poll(() => after).toBeGreaterThanOrEqual(0)
      await hasReads(s, after, scope === 'file' ? filePath : batchPath, filesPath)
      await expect(send).toHaveCount(0)
      await expect(button(page, label[scope])).toBeDisabled()
      await expect(page.locator('body')).toContainText(
        code === 'ODS_ALREADY_VOIDED' ? /已作废|全部作废/ : /正在导入|等待|处理中/,
      )
      await expect(page.locator('body')).not.toContainText(/private-server-detail|作废成功/)
      expect(s.writes.length).toBe(1)
    })
  }
  for (const kind of [
    '超时已生效',
    '超时未查到',
    '503未就绪',
    '503结果未知',
    '500',
    '回执对象错误',
    '回执状态错误',
  ] as const) {
    test(scope + ' ' + kind + ' 先读详情与文件清单，禁止自动重发', async ({ page }) => {
      await page.clock.install()
      const s = await scenario(page)
      let after = -1
      s.post = async (r) => {
        after = s.reads.length
        switch (kind) {
          case '503未就绪':
            return failure(r, 503, 'ODS_NOT_READY')
          case '503结果未知':
            return failure(r, 503, 'ODS_UNAVAILABLE')
          case '500':
            return failure(r, 500, 'ODS_UNAVAILABLE')
          case '回执对象错误':
            return success(r, { ...(scope === 'file' ? marked(first) : empty), id: '777' })
          case '回执状态错误':
            return success(r, scope === 'file' ? first : initial)
          case '超时已生效':
            finish(s, scope)
        }
        return r.abort('timedout')
      }
      await open(page, scope)
      const send = await confirm(page, scope)
      await send.click()
      await expect.poll(() => after).toBeGreaterThanOrEqual(0)
      await hasReads(s, after, scope === 'file' ? filePath : batchPath, filesPath)
      await expect(send).toHaveCount(0)
      const body = page.locator('body')
      await expect(body).not.toContainText(/private-server-detail|作废成功/)
      if (kind === '超时已生效') {
        await expect(page.locator('main header:visible')).toContainText(
          scope === 'file' ? '已作废' : '全部作废',
        )
        await expect(button(page, label[scope])).toBeDisabled()
      } else if (kind === '503未就绪') {
        await expect(body).toContainText(/未就绪|尚未开放|暂不可用/)
      } else {
        await expect(body).toContainText(/核实|核对|未知|无法确认/)
        await expect(button(page, label[scope])).toBeDisabled()
        if (scope === 'file') await expect(button(page, '重新导入')).toBeDisabled()
      }
      await checkStorage(page, reason)
      await page.clock.fastForward(120000)
      expect(s.writes.length).toBe(1)
    })
  }
}
for (const [status, code, message] of [
  [403, 'FORBIDDEN', /权限/],
  [404, 'ODS_NOT_FOUND', /不存在|不可用/],
  [422, 'VALIDATION_ERROR', /原因|参数|无效/],
] as const) {
  test('明确拒绝 ' + status + '，不泄露错误详情', async ({ page }) => {
    const s = await scenario(page)
    s.post = (r) => failure(r, status, code)
    await open(page, 'file')
    await (await confirm(page, 'file')).click()
    await expect(page.getByRole('alert').filter({ hasText: message }).first()).toBeVisible()
    await expect(page.locator('body')).not.toContainText(/private-server-detail|作废成功/)
    expect(s.writes.length).toBe(1)
  })
}
test('401 清除登录和处置草稿并停止核对', async ({ page, api }) => {
  await page.clock.install()
  const s = await scenario(page)
  s.post = async (r) => {
    api.signedIn = false
    await failure(r, 401, 'AUTH_UNAUTHORIZED')
  }
  await open(page, 'file')
  await (await confirm(page, 'file')).click()
  await expect(page).toHaveURL(/\/login/)
  const reads = s.reads.length
  await page.clock.fastForward(120000)
  await expect(page.locator('body')).not.toContainText(first.file_name)
  expect((await page.locator('body').innerText()).includes(reason)).toBe(false)
  await checkStorage(page, reason, api.identity.csrf_token)
  expect(s.reads.length).toBe(reads)
  expect(s.writes.length).toBe(1)
})

test('200 后文件读回失败，保留作废事实，刷新只发 GET', async ({ page }) => {
  const s = await scenario(page)
  s.post = async (r) => {
    await page.route('**' + filePath, (route) => failure(route, 503, 'ODS_UNAVAILABLE'), {
      times: 1,
    })
    await success(r, finish(s, 'file'))
  }
  await open(page, 'file')
  await (await confirm(page, 'file')).click()
  await expect(page.getByRole('dialog')).toBeHidden()
  await expect(page.locator('main')).toContainText(/已作废|作废成功/)
  await expect(button(page, '作废文件')).toBeDisabled()
  await expect(button(page, '重新导入')).toBeDisabled()
  await expect(
    page
      .getByRole('alert')
      .filter({ hasText: /刷新|加载|读取|失败/ })
      .first(),
  ).toBeVisible()
  await button(page, '刷新').click()
  await expect(page.locator('main header:visible')).toContainText('已作废')
  expect(s.writes.length).toBe(1)
})
test('整批作废待核实时，进入同批文件仍不能重新导入或作废', async ({ page }) => {
  const s = await scenario(page)
  await open(page, 'batch')
  await (await confirm(page, 'batch')).click()
  await expect(button(page, '重新核对')).toBeEnabled()
  await button(page, '文件详情').first().click()
  await expect(page.getByRole('heading', { name: first.file_name })).toBeVisible()
  await expect(button(page, '作废文件')).toBeDisabled()
  await expect(button(page, '重新导入')).toBeDisabled()
  await button(page, '返回批次详情').click()
  await expect(button(page, '重新核对')).toBeEnabled()
  finish(s, 'batch')
  await button(page, '重新核对').click()
  await expect(page.locator('main header:visible')).toContainText('全部作废')
  expect(s.writes.length).toBe(1)
})
test('作废后迟到的旧文件响应不可恢复入口', async ({ page }) => {
  const s = await scenario(page)
  let release!: () => void
  let late: Request | undefined
  let settled = false
  page.on('requestfinished', (req) => {
    if (late === req) settled = true
  })
  page.on('requestfailed', (req) => {
    if (late === req && req.failure()?.errorText.includes('ERR_ABORTED')) settled = true
  })
  const gate = new Promise<void>((resolve) => {
    release = resolve
  })
  s.post = async (r) => {
    await page.route(
      '**' + filePath,
      async (old) => {
        late = old.request()
        await gate
        await success(old, first)
      },
      { times: 1 },
    )
    await success(r, finish(s, 'file'))
  }
  await open(page, 'file')
  const send = await confirm(page, 'file')
  try {
    await send.click()
    await expect.poll(() => !!late).toBe(true)
    await expect(button(page, '重新导入')).toBeDisabled()
    await expect(button(page, '作废文件')).toBeDisabled()
  } finally {
    release()
  }
  await expect.poll(() => settled).toBe(true)
  // 等待浏览器处理该次完成或取消以及随后 Vue 的渲染。
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  )
  await expect(page.getByRole('dialog')).toBeHidden()
  await expect(page.locator('main header:visible')).toContainText('已作废')
  await expect(button(page, '重新导入')).toBeDisabled()
  await expect(button(page, '作废文件')).toBeDisabled()
  expect(s.writes.length).toBe(1)
})

test('超时后核实失败，同页往返只重查，未确认前不可重发', async ({ page }) => {
  const s = await scenario(page)
  s.post = async (r) => {
    await page.route('**' + filePath, (route) => failure(route, 503, 'ODS_UNAVAILABLE'), {
      times: 1,
    })
    await r.abort('timedout')
  }
  await open(page, 'file')
  await (await confirm(page, 'file')).click()
  await expect(button(page, '重新核对')).toBeEnabled()
  await expect(button(page, '作废文件')).toBeDisabled()
  await button(page, '返回批次详情').click()
  await expect(page.getByLabel('批次文件列表', { exact: true })).toBeVisible()
  await expect(button(page, '整批作废')).toBeDisabled()
  await button(page, '文件详情').first().click()
  await expect(button(page, '重新核对')).toBeEnabled()
  finish(s, 'file')
  await button(page, '重新核对').click()
  await expect(page.locator('main header:visible')).toContainText('已作废')
  await expect(button(page, '重新导入')).toBeDisabled()
  expect(s.writes.length).toBe(1)
})

for (const [name, changes] of [
  ['批次不符', { batch_id: '777' }],
  ['原处理状态被改写', { status: 4 }],
] as const) {
  test('单文件回执对象已作废但' + name + '，需重新核对', async ({ page }) => {
    const s = await scenario(page)
    let after = -1
    s.post = async (r) => {
      after = s.reads.length
      await success(r, { ...marked(first), ...changes })
    }
    await open(page, 'file')
    await (await confirm(page, 'file')).click()
    await expect(button(page, '重新核对')).toBeEnabled()
    expect(after).toBeGreaterThanOrEqual(0)
    await hasReads(s, after, filePath, filesPath)
    await expect(page.locator('main header:visible')).not.toContainText('已作废')
    await expect(page.locator('main')).not.toContainText('作废成功')
    await expect(button(page, '重新导入')).toBeDisabled()
    await expect(button(page, '作废文件')).toBeDisabled()
    expect(s.writes.length).toBe(1)
  })
}
for (const scope of ['batch', 'file'] as const) {
  test(scope + ' 最终确认前无法核实范围，阻止提交', async ({ page }) => {
    const s = await scenario(page)
    await open(page, scope)
    const send = await confirm(page, scope)
    let failed = false
    await page.route('**/api/v1/ods/**', async (r) => {
      const req = r.request()
      if (
        req.method() === 'GET' &&
        new URL(req.url()).pathname === (scope === 'file' ? filePath : filesPath)
      ) {
        failed = true
        return failure(r, 503, 'ODS_UNAVAILABLE')
      }
      return r.fallback()
    })
    await send.click()
    await expect.poll(() => failed).toBe(true)
    await expect(
      page
        .getByRole('alert')
        .filter({ hasText: /核实|核对|加载|失败|不可用|无法/ })
        .first(),
    ).toBeVisible()
    await expect(page.locator('body')).not.toContainText(/private-server-detail|作废成功/)
    expect(s.writes).toHaveLength(0)
  })
}
