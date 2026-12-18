import { describe, it, expect } from 'vitest'
import { emptyFilters, labels, toFilters } from '../../src/views/operation-logs/query'
import { url } from '../../src/utils/query'
describe('操作日志查询', () => {
  it('空值不发送，失败和长 ID 原样保留', () => {
    const draft = emptyFilters()
    expect(url('/logs', toFilters(draft))).toBe('/logs')
    draft.success = 'false'
    draft.operator_id = '9007199254740999'
    expect(url('/logs', toFilters(draft))).toBe('/logs?operator_id=9007199254740999&success=false')
  })
  it('允许单边日期，结束日取本地次日零点', () => {
    const draft = emptyFilters()
    draft.end = '2026-12-31'
    expect(toFilters(draft).created_at_start).toBeUndefined()
    expect(toFilters(draft).created_at_end).toBe(new Date(2027, 0, 1).toISOString())
  })
  it('只使用服务端定义与安全编码，忽略危险文本', () => {
    const names = labels([
      { module: 'next', module_name: '新模块', action: 'next.view', name: '查看' },
    ])
    expect(names.module('next')).toBe('新模块')
    expect(names.action('next.view')).toBe('查看')
    expect(names.action('auth.login')).toBe('未知操作（auth.login）')
    expect(names.module('<script>')).toBe('未知模块')
  })
})
