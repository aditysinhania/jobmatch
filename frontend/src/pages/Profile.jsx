import { useEffect, useState } from 'react'
import { ArrowUpRight, FileText } from 'lucide-react'
import { api } from '../services/api'
import { SectionEyebrow } from '../components/common'
import { levelLabel, mergeExtracted, toList } from '../lib/format'

export const emptyProfile = { full_name: 'Your profile', email: '', education: '', degree: '', graduation_year: '', work_experience: '', technical_skills: [], soft_skills: [], preferred_roles: [], preferred_locations: [], preferred_employment_types: [], preferred_experience_levels: [], remote_preference: 'any', career_interests: '', resume_text: '' }
const LISTS = ['technical_skills', 'soft_skills', 'preferred_roles', 'preferred_locations', 'preferred_employment_types']
const LEVELS = ['internship', 'entry', 'mid', 'senior']

export default function Profile({ profile, onSaved }) {
  const [form, setForm] = useState(profile)
  const [resume, setResume] = useState(profile.resume_text || '')
  const [status, setStatus] = useState({ busy: false, message: '', error: '' })
  const [completeness, setCompleteness] = useState(null)
  useEffect(() => { setForm(profile) }, [profile])
  useEffect(() => { api.dashboard().then(d => setCompleteness(d.profile)).catch(() => {}) }, [profile])

  const update = (key, value) => { setForm(f => ({ ...f, [key]: value })); setStatus(s => ({ ...s, message: '' })) }
  const text = key => ({ value: form[key] ?? '', onChange: e => update(key, e.target.value) })
  // While typing a list stays a string; it is split on save.
  const list = key => ({ value: Array.isArray(form[key]) ? form[key].join(', ') : form[key] || '', onChange: e => update(key, e.target.value) })
  const levels = form.preferred_experience_levels || []
  const toggle = level => update('preferred_experience_levels', levels.includes(level) ? levels.filter(l => l !== level) : [...levels, level])

  const save = async e => {
    e.preventDefault()
    setStatus({ busy: true, message: '', error: '' })
    try {
      const clean = { ...form, graduation_year: form.graduation_year === '' ? null : form.graduation_year, preferred_experience_levels: levels.filter(l => LEVELS.includes(l)) }
      for (const key of LISTS) clean[key] = toList(form[key])
      clean.remote_preference = ['remote', 'hybrid', 'onsite'].includes(form.remote_preference) ? form.remote_preference : 'any'
      onSaved(await api.updateProfile(clean))
      setStatus({ busy: false, message: 'Profile saved.', error: '' })
    } catch (err) {
      setStatus({ busy: false, message: '', error: err.message })
    }
  }
  const parse = async () => {
    try {
      const result = await api.parseResume(resume)
      setForm(f => mergeExtracted(f, result.extracted))
      setStatus({ busy: false, message: 'Suggestions added. Review them, then save.', error: '' })
    } catch (err) {
      setStatus({ busy: false, message: '', error: err.message })
    }
  }

  const heading = (number, title, note) => <div className="form-heading"><div className="form-number">{number}</div><div><h3>{title}</h3><p>{note}</p></div></div>
  return <main className="page profile-page">
    <div className="page-heading">
      <div><SectionEyebrow>Candidate profile</SectionEyebrow><h1>Make your signal <em>clearer.</em></h1><p>Recommendations use what you save here.</p></div>
      {completeness && <div className="profile-score"><div className="score-circle">{completeness.percent}</div><div><strong>Percent complete</strong><span>{completeness.missing.length ? `Missing: ${completeness.missing.slice(0, 2).join(', ')}` : 'All key fields filled'}</span></div></div>}
    </div>
    <div className="profile-layout">
      <form className="profile-form" onSubmit={save}>
        <section className="form-section">{heading('01', 'Your basics', 'Used to tailor recommendations.')}
          <div className="form-grid">
            <label>Full name<input maxLength={180} {...text('full_name')} /></label>
            <label>Email <span className="optional">optional</span><input type="email" maxLength={240} {...text('email')} /></label>
            <label>Degree<input maxLength={160} placeholder="e.g. B.Tech Computer Science" {...text('degree')} /></label>
            <label>Graduation year<input type="number" min="1950" max="2100" {...text('graduation_year')} /></label>
          </div>
          <label>Education<textarea rows="2" {...text('education')} /></label>
          <label>Experience<textarea rows="4" {...text('work_experience')} /></label>
        </section>
        <section className="form-section">{heading('02', 'Skills', 'Separate items with commas.')}
          <label>Technical skills<input placeholder="Python, FastAPI, PostgreSQL" {...list('technical_skills')} /></label>
          <label>Soft skills<input {...list('soft_skills')} /></label>
          <label>Career interests<textarea rows="3" {...text('career_interests')} /></label>
        </section>
        <section className="form-section">{heading('03', 'Preferences', 'Experience levels limit what is recommended to you.')}
          <label>Preferred roles<input placeholder="Backend Engineer, Data Engineer" {...list('preferred_roles')} /></label>
          <label>Preferred locations<input placeholder="Bengaluru, Remote" {...list('preferred_locations')} /></label>
          <label>Employment types<input placeholder="full_time, internship, contract" {...list('preferred_employment_types')} /></label>
          <fieldset className="check-row"><legend>Experience levels</legend>{LEVELS.map(level => <label key={level}><input type="checkbox" checked={levels.includes(level)} onChange={() => toggle(level)} />{level === 'mid' ? 'Mid or not stated' : levelLabel(level)}</label>)}</fieldset>
          <label>Work mode preference<select {...text('remote_preference')}><option value="any">Any</option><option value="remote">Remote</option><option value="hybrid">Hybrid</option><option value="onsite">On-site</option></select></label>
        </section>
        <section className="form-section">{heading('04', 'Resume', 'Adds suggested skills and roles. Nothing you typed is replaced.')}
          <textarea aria-label="Resume text" rows="7" maxLength={50000} value={resume} onChange={e => setResume(e.target.value)} placeholder="Paste your resume text here…" />
          <button type="button" className="secondary-button resume-button" onClick={parse} disabled={!resume.trim()}><FileText size={16} /> Extract skills</button>
        </section>
        <div className="form-actions">
          <span role="status" className={status.error ? 'form-error' : ''}>{status.busy ? 'Saving…' : status.error || status.message}</span>
          <button className="primary-button" type="submit" disabled={status.busy}>Save profile <ArrowUpRight size={16} /></button>
        </div>
      </form>
    </div>
  </main>
}
