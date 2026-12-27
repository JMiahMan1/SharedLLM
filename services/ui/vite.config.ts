import { defineConfig } from 'vitest/config'
import type { Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'path'
import fs from 'fs'
import { execSync } from 'child_process'

// Resolve the git SHA at config-load time so it can be embedded into the
// bundle as __BUILD_SHA__ (used by the OTA updater as a runtime fallback).
const buildSha: string = process.env.GIT_SHA || (() => {
  try {
    return execSync('git rev-parse --short HEAD').toString().trim()
  } catch {
    return 'unknown'
  }
})()

// Where `vite` (dev server) forwards /api, /health, /v1 and /map-tiles: your gateway, from
// VITE_PROXY_TARGET (e.g. VITE_PROXY_TARGET=http://192.0.2.205:8080 npx vite).
// Unset means no proxy at all (said once at startup), never a guessed host.
// The hermetic Playwright suite mocks every request and needs none.
const proxyTarget: string = (process.env.VITE_PROXY_TARGET || '').trim()
if (!proxyTarget && !process.env.VITEST) {
  console.warn('[vite] VITE_PROXY_TARGET is not set: the dev server proxies nothing (/api, /health, /v1 are not forwarded).')
}
const devProxy = proxyTarget
  ? {
      '/api': { target: proxyTarget, changeOrigin: true, ws: true },
      '/health': { target: proxyTarget, changeOrigin: true },
      '/v1': { target: proxyTarget, changeOrigin: true },
      '/map-tiles': { target: proxyTarget, changeOrigin: true },
    }
  : undefined

// The grammar checker's file (writing help). It is not part of the build, or every update of the phone
// app would carry 8 MB more: the web image puts it beside the pages (Dockerfile), here it comes as it is.
const harper = path.resolve(__dirname, 'node_modules/harper.js')
const serveGrammarWasm = (_request: unknown, response: import('node:http').ServerResponse) => {
  response.setHeader('Content-Type', 'application/wasm')
  fs.createReadStream(path.join(harper, 'dist/harper_wasm_slim_bg.wasm')).pipe(response)
}
const grammarFile: Plugin = {
  name: 'grammar-file',
  configureServer(server) {
    server.middlewares.use('/grammar/harper.wasm', serveGrammarWasm)
  },
  configurePreviewServer(server) {
    server.middlewares.use('/grammar/harper.wasm', serveGrammarWasm)
  },
}

// https://vite.dev/config/
export default defineConfig({
  define: {
    __BUILD_SHA__: JSON.stringify(buildSha),
    __HARPER_VERSION__: JSON.stringify(JSON.parse(fs.readFileSync(path.join(harper, 'package.json'), 'utf8')).version),
  },
  plugins: [
    react(),
    tailwindcss(),
    grammarFile,
  ],
  esbuild: {
    jsx: 'automatic',
  },
  // The grammar worker loads parts of its library on demand, which the old single-file form can not.
  worker: { format: 'es' },
  optimizeDeps: {
    // Only a worker uses it: found late, it would reload the page in the middle of typing.
    include: ['nspell', 'harper.js'],
    esbuildOptions: {
      jsx: 'automatic',
    },
  },
  build: {
    minify: 'esbuild',
    commonjsOptions: {
      transformMixedEsModules: true,
    },
    rollupOptions: {
      input: {
        main: './index.html',
      },
      output: {
        chunkFileNames: 'assets/[name]-[hash].js',
        assetFileNames: 'assets/[name]-[hash][extname]',
        // Vendor libraries get their own files: they change only when a
        // dependency is upgraded, so a browser keeps them across deploys
        // instead of re-downloading a single multi-megabyte bundle, and the
        // phone can fetch them in parallel with the app's own code.
        manualChunks(id: string) {
          if (!id.includes('node_modules')) return;
          if (id.includes('/react-dom/') || id.includes('/react/') || id.includes('/scheduler/')) return 'vendor-react';
          if (id.includes('react-router')) return 'vendor-router';
          if (id.includes('@tanstack')) return 'vendor-query';
          if (id.includes('framer-motion') || id.includes('motion-dom') || id.includes('motion-utils')) return 'vendor-motion';
          if (id.includes('recharts') || id.includes('d3-')) return 'vendor-charts';
          if (id.includes('lucide-react')) return 'vendor-icons';
          if (id.includes('monaco')) return 'vendor-monaco';
          if (id.includes('react-markdown') || id.includes('remark') || id.includes('rehype') || id.includes('micromark') || id.includes('mdast') || id.includes('hast')) return 'vendor-markdown';
          if (id.includes('@capacitor')) return 'vendor-capacitor';
        },
      },
    },
  },
  resolve: {
    alias: process.env.VITEST
      ? {
          '@monaco-editor/react': path.resolve(__dirname, 'src/test/__mocks__/@monaco-editor/react.tsx'),
          '@monaco-editor/loader': path.resolve(__dirname, 'src/test/__mocks__/@monaco-editor/loader.ts'),
        }
      : {},
  },
  test: {
    globals: true,
    environment: 'happy-dom',
    setupFiles: './src/test/setup.ts',
    // These render whole pages (msw + providers + charts), so they lose the
    // race for CPU when ~80 files run in parallel and were blowing vitest's
    // default 5s budget. Every failure was a bare "Test timed out in 5000ms",
    // never an assertion, and each file passed on its own. 20s keeps a real
    // hang failing rather than hanging forever.
    testTimeout: 20000,
    hookTimeout: 20000,
    // sendspin-js ships extensionless ESM imports that Node cannot resolve;
    // inlining lets Vite transform it (the shape test uses the real library).
    server: { deps: { inline: ['@sendspin/sendspin-js'] } },
    exclude: [
      '**/e2e/**/*.spec.ts',
      '**/node_modules/**',
      '**/dist/**',
      '**/android/**',
    ],
  },
  server: {
    proxy: devProxy,
  }
})
