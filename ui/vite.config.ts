import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', '')
  const remote = env.HOPEWISE_DEV_API_TARGET?.trim()
  const target = remote || 'http://localhost:8000'
  const sandbox = mode === 'preview-test'
  if (sandbox && remote !== 'http://127.0.0.1:18182') {
    throw new Error('可写测试版必须连接独立测试 API 的 SSH 端口 18182。')
  }
  const readOnly = Boolean(remote) && !sandbox
  const proxy = {
    '/api': { target, changeOrigin: true },
    '/ws': { target, ws: true, changeOrigin: true },
  }
  return {
    plugins: [
      react(),
      {
        name: 'hopewise-remote-preview',
        configureServer(server) {
          if (!readOnly) return
          server.middlewares.use((req, res, next) => {
            if (!/^\/(api|ws)/.test(req.url || '') || ['GET', 'HEAD', 'OPTIONS'].includes(req.method || '')) {
              next()
              return
            }
            res.statusCode = 403
            res.setHeader('Content-Type', 'application/json; charset=utf-8')
            res.end(JSON.stringify({ detail: '本地预览只读，正式数据写入已停用。' }))
          })
        },
      },
    ],
    define: {
      'import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW': JSON.stringify(readOnly),
      'import.meta.env.VITE_HOPEWISE_SANDBOX': JSON.stringify(sandbox),
    },
    server: { host: '127.0.0.1', port: 5173, proxy },
  }
})
