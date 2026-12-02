import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';

const target = 'http://127.0.0.1:8791';
const proxy = () => ({
  target,
  changeOrigin: true,
  configure(server) {
    server.on('proxyReq', request => request.setHeader('origin', target));
  },
});

export default ({ command }) => ({
  base: command === 'build' ? '/static/' : '/',
  plugins: [react()],
  // This reviewed fixture directory contains no operator .env files.
  envDir: fileURLToPath(new URL('./e2e/fixtures/canvas/', import.meta.url)),
  server: {
    host: '127.0.0.1',
    port: 5184,
    strictPort: true,
    proxy: { '/api': proxy(), '/media': proxy() },
  },
  build: { outDir: 'dist-qa', emptyOutDir: true },
});
