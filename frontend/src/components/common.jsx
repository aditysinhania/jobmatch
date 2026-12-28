import { RefreshCw } from 'lucide-react'
import { timeAgo } from '../lib/format'

export function SectionEyebrow({ children }) { return <div className="eyebrow"><span className="eyebrow-dot" />{children}</div> }

export function EmptyState({ icon: Icon, title, children, large }) {
  return <div className={`empty-state ${large ? 'large' : ''}`}>{Icon && <Icon size={24} />}<h3>{title}</h3>{children}</div>
}

export function Loading({ label }) { return <div className="empty-state" role="status"><RefreshCw className="spin" /> {label}</div> }

const HEALTH = { healthy: 'up to date', stale: 'out of date', degraded: 'last run had problems', never_run: 'not run yet' }

export function SourceHealth({ sources }) {
  if (!sources) return null
  return <ul className="source-health">{sources.map(s => <li key={s.name}>
    <span className={`status-dot health-${s.health}`} aria-hidden="true" />
    <strong>{s.name}</strong>
    <span>{HEALTH[s.health]} · {s.active_jobs.toLocaleString()} active · last success {timeAgo(s.last_success_at)}</span>
  </li>)}</ul>
}
