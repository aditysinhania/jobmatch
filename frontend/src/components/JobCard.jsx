import { useMemo } from 'react'
import { ArrowUpRight, Bookmark, BriefcaseBusiness, Clock3, MapPin, Zap } from 'lucide-react'
import { levelLabel, plainText, words } from '../lib/format'

function Score({ score }) {
  const value = Math.round(score * 100)
  return <div className="score" title="Ranking signal, not a probability"><span className="score-track"><span style={{ width: `${value}%` }} /></span><strong>{value}</strong><small>signal</small></div>
}

export default function JobCard({ job, onSave, savedIds, compact = false }) {
  const saved = savedIds.has(job.id)
  const description = useMemo(() => compact ? '' : plainText(job.description), [job.description, compact])
  return <article className={`job-card ${compact ? 'job-card-compact' : ''}`}>
    <div className="job-card-top">
      <div className="company-mark" aria-hidden="true">{job.company_name?.slice(0, 1) || 'J'}</div>
      <div className="job-card-heading"><div className="muted-line">{job.company_name} <span className="source-dot" /> {job.source_name}{job.active === false && ' · no longer listed'}</div><h3>{job.title}</h3></div>
      <button className={`icon-button ${saved ? 'saved' : ''}`} onClick={() => onSave(job)} aria-pressed={saved} aria-label={`${saved ? 'Remove saved job' : 'Save job'}: ${job.title}`}><Bookmark size={17} fill={saved ? 'currentColor' : 'none'} /></button>
    </div>
    <div className="job-meta">
      <span><MapPin size={14} />{job.location || 'Location not listed'}</span>
      <span><BriefcaseBusiness size={14} />{job.employment_type === 'unknown' ? 'Type not listed' : words(job.employment_type)}</span>
      <span><Clock3 size={14} />{levelLabel(job.experience_level)}</span>
      {job.publication_date && <span>Posted {new Date(job.publication_date).toLocaleDateString()}</span>}
    </div>
    {!compact && <><p className="job-description">{description.length > 280 ? `${description.slice(0, 280)}…` : description}</p>
      <div className="skill-row">{(job.required_skills || []).slice(0, 4).map(skill => <span className="pill pill-skill" key={skill}>{skill}</span>)}</div></>}
    <div className="job-card-bottom">
      {job.match_explanation && <div className="match-note"><Zap size={14} />{job.match_explanation}</div>}
      {job.relevance_score != null && <Score score={job.relevance_score} />}
      <a className="text-button" href={job.application_url} target="_blank" rel="noreferrer">View role <ArrowUpRight size={15} /></a>
    </div>
  </article>
}
