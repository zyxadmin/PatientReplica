import { test, expect, institution, prefix, success } from './ods-api'
import { failure } from './auth-api'
import type { Schema } from '../../src/api/ods/validate'
for (const change of [false, true]) {
  test(
    '超时后重放未就绪，恢复后' + (change ? '修改内容换键' : '原样提交仍用原键'),
    async ({ page }) => {
      const keys: string[] = []
      await page.route('**' + prefix + '/import-batches', async (r) => {
        if (r.request().method() !== 'POST') return r.fallback()
        const key = r.request().headers()['idempotency-key']
        if (!key) throw Error('缺少幂等键')
        keys.push(key)
        if (keys.length === 1) return r.abort('timedout')
        if (keys.length === 2) return failure(r, 503, 'ODS_NOT_READY')
        await success(
          r,
          {
            batch_id: '24',
            batch_no: 'B20261218-0020',
            accepted_count: 1,
            duplicate_count: 0,
            rejected_count: 0,
            files: [{ index: 0, result: 'ACCEPTED', file_id: '35', task_id: '65' }],
          } satisfies Schema['UploadReceipt'],
          202,
        )
      })
      await page.goto('/ods')
      await page.getByRole('button', { name: '新建导入批次' }).click()
      const dialog = page.getByRole('dialog')
      await dialog.getByRole('combobox', { name: '医疗机构' }).click()
      await page.getByRole('option', { name: institution.institution_name }).click()
      await dialog.locator('input[type=file]').setInputFiles({
        name: 'sample.xlsx',
        mimeType: 'application/octet-stream',
        buffer: Buffer.from([1]),
      })
      const send = dialog.getByRole('button', { name: '提交导入' })
      await send.click()
      await expect(dialog.getByRole('alert')).toContainText('核实')
      await send.click()
      await expect(dialog.getByRole('alert')).toContainText('未就绪')
      const previous = await dialog.innerText()
      if (change) await dialog.getByLabel('备注').fill('修改')
      await send.click()
      await expect(dialog).toContainText('B20261218-0020')
      expect(keys).toHaveLength(3)
      expect(keys[1]).toBe(keys[0])
      if (change) expect(keys[2]).not.toBe(keys[0])
      else expect(keys[2] === keys[0]).toBe(true)
      expect(previous).toContain('核实')
    },
  )
}
