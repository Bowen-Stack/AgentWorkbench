import { useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import { scanPromptForSecrets } from '../lib/agentSecretScan'
import { eventLabel, eventReason } from '../lib/eventLabels'
import type {
  AgentContent,
  AgentDetail,
  AgentEvent,
  AgentRuntimeInfo,
  AgentToolInfo,
  AgentVersion,
} from '../lib/types'

interface AgentEditorProps {
  agent: AgentDetail | null
  template?: AgentContent | null
  tools: AgentToolInfo[]
  runtime: AgentRuntimeInfo | null
  onSaved: (detail: AgentDetail) => void
  onClose: () => void
}

interface DryToolCall {
  id: string
  name: string
  arguments: Record<string, unknown>
  status: 'called' | 'ok' | 'failed'
  result?: string | null
  error?: string | null
}

interface DryApproval {
  approvalId: string
  taskId: string
  name: string
  arguments: Record<string, unknown>
  riskLevel?: string | null
  timeoutS?: number | null
  status: 'pending' | 'submitting'
}

const EMPTY_CONTENT: AgentContent = {
  name: '',
  description: '',
  icon: 'bot',
  category: 'general',
  spec: {
    system_prompt: '',
    model: { provider: 'deployment', model: '', temperature: 0.7, max_tokens: null },
    tools: [],
    memory: { enabled: false, namespace: 'default' },
    max_steps: 20,
    token_budget: 200_000,
  },
}

const VERSION_STATUS_LABEL: Record<AgentVersion['status'], string> = {
  draft: '草稿',
  published: '已发布',
  superseded: '历史草稿（已被替代）',
}

function errorMessage(exc: unknown): string {
  return exc instanceof Error ? exc.message : String(exc)
}

function formatDate(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function parsePositiveInt(value: string, label: string, min: number, max: number): number {
  const parsed = Number(value)
  if (!Number.isInteger(parsed) || parsed < min || parsed > max) {
    throw new Error(`${label}必须是 ${min}–${max} 之间的整数`)
  }
  return parsed
}

export function AgentEditor({
  agent,
  template,
  tools,
  runtime,
  onSaved,
  onClose,
}: AgentEditorProps) {
  const source = agent?.draft?.content ?? agent?.published?.content ?? template ?? EMPTY_CONTENT
  const sourceModel = source.spec.model ?? EMPTY_CONTENT.spec.model!
  const sourceMemory = source.spec.memory ?? EMPTY_CONTENT.spec.memory!
  const sourceTools = source.spec.tools ?? []
  const [name, setName] = useState(source.name)
  const [description, setDescription] = useState(source.description)
  const [icon, setIcon] = useState(source.icon)
  const [category, setCategory] = useState(source.category)
  const [systemPrompt, setSystemPrompt] = useState(source.spec.system_prompt)
  const [provider, setProvider] = useState(sourceModel.provider)
  const [model, setModel] = useState(sourceModel.model)
  const [temperature, setTemperature] = useState(String(sourceModel.temperature))
  const [maxTokens, setMaxTokens] = useState(
    sourceModel.max_tokens != null ? String(sourceModel.max_tokens) : '',
  )
  const [selectedTools, setSelectedTools] = useState<string[]>(sourceTools)
  const [memoryEnabled, setMemoryEnabled] = useState(sourceMemory.enabled)
  const [memoryNamespace, setMemoryNamespace] = useState(sourceMemory.namespace)
  const [maxSteps, setMaxSteps] = useState(String(source.spec.max_steps))
  const [tokenBudget, setTokenBudget] = useState(String(source.spec.token_budget))
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState<'save' | 'publish' | 'version' | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [dryInput, setDryInput] = useState('')
  const [dryTarget, setDryTarget] = useState(agent?.draft?.id ?? agent?.published?.id ?? '')
  const [dryRunning, setDryRunning] = useState(false)
  const [dryStatus, setDryStatus] = useState<
    'idle' | 'running' | 'completed' | 'failed' | 'aborted'
  >('idle')
  const [dryOutput, setDryOutput] = useState('')
  const [dryTools, setDryTools] = useState<DryToolCall[]>([])
  const [dryTrace, setDryTrace] = useState<AgentEvent[]>([])
  const [dryError, setDryError] = useState<string | null>(null)
  const [dryApprovals, setDryApprovals] = useState<DryApproval[]>([])
  const [dryApprovalError, setDryApprovalError] = useState<string | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  useEffect(
    () => () => {
      abortRef.current?.abort()
    },
    [],
  )

  const draftVersionId = agent?.draft?.id
  const publishedVersionId = agent?.published?.id
  const validDryTargets = [draftVersionId, publishedVersionId].filter((value): value is string =>
    Boolean(value),
  )
  const effectiveDryTarget = validDryTargets.includes(dryTarget)
    ? dryTarget
    : (draftVersionId ?? publishedVersionId ?? '')

  const secretWarnings = scanPromptForSecrets(systemPrompt)
  const providerOptions = Array.from(new Set(['deployment', ...(runtime?.providers ?? [])]))
  const currentPublishedId = agent?.published_version_id ?? null
  const canPublishDirectly = Boolean(agent?.draft) && !dirty
  const publishDisabled = busy !== null || (Boolean(agent) && !agent?.draft && !dirty)

  const markDirty = () => {
    setDirty(true)
    setNotice(null)
  }

  const toggleTool = (toolName: string) => {
    markDirty()
    setSelectedTools((prev) =>
      prev.includes(toolName) ? prev.filter((item) => item !== toolName) : [...prev, toolName],
    )
  }

  const buildContent = (): AgentContent => {
    const trimmedName = name.trim()
    if (!trimmedName) throw new Error('名称不能为空')
    if (trimmedName.length > 80) throw new Error('名称不能超过 80 个字符')
    if (!systemPrompt.trim()) throw new Error('系统提示词不能为空')
    if (systemPrompt.length > 20_000) throw new Error('系统提示词不能超过 20000 个字符')
    if (!/^[a-z0-9_-]{1,32}$/.test(icon))
      throw new Error('图标标识需为 1–32 位小写字母、数字、_ 或 -')
    if (!/^[a-z0-9_-]{1,32}$/.test(category)) {
      throw new Error('类别需为 1–32 位小写字母、数字、_ 或 -')
    }
    const temp = Number(temperature)
    if (!Number.isFinite(temp) || temp < 0 || temp > 2) throw new Error('温度必须在 0–2 之间')
    let parsedMaxTokens: number | null = null
    if (maxTokens.trim() !== '') {
      parsedMaxTokens = parsePositiveInt(maxTokens, '最大输出 token', 16, 32_768)
    }
    if (!/^[a-z0-9][a-z0-9_-]{0,47}$/.test(memoryNamespace)) {
      throw new Error('记忆命名空间需为 1–48 位小写字母、数字、_ 或 -，且以字母或数字开头')
    }
    const steps = parsePositiveInt(maxSteps, '最大步数', 1, 200)
    const budget = parsePositiveInt(tokenBudget, 'token 预算', 500, 2_000_000)
    return {
      name: trimmedName,
      description: description.trim(),
      icon,
      category,
      spec: {
        system_prompt: systemPrompt,
        model: {
          provider,
          model: model.trim(),
          temperature: temp,
          max_tokens: parsedMaxTokens,
        },
        tools: selectedTools,
        memory: { enabled: memoryEnabled, namespace: memoryNamespace },
        max_steps: steps,
        token_budget: budget,
      },
    }
  }

  const saveDraftInternal = async (): Promise<AgentDetail> => {
    const content = buildContent()
    const detail = agent
      ? await api.updateAgent(agent.id, content)
      : await api.createAgent({
          name: content.name,
          description: content.description,
          icon: content.icon,
          category: content.category,
          spec: content.spec,
        })
    setDirty(false)
    return detail
  }

  const handleSave = async () => {
    setBusy('save')
    setFormError(null)
    setNotice(null)
    try {
      const detail = await saveDraftInternal()
      onSaved(detail)
      setNotice(`已保存草稿 v${detail.draft_version ?? ''}`)
    } catch (exc) {
      setFormError(errorMessage(exc))
    } finally {
      setBusy(null)
    }
  }

  const handlePublish = async () => {
    setBusy('publish')
    setFormError(null)
    setNotice(null)
    try {
      let detail = agent
      if (!detail || !canPublishDirectly) {
        detail = await saveDraftInternal()
        onSaved(detail)
      }
      const draft = detail.draft
      if (!draft) throw new Error('没有可发布的草稿版本，请先保存草稿')
      const published = await api.publishAgent(detail.id, draft.id)
      onSaved(published)
      setDirty(false)
      setNotice(`已发布版本 v${published.published_version ?? ''}`)
    } catch (exc) {
      setFormError(errorMessage(exc))
    } finally {
      setBusy(null)
    }
  }

  const handlePublishVersion = async (version: AgentVersion) => {
    if (!agent) return
    setBusy('version')
    setFormError(null)
    setNotice(null)
    try {
      const published = await api.publishAgent(agent.id, version.id)
      onSaved(published)
      setDirty(false)
      setNotice(`已发布版本 v${published.published_version ?? version.version}`)
    } catch (exc) {
      setFormError(errorMessage(exc))
    } finally {
      setBusy(null)
    }
  }

  const handleRollback = async (version: AgentVersion) => {
    if (!agent) return
    setBusy('version')
    setFormError(null)
    setNotice(null)
    try {
      const rolled = await api.rollbackAgent(agent.id, version.version)
      onSaved(rolled)
      setDirty(false)
      setNotice(
        `已回滚：以 v${version.version} 的内容创建新版本 v${rolled.published_version ?? ''}`,
      )
    } catch (exc) {
      setFormError(errorMessage(exc))
    } finally {
      setBusy(null)
    }
  }

  const runDryRun = async () => {
    if (!agent) return
    const message = dryInput.trim()
    if (!message) {
      setDryError('请输入试运行消息')
      return
    }
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    setDryRunning(true)
    setDryStatus('running')
    setDryError(null)
    setDryOutput('')
    setDryTools([])
    setDryTrace([])
    setDryApprovals([])
    setDryApprovalError(null)
    try {
      await api.dryRunAgent(
        agent.id,
        { message, version_id: effectiveDryTarget || undefined },
        (event) => {
          setDryTrace((prev) => [...prev.slice(-49), event])
          const payload = event.payload
          if (event.type === 'agent.stream') {
            const delta = typeof payload.delta === 'string' ? payload.delta : ''
            if (delta) setDryOutput((prev) => prev + delta)
          } else if (event.type === 'tool.called') {
            const id = String(payload.tool_call_id ?? event.id)
            setDryTools((prev) => [
              ...prev,
              {
                id,
                name: String(payload.name ?? ''),
                arguments: (payload.arguments ?? {}) as Record<string, unknown>,
                status: 'called',
              },
            ])
          } else if (event.type === 'approval.required') {
            const approvalId = String(payload.approval_id ?? '')
            if (!approvalId) return
            setDryApprovals((prev) =>
              prev.some((item) => item.approvalId === approvalId)
                ? prev
                : [
                    ...prev,
                    {
                      approvalId,
                      taskId: event.task_id,
                      name: String(payload.name ?? ''),
                      arguments: (payload.arguments ?? {}) as Record<string, unknown>,
                      riskLevel: payload.risk_level == null ? null : String(payload.risk_level),
                      timeoutS: typeof payload.timeout_s === 'number' ? payload.timeout_s : null,
                      status: 'pending',
                    },
                  ],
            )
          } else if (event.type === 'approval.decided' || event.type === 'approval.timeout') {
            const approvalId = String(payload.approval_id ?? '')
            setDryApprovals((prev) => prev.filter((item) => item.approvalId !== approvalId))
          } else if (event.type === 'tool.result' || event.type === 'tool.failed') {
            const id = String(payload.tool_call_id ?? '')
            setDryTools((prev) =>
              prev.map((item) =>
                item.id === id
                  ? {
                      ...item,
                      status: event.type === 'tool.result' ? 'ok' : 'failed',
                      result: payload.result == null ? null : String(payload.result as string),
                      error: payload.error == null ? null : String(payload.error as string),
                    }
                  : item,
              ),
            )
          } else if (event.type === 'task.completed') {
            setDryApprovals([])
            setDryStatus('completed')
            if (typeof payload.output === 'string' && payload.output) {
              setDryOutput((prev) => prev || String(payload.output))
            }
          } else if (event.type === 'task.failed') {
            setDryApprovals([])
            setDryStatus('failed')
            setDryError(String(payload.error ?? '试运行失败'))
          } else if (event.type === 'task.cancelled') {
            setDryApprovals([])
            setDryStatus('aborted')
          }
        },
        controller.signal,
      )
      setDryApprovals([])
      setDryStatus((prev) => (prev === 'running' ? 'completed' : prev))
    } catch (exc) {
      if (exc instanceof DOMException && exc.name === 'AbortError') {
        setDryStatus('aborted')
      } else if (exc instanceof Error && exc.name === 'AbortError') {
        setDryStatus('aborted')
      } else {
        setDryError(errorMessage(exc))
        setDryStatus('failed')
      }
    } finally {
      setDryRunning(false)
      if (abortRef.current === controller) abortRef.current = null
    }
  }

  const stopDryRun = () => {
    setDryApprovals([])
    abortRef.current?.abort()
  }

  const decideDryApproval = async (approval: DryApproval, decision: 'approve' | 'reject') => {
    if (!agent) return
    setDryApprovalError(null)
    setDryApprovals((prev) =>
      prev.map((item) =>
        item.approvalId === approval.approvalId ? { ...item, status: 'submitting' } : item,
      ),
    )
    try {
      await api.approveDryRun(agent.id, approval.taskId, approval.approvalId, decision)
      setDryApprovals((prev) => prev.filter((item) => item.approvalId !== approval.approvalId))
    } catch (exc) {
      setDryApprovals((prev) =>
        prev.map((item) =>
          item.approvalId === approval.approvalId ? { ...item, status: 'pending' } : item,
        ),
      )
      setDryApprovalError(errorMessage(exc))
    }
  }

  const dryStatusLabel: Record<typeof dryStatus, string> = {
    idle: '未开始',
    running: '运行中',
    completed: '已完成',
    failed: '失败',
    aborted: '已停止',
  }

  return (
    <section className="hud-panel min-w-0 p-5" aria-label="Agent 编辑器">
      <header className="flex flex-wrap items-center gap-3 border-b border-hud pb-3">
        <div className="min-w-0 flex-1">
          <p className="micro">{agent ? `编辑 Agent · ${agent.id.slice(0, 8)}` : '新建 Agent'}</p>
          <h2 className="display mt-1 text-lg font-bold text-ink">
            {agent ? agent.name : template ? `基于模板新建：${template.name}` : '从空白新建'}
          </h2>
        </div>
        <button type="button" className="btn ghost" onClick={onClose}>
          关闭编辑器
        </button>
      </header>

      <form
        noValidate
        className="mt-4 space-y-5"
        onSubmit={(event) => {
          event.preventDefault()
          void handleSave()
        }}
      >
        <fieldset className="space-y-3">
          <legend className="display text-sm font-bold text-ink">基本信息</legend>
          <div className="grid gap-3 md:grid-cols-2">
            <label className="block text-[12px] text-ink-soft">
              名称
              <input
                value={name}
                onChange={(event) => {
                  markDirty()
                  setName(event.target.value)
                }}
                maxLength={80}
                className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 text-sm text-ink focus:border-brand/60"
              />
            </label>
            <label className="block text-[12px] text-ink-soft">
              类别
              <input
                value={category}
                onChange={(event) => {
                  markDirty()
                  setCategory(event.target.value)
                }}
                className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-sm text-ink focus:border-brand/60"
              />
            </label>
            <label className="block text-[12px] text-ink-soft md:col-span-2">
              描述
              <input
                value={description}
                onChange={(event) => {
                  markDirty()
                  setDescription(event.target.value)
                }}
                maxLength={500}
                className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 text-sm text-ink focus:border-brand/60"
              />
            </label>
            <label className="block text-[12px] text-ink-soft">
              图标标识
              <input
                value={icon}
                onChange={(event) => {
                  markDirty()
                  setIcon(event.target.value)
                }}
                className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-sm text-ink focus:border-brand/60"
              />
            </label>
          </div>
        </fieldset>

        <fieldset className="space-y-2">
          <legend className="display text-sm font-bold text-ink">系统提示词</legend>
          <textarea
            value={systemPrompt}
            onChange={(event) => {
              markDirty()
              setSystemPrompt(event.target.value)
            }}
            rows={8}
            maxLength={20_000}
            aria-label="系统提示词"
            placeholder="定义这个 Agent 的角色、目标与输出要求。平台安全规则会自动追加在末尾，不能通过提示词移除。"
            className="w-full resize-y rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-[12.5px] leading-6 text-ink focus:border-brand/60"
          />
          <p className="text-[11px] leading-5 text-muted">
            不可信内容隔离、工具白名单、高风险审批、出网检测与沙箱策略由平台在提示词之外强制生效。
            提示词中请勿写入 API key 等密钥，密钥只来自部署配置。
          </p>
          {secretWarnings.length > 0 && (
            <p
              role="alert"
              data-testid="secret-warning"
              className="rounded-md border border-warning/50 bg-warning/10 px-3 py-2 text-[12px] text-warning-text"
            >
              疑似包含密钥（{secretWarnings.join('、')}），建议删除后保存。定义会以明文存储。
            </p>
          )}
        </fieldset>

        <fieldset className="space-y-3">
          <legend className="display text-sm font-bold text-ink">模型配置</legend>
          <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-4">
            <label className="block text-[12px] text-ink-soft">
              模型提供方
              <select
                value={provider}
                onChange={(event) => {
                  markDirty()
                  setProvider(
                    event.target.value as NonNullable<AgentContent['spec']['model']>['provider'],
                  )
                }}
                className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-[12px] text-ink"
              >
                {providerOptions.map((item) => (
                  <option key={item} value={item}>
                    {item === 'deployment'
                      ? `deployment（当前：${runtime?.provider ?? '部署配置'}）`
                      : item}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-[12px] text-ink-soft">
              模型名
              <input
                value={model}
                onChange={(event) => {
                  markDirty()
                  setModel(event.target.value)
                }}
                placeholder={runtime?.model ?? '沿用部署默认模型'}
                className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-[12px] text-ink"
              />
            </label>
            <label className="block text-[12px] text-ink-soft">
              温度（0–2）
              <input
                type="number"
                step="0.05"
                min={0}
                max={2}
                value={temperature}
                onChange={(event) => {
                  markDirty()
                  setTemperature(event.target.value)
                }}
                className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-[12px] text-ink"
              />
            </label>
            <label className="block text-[12px] text-ink-soft">
              最大输出 token（可选）
              <input
                type="number"
                min={16}
                max={32768}
                value={maxTokens}
                onChange={(event) => {
                  markDirty()
                  setMaxTokens(event.target.value)
                }}
                placeholder="留空沿用部署"
                className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-[12px] text-ink"
              />
            </label>
          </div>
          <p className="text-[11px] text-muted">
            提供方与模型名只决定调用哪个已配置端点；API key 始终使用部署配置，不会写入定义。
          </p>
        </fieldset>

        <fieldset className="space-y-2">
          <legend className="display text-sm font-bold text-ink">可用工具（白名单）</legend>
          {tools.length === 0 ? (
            <p className="text-[12px] text-muted">未读取到工具清单；保存前请确认后端可用。</p>
          ) : (
            <div className="grid gap-2 sm:grid-cols-2">
              {tools.map((tool) => (
                <label
                  key={tool.name}
                  className="flex cursor-pointer items-start gap-2 rounded-md border border-hud bg-paper/40 px-3 py-2 text-[12px]"
                >
                  <input
                    type="checkbox"
                    checked={selectedTools.includes(tool.name)}
                    onChange={() => toggleTool(tool.name)}
                    className="mt-0.5"
                  />
                  <span className="min-w-0">
                    <span className="block break-all font-mono text-ink">{tool.name}</span>
                    <span className="mt-0.5 block text-[11px] leading-5 text-muted">
                      {tool.description}
                    </span>
                    <span
                      className={
                        tool.risk === 'high'
                          ? 'mt-1 inline-block rounded border border-warning/50 px-1.5 py-0.5 font-mono text-[10px] text-warning-text'
                          : 'mt-1 inline-block rounded border border-hud px-1.5 py-0.5 font-mono text-[10px] text-ink-soft'
                      }
                    >
                      {tool.risk === 'high' ? '高风险 · 需人工审批' : '低风险'}
                    </span>
                  </span>
                </label>
              ))}
            </div>
          )}
        </fieldset>

        <fieldset className="space-y-3">
          <legend className="display text-sm font-bold text-ink">记忆与预算</legend>
          <div className="grid items-end gap-3 md:grid-cols-2 lg:grid-cols-4">
            <label className="flex items-center gap-2 text-[12px] text-ink-soft">
              <input
                type="checkbox"
                checked={memoryEnabled}
                onChange={(event) => {
                  markDirty()
                  setMemoryEnabled(event.target.checked)
                }}
              />
              启用长期记忆
            </label>
            <label className="block text-[12px] text-ink-soft">
              记忆命名空间
              <input
                value={memoryNamespace}
                disabled={!memoryEnabled}
                onChange={(event) => {
                  markDirty()
                  setMemoryNamespace(event.target.value)
                }}
                className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-[12px] text-ink disabled:opacity-50"
              />
            </label>
            <label className="block text-[12px] text-ink-soft">
              最大步数（1–200）
              <input
                type="number"
                min={1}
                max={200}
                value={maxSteps}
                onChange={(event) => {
                  markDirty()
                  setMaxSteps(event.target.value)
                }}
                className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-[12px] text-ink"
              />
            </label>
            <label className="block text-[12px] text-ink-soft">
              token 预算上限
              <input
                type="number"
                min={500}
                max={2000000}
                value={tokenBudget}
                onChange={(event) => {
                  markDirty()
                  setTokenBudget(event.target.value)
                }}
                className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-[12px] text-ink"
              />
            </label>
          </div>
        </fieldset>

        {formError && (
          <p
            role="alert"
            className="rounded-md border border-danger/40 bg-danger/10 px-3 py-2 font-mono text-[12px] text-danger"
          >
            {formError}
          </p>
        )}
        {notice && (
          <p role="status" className="font-mono text-[12px] text-lime">
            {notice}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-2 border-t border-hud pt-3">
          <button type="submit" className="btn ghost" disabled={busy !== null}>
            {busy === 'save' ? '保存中…' : '保存草稿'}
          </button>
          <button
            type="button"
            className="btn"
            disabled={publishDisabled || busy !== null}
            onClick={() => void handlePublish()}
          >
            {busy === 'publish' ? '发布中…' : '发布草稿'}
          </button>
          {dirty && <span className="micro text-warning-text">有未保存修改</span>}
          {!dirty && agent && !agent.draft && <span className="micro">修改并保存草稿后可发布</span>}
        </div>
      </form>

      {agent && (
        <section className="mt-6 border-t border-hud pt-4" aria-label="版本历史">
          <h3 className="display text-sm font-bold text-ink">版本历史</h3>
          <p className="mt-1 text-[11px] text-ink-soft">
            已发布版本不可修改；保存草稿会创建新版本；回滚会以历史版本内容创建一个新的已发布版本。
          </p>
          <div className="mt-2 overflow-x-auto">
            <table className="data-table">
              <caption className="sr-only">版本历史列表</caption>
              <thead>
                <tr>
                  <th scope="col">版本</th>
                  <th scope="col">状态</th>
                  <th scope="col">创建时间</th>
                  <th scope="col">操作</th>
                </tr>
              </thead>
              <tbody>
                {(agent.versions ?? []).map((version) => (
                  <tr key={version.id}>
                    <td className="font-mono">
                      v{version.version}
                      {version.id === currentPublishedId ? ' · 当前发布' : ''}
                    </td>
                    <td>{VERSION_STATUS_LABEL[version.status]}</td>
                    <td className="font-mono">{formatDate(version.created_at)}</td>
                    <td>
                      <span className="flex flex-wrap gap-2">
                        {version.status === 'draft' && (
                          <button
                            type="button"
                            className="pill"
                            disabled={busy !== null}
                            onClick={() => void handlePublishVersion(version)}
                          >
                            发布此草稿
                          </button>
                        )}
                        {version.id !== currentPublishedId && version.status !== 'draft' && (
                          <button
                            type="button"
                            className="pill"
                            disabled={busy !== null}
                            onClick={() => void handleRollback(version)}
                          >
                            回滚到此版本
                          </button>
                        )}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section
        className="mt-6 border-t border-hud pt-4"
        aria-label="对话式试运行"
        data-testid="dry-run-panel"
      >
        <h3 className="display text-sm font-bold text-ink">对话式试运行</h3>
        <p className="mt-1 text-[11px] leading-5 text-ink-soft">
          在发布前用一条消息验证提示词与工具效果；试运行不会写入任务列表或长期记忆，高风险工具会在试运行中等待你批准或拒绝。
        </p>
        {!agent ? (
          <p className="mt-2 text-[12px] text-muted">保存草稿后即可试运行。</p>
        ) : (
          <>
            <div className="mt-3 flex flex-wrap items-end gap-2">
              {(agent.draft || agent.published) && (
                <label className="block text-[12px] text-ink-soft">
                  试运行版本
                  <select
                    value={effectiveDryTarget}
                    onChange={(event) => setDryTarget(event.target.value)}
                    aria-label="试运行版本"
                    className="ml-2 rounded-md border border-hud bg-paper/60 px-2 py-1.5 font-mono text-[12px] text-ink"
                  >
                    {agent.draft && (
                      <option value={agent.draft.id}>草稿 v{agent.draft.version}</option>
                    )}
                    {agent.published && (
                      <option value={agent.published.id}>已发布 v{agent.published.version}</option>
                    )}
                  </select>
                </label>
              )}
              <span className="micro ml-auto" role="status">
                状态：{dryStatusLabel[dryStatus]}
              </span>
            </div>
            <textarea
              value={dryInput}
              onChange={(event) => setDryInput(event.target.value)}
              rows={2}
              aria-label="试运行消息"
              placeholder="输入一条测试消息，例如：用一句话介绍你能做什么"
              className="mt-2 w-full resize-y rounded-md border border-hud bg-paper/60 px-3 py-2 text-sm text-ink placeholder:text-muted focus:border-brand/60"
            />
            <div className="mt-2 flex flex-wrap gap-2">
              <button
                type="button"
                className="btn"
                disabled={dryRunning || dryInput.trim().length === 0}
                onClick={() => void runDryRun()}
              >
                {dryRunning ? '试运行中…' : '开始试运行'}
              </button>
              {dryRunning && (
                <button type="button" className="btn ghost" onClick={stopDryRun}>
                  停止
                </button>
              )}
            </div>
            {dryError && (
              <p
                role="alert"
                className="mt-2 rounded-md border border-danger/40 bg-danger/10 px-3 py-2 font-mono text-[12px] text-danger"
              >
                试运行失败：{dryError}
              </p>
            )}
            {dryApprovalError && (
              <p
                role="alert"
                className="mt-2 rounded-md border border-danger/40 bg-danger/10 px-3 py-2 font-mono text-[12px] text-danger"
              >
                审批提交失败：{dryApprovalError}
              </p>
            )}
            {dryApprovals.length > 0 && (
              <div className="mt-3 space-y-2" data-testid="dry-run-approvals">
                {dryApprovals.map((approval) => (
                  <div
                    key={approval.approvalId}
                    role="group"
                    aria-label={`试运行审批 ${approval.name}`}
                    className="rounded-md border border-warning-text/40 bg-warning-text/5 px-3 py-2 text-[12px]"
                  >
                    <p className="micro">待审批的高风险工具调用</p>
                    <p className="mt-1 font-mono text-ink">{approval.name}</p>
                    {Object.keys(approval.arguments).length > 0 && (
                      <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-words rounded border border-hud bg-paper/60 p-2 font-mono text-[11px] text-ink-soft">
                        {JSON.stringify(approval.arguments, null, 2)}
                      </pre>
                    )}
                    {approval.timeoutS != null && approval.timeoutS > 0 && (
                      <p className="mt-1 font-mono text-[11px] text-muted">
                        超时后自动跳过（{approval.timeoutS} 秒）
                      </p>
                    )}
                    <div className="mt-2 flex flex-wrap gap-2">
                      <button
                        type="button"
                        className="btn"
                        disabled={approval.status === 'submitting'}
                        onClick={() => void decideDryApproval(approval, 'approve')}
                      >
                        批准
                      </button>
                      <button
                        type="button"
                        className="btn ghost"
                        disabled={approval.status === 'submitting'}
                        onClick={() => void decideDryApproval(approval, 'reject')}
                      >
                        拒绝
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
            {(dryOutput || dryTools.length > 0 || dryTrace.length > 0) && (
              <div className="mt-3 grid gap-3 lg:grid-cols-2">
                <div>
                  <p className="micro mb-1">流式输出</p>
                  <pre
                    aria-label="试运行输出"
                    aria-live="polite"
                    className="max-h-64 min-h-16 overflow-auto whitespace-pre-wrap break-words rounded-md border border-hud bg-paper/60 p-3 font-mono text-[12px] leading-6 text-ink"
                  >
                    {dryOutput || '（暂无文本输出）'}
                  </pre>
                </div>
                <div className="min-w-0">
                  <p className="micro mb-1">工具调用与过程</p>
                  {dryTools.length > 0 && (
                    <ul className="mb-2 space-y-2">
                      {dryTools.map((tool) => (
                        <li
                          key={tool.id}
                          data-testid="dry-run-tool"
                          className="rounded-md border border-hud bg-paper/40 px-3 py-2 text-[12px]"
                        >
                          <span className="font-mono text-ink">{tool.name}</span>{' '}
                          <span className="font-mono text-[11px] text-muted">
                            {tool.status === 'called'
                              ? '调用中'
                              : tool.status === 'ok'
                                ? '成功'
                                : '失败'}
                          </span>
                          {tool.error && (
                            <span className="block break-words font-mono text-[11px] text-danger">
                              {tool.error}
                            </span>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                  {dryTrace.length > 0 && (
                    <ol className="max-h-40 space-y-1 overflow-auto font-mono text-[11px] text-ink-soft">
                      {dryTrace.map((event) => (
                        <li key={`${event.seq}-${event.id}`}>
                          #{event.seq} {eventLabel(event.type)}
                          {eventReason(event) ? ` · ${eventReason(event)}` : ''}
                        </li>
                      ))}
                    </ol>
                  )}
                </div>
              </div>
            )}
          </>
        )}
      </section>
    </section>
  )
}

export default AgentEditor
