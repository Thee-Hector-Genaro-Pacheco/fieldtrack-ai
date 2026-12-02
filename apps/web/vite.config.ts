import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

// Paths the Pi agent answers. In `npm run dev` they're proxied so the browser
// sees one origin and the agent's SameSite=Strict session cookie works.
const AGENT_PATHS = [
  '/auth',
  '/health',
  '/telemetry',
  '/camera',
  '/motion',
  '/environment',
  '/weather',
  '/lcd',
  '/notifications',
  '/rgb',
  '/docs',
  '/openapi.json',
]

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  // Where the dev server forwards API calls (the Pi agent)
  const target = env.VITE_PI_AGENT_API_URL || 'http://pacific-core-01.local:8000'

  return {
    plugins: [react()],
    server: {
      host: '0.0.0.0',
      port: 5173,
      proxy: Object.fromEntries(AGENT_PATHS.map((p) => [p, { target, changeOrigin: true, ws: true }])),
    },
  }
})
