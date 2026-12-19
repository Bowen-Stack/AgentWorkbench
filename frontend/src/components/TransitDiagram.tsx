import { useMemo } from 'react'
import { AGENT_COLORS } from '../lib/agents'
import type { TaskMode } from '../lib/types'

/**
 * The signature move: the pipeline drawn as a transit network.
 * Research mode shows the multi-agent value chain (规划→采集→执行→评审→定稿);
 * single-agent `run` mode has no reviewer/coder phases, so it uses a three-stop
 * line (目标→工具循环→回答) instead of faking the five research stages.
 */

interface Station {
  x: number
  y: number
  label: string
  labelDy: number
}

interface Segment {
  d: string
  color: string
  length: number
  from: Station
  to: Station
}

const RESEARCH_STATIONS: Station[] = [
  { x: 70, y: 200, label: '规划', labelDy: 34 },
  { x: 210, y: 200, label: '采集', labelDy: 34 },
  { x: 320, y: 90, label: '执行', labelDy: -16 },
  { x: 470, y: 90, label: '评审', labelDy: -16 },
  { x: 580, y: 200, label: '定稿', labelDy: 34 },
]

const RUN_STATIONS: Station[] = [
  { x: 90, y: 190, label: '目标', labelDy: 34 },
  { x: 325, y: 115, label: '工具循环', labelDy: -16 },
  { x: 560, y: 190, label: '回答', labelDy: 34 },
]

/** Segment line ink = the agent responsible for the work toward the next station. */
const RESEARCH_COLORS = [
  AGENT_COLORS.researcher,
  AGENT_COLORS.coder,
  AGENT_COLORS.reviewer,
  AGENT_COLORS.supervisor,
]
const RUN_COLORS = ['#5B93FF', AGENT_COLORS.supervisor]

const ENDPOINT_INDEXES = new Set([0, 4])

function buildSegments(stations: Station[], colors: string[]): Segment[] {
  const segs: Segment[] = []
  for (let i = 0; i < stations.length - 1; i++) {
    const from = stations[i]
    const to = stations[i + 1]
    segs.push({
      d: `M ${from.x} ${from.y} L ${to.x} ${to.y}`,
      color: colors[i % colors.length],
      length: Math.hypot(to.x - from.x, to.y - from.y),
      from,
      to,
    })
  }
  return segs
}

function pointAt(segments: Segment[], t: number): { x: number; y: number } {
  if (segments.length === 0) return { x: 0, y: 0 }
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
  mode = 'research',
  className = '',
}: {
  progress?: number
  running?: boolean
  showTrain?: boolean
  mode?: TaskMode
  className?: string
}) {
  const isRun = mode === 'run'
  const stations = isRun ? RUN_STATIONS : RESEARCH_STATIONS
  const colors = isRun ? RUN_COLORS : RESEARCH_COLORS
  const segments = useMemo(
    () =>
      buildSegments(isRun ? RUN_STATIONS : RESEARCH_STATIONS, isRun ? RUN_COLORS : RESEARCH_COLORS),
    [isRun],
  )
  const train = useMemo(() => pointAt(segments, progress), [segments, progress])
  const trainColor =
    colors[Math.min(colors.length - 1, Math.floor(progress * colors.length))] ?? colors[0]

  return (
    <svg
      viewBox="0 0 650 260"
      className={`transit-map ${className}`}
      role="img"
      aria-label={
        isRun
          ? '单 Agent 行车图：目标、工具循环、回答三站'
          : '多 Agent 行车图：规划、采集、执行、评审、定稿五站，四条线路在换乘站交接'
      }
    >
      {segments.map((s, i) => (
        <path key={i} className="line" d={s.d} stroke={s.color} />
      ))}
      {stations.map((s, i) => {
        const endpoint = isRun ? i === 0 || i === stations.length - 1 : ENDPOINT_INDEXES.has(i)
        return (
          <g key={s.label}>
            <circle
              className={endpoint ? 'station' : 'interchange'}
              cx={s.x}
              cy={s.y}
              r={endpoint ? 7 : 9}
            />
            <text className="station-label" x={s.x} y={s.y + s.labelDy} textAnchor="middle">
              {s.label}
            </text>
          </g>
        )
      })}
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
