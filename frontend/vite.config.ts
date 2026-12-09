import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { port: 5173, strictPort: true },
  test: {
    environment: 'jsdom',
    include: ['tests/unit/**/*.test.{ts,tsx}'],
    setupFiles: ['tests/unit/setup.ts'],
    env: {
      VITE_API_BASE_URL: 'http://api.test',
      VITE_OIDC_AUTHORITY: 'http://idp.test/realms/edi',
      VITE_OIDC_CLIENT_ID: 'edi-frontend',
    },
  },
})
