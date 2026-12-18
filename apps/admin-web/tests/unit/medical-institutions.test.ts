import { expect, it } from 'vitest'
import {
  changes,
  createBody,
  draftOf,
  formatTime,
  grade,
  locationOf,
  validPhone,
} from '../../src/views/medical-institutions/institution'
import { regions } from '../../src/views/medical-institutions/regions'
import type { InstitutionDetail } from '../../src/api/medicalInstitutions'

const original: InstitutionDetail = {
  id: '10000000000000000000',
  institution_code: 'MI000012',
  institution_name: '模拟综合医院',
  institution_type: 1,
  hospital_grade: 10,
  province: '甲省',
  city: '乙市',
  contact_name: '示例联系人',
  contact_phone: '010-12345678 转 9',
  status: 1,
  remark: '示例',
  created_at: '2026-01-01T10:00:00Z',
  updated_at: '2026-01-01T11:00:00Z',
}

it('资料编辑白名单，忽略状态、编码及未修改的详情字段，清空用 null', () => {
  const draft = draftOf(original)
  draft.status = 0
  draft.institution_name += ' '
  const body = createBody(draft)!
  expect(changes(body, original)).toEqual({})
  expect(body).not.toHaveProperty('institution_code')
  Object.assign(draft, {
    city: '',
    province: '',
    hospital_grade: null,
    contact_phone: ' ',
    contact_name: '',
    remark: '',
  })
  expect(changes(createBody(draft)!, original)).toEqual({
    city: null,
    province: null,
    hospital_grade: null,
    contact_phone: null,
    contact_name: null,
    remark: null,
  })
  expect(original.remark).toBe('示例')
})
it('预览以外的必填项、状态及电话格式', () => {
  const draft = draftOf()
  expect(draft.status).toBe(1)
  expect(createBody(draft)).toBeUndefined()
  draft.institution_type = 99
  draft.institution_name = ' '
  expect(createBody(draft)).toBeUndefined()
  for (const value of [
    '',
    '010-12345678 转 9',
    '12345',
    '+86 (021) 12345678 ext.301',
    '13900001234',
    '020-12345678#201',
  ])
    expect(validPhone(value)).toBe(true)
  for (const value of ['****', '139****1234', 'abc', '9'.repeat(33)])
    expect(validPhone(value)).toBe(false)
})
it('北京时间跨年、未定级与空等级、地区选择和显示', () => {
  expect(formatTime('2025-12-31T16:00:00Z')).toBe('2026-01-01 00:00:00')
  expect(grade(null)).toBe('—')
  expect(grade(10)).toBe('未定级')
  expect(locationOf({ province: '北京市', city: '北京市' })).toBe('北京市')
  expect(regions.湖北省).toContain('仙桃市')
  expect(Object.keys(regions)).toHaveLength(34)
  for (const [province, cities] of Object.entries(regions)) {
    expect(cities.length).toBeGreaterThan(0)
    expect([province, ...cities].every((name) => name.length > 0 && name.length <= 32)).toBe(true)
  }
})
