import {
  Bar,
  BarChart,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import type { AgentEvent } from '../lib/types'
import { AGENT_COLORS, AGENT_ORDER } from '../lib/agents'

const TOOLTIP_STYLE = {
  background: 'rgba(11,21,38,0.97)',
  border: '1px solid rgba(244,246,250,0.16)',
  borderRadius: 8,
  fontSize: 12,
  fontFamily: '"Overpass Mono", monospace',
  color: '#f4f6fa',
  boxShadow: '0 12px 30px rgba(0,0,0,0.4)',
}

const AXIS_STYLE = { stroke: 'rgba(244,246,250,0.12)' }
const TICK_STYLE = { fontSize: 10, fill: '#93a3be', fontFamily: '"Overpass Mono", monospace' }

export function StepsByAgent({ events }: { events: AgentEvent[] }) {
  const data = AGENT_ORDER.map((agent) => ({
    agent,
    steps: events.filter((e) => e.agent === agent && e.type === 'agent.step').length,
  }))
  return (
    <div
      className="h-36 min-w-0"
      role="img"
      aria-label={data.map((entry) => `${entry.agent} ${entry.steps} 步`).join('，')}
    >
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 4, right: 0, bottom: 0, left: -26 }}>
          <XAxis
            dataKey="agent"
            {...AXIS_STYLE}
            tick={TICK_STYLE}
            tickLine={false}
            axisLine={false}
          />
          <YAxis
            {...AXIS_STYLE}
            tick={TICK_STYLE}
            tickLine={false}
            axisLine={false}
            allowDecimals={false}
          />
          <Tooltip
            contentStyle={TOOLTIP_STYLE}
            labelStyle={{ color: '#93a3be' }}
            itemStyle={{ color: '#7fb0ff' }}
            cursor={{ fill: 'rgba(91,147,255,0.08)' }}
          />
          <Bar dataKey="steps" radius={[4, 4, 0, 0]}>
            {data.map((entry) => (
              <Cell key={entry.agent} fill={AGENT_COLORS[entry.agent]} fillOpacity={0.85} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

const MIX_COLORS: Record<string, string> = {
  agent: '#5B93FF',
  tool: '#3FA66A',
  state: '#93A3BE',
  security: '#E8A33D',
  task: '#E4573D',
}

export function EventMix({ events }: { events: AgentEvent[] }) {
  const counts: Record<string, number> = { agent: 0, tool: 0, state: 0, security: 0, task: 0 }
  for (const event of events) {
    if (event.type.startsWith('agent.')) counts.agent += 1
    else if (event.type.startsWith('tool.')) counts.tool += 1
    else if (event.type.startsWith('state.')) counts.state += 1
    else if (event.type.startsWith('task.')) counts.task += 1
    else counts.security += 1
  }
  const data = Object.entries(counts)
    .filter(([, value]) => value > 0)
    .map(([name, value]) => ({ name, value }))
  return (
    <div
      className="relative h-36 min-w-0"
      role="img"
      aria-label={data.map((entry) => `${entry.name} ${entry.value} 条`).join('，') || '暂无事件'}
    >
      <ResponsiveContainer width="100%" height="100%">
        <PieChart>
          <Pie
            data={data}
            dataKey="value"
            nameKey="name"
            innerRadius="62%"
            outerRadius="88%"
            paddingAngle={2}
            stroke="none"
          >
            {data.map((entry) => (
              <Cell key={entry.name} fill={MIX_COLORS[entry.name]} fillOpacity={0.9} />
            ))}
          </Pie>
          <Tooltip contentStyle={TOOLTIP_STYLE} itemStyle={{ color: '#f4f6fa' }} />
        </PieChart>
      </ResponsiveContainer>
      <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
        <span className="font-mono text-lg text-ink">{events.length}</span>
        <span className="micro">事件</span>
      </div>
    </div>
  )
}

export function LatencyBars({ items }: { items: { name: string; ms: number }[] }) {
  if (items.length === 0) {
    return <p className="py-4 text-center font-mono text-[12px] text-muted">暂无工具调用</p>
  }
  const max = Math.max(...items.map((i) => i.ms), 1)
  return (
    <div className="space-y-2">
      {items.slice(-8).map((item, index) => (
        <div key={`${item.name}-${index}`} className="flex items-center gap-2">
          <span className="w-32 truncate font-mono text-[11px] text-muted">{item.name}</span>
          <div className="h-1.5 flex-1 rounded-full bg-ink/10">
            <div
              className="h-full rounded-full bg-brand/80"
              style={{ width: `${Math.max(4, (item.ms / max) * 100)}%` }}
            />
          </div>
          <span className="w-12 text-right font-mono text-[11px] text-ink-soft">{item.ms}ms</span>
        </div>
      ))}
    </div>
  )
}
