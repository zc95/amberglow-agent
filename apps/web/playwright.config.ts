import { defineConfig } from '@playwright/test'
export default defineConfig({
  testDir: './e2e',
  timeout: 45000,
  expect: { timeout: 20000 },
  workers: 1,
  use: {
    baseURL: process.env.BASE_URL || 'http://127.0.0.1:8765',
    channel: process.env.CI ? undefined : 'chrome',
    trace: 'retain-on-failure',
    timezoneId: 'Asia/Shanghai',
  },
})
