import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { defineConfig } from '@playwright/test'

// Flows run against the built app, served by the mock under the production CSP.
// Screenshots go to $SHOTS (default: a temp folder), never into the repo.
const port = 8791

export default defineConfig({
  testDir: 'e2e',
  outputDir: join(tmpdir(), 'twiggy-e2e'),
  fullyParallel: true,
  workers: 4,
  reporter: 'list',
  timeout: 60_000,
  use: { baseURL: `http://127.0.0.1:${port}` },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'phone', use: { viewport: { width: 390, height: 844 }, hasTouch: true } },
  ],
  webServer: {
    command: 'node mock/server.mjs --static dist',
    url: `http://127.0.0.1:${port}`,
    env: { PORT: String(port), ORDER_STATUS_SECONDS: '4,8,12,16', MOCK_DELAY_MS: '150' },
  },
})
