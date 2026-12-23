/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_BACKEND_HOST?: string
  readonly VITE_BACKEND_PORT?: string
  readonly VITE_ASR_WS_PORT?: string
  readonly VITE_SSL_KEY_PATH?: string
  readonly VITE_SSL_CERT_PATH?: string
  // 更多环境变量...
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
