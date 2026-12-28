import { useEffect, useState } from 'react'
import { Activity, ArrowUpRight, Bookmark, Layers3, Search, Sparkles, Zap } from 'lucide-react'
import { api } from '../services/api'
import JobCard from '../components/JobCard'
import { EmptyState, Loading, SectionEyebrow, SourceHealth } from '../components/common'

function Stat({ icon: Icon, tone, label, value, note }) {
  return <div className="stat-card"><div className={`stat-icon ${tone}`}><Icon size={18} /></div><div><span>{label}</span><strong>{value}</strong><small>{note}</small></div></div>
}

export default function Overview({ onSave, savedIds, setActive, onError }) {
  const [data, setData] = useState(null)
  const [jobs, setJobs] = useState(null)
  useEffect(() => {
    api.dashboard().then(setData).catch(e => onError(e.message))
    api.jobs({ sort: 'recommended', page_size: 3 }).then(r => setJobs(r.items)).catch(e => { setJobs([]); onError(e.message) })
  }, [onError])

  const hasSignal = jobs?.some(job => job.relevance_score != null)
  return <main className="page">
    <div className="page-heading"><div>
      <SectionEyebrow>{new Date().toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}</SectionEyebrow>
      <h1>Find the signal <em>in your search.</em></h1>
      <div className="hero-actions">
        <button className="primary-button" onClick={() => setActive('search')}><Search size={17} /> Explore roles</button>
        <button className="secondary-button" onClick={() => setActive('assistant')}><Sparkles size={17} /> Ask your agent</button>
      </div>
    </div></div>
    {data && <div className="stats-row">
      <Stat icon={Zap} tone="lime" label="Active listings" value={data.active_jobs.toLocaleString()} note={`${data.added_last_7_days.toLocaleString()} first collected in 7 days`} />
      <Stat icon={Bookmark} tone="blue" label="Saved roles" value={savedIds.size} note="your shortlist" />
      <Stat icon={Activity} tone="peach" label="Sources up to date" value={`${data.sources.filter(s => s.health === 'healthy').length}/${data.sources.length}`} note="see source status" />
      <div className="progress-card">
        <div className="progress-head"><span>Profile completeness</span><strong>{data.profile.percent}%</strong></div>
        <div className="progress-track"><span style={{ width: `${data.profile.percent}%` }} /></div>
        {data.profile.missing.length > 0 && <button onClick={() => setActive('profile')}>Add {data.profile.missing[0].toLowerCase()} <ArrowUpRight size={14} /></button>}
      </div>
    </div>}
    <div className="content-grid">
      <section>
        <div className="section-heading"><div>
          <SectionEyebrow>{hasSignal ? 'Matched to your profile' : 'Newest listings'}</SectionEyebrow>
          <h2>{hasSignal ? 'Roles for you' : 'Recently posted'}</h2>
        </div><button className="text-button" onClick={() => setActive('search')}>View all roles <ArrowUpRight size={15} /></button></div>
        {!jobs ? <Loading label="Loading roles…" /> : jobs.length ? <div className="job-list">{jobs.map(job => <JobCard key={job.id} job={job} onSave={onSave} savedIds={savedIds} />)}</div>
          : <EmptyState icon={Search} title="No matching roles yet"><p>Adjust your profile, or wait for the next collection run.</p></EmptyState>}
      </section>
      {data && <aside className="insight-panel">
        <div className="panel-top"><SectionEyebrow>Skill gaps</SectionEyebrow><Layers3 size={19} /></div>
        {data.skill_gaps.length ? <>
          <p>Named in your top {data.recommendations_analysed} matches but not on your profile:</p>
          <ul className="gap-list">{data.skill_gaps.map(g => <li key={g.skill}><strong>{g.skill}</strong><span>{g.jobs} listings</span></li>)}</ul>
        </> : <p>Add skills or preferred roles to your profile to see what matching listings ask for.</p>}
        <div className="insight-divider" />
        <SectionEyebrow>Sources</SectionEyebrow>
        <SourceHealth sources={data.sources} />
      </aside>}
    </div>
  </main>
}
