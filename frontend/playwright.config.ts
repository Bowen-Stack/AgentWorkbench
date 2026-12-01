import { existsSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, devices } from '@playwright/test'

const frontendDir = path.dirname(fileURLToPath(import.meta.url))
const repoRoot = path.resolve(frontendDir, '..')
const win = process.platform === 'win32'
const venvPython = path.join(
  repoRoot,
  '.venv',
  win ? 'Scripts' : 'bin',
  win ? 'python.exe' : 'python',
)
// CI installs the backend into the runner's Python (no .venv); fall back to PATH python.
const backendPython = existsSync(venvPython) ? venvPython : 'python'

export default defineConfig({
  testDir: './e2e',
  timeout: 90_000,
  expect: { timeout: 10_000 },
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5173',
    trace: 'on-first-retry',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: [
    {
      command: `"${backendPython}" -m uvicorn --factory agent_workbench.api.main:create_app --port 8000`,
      cwd: repoRoot,
      port: 8000,
      reuseExistingServer: true,
      timeout: 120_000,
    },
    {
      command: 'npm run dev',
      cwd: frontendDir,
      port: 5173,
      reuseExistingServer: true,
      timeout: 120_000,
    },
  ],
})
