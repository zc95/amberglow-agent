import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
export default defineConfig({
  plugins: [vue()],
  server: { fs: { allow: ['.', '../data/places.json'] }, proxy: { '/api': 'http://127.0.0.1:8765' } },
})
