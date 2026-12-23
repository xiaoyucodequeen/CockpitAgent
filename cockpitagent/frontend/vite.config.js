import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import path from 'node:path'
import fs from 'node:fs'

export default defineConfig(({ mode }) => {
  const root = path.resolve(__dirname, '../..')
  const env = { ...loadEnv(mode, root, 'VITE_'), ...process.env }
  const key = env.VITE_SSL_KEY_PATH
  const cert = env.VITE_SSL_CERT_PATH
  if (Boolean(key) !== Boolean(cert)) {
    throw new Error('Set both VITE_SSL_KEY_PATH and VITE_SSL_CERT_PATH for TLS.')
  }
  const https = key && cert ? {
    key: fs.readFileSync(path.resolve(__dirname, key)),
    cert: fs.readFileSync(path.resolve(__dirname, cert))
  } : undefined
  const port = Number(env.VITE_FRONTEND_PORT || 5173)
  return {
    plugins: [vue()],
    envDir: root,
    resolve: { alias: { '@': path.resolve(__dirname, 'src') } },
    server: { host: '127.0.0.1', port, ...(https ? { https } : {}) },
    preview: { host: '127.0.0.1', port, ...(https ? { https } : {}) }
  }
})
