import { failure } from './auth-api'
import {
  test,
  expect,
  btn,
  main,
  visibleWords,
  visibleRecipient,
  disease,
  field,
  run,
  results,
  choose,
  show,
  detail,
  manage,
  patch,
  opened,
  submitted,
  ok,
  endpoints,
  entry,
  count,
  standard,
  bySource,
  source,
  defaults,
  article,
  first,
  more,
} from './literature-search-api'

test('客户端只为计数列表放宽时限，选项仍为十秒', async ({ page, lit }) => {
  await page.addInitScript(() => {
    const original = XMLHttpRequest.prototype.open,
      send = XMLHttpRequest.prototype.send
    const paths = new WeakMap<XMLHttpRequest, string>()
    const limits: [string, number][] = []
    Reflect.set(window, 'limits', limits)
    XMLHttpRequest.prototype.open = new Proxy(original, {
      apply(target, xhr: XMLHttpRequest, args) {
        paths.set(xhr, new URL(args[1], location.href).pathname)
        return Reflect.apply(target, xhr, args)
      },
    })
    XMLHttpRequest.prototype.send = function (body) {
      const path = paths.get(this)
      if (path?.startsWith('/api/v1/literature-')) limits.push([path, this.timeout])
      return send.call(this, body)
    }
  })
  await opened(lit)
  expect(await page.evaluate(() => Reflect.get(window, 'limits'))).toEqual([
    ['/api/v1/literature-options', 10000],
    ['/api/v1/literature-counts', 25000],
    ['/api/v1/literature-results', 25000],
  ])
})
test('明确零命中不预取列表', async ({ page, lit }) => {
  await lit.ready()
  await choose(page)
  lit.count({ ...count, hit_count: 0 })
  await run(page).click()
  await expect(results(page)).toContainText(/命中\s*0|未找到匹配文献/)
  await expect(results(page).getByRole('alert')).toHaveCount(0)
  await expect(main(page).locator('button:enabled').filter({ hasText: '查看列表' })).toHaveCount(0)
  expect(lit.seen).toEqual([endpoints.options, endpoints.count])
})
for (const [status, code, reason] of [
  [422, 'QUERY_TOO_LONG', /过长.*减少|缩短/],
  [502, 'SOURCE_BAD_RESPONSE', /来源.*(无效|异常|过大)/],
  [503, 'SOURCE_STATE_UNAVAILABLE', /限频.*不可用/],
  [503, 'PAGINATION_UNAVAILABLE', /分页.*(未配置|不可用)/],
  [503, 'SOURCE_EGRESS_DISABLED', /出口.*(未确认|不可用|未启用)/],
  [504, 'SOURCE_TIMEOUT', /请求.*超时|查询.*超时/],
] as const) {
  test('计数 ' + code + ' 有具体原因，保留输入，手动重试前无重放', async ({ page, lit }) => {
    await lit.ready()
    await choose(page)
    lit.plan({ key: endpoints.count, query: standard, reply: (r) => failure(r, status, code) })
    await run(page).click()
    const alert = main(page).getByRole('alert').filter({ hasText: reason })
    await expect(alert).toBeVisible()
    await expect(main(page)).not.toContainText(/private-server-detail|命中\s*0|未找到匹配文献/)
    await expect(main(page).getByRole('group', { name: '实际外发词' })).toContainText('COPD')
    expect(lit.seen).toEqual([endpoints.options, endpoints.count])
    lit.count()
    await run(page).click()
    await expect(results(page)).toContainText('63')
    await expect(alert).toBeHidden()
    expect(lit.seen).toEqual([endpoints.options, endpoints.count, endpoints.count])
  })
}
for (const kind of ['非 JSON', '缺失命中数', '不匹配的来源版本']) {
  test(kind + ' 成功响应不能变成零命中或可用结果', async ({ page, lit }) => {
    await lit.ready()
    await choose(page)
    lit.plan({
      key: endpoints.count,
      query: standard,
      reply: (r) =>
        kind === '非 JSON'
          ? r.fulfill({ status: 200, contentType: 'text/html', body: 'private-server-detail' })
          : ok(
              r,
              kind === '缺失命中数'
                ? { ...count, hit_count: undefined }
                : { ...count, source_version: 6 },
            ),
    })
    await run(page).click()
    await expect(
      main(page)
        .getByRole('alert')
        .filter({ hasText: /异常|无效|不匹配/ }),
    ).toBeVisible()
    await expect(main(page)).not.toContainText(/private-server-detail|命中\s*0|未找到匹配文献/)
    await expect(show(page)).toHaveCount(0)
  })
}
test('撤稿冲突阻断整页，不混淆空结果，不再展示旧文章', async ({ page, lit }) => {
  await opened(lit)
  lit.plan({
    key: endpoints.list,
    query: { ...standard, page_size: 20 },
    cursor: first.next_cursor,
    reply: (r) => failure(r, 502, 'RETRACTION_CONFLICT'),
  })
  await btn(results(page), '下一页').click()
  await expect(main(page).getByRole('alert')).toContainText(/撤稿.*重查|撤稿.*重新查询/)
  await expect(main(page)).not.toContainText(
    /Pulmonary sample|暂无文献|未找到匹配|命中\s*0|private-server-detail/,
  )
  await expect(btn(main(page), '详情')).toHaveCount(0)
  expect(lit.seen).toHaveLength(4)
})
test('来源落地页混入非受信目标时阻止展示危险链接', async ({ page, lit }) => {
  await submitted(lit)
  lit.list({
    ...first,
    items: [
      { ...article, landing_url: 'https://europepmc.org.outside.invalid/article/MED/847521' },
    ],
  })
  await show(page).click()
  await expect(
    main(page)
      .getByRole('alert')
      .filter({ hasText: /异常|无效|不可信/ }),
  ).toBeVisible()
  await expect(page.locator('a[href*="outside.invalid"]')).toHaveCount(0)
})
for (const code of ['SOURCE_DISABLED', 'CONFIG_CHANGED']) {
  test(code + ' 重新读取可用选项，不自动重放旧条件', async ({ page, lit }) => {
    await submitted(lit)
    lit.plan({
      key: endpoints.list,
      query: { ...standard, page_size: 20 },
      reply: (r) => failure(r, 409, code),
    })
    const changed = { ...source, version: 8, host: 'updated.example.org', is_default: false }
    lit.options({ ...defaults, sources: code === 'CONFIG_CHANGED' ? [changed] : [] })
    await show(page).click()
    await expect(
      main(page)
        .getByRole('alert')
        .filter({ hasText: code === 'CONFIG_CHANGED' ? /已变更|已更新/ : /已停用/ }),
    ).toBeVisible()
    await expect(results(page)).toBeHidden()
    await expect(main(page)).toContainText(
      code === 'CONFIG_CHANGED' ? changed.host : /暂无可用数据源|未启用数据源/,
    )
    expect(lit.seen).toEqual([
      endpoints.options,
      endpoints.count,
      endpoints.list,
      endpoints.options,
    ])
    if (code === 'CONFIG_CHANGED') {
      await choose(page)
      await visibleRecipient(page, changed)
      lit.count(
        { ...count, source_version: 8, host: changed.host },
        { ...standard, source_version: 8 },
      )
      await run(page).click()
      await expect(results(page)).toContainText(changed.host)
    } else await expect(run(page)).toBeDisabled()
  })
}
test('列表 429 冷却同源计数，尊重非默认等待秒数且不自动重发', async ({ page, lit }) => {
  await page.clock.install()
  await submitted(lit)
  lit.plan({
    key: endpoints.list,
    query: { ...standard, page_size: 20 },
    reply: (r) =>
      r.fulfill({
        status: 429,
        headers: { 'Retry-After': '47' },
        json: {
          code: 'SOURCE_RATE_LIMITED',
          message: 'private-server-detail',
          data: null,
          request_id: 'rate_1',
        },
      }),
  })
  await show(page).click()
  await expect(main(page).getByRole('alert')).toContainText(/4[67]\s*秒/)
  await expect(show(page)).toBeDisabled()
  await expect(run(page)).toBeDisabled()
  await page.clock.fastForward(31000)
  await expect(show(page)).toBeDisabled()
  await page.clock.fastForward(17000)
  await expect(show(page)).toBeEnabled()
  expect(lit.seen).toHaveLength(3)
  lit.list()
  await show(page).click()
  await expect(results(page)).toContainText('Pulmonary sample')
})
for (const label of ['临时词', '附加词']) {
  test('422 安全反馈指明' + label + '及原因，不泄露输入', async ({ page, lit }) => {
    await lit.ready()
    const temporary = label === '临时词'
    if (temporary) await field(page, '临时词模式').check()
    else {
      await choose(page)
      await more(page).click()
    }
    const word = 'pulmonary exercise'
    lit.trackWords(temporary ? { temporary_terms: [word] } : { extra_terms: [word] })
    await field(page, label).fill(word)
    await visibleWords(main(page), temporary ? [word] : [...disease.keywords, word])
    lit.plan({
      key: endpoints.count,
      query: temporary ? bySource : standard,
      words: temporary ? { temporary_terms: [word] } : { extra_terms: [word] },
      reply: (r) =>
        r.fulfill({
          status: 422,
          json: {
            code: 'SEARCH_INVALID',
            message:
              label + '校验失败，仅接受公开医学短语，请移除个人信息、病历内容、控制字符或查询语法',
            data: null,
            request_id: 'invalid_1',
          },
        }),
    })
    await run(page).click()
    const alert = main(page).getByRole('alert').filter({ hasText: label })
    await expect(alert).toContainText(/公开医学短语|个人信息/)
    await expect(alert).not.toContainText(word)
    await expect(field(page, label)).toHaveValue(word)
  })
}
for (const status of [401, 403]) {
  test(status + ' 撤销检索时清除当前文章和分页，不恢复或重放', async ({ page, lit }) => {
    await opened(lit)
    const reads = lit.grantsRead
    lit.permissions = []
    lit.plan({
      key: endpoints.list,
      query: { ...standard, page_size: 20 },
      cursor: first.next_cursor,
      reply: (r) => failure(r, status, status === 401 ? 'AUTH_UNAUTHORIZED' : 'AUTH_FORBIDDEN'),
    })
    await btn(results(page), '下一页').click()
    if (status === 401) await expect(page).toHaveURL('/login')
    else {
      await expect(page.getByRole('heading', { name: '暂无访问权限' })).toBeVisible()
      expect(lit.grantsRead).toBe(reads + 1)
    }
    await expect(page.locator('body')).not.toContainText(
      /Pulmonary sample|COPD|private-server-detail/,
    )
    await expect(run(page)).toHaveCount(0)
    expect(lit.seen).toHaveLength(4)
  })
}
test('退出并更换身份后只恢复空白条件，挂起响应不能覆盖新会话', async ({ page, api, lit }) => {
  await opened(lit)
  let release!: () => void, done!: () => void
  const parked = new Promise<void>((resolve) => {
    release = resolve
  })
  const finished = new Promise<void>((resolve) => {
    done = resolve
  })
  lit.plan({
    key: endpoints.list,
    query: { ...standard, page_size: 20 },
    cursor: first.next_cursor,
    reply: async (r) => {
      await parked
      try {
        await ok(r, { ...first, items: [{ ...article, title: 'Late sample' }] })
      } finally {
        done()
      }
    },
  })
  try {
    await btn(results(page), '下一页').click()
    await expect.poll(() => lit.seen.length).toBe(4)
    await btn(page, '方宁，用户菜单').click()
    await page.getByRole('menuitem', { name: '退出登录' }).click()
    await btn(page.getByRole('dialog'), '退出登录').click()
    await expect(page).toHaveURL('/login')
    api.identity = {
      ...api.identity,
      id: '111',
      username: 'second_reader',
      real_name: '新读者',
      csrf_token: 'second-fixture-only',
    }
    lit.secrets.add(api.identity.csrf_token)
    await page.getByLabel('用户名', { exact: true }).fill(api.identity.username)
    await page.getByLabel('密码', { exact: true }).fill('sample-only')
    await expect(page.locator('form img')).toHaveAttribute('src', /^data:image/)
    await page.getByLabel('图形验证码', { exact: true }).fill('K7M3P')
    lit.options()
    await btn(page, '立即登录').click()
    await expect(page).toHaveURL(entry)
    await expect(btn(page, '新读者，用户菜单')).toBeVisible()
    await expect(main(page)).toContainText(source.host)
  } finally {
    release()
  }
  await finished
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  )
  await expect(results(page)).toBeHidden()
  await expect(run(page)).toBeDisabled()
  await expect(main(page)).not.toContainText(/Late sample|Pulmonary sample/)
  expect(lit.seen).toHaveLength(5)
})
test('维护中的病种已不存在，重读移除目标并废弃编辑，不能重放', async ({ page, lit }) => {
  lit.permissions.push(manage)
  await lit.ready()
  lit.diseases()
  await btn(main(page), '病种管理').click()
  const d = page.getByRole('dialog', { name: '病种管理' })
  await btn(d, '编辑').click()
  await d.getByLabel('中文名').fill('待更新病种')
  lit.plan({
    key: patch,
    body: { version: detail.version, name_zh: '待更新病种' },
    reply: (r) => failure(r, 404, 'DISEASE_NOT_FOUND'),
  })
  lit.diseases([])
  lit.options({ ...defaults, diseases: [] })
  await btn(d, '保存').click()
  await expect(d.getByRole('alert')).toContainText(/不存在|已移除/)
  await expect(d.getByRole('row').filter({ hasText: detail.name_zh })).toHaveCount(0)
  await expect(d.locator('button:enabled').filter({ hasText: '保存' })).toHaveCount(0)
  expect(lit.seen.filter((key) => key === patch)).toHaveLength(1)
})
test('无启用病种仍可用临时词，拒绝回显不可信错误消息，路由存储和控制台不保留原词', async ({
  page,
  lit,
}) => {
  await lit.ready({ ...defaults, diseases: [] })
  await expect(main(page)).toContainText(/暂无可用病种|暂无启用病种/)
  await field(page, '临时词模式').check()
  const word = 'exercise intolerance'
  lit.trackWords({ temporary_terms: [word] })
  await field(page, '临时词').fill(word)
  await visibleWords(main(page), [word])
  lit.plan({
    key: endpoints.count,
    query: bySource,
    words: { temporary_terms: [word] },
    reply: (r) =>
      r.fulfill({
        status: 422,
        json: {
          code: 'SEARCH_INVALID',
          message: '临时词校验失败，private-server-detail ' + word,
          data: null,
          request_id: 'invalid_2',
        },
      }),
  })
  await run(page).click()
  const alert = main(page)
    .getByRole('alert')
    .filter({ hasText: /短语|筛选|输入|条件/ })
  await expect(alert).toBeVisible()
  await expect(alert).not.toContainText(word)
  await expect(page.locator('body')).not.toContainText('private-server-detail')
  await lit.clean()
  await btn(main(page), '重置').click()
  await expect(main(page)).not.toContainText(word)
})
