import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useDocumentTitle } from '../hooks/useDocumentTitle'
import { api, ApiError, resetApiKeyPrompt } from '../lib/api'
import type { MemoryItem, MemoryNamespaceInfo } from '../lib/types'

function errorMessage(exc: unknown): string {
  return exc instanceof Error ? exc.message : String(exc)
}

function namespaceLabel(info: MemoryNamespaceInfo): string {
  const names = info.agents
    .map((agent) => agent.name)
    .filter(Boolean)
    .join('、')
  return names ? `${names}（${info.namespace}）` : info.namespace
}

function MemoryCard({
  item,
  deleting,
  onDelete,
}: {
  item: MemoryItem
  deleting: boolean
  onDelete: (id: string) => void
}) {
  return (
    <li className="hud-panel min-w-0 p-4">
      <div className="flex flex-wrap items-start gap-3">
        <p className="min-w-0 flex-1 whitespace-pre-wrap break-words text-sm leading-6 text-ink-soft">
          {item.content}
        </p>
        <button
          type="button"
          className="pill text-danger"
          disabled={deleting}
          aria-label={`删除记忆 ${item.id.slice(0, 8)}`}
          onClick={() => onDelete(item.id)}
        >
          删除
        </button>
      </div>
      <p className="mt-2 break-all font-mono text-[11px] text-muted">
        {item.agent ?? 'system'} · {new Date(item.created_at).toLocaleString()}
        {item.task_id ? ` · 任务 ${item.task_id.slice(0, 8)}` : ''}
        {item.tags.length > 0 ? ` · 标签 ${item.tags.join(', ')}` : ''}
      </p>
    </li>
  )
}

export function Memories() {
  useDocumentTitle('长期记忆')
  const queryClient = useQueryClient()
  const [confirmClear, setConfirmClear] = useState(false)
  const [selectedNamespace, setSelectedNamespace] = useState('default')
  const namespacesQuery = useQuery({
    queryKey: ['memory-namespaces'],
    queryFn: api.listMemoryNamespaces,
    retry: false,
  })
  const namespaces = (namespacesQuery.data ?? []).filter(
    (item) => typeof item?.namespace === 'string' && item.namespace !== 'default',
  )
  const activeNamespace =
    selectedNamespace !== 'default' &&
    namespaces.some((item) => item.namespace === selectedNamespace)
      ? selectedNamespace
      : 'default'
  const namespaceParam = activeNamespace === 'default' ? undefined : activeNamespace
  const memories = useQuery({
    queryKey: ['memories', activeNamespace],
    queryFn: () => (namespaceParam ? api.listMemories(namespaceParam) : api.listMemories()),
  })
  const remove = useMutation({
    mutationFn: (id: string) =>
      namespaceParam ? api.deleteMemory(id, namespaceParam) : api.deleteMemory(id),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['memories'] }),
  })
  const clear = useMutation({
    mutationFn: () => (namespaceParam ? api.clearMemories(namespaceParam) : api.clearMemories()),
    onSuccess: () => {
      setConfirmClear(false)
      void queryClient.invalidateQueries({ queryKey: ['memories'] })
    },
  })
  const authFailed = memories.error instanceof ApiError && memories.error.status === 401
  const items = memories.data ?? []

  return (
    <div className="wrap min-w-0 space-y-4 pb-10 pt-10">
      <header className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1">
          <p className="micro">跨任务沉淀 · 按命名空间记录任务结论与评审摘要</p>
          <h1 className="display mt-1 text-2xl font-extrabold text-ink">长期记忆</h1>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-ink-soft">
            默认命名空间由研究模式 Supervisor 在评审通过后写入任务结论摘要，供后续任务在规划时参考。
            自定义 Agent 启用长期记忆后，单 Agent
            完成、工作角色子任务完成以及评审时都会向其命名空间写入摘要（并不都经过评审通过），命名空间设为
            default 时同样写入默认命名空间。可按 Agent 切换查看、逐条删除或清空该命名空间的记忆。
          </p>
        </div>
        <label className="flex flex-wrap items-center gap-2 text-[12px] text-ink-soft">
          查看命名空间
          <select
            aria-label="记忆命名空间"
            value={activeNamespace}
            onChange={(event) => {
              setConfirmClear(false)
              setSelectedNamespace(event.target.value)
            }}
            className="rounded-md border border-hud bg-paper/60 px-2 py-1.5 font-mono text-[12px] text-ink"
          >
            <option value="default">默认命名空间</option>
            {namespaces.map((item) => (
              <option key={item.namespace} value={item.namespace}>
                {namespaceLabel(item)}
              </option>
            ))}
          </select>
        </label>
        <Link to="/" className="btn ghost">
          ◂ 返回任务列表
        </Link>
        {items.length > 0 &&
          (confirmClear ? (
            <span className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                className="btn"
                disabled={clear.isPending}
                onClick={() => clear.mutate()}
              >
                确认清空全部
              </button>
              <button
                type="button"
                className="btn ghost"
                disabled={clear.isPending}
                onClick={() => setConfirmClear(false)}
              >
                取消
              </button>
            </span>
          ) : (
            <button type="button" className="btn ghost" onClick={() => setConfirmClear(true)}>
              清空全部记忆
            </button>
          ))}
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
              void memories.refetch()
            }}
          >
            重试
          </button>
        </div>
      )}

      {memories.isError && !authFailed && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 rounded-lg border border-danger/40 bg-danger/10 px-4 py-2.5"
        >
          <span className="text-sm text-danger">记忆加载失败：{errorMessage(memories.error)}</span>
          <button
            type="button"
            className="btn ghost ml-auto"
            onClick={() => void memories.refetch()}
          >
            重试 ↻
          </button>
        </div>
      )}

      {(remove.isError || clear.isError) && (
        <p
          role="alert"
          className="rounded-md border border-danger/40 bg-danger/10 px-3 py-2 font-mono text-[12px] text-danger"
        >
          {remove.isError
            ? `删除失败：${errorMessage(remove.error)}`
            : `清空失败：${errorMessage(clear.error)}`}
        </p>
      )}

      {memories.isPending ? (
        <p className="hud-panel px-4 py-8 text-center text-sm text-muted">正在加载长期记忆…</p>
      ) : items.length === 0 && !memories.isError ? (
        <section className="hud-panel px-4 py-10 text-center">
          <h2 className="display text-base font-bold text-ink">暂无长期记忆</h2>
          <p className="mx-auto mt-2 max-w-md text-sm leading-6 text-ink-soft">
            {activeNamespace === 'default'
              ? '完成一个通过评审的研究任务后，结论摘要会出现在这里；启用长期记忆且使用 default 命名空间的自定义 Agent 也会写入这里。'
              : '该 Agent 命名空间下暂无记忆；对应 Agent 完成单 Agent 任务、工作角色子任务或评审后会写入这里。'}
          </p>
          <Link to="/" className="btn mt-4">
            去新建任务
          </Link>
        </section>
      ) : items.length > 0 ? (
        <section aria-label="长期记忆列表">
          <p className="micro mb-2">共 {items.length} 条记忆</p>
          <ul className="space-y-3">
            {items.map((item) => (
              <MemoryCard
                key={item.id}
                item={item}
                deleting={remove.isPending}
                onDelete={(id) => remove.mutate(id)}
              />
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  )
}

export default Memories
