import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  build: {
    // The CSP has font-src 'self', so no asset may become a data: URL.
    assetsInlineLimit: 0,
  },
  server: {
    port: 5273,
    proxy: { '/api': process.env.API_TARGET || 'http://127.0.0.1:8787' },
  },
})
