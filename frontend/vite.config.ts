import { defineConfig } from 'vitest/config'
import type { Plugin } from 'vite'
import react from '@vitejs/plugin-react'

function requireProdApiUrl(): Plugin {
  return {
    name: 'require-prod-api-url',
    configResolved(config) {
      if (config.command === 'build' && !config.env.VITE_API_URL?.trim()) {
        throw new Error(
          'Build failed: VITE_API_URL must be set for a production build (no localhost fallback is allowed).',
        )
      }
    },
  }
}

export default defineConfig({
  plugins: [react(), requireProdApiUrl()],
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    css: true,
  },
})
