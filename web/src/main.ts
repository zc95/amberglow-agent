import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import ForecastPage from './ForecastPage.vue'
import './style.css'

const router = createRouter({
  history: createWebHistory(),
  routes: [{ path: '/', component: ForecastPage }],
  scrollBehavior: () => ({ top: 0 }),
})
createApp(App).use(createPinia()).use(router).mount('#app')
