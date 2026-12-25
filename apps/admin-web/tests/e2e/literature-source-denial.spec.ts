import { expect, failure } from './auth-api'
import { btn, ok, type S } from './directory-api'
import { initial, openSource, row, test } from './literature-source-api'

// 仅覆盖提交时的拒绝和禁止重放。后端是否落库、是否出站由真实联调另证。
for (const action of ['编辑', '测试连接'] as const) {
  test(action + '提交时已失权，不重放、不显示成功或保留可用草稿', async ({ page, api, source }) => {
    await openSource(page)
    const grants = 'GET /api/v1/admin-users/me/permissions'
    const before = api.count(grants)
    const readOnly: S['MyPermissions'] = {
      is_admin: false,
      permissions: ['literature_sources.view'],
    }
    api.reply.set(grants, (r) => ok(r, readOnly))
    if (action === '编辑') {
      await btn(row(page), action).click()
      const d = page.getByRole('dialog', { name: '编辑数据源' })
      await d.getByLabel('名称').fill('丢弃的草稿')
      source.next({ kind: 'edit', body: { version: 7, config: { name: '丢弃的草稿' } } }, (r) =>
        failure(r, 403, 'AUTH_FORBIDDEN'),
      )
      await btn(d, '保存').click()
    } else {
      source.next({ kind: 'test', body: { version: 7 } }, (r) => failure(r, 403, 'AUTH_FORBIDDEN'))
      await btn(row(page), action).click()
    }
    await expect.poll(() => api.count(grants)).toBe(before + 1)
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(row(page)).toContainText(initial.config.name)
    await expect(row(page)).toContainText('已停用')
    await expect(btn(row(page), action)).toHaveCount(0)
    await expect(page.locator('body')).not.toContainText(
      /丢弃的草稿|保存成功|测试成功|连接成功|private-server-detail/,
    )
    expect(source.writes).toHaveLength(1)
  })
}
