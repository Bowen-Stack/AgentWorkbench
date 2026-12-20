import { existsSync, mkdtempSync, readFileSync, rmSync, statSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, devices } from '@playwright/test'

const frontendDir = path.dirname(fileURLToPath(import.meta.url))
const repoRoot = path.resolve(frontendDir, '..')
const win = process.platform === 'win32'

function venvPythonAt(root: string): string {
  return path.join(root, '.venv', win ? 'Scripts' : 'bin', win ? 'python.exe' : 'python')
}

/** A git worktree has a .git file pointing at <main>/.git/worktrees/<name>. */
function linkedMainRoot(): string | null {
  const dotGit = path.join(repoRoot, '.git')
  try {
    if (!statSync(dotGit).isFile()) return null
    const match = /^gitdir:\s*(.+)$/m.exec(readFileSync(dotGit, 'utf8'))
    if (!match) return null
    return path.resolve(path.dirname(dotGit), path.dirname(match[1].trim()), '..', '..')
  } catch {
    return null
  }
}

const mainRoot = linkedMainRoot()
const pythonCandidates = [
  process.env.AW_E2E_PYTHON,
  venvPythonAt(repoRoot),
  mainRoot ? venvPythonAt(mainRoot) : null,
].filter((candidate): candidate is string => Boolean(candidate))
// CI installs the backend into the runner's Python (no .venv); fall back to PATH python.
const backendPython = pythonCandidates.find((candidate) => existsSync(candidate)) ?? 'python'

// AW3-11: e2e must never reuse a developer's :8000 backend or read its local env.
// Use dedicated ports, a throwaway working/data directory, scripted mock model and
// the fake browser so the run is hermetic and deterministic.
const backendPort = Number(process.env.AW_E2E_BACKEND_PORT ?? 18080)
const frontendPort = Number(process.env.AW_E2E_FRONTEND_PORT ?? 15173)
const dataDir = mkdtempSync(path.join(os.tmpdir(), 'aw-e2e-'))
const cleanup = (): void => {
  try {
    rmSync(dataDir, { recursive: true, force: true })
  } catch {
    /* server may still hold a file handle on Windows; temp dir is disposable */
  }
}
process.once('exit', cleanup)
process.once('SIGINT', cleanup)
process.once('SIGTERM', cleanup)

// Prefer this worktree's source over an editable install pointing at another checkout.
const pythonPath = [path.join(repoRoot, 'src'), process.env.PYTHONPATH]
  .filter(Boolean)
  .join(path.delimiter)

const backendEnv: Record<string, string> = {
  PYTHONPATH: pythonPath,
  AW_API_HOST: '127.0.0.1',
  AW_API_PORT: String(backendPort),
  AW_API_KEY: '',
  AW_LLM_API_KEY: '',
  AW_LLM_BASE_URL: '',
  AW_LLM_MODEL: '',
  AW_LLM_PROVIDER: 'openai',
  AW_LLM_MODE: 'live',
  AW_ALLOW_MOCK: 'true',
  AW_BROWSER_MODE: 'fake',
  AW_SANDBOX_MODE: 'local',
  AW_ALLOW_INSECURE_SANDBOX: 'true',
  AW_ARTIFACTS_DIR: path.join(dataDir, 'artifacts'),
  AW_CHECKPOINT_DB: path.join(dataDir, 'artifacts', 'checkpoints.db'),
  AW_STATE_DB: path.join(dataDir, 'artifacts', 'workbench.db'),
  AW_LOG_LEVEL: 'WARNING',
}

export default defineConfig({
  testDir: './e2e',
  timeout: 90_000,
  expect: { timeout: 10_000 },
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: `http://127.0.0.1:${frontendPort}`,
    trace: 'on-first-retry',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: [
    {
      command: `"${backendPython}" -m uvicorn --factory agent_workbench.api.main:create_app --host 127.0.0.1 --port ${backendPort} --no-proxy-headers`,
      cwd: dataDir,
      port: backendPort,
      reuseExistingServer: false,
      timeout: 120_000,
      env: backendEnv,
    },
    {
      command: `npm run dev -- --host 127.0.0.1 --port ${frontendPort} --strictPort`,
      cwd: frontendDir,
      port: frontendPort,
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        AW_PROXY_TARGET: `http://127.0.0.1:${backendPort}`,
      },
    },
  ],
})
