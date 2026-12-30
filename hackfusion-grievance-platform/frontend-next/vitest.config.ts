import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import path from 'node:path'

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    ...(process.env.VITEST ? { fs: { allow: ['.', '../extension'] } } : {}),
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/test/setup.ts',
    include: ['src/**/*.test.{ts,tsx}', '../extension/tests/**/*.test.js'],
    testTimeout: 15000,
    maxWorkers: 2,
  },
})
