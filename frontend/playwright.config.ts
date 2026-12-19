import { defineConfig, devices } from '@playwright/test'

const baseURL = process.env.E2E_BASE_URL ?? 'http://localhost:5173'

export default defineConfig({
  testDir: 'tests/e2e',
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: [['list']],
  use: { baseURL, trace: 'retain-on-failure' },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: process.env.E2E_BASE_URL
    ? undefined
    : {
        command: 'npm run dev',
        url: baseURL,
        reuseExistingServer: !process.env.CI,
        env: {
          VITE_API_BASE_URL: 'http://localhost:8000',
          VITE_AUTH_MODE: 'oidc',
          VITE_OIDC_AUTHORITY: 'http://localhost:8080/realms/edi',
          VITE_OIDC_CLIENT_ID: 'edi-frontend',
        },
      },
})
