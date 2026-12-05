import { defineConfig, searchForWorkspaceRoot } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  // Read the shared .env from the repo root.
  envDir: '..',
  server: {
    port: 5173,
    // The dev server may also read ../shared (timing cases, slide design JSON),
    // and nothing else outside the frontend.
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), '../shared'] },
  },
});
