import { useEffect } from 'react'

export const SITE_TITLE = 'AgentWorkbench · 多 Agent 研究与评测平台'

/** AW3-17: keep the document title in sync with the active route. */
export function useDocumentTitle(title?: string | null): void {
  useEffect(() => {
    document.title = title ? `${title} · AgentWorkbench` : SITE_TITLE
  }, [title])
}
