import { shallowReactive } from 'vue'
import type { Identity } from '@/api/auth'
import type { TaskAction } from '@/api/ods/write'

// 只在当前登录身份存续期间保留文件号、操作范围和前序。退出后不跨身份复用。
type Pending = Map<string, { type: TaskAction; latest: string; batchId: string }>
const sessions = new WeakMap<Identity, Pending>()
export function pendingFor(identity: Identity) {
  let pending = sessions.get(identity)
  if (!pending) {
    pending = shallowReactive(new Map())
    sessions.set(identity, pending)
  }
  return pending
}
