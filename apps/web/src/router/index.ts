import { createRouter, createWebHistory } from 'vue-router'
import ForecastPage from '../views/forecast/index.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [{ path: '/', component: ForecastPage }],
  // 路由切换时回到顶部。预报场次由 Pinia 切换，不会触发这里的滚动逻辑。
  scrollBehavior: () => ({ top: 0 }),
})
