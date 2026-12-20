import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AgentEditor } from '../components/AgentEditor'
import { useDocumentTitle } from '../hooks/useDocumentTitle'
import { api, ApiError, resetApiKeyPrompt } from '../lib/api'
import type { AgentContent, AgentDetail, AgentSummary, AgentImportBody } from '../lib/types'

interface EditorState {
  key: string
  agent: AgentDetail | null
  template?: AgentContent | null
}

function errorMessage(exc: unknown): string {
  return exc instanceof Error ? exc.message : String(exc)
}

function formatDate(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function summaryStatus(agent: AgentSummary): string {
  if (agent.published_version != null && agent.has_unpublished_changes) {
    return `已发布 v${agent.published_version} · 草稿 v${agent.draft_version ?? '?'}`
  }
  if (agent.published_version != null) return `已发布 v${agent.published_version}`
  if (agent.draft_version != null) return `草稿 v${agent.draft_version}（未发布）`
  return '未发布'
}

function downloadJson(filename: string, content: string): void {
  if (typeof URL.createObjectURL !== 'function') {
    throw new Error('当前浏览器不支持文件下载')
  }
  const blob = new Blob([content], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

export function Agents() {
  useDocumentTitle('Agent 管理')
  const queryClient = useQueryClient()
  const [editor, setEditor] = useState<EditorState | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  const [importOpen, setImportOpen] = useState(false)
  const [importText, setImportText] = useState('')
  const [actionError, setActionError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const agentsQuery = useQuery({ queryKey: ['agents'], queryFn: api.listAgents })
  const toolsQuery = useQuery({ queryKey: ['agent-tools'], queryFn: api.listAgentTools })
  const runtimeQuery = useQuery({ queryKey: ['agent-runtime'], queryFn: api.getAgentRuntime })

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['agents'] })
  }

  const copy = useMutation({
    mutationFn: async (input: { id: string; preset: boolean }) => {
      const detail = await api.copyAgent(input.id)
      return { detail, preset: input.preset }
    },
    onSuccess: ({ detail, preset }) => {
      invalidate()
      setActionError(null)
      setNotice(
        preset
          ? `已基于预设创建自定义 Agent「${detail.name}」（草稿 v${detail.draft_version ?? 1}）`
          : `已复制为「${detail.name}」`,
      )
    },
    onError: (exc) => setActionError(`复制失败：${errorMessage(exc)}`),
  })

  const remove = useMutation({
    mutationFn: (id: string) => api.deleteAgent(id),
    onSuccess: (_data, id) => {
      setConfirmDelete(null)
      setActionError(null)
      setNotice('已删除 Agent 定义；历史任务中的版本快照仍然保留。')
      if (editor?.agent?.id === id) setEditor(null)
      invalidate()
    },
    onError: (exc) => {
      setConfirmDelete(null)
      setActionError(`删除失败：${errorMessage(exc)}`)
    },
  })

  const startEdit = async (id: string) => {
    setActionError(null)
    setNotice(null)
    try {
      const detail = await api.getAgent(id)
      setEditor({ key: detail.id, agent: detail })
    } catch (exc) {
      setActionError(`加载 Agent 失败：${errorMessage(exc)}`)
    }
  }

  const startFromPreset = async (id: string) => {
    setActionError(null)
    setNotice(null)
    try {
      const detail = await api.getAgent(id)
      const content = detail.published?.content ?? detail.versions?.[0]?.content ?? null
      if (!content) throw new Error('预设内容不可用')
      setEditor({
        key: `preset-${id}-${Date.now()}`,
        agent: null,
        template: { ...content, name: `${detail.name} 副本` },
      })
    } catch (exc) {
      setActionError(`加载预设失败：${errorMessage(exc)}`)
    }
  }

  const handleExport = async (id: string, name: string) => {
    setActionError(null)
    setNotice(null)
    try {
      const payload = await api.exportAgent(id)
      const safeName = name.replace(/[^\w\u4e00-\u9fa5-]+/g, '-').slice(0, 40) || 'agent'
      downloadJson(`${safeName}.agent.json`, JSON.stringify(payload, null, 2))
      setNotice(`已导出「${name}」的 JSON 定义。`)
    } catch (exc) {
      setActionError(`导出失败：${errorMessage(exc)}`)
    }
  }

  const handleImport = async () => {
    setActionError(null)
    setNotice(null)
    try {
      let parsed: unknown
      try {
        parsed = JSON.parse(importText)
      } catch {
        throw new Error('不是合法的 JSON 文本')
      }
      if (parsed == null || typeof parsed !== 'object') {
        throw new Error('导入内容必须是 JSON 对象')
      }
      const candidate = parsed as Partial<AgentImportBody>
      if (candidate.format !== 'agent-workbench.agent/v1' || !candidate.agent) {
        throw new Error('导入格式需为导出文件（format=agent-workbench.agent/v1 且包含 agent）')
      }
      const detail = await api.importAgent({
        format: candidate.format,
        agent: candidate.agent,
      })
      invalidate()
      setImportOpen(false)
      setImportText('')
      setEditor({ key: detail.id, agent: detail })
      setNotice(`已导入 Agent「${detail.name}」为草稿 v${detail.draft_version ?? 1}。`)
    } catch (exc) {
      setActionError(`导入失败：${errorMessage(exc)}`)
    }
  }

  const authFailed = [agentsQuery, toolsQuery, runtimeQuery].some(
    (query) => query.error instanceof ApiError && query.error.status === 401,
  )
  const loadError = agentsQuery.error ?? toolsQuery.error ?? runtimeQuery.error
  const presets = agentsQuery.data?.presets ?? []
  const custom = agentsQuery.data?.custom ?? []

  return (
    <div className="wrap min-w-0 space-y-5 pb-10 pt-10">
      <header className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1">
          <p className="micro">用户自定义 Agent · 草稿 / 版本 / 工具白名单</p>
          <h1 className="display mt-1 text-2xl font-extrabold text-ink">Agent 管理</h1>
          <p className="mt-2 max-w-3xl text-sm leading-6 text-ink-soft">
            基于内置预设复制或从空白创建自己的
            Agent，配置系统提示词、模型、可用工具、长期记忆与预算；
            发布前可以先对话式试运行。平台安全规则、高风险审批与出网检测始终由平台强制执行，不能被提示词移除。
          </p>
        </div>
        <Link to="/" className="btn ghost">
          ◂ 返回任务列表
        </Link>
        <button
          type="button"
          className="btn ghost"
          onClick={() => {
            setImportOpen((open) => !open)
            setActionError(null)
          }}
          aria-expanded={importOpen}
        >
          {importOpen ? '收起导入' : '导入 JSON'}
        </button>
        <button
          type="button"
          className="btn"
          onClick={() => {
            setActionError(null)
            setNotice(null)
            setEditor({ key: `new-${Date.now()}`, agent: null, template: null })
          }}
        >
          新建 Agent
        </button>
      </header>

      {authFailed && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 rounded-lg border border-danger/40 bg-danger/10 px-4 py-2.5"
        >
          <span className="text-sm font-semibold text-danger">需要 API key</span>
          <span className="text-[13px] text-ink-soft">请提供正确的密钥后重试。</span>
          <button
            type="button"
            className="btn ghost ml-auto"
            onClick={() => {
              resetApiKeyPrompt()
              void agentsQuery.refetch()
              void toolsQuery.refetch()
              void runtimeQuery.refetch()
            }}
          >
            重试
          </button>
        </div>
      )}

      {loadError && !authFailed && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 rounded-lg border border-danger/40 bg-danger/10 px-4 py-2.5"
        >
          <span className="text-sm text-danger">Agent 数据加载失败：{errorMessage(loadError)}</span>
          <button
            type="button"
            className="btn ghost ml-auto"
            onClick={() => {
              void agentsQuery.refetch()
              void toolsQuery.refetch()
              void runtimeQuery.refetch()
            }}
          >
            重试 ↻
          </button>
        </div>
      )}

      {actionError && (
        <p
          role="alert"
          className="rounded-md border border-danger/40 bg-danger/10 px-3 py-2 font-mono text-[12px] text-danger"
        >
          {actionError}
        </p>
      )}
      {notice && (
        <p
          role="status"
          className="rounded-md border border-hud bg-paper/50 px-3 py-2 font-mono text-[12px] text-lime"
        >
          {notice}
        </p>
      )}

      {importOpen && (
        <section className="hud-panel p-4" aria-label="导入 Agent 面板">
          <label className="block text-[12px] text-ink-soft">
            粘贴导出的 Agent JSON（format=agent-workbench.agent/v1）
            <textarea
              value={importText}
              onChange={(event) => setImportText(event.target.value)}
              rows={6}
              aria-label="导入 Agent JSON"
              placeholder='{"format":"agent-workbench.agent/v1","agent":{...}}'
              className="mt-2 w-full resize-y rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-[12px] text-ink"
            />
          </label>
          <div className="mt-2 flex gap-2">
            <button
              type="button"
              className="btn"
              disabled={importText.trim().length === 0}
              onClick={() => void handleImport()}
            >
              确认导入
            </button>
            <button
              type="button"
              className="btn ghost"
              onClick={() => {
                setImportOpen(false)
                setImportText('')
              }}
            >
              取消
            </button>
          </div>
        </section>
      )}

      {editor && (
        <AgentEditor
          key={editor.key}
          agent={editor.agent}
          template={editor.template}
          tools={toolsQuery.data ?? []}
          runtime={runtimeQuery.data ?? null}
          onSaved={(detail) => {
            setEditor((prev) =>
              prev ? { ...prev, agent: detail } : { key: detail.id, agent: detail },
            )
            invalidate()
          }}
          onClose={() => setEditor(null)}
        />
      )}

      <section aria-label="内置预设" className="space-y-2">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <h2 className="display text-base font-bold text-ink">内置预设（只读）</h2>
            <p className="mt-1 text-[12px] text-ink-soft">
              现有四个内置角色作为只读模板提供；不能修改或删除，可以复制为自己的 Agent 或导出参考。
            </p>
          </div>
          <span className="micro">共 {presets.length} 个预设</span>
        </div>
        <div className="grid gap-3 md:grid-cols-2">
          {presets.map((preset) => (
            <article key={preset.id} className="hud-panel min-w-0 p-4">
              <div className="flex flex-wrap items-start gap-2">
                <div className="min-w-0 flex-1">
                  <h3 className="display text-sm font-bold text-ink">{preset.name}</h3>
                  <p className="mt-1 break-all font-mono text-[11px] text-muted">{preset.id}</p>
                </div>
                <span className="rounded-md border border-hud px-2 py-1 font-mono text-[11px] text-ink-soft">
                  只读 · 发布 v{preset.published_version ?? 1}
                </span>
              </div>
              <p className="mt-2 text-[12.5px] leading-6 text-ink-soft">{preset.description}</p>
              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  className="pill"
                  disabled={copy.isPending}
                  aria-label={`复制预设 ${preset.name}`}
                  onClick={() => copy.mutate({ id: preset.id, preset: true })}
                >
                  复制为自定义 Agent
                </button>
                <button
                  type="button"
                  className="pill"
                  aria-label={`基于 ${preset.name} 新建`}
                  onClick={() => void startFromPreset(preset.id)}
                >
                  基于此新建
                </button>
                <button
                  type="button"
                  className="pill"
                  aria-label={`导出预设 ${preset.name}`}
                  onClick={() => void handleExport(preset.id, preset.name)}
                >
                  导出 JSON
                </button>
              </div>
            </article>
          ))}
        </div>
      </section>

      <section aria-label="自定义 Agent" className="space-y-2">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <h2 className="display text-base font-bold text-ink">自定义 Agent</h2>
            <p className="mt-1 text-[12px] text-ink-soft">
              单实例内对所有使用者可见；删除正在被运行中任务使用的定义会被拒绝，历史任务保留版本快照。
            </p>
          </div>
          <span className="micro">共 {custom.length} 个</span>
        </div>
        {agentsQuery.isPending ? (
          <p className="hud-panel px-4 py-8 text-center text-sm text-muted">正在加载 Agent…</p>
        ) : custom.length === 0 && !agentsQuery.isError ? (
          <div className="hud-panel px-4 py-8 text-center">
            <h3 className="display text-base font-bold text-ink">还没有自定义 Agent</h3>
            <p className="mx-auto mt-2 max-w-md text-sm leading-6 text-ink-soft">
              从内置预设复制、导入 JSON，或从空白创建一个新的 Agent。
            </p>
          </div>
        ) : custom.length > 0 ? (
          <div className="hud-panel overflow-hidden">
            <div className="overflow-x-auto">
              <table className="data-table">
                <caption className="sr-only">自定义 Agent 列表（{custom.length} 个）</caption>
                <thead>
                  <tr>
                    <th scope="col">名称</th>
                    <th scope="col">说明</th>
                    <th scope="col">版本状态</th>
                    <th scope="col">更新时间</th>
                    <th scope="col">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {custom.map((item) => (
                    <tr key={item.id}>
                      <td className="font-semibold text-ink">
                        {item.name}
                        <span className="mt-0.5 block font-mono text-[11px] font-normal text-muted">
                          {item.id.slice(0, 8)} · {item.category}
                        </span>
                      </td>
                      <td className="max-w-[280px] text-[12.5px] text-ink-soft">
                        {item.description || '—'}
                      </td>
                      <td className="font-mono text-[12px]">{summaryStatus(item)}</td>
                      <td className="font-mono text-[12px]">{formatDate(item.updated_at)}</td>
                      <td>
                        <span className="flex flex-wrap gap-1.5">
                          <button
                            type="button"
                            className="pill"
                            aria-label={`编辑 ${item.name}`}
                            onClick={() => void startEdit(item.id)}
                          >
                            编辑
                          </button>
                          <button
                            type="button"
                            className="pill"
                            disabled={copy.isPending}
                            aria-label={`复制 ${item.name}`}
                            onClick={() => copy.mutate({ id: item.id, preset: false })}
                          >
                            复制
                          </button>
                          <button
                            type="button"
                            className="pill"
                            aria-label={`导出 ${item.name}`}
                            onClick={() => void handleExport(item.id, item.name)}
                          >
                            导出
                          </button>
                          {confirmDelete === item.id ? (
                            <>
                              <button
                                type="button"
                                className="pill text-danger"
                                disabled={remove.isPending}
                                onClick={() => remove.mutate(item.id)}
                              >
                                确认删除
                              </button>
                              <button
                                type="button"
                                className="pill"
                                disabled={remove.isPending}
                                onClick={() => setConfirmDelete(null)}
                              >
                                取消
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              className="pill text-danger"
                              aria-label={`删除 ${item.name}`}
                              onClick={() => setConfirmDelete(item.id)}
                            >
                              删除
                            </button>
                          )}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : null}
      </section>
    </div>
  )
}

export default Agents
