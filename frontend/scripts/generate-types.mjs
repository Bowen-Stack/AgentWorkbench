/**
 * ARCH-09: generate src/lib/api-types.ts from the FastAPI OpenAPI schema.
 *
 * Steps (cross-platform wrapper around the two canonical commands):
 *   1. <repo>/.venv python -c "from agent_workbench.api.main import create_app; import json;
 *      print(json.dumps(create_app().openapi()))"  → frontend/openapi.json
 *      (the app logs JSON lines to stdout; the schema is the last JSON line)
 *   2. npx openapi-typescript frontend/openapi.json -o src/lib/api-types.ts
 *
 * openapi.json is a generated artifact (gitignored); api-types.ts is committed so
 * typecheck/build work without a Python environment. Run: npm run types:generate
 */
import { execFileSync } from 'node:child_process'
import { existsSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const repoRoot = path.resolve(frontendDir, '..')
const win = process.platform === 'win32'
const venvPython = path.join(
    repoRoot,
    '.venv',
    win ? 'Scripts' : 'bin',
    win ? 'python.exe' : 'python',
)
const python = existsSync(venvPython) ? venvPython : 'python'

const stdout = execFileSync(
    python,
    [
        '-c',
        'from agent_workbench.api.main import create_app; import json; print(json.dumps(create_app().openapi()))',
    ],
    { cwd: repoRoot, encoding: 'utf8', maxBuffer: 32 * 1024 * 1024 },
)

// The backend may emit structured log lines before the schema; pick the last
// line that parses as an OpenAPI document.
let schema
for (const line of stdout.split('\n').reverse()) {
    const trimmed = line.trim()
    if (!trimmed.startsWith('{')) continue
    try {
        const parsed = JSON.parse(trimmed)
        if (parsed.openapi && parsed.paths) {
            schema = parsed
            break
        }
    } catch {
        /* not JSON — keep scanning */
    }
}
if (!schema) {
    console.error('could not locate an OpenAPI document in backend stdout')
    process.exit(1)
}

const schemaPath = path.join(frontendDir, 'openapi.json')
writeFileSync(schemaPath, `${JSON.stringify(schema, null, 2)}\n`)

const cli = path.join(frontendDir, 'node_modules', 'openapi-typescript', 'bin', 'cli.js')
execFileSync(process.execPath, [cli, schemaPath, '-o', path.join('src', 'lib', 'api-types.ts')], {
    cwd: frontendDir,
    stdio: 'inherit',
})
console.log('generated src/lib/api-types.ts from backend OpenAPI schema')
