import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { router } from './router'
import App from './App.vue'
import './styles/main.css'

// 应用入口先安装共享状态和路由，再挂载根组件。页面加载预报的时机由路由组件控制。
createApp(App).use(createPinia()).use(router).mount('#app')
