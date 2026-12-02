import { useMemo } from 'react'
import { AGENT_COLORS } from '../lib/agents'

/**
 * The signature move: the multi-agent pipeline drawn as a transit network.
 * Stations are the value chain (规划→采集→执行→评审→定稿); each segment is
 * the line of the agent doing the work; interchanges are handoffs. Lines bend
 * only at 45/90°. On TaskDetail a train dot rides the path driven by real SSE
 * progress; on the home overview it is a static, always-true mechanism map.
 */

interface Station {
  x: number
  y: number
  label: string
  labelDy: number
}

const STATIONS: Station[] = [
  { x: 70, y: 200, label: '规划', labelDy: 34 },
  { x: 210, y: 200, label: '采集', labelDy: 34 },
  { x: 320, y: 90, label: '执行', labelDy: -16 },
  { x: 470, y: 90, label: '评审', labelDy: -16 },
  { x: 580, y: 200, label: '定稿', labelDy: 34 },
]

/** Segment line ink = the agent responsible for the work toward the next station. */
const SEGMENT_COLORS = [
  AGENT_COLORS.researcher,
  AGENT_COLORS.coder,
  AGENT_COLORS.reviewer,
  AGENT_COLORS.supervisor,
]

interface Segment {
  d: string
  color: string
  length: number
  from: Station
  to: Station
}

function buildSegments(): Segment[] {
  const segs: Segment[] = []
  for (let i = 0; i < STATIONS.length - 1; i++) {
    const from = STATIONS[i]
    const to = STATIONS[i + 1]
    segs.push({
      d: `M ${from.x} ${from.y} L ${to.x} ${to.y}`,
      color: SEGMENT_COLORS[i],
      length: Math.hypot(to.x - from.x, to.y - from.y),
      from,
      to,
    })
  }
  return segs
}

function pointAt(segments: Segment[], t: number): { x: number; y: number } {
  const total = segments.reduce((sum, s) => sum + s.length, 0)
  let dist = Math.max(0, Math.min(1, t)) * total
  for (const s of segments) {
    if (dist <= s.length) {
      const f = s.length === 0 ? 0 : dist / s.length
      return { x: s.from.x + (s.to.x - s.from.x) * f, y: s.from.y + (s.to.y - s.from.y) * f }
    }
    dist -= s.length
  }
  const last = segments[segments.length - 1]
  return { x: last.to.x, y: last.to.y }
}

export function TransitDiagram({
  progress = 0,
  running = false,
  showTrain = false,
  className = '',
}: {
  progress?: number
  running?: boolean
  showTrain?: boolean
  className?: string
}) {
  const segments = useMemo(() => buildSegments(), [])
  const train = useMemo(() => pointAt(segments, progress), [segments, progress])
  const trainColor =
    SEGMENT_COLORS[
      Math.min(SEGMENT_COLORS.length - 1, Math.floor(progress * SEGMENT_COLORS.length))
    ]

  return (
    <svg
      viewBox="0 0 650 260"
      className={`transit-map ${className}`}
      role="img"
      aria-label="多 Agent 行车图：规划、采集、执行、评审、定稿五站，四条线路在换乘站交接"
    >
      {segments.map((s, i) => (
        <path key={i} className="line" d={s.d} stroke={s.color} />
      ))}
      {STATIONS.map((s, i) => (
        <g key={s.label}>
          <circle
            className={i === 0 || i === STATIONS.length - 1 ? 'station' : 'interchange'}
            cx={s.x}
            cy={s.y}
            r={i === 0 || i === STATIONS.length - 1 ? 7 : 9}
          />
          <text className="station-label" x={s.x} y={s.y + s.labelDy} textAnchor="middle">
            {s.label}
          </text>
        </g>
      ))}
      {showTrain && (
        <g
          style={{
            transform: `translate(${train.x}px, ${train.y}px)`,
            transition: running ? 'transform 0.6s cubic-bezier(.16,1,.3,1)' : 'none',
          }}
        >
          <circle className="train" r={7} fill={trainColor} />
        </g>
      )}
    </svg>
  )
}

export default TransitDiagram
