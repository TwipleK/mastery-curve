import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// `base: './'` keeps every asset URL relative so the build works from any static host / sub-path.
export default defineConfig({
  base: './',
  // HashRouter needs no SPA fallback; 'mpa' makes missing files (e.g. data/mastery.json) a real 404.
  appType: 'mpa',
  plugins: [react()],
  server: { port: 5173, strictPort: true },
  preview: { port: 4173 },
  build: { target: 'es2022', sourcemap: false },
});
