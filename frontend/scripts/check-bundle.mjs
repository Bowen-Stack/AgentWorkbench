/**
 * FE-03 bundle size budget: fail if any built JS/CSS chunk exceeds 500 kB raw
 * (same unit Vite reports). Run `npm run build` first, then `npm run size`.
 */
import { readdirSync, statSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const BUDGET_BYTES = 500 * 1000
const assetsDir = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'dist', 'assets')

let files
try {
    files = readdirSync(assetsDir)
} catch {
    console.error('dist/assets not found — run `npm run build` first')
    process.exit(1)
}

let failed = false
for (const file of files.filter((f) => /\.(js|css)$/.test(f)).sort()) {
    const size = statSync(path.join(assetsDir, file)).size
    const ok = size <= BUDGET_BYTES
    console.log(
        `${ok ? 'ok  ' : 'FAIL'} ${String((size / 1000).toFixed(2)).padStart(9)} kB  ${file}`,
    )
    if (!ok) failed = true
}

if (failed) {
    console.error(`bundle budget exceeded: every chunk must be <= ${BUDGET_BYTES / 1000} kB`)
    process.exit(1)
}
console.log('bundle size budget ok')
