import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import { VitePWA } from 'vite-plugin-pwa'
import path from 'path'

// `npm run build` ships landing.html as index.html and the React app as app.html.
// Mirror that in dev/preview. Without it "/" served the React app, whose fallback
// route redirects to "/", so localhost reloaded forever.
const LANDING = ['/', '/login', '/register']
const APP = /^\/(dashboard|stocks|predictions|portfolio|news|admin|backtesting)(\/|$)/
const landingRoutes = (): Plugin => ({
  name: 'landing-routes',
  configureServer(server) {
    server.middlewares.use((req, _res, next) => {
      const [path, query] = (req.url ?? '').split('?')
      if (LANDING.includes(path)) req.url = '/landing.html' + (query ? `?${query}` : '')
      next()
    })
  },
  configurePreviewServer(server) {
    server.middlewares.use((req, _res, next) => {
      const path = (req.url ?? '').split('?')[0]
      if (LANDING.includes(path)) req.url = '/index.html'
      else if (APP.test(path)) req.url = '/app.html'
      next()
    })
  },
})

export default defineConfig({
  plugins: [
    landingRoutes(),
    react(),
    VitePWA({
      registerType: 'autoUpdate',
      includeAssets: ['favicon.svg'],
      manifest: {
        name: 'TickerScope — AI-Powered Markets',
        short_name: 'TickerScope',
        description: 'Real-time stock market analysis, AI predictions, ICT/SMC signals, and portfolio management.',
        theme_color: '#D4A853',
        background_color: '#0a0a0a',
        display: 'standalone',
        start_url: '/dashboard',
        scope: '/',
        icons: [
          { src: '/favicon.svg', sizes: 'any', type: 'image/svg+xml', purpose: 'any maskable' },
        ],
      },
      workbox: {
        globPatterns: ['**/*.{js,css,ico,png,svg,woff,woff2}'],
        navigateFallback: null,
        runtimeCaching: [
          {
            urlPattern: /\/api\/stocks\/quote\/.*/i,
            handler: 'StaleWhileRevalidate',
            options: {
              cacheName: 'stock-quotes',
              expiration: { maxEntries: 50, maxAgeSeconds: 60 },
            },
          },
          {
            // Never store personal data (session, portfolio, ...) in the shared cache
            urlPattern: /\/api\/(?!auth|admin|portfolio|paper|broker|watchlist|visitor|reports).*/i,
            handler: 'NetworkFirst',
            options: {
              cacheName: 'api-cache',
              expiration: { maxEntries: 30, maxAgeSeconds: 300 },
              networkTimeoutSeconds: 5,
            },
          },
          {
            urlPattern: /^https:\/\/fonts\.googleapis\.com\/.*/i,
            handler: 'CacheFirst',
            options: {
              cacheName: 'google-fonts-stylesheets',
              expiration: { maxEntries: 10, maxAgeSeconds: 60 * 60 * 24 * 365 },
            },
          },
        ],
      },
    }),
  ],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
      '@components': path.resolve(__dirname, './src/components'),
      '@pages': path.resolve(__dirname, './src/pages'),
      '@hooks': path.resolve(__dirname, './src/hooks'),
      '@services': path.resolve(__dirname, './src/services'),
      '@store': path.resolve(__dirname, './src/store'),
      '@types': path.resolve(__dirname, './src/types'),
      '@utils': path.resolve(__dirname, './src/utils'),
    },
  },
  server: {
    port: 3000,
    proxy: {
      '/api': {
        target: 'http://localhost:8888',
        changeOrigin: true,
      },
      '/ws': { target: 'ws://localhost:8888', ws: true },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    minify: 'esbuild',
  },
})
