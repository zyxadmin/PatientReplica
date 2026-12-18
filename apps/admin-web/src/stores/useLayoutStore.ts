import { defineStore } from 'pinia'

const THEME_KEY = 'patient-replica.admin.theme'

function readDarkPreference(): boolean {
  try {
    return localStorage.getItem(THEME_KEY) === 'dark'
  } catch {
    return false
  }
}

export const useLayoutStore = defineStore('layout', {
  state: () => ({ isCollapsed: false, isDark: readDarkPreference(), hasUnread: false }),
  actions: {
    toggleSidebar() {
      this.isCollapsed = !this.isCollapsed
    },
    toggleTheme() {
      this.isDark = !this.isDark
      try {
        localStorage.setItem(THEME_KEY, this.isDark ? 'dark' : 'light')
      } catch {
        // 禁用本地存储时，当前页面仍可切换主题。
      }
    },
  },
})
