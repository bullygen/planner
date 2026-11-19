import { defineConfig } from 'vite';

export default defineConfig({
  base: '/workbench/',
  build: { outDir: 'dist', sourcemap: false, target: 'es2022', assetsInlineLimit: 0 },
});
