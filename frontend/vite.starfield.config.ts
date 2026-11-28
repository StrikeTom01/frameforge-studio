import { defineConfig } from 'vite';

// Self-contained library: no React or external CDN required by the portable build.
export default defineConfig({
  build: {
    outDir: 'starfield-kit',
    lib: {
      entry: 'src/effects/starfield/index.ts', name: 'FrameForgeStarfield',
      formats: ['es', 'umd'], fileName: format => `starfield.${format === 'es' ? 'js' : 'umd.js'}`,
      cssFileName: 'starfield',
    },
  },
});
