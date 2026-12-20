import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { TransitDiagram } from './TransitDiagram'

describe('TransitDiagram modes (AW-19)', () => {
  it('renders the five research stations for research mode', () => {
    render(<TransitDiagram mode="research" progress={0.5} />)
    const svg = screen.getByRole('img', { name: /多 Agent 行车图/ })
    expect(svg).toBeInTheDocument()
    for (const label of ['规划', '采集', '执行', '评审', '定稿']) {
      expect(screen.getByText(label)).toBeInTheDocument()
    }
  })

  it('uses a three-stop line instead of the five research stages in single-agent mode', () => {
    render(<TransitDiagram mode="run" progress={0.5} />)
    expect(screen.getByRole('img', { name: /单 Agent 行车图/ })).toBeInTheDocument()
    expect(screen.getByText('目标')).toBeInTheDocument()
    expect(screen.getByText('工具循环')).toBeInTheDocument()
    expect(screen.getByText('回答')).toBeInTheDocument()
    expect(screen.queryByText('评审')).not.toBeInTheDocument()
    expect(screen.queryByText('采集')).not.toBeInTheDocument()
  })
})
