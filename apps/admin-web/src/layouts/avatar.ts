const STORAGE_KEY = 'patient-replica.admin.demo-avatar'
const avatars = ['penguin', 'red-panda', 'sea-otter', 'snowy-owl']

export function getAvatar(): string {
  let name = avatars[Math.floor(Math.random() * avatars.length)] ?? 'penguin'
  try {
    const stored = sessionStorage.getItem(STORAGE_KEY)
    if (stored && avatars.includes(stored)) {
      name = stored
    } else if (name) {
      sessionStorage.setItem(STORAGE_KEY, name)
    }
  } catch {
    // 禁止站点存储时仍展示当前页面选中的头像。
  }
  return new URL(`../assets/avatars/${name}.png`, import.meta.url).pathname
}
export function clearAvatar() {
  try {
    sessionStorage.removeItem(STORAGE_KEY)
  } catch {
    /* 禁用存储时无须清理 */
  }
}
