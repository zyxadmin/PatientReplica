import { createApp, watchEffect } from 'vue'
import { createPinia } from 'pinia'
import 'element-plus/es/components/button/style/css'
import 'element-plus/es/components/dropdown/style/css'
import 'element-plus/es/components/tooltip/style/css'
import './styles/index.scss'
import App from './App.vue'
import router from './router'
import { useLayoutStore } from './stores/useLayoutStore'

const app = createApp(App)
app.use(createPinia())
const layout = useLayoutStore()
watchEffect(() => {
  document.documentElement.classList.toggle('dark', layout.isDark)
})
app.use(router).mount('#app')
