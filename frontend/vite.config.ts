import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  build: {
    rolldownOptions: {
      output: {
        /* split heavy vendors so no single chunk exceeds the 500 kB budget. */
        codeSplitting: {
          groups: [
            {
              name: 'vendor-d3',
              test: /[\\/]node_modules[\\/](victory-vendor|d3-[^\\/]+|internmap|delaunator|robust-predicates)[\\/]/,
              priority: 40,
            },
            {
              name: 'vendor-state',
              test: /[\\/]node_modules[\\/](@reduxjs[\\/]toolkit|redux|redux-thunk|immer|react-redux|reselect|use-sync-external-store)[\\/]/,
              priority: 35,
            },
            {
              name: 'vendor-charts',
              test: /[\\/]node_modules[\\/](recharts|es-toolkit|decimal\.js-light|eventemitter3|clsx|tiny-invariant)[\\/]/,
              priority: 30,
            },
            {
              name: 'vendor-motion',
              test: /[\\/]node_modules[\\/](framer-motion|motion-dom|motion-utils)[\\/]/,
              priority: 20,
            },
            {
              name: 'vendor-markdown',
              test: /[\\/]node_modules[\\/](react-markdown|unified|remark-[^\\/]+|rehype-[^\\/]+|micromark[^\\/]*|mdast-[^\\/]+|hast-[^\\/]+|unist-[^\\/]+|vfile[^\\/]*|bail|trough|decode-named-character-reference|character-entities[^\\/]*|character-reference-invalid|property-information|space-separated-tokens|comma-separated-tokens|zwitch|ccount|escape-string-regexp|markdown-table|longest-streak|html-url-attributes|devlop|estree-util-is-identifier-name|is-plain-obj|trim-lines|web-namespaces|html-void-elements|stringify-entities|is-alphabetical|is-alphanumerical|is-decimal|is-hexadecimal|parse-entities|collapse-white-space|direction|style-to-object|inline-style-parser)[\\/]/,
              priority: 20,
            },
            { name: 'vendor', test: /[\\/]node_modules[\\/]/, priority: 10 },
          ],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        // e2e passes AW_PROXY_TARGET so it never depends on a developer's :8000.
        target: process.env.AW_PROXY_TARGET ?? 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
