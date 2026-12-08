import { routes, type VercelConfig } from '@vercel/config/v1'

const backend = new URL(process.env.BTCPILOT_BACKEND_ORIGIN ?? '')
if (backend.protocol !== 'https:' || backend.origin !== backend.href.slice(0, -1)
    || backend.username || backend.password) {
  throw new Error('Set BTCPILOT_BACKEND_ORIGIN to the backend HTTPS origin')
}

export const config: VercelConfig = {
  framework: 'vite',
  buildCommand: 'npm run build',
  outputDirectory: 'dist',
  rewrites: [routes.rewrite('/api/(.*)', backend.origin + '/api/$1')],
  headers: [{
    source: '/(.*)',
    headers: [
      { key: 'Referrer-Policy', value: 'no-referrer' },
      { key: 'X-Content-Type-Options', value: 'nosniff' },
      {
        key: 'Content-Security-Policy',
        value: "default-src 'self'; img-src 'self' https://lh3.googleusercontent.com https://lh4.googleusercontent.com https://lh5.googleusercontent.com https://lh6.googleusercontent.com; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
      },
    ],
  }],
}
