import fs from 'node:fs'
import path from 'node:path'
import { defineConfig, devices } from '@playwright/test'

function detectInstalledChromiumExecutable(): string | undefined {
  if (process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH) {
    return process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH
  }
  const localAppData = process.env.LOCALAPPDATA
  if (!localAppData) return undefined
  const cacheDir = path.join(localAppData, 'ms-playwright')
  if (!fs.existsSync(cacheDir)) return undefined
  const entries = fs.readdirSync(cacheDir).filter((e) => e.startsWith('chromium-')).sort().reverse()
  for (const entry of entries) {
    const candidate = path.join(cacheDir, entry, 'chrome-win64', 'chrome.exe')
    if (fs.existsSync(candidate)) return candidate
  }
  return undefined
}

const executablePath = detectInstalledChromiumExecutable()

export default defineConfig({
  testDir: './tests',
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: 'list',
  use: {
    baseURL: process.env.NEXT_TEST_BASE_URL || 'http://127.0.0.1:3000',
    trace: 'on-first-retry',
    ...(executablePath ? { launchOptions: { executablePath } } : {}),
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: process.env.NEXT_SKIP_WEBSERVER
    ? undefined
    : {
        command: 'pnpm start --hostname 127.0.0.1 --port 3000',
        url: 'http://127.0.0.1:3000',
        reuseExistingServer: !process.env.CI,
        timeout: 120000,
      },
})
