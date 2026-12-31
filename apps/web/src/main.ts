import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import './styles/main.css'

// 应用入口先安装共享状态，再挂载预报页。
createApp(App).use(createPinia()).mount('#app')
