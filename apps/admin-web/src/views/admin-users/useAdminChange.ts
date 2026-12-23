import { computed, onBeforeUnmount, reactive, ref, type Ref } from 'vue'
import { saveAdmin, type AdminDetail, type AdminEdit, type AdminStatus } from '@/api/adminUsers'
import type { Membership } from '@/api/directory'
import { uncertainWrite } from '@/api/auth'
import { useAuthStore } from '@/stores/useAuthStore'
import { RequestError } from '@/utils/request'

export function useAdminChange(info: Ref<AdminDetail | undefined>) {
  const auth = useAuthStore()
  const mode = ref<'detail' | 'edit' | 'status'>('detail')
  const self = computed(() => info.value?.id === auth.user?.id)
  const busy = ref(false)
  const changed = ref(false)
  const stale = ref(false)
  const error = ref('')
  const errors = reactive({ real_name: '', phone: '', email: '' })
  const memberships = ref<Membership[]>([])
  const blocked = ref(false)
  const draft = reactive({ real_name: '', phone: '', email: '', is_admin: false })
  const lifetime = new AbortController()
  onBeforeUnmount(() => lifetime.abort())

  function reset() {
    blocked.value = false
    memberships.value = []
    error.value = ''
    stale.value = false
    errors.real_name = errors.phone = errors.email = ''
    mode.value = 'detail'
  }
  function start(action: 'edit' | 'status') {
    const user = info.value
    if (!user || busy.value || !auth.isAdmin || (action === 'status' && self.value)) return
    reset()
    draft.real_name = user.real_name
    draft.phone = user.phone
    draft.email = user.email ?? ''
    draft.is_admin = user.is_admin
    memberships.value = user.memberships.map((m) => ({
      department_id: m.department_id,
      role_ids: m.roles.map((x) => x.id),
    }))
    mode.value = action
  }
  const patch = computed(() => {
    const user = info.value
    if (!user || mode.value === 'detail') return
    if (mode.value === 'status') {
      if (self.value) return
      return { version: user.version, status: user.status === 1 ? 0 : 1 } satisfies AdminStatus
    }
    const body: AdminEdit = { version: user.version }
    const name = draft.real_name.trim(),
      phone = draft.phone.trim(),
      email = draft.email.trim() || null
    if (name !== user.real_name) body.real_name = name
    if (phone !== user.phone) body.phone = phone
    if (email !== user.email) body.email = email
    if (!self.value && draft.is_admin !== user.is_admin) body.is_admin = draft.is_admin
    const changedGroups =
      memberships.value.length !== user.memberships.length ||
      memberships.value.some((item) => {
        const old = user.memberships.find((x) => x.department_id === item.department_id)
        return (
          !old ||
          old.roles.length !== item.role_ids.length ||
          old.roles.some((x) => !item.role_ids.includes(x.id))
        )
      })
    if (changedGroups) body.memberships = memberships.value
    return Object.keys(body).length > 1 ? body : undefined
  })
  const canSave = computed(
    () => !!patch.value && !blocked.value && !busy.value && !stale.value && auth.isAdmin,
  )
  function validate() {
    const name = draft.real_name.trim(),
      email = draft.email.trim()
    errors.real_name = !name || Array.from(name).length > 50 ? '请输入 1 至 50 个字符的姓名' : ''
    errors.phone = /^1[3-9][0-9]{9}$/.test(draft.phone.trim()) ? '' : '请输入 11 位大陆手机号'
    errors.email =
      email && (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email) || email.length > 254)
        ? '请输入有效的邮箱地址'
        : ''
    return !Object.values(errors).some(Boolean)
  }
  function failed(e: unknown) {
    const code = e instanceof RequestError ? e.code : ''
    if (code === 'INVALID_DEPARTMENT' || code === 'INVALID_ROLE') {
      stale.value = true
      error.value = '部门或角色不可分配，请重新加载并核对归属。'
    } else if (code === 'PHONE_CONFLICT') errors.phone = '手机号已被使用'
    else if (code === 'EMAIL_CONFLICT') errors.email = '邮箱已被使用'
    else if (code === 'SELF_ADMIN_CHANGE_FORBIDDEN')
      error.value = '不能停用自己或撤销自己的管理员身份。'
    else if (code === 'LAST_ACTIVE_ADMIN') error.value = '至少需要保留一名启用中的管理员。'
    else if (code === 'VERSION_CONFLICT' || code === 'WRITE_CONFLICT' || uncertainWrite(e)) {
      stale.value = true
      const reason =
        code === 'VERSION_CONFLICT'
          ? '账号已被其他人更新。'
          : code === 'WRITE_CONFLICT'
            ? '其他操作正在修改账号。'
            : '保存结果无法确认。'
      error.value = reason + '请重新加载并核对最新资料后再操作。'
    } else if (e instanceof RequestError) {
      if (e.status === 404) error.value = '账号不存在，请关闭后刷新列表。'
      else if (e.status === 422) error.value = '请检查账号资料的格式和长度。'
      else error.value = e.message
    }
  }
  async function save() {
    const user = info.value,
      body = patch.value
    if (!user || !body || !canSave.value) return
    error.value = ''
    if (mode.value === 'edit' && !validate()) return
    busy.value = true
    try {
      const saved = await auth.authorized((csrf, signal) =>
        saveAdmin(user.id, body, csrf, AbortSignal.any([signal, lifetime.signal])),
      )
      if (lifetime.signal.aborted || !auth.isAdmin) return
      info.value = saved
      if (auth.user?.id === saved.id && auth.user.real_name !== saved.real_name)
        auth.user = { ...auth.user, real_name: saved.real_name }
      changed.value = true
      reset()
    } catch (e) {
      if (!lifetime.signal.aborted && auth.isAdmin) failed(e)
    } finally {
      busy.value = false
    }
  }
  return {
    memberships,
    blocked,
    mode,
    self,
    busy,
    changed,
    stale,
    error,
    errors,
    draft,
    canSave,
    start,
    save,
    reset,
  }
}
