import { useCallback, useEffect, useRef, useState } from 'react'
import { Filter, RefreshCw, Search } from 'lucide-react'
import { api } from '../services/api'
import JobCard from '../components/JobCard'
import { EmptyState, Loading, SectionEyebrow, SourceHealth } from '../components/common'
import { levelLabel, words } from '../lib/format'

export const emptySearch = { query: '', location: '', company: '', work_mode: '', experience_level: '', employment_type: '', source: '', date_posted: '', sort: 'latest', page: 1 }
const PAGE_SIZE = 12

function Select({ label, value, onChange, options, format = words }) {
  return <select aria-label={label} value={value} onChange={e => onChange(e.target.value)}>
    <option value="">{label}: any</option>
    {(options || []).map(o => <option key={o.value} value={o.value}>{format(o.value)} ({o.count.toLocaleString()})</option>)}
  </select>
}

export default function SearchPage({ search, setSearch, onSave, savedIds }) {
  const [draft, setDraft] = useState({ query: search.query, location: search.location, company: search.company })
  const [result, setResult] = useState(null)
  const [facets, setFacets] = useState({})
  const [sources, setSources] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const latest = useRef(0)

  const load = useCallback(async () => {
    const request = ++latest.current
    setLoading(true)
    setError('')
    try {
      const data = await api.jobs({ ...search, page_size: PAGE_SIZE })
      if (request === latest.current) setResult(data) // ignore answers to older searches
    } catch (e) {
      if (request === latest.current) { setError(e.message); setResult(null) }
    } finally {
      if (request === latest.current) setLoading(false)
    }
  }, [search])
  const loadMeta = useCallback(() => {
    api.facets().then(setFacets).catch(() => {})
    api.sources().then(r => setSources(r.items)).catch(() => {})
  }, [])
  useEffect(() => { load() }, [load])
  useEffect(() => { loadMeta() }, [loadMeta])

  const change = updates => setSearch(s => ({ ...s, page: 1, ...updates }))
  const submit = e => {
    e.preventDefault()
    const query = draft.query.trim()
    change({ ...draft, query, sort: query ? (search.query ? search.sort : 'relevance') : search.sort === 'relevance' ? 'latest' : search.sort })
  }
  const clear = () => { setDraft({ query: '', location: '', company: '' }); setSearch(emptySearch) }
  const pages = result ? Math.max(1, Math.ceil(result.total / PAGE_SIZE)) : 1

  return <main className="page">
    <div className="page-heading">
      <div><SectionEyebrow>Search workspace</SectionEyebrow><h1>Find your next <em>good fit.</em></h1><p>Search collected listings. Filters are applied to every result.</p></div>
      <button className="secondary-button" onClick={() => { load(); loadMeta() }} disabled={loading} title="Reload results and source status"><RefreshCw size={16} className={loading ? 'spin' : ''} /> Refresh results</button>
    </div>
    <form onSubmit={submit}>
      <div className="search-box"><Search size={20} /><input aria-label="Search jobs" maxLength={500} value={draft.query} onChange={e => setDraft({ ...draft, query: e.target.value })} placeholder="Try “Python backend”" /><button type="submit" className="primary-button">Search</button></div>
      <div className="filter-row">
        <div className="filter-label"><Filter size={15} /> Filter by</div>
        <input aria-label="Location" list="locations" maxLength={200} placeholder="Location" value={draft.location} onChange={e => setDraft({ ...draft, location: e.target.value })} />
        <datalist id="locations">{(facets.locations || []).map(o => <option key={o.value} value={o.value} />)}</datalist>
        <input aria-label="Company" maxLength={200} placeholder="Company" value={draft.company} onChange={e => setDraft({ ...draft, company: e.target.value })} />
        <Select label="Work mode" value={search.work_mode} onChange={v => change({ work_mode: v })} options={facets.work_modes} />
        <Select label="Experience" value={search.experience_level} onChange={v => change({ experience_level: v })} options={facets.experience_levels} format={level => levelLabel(level, true)} />
        <Select label="Type" value={search.employment_type} onChange={v => change({ employment_type: v })} options={facets.employment_types} />
        <Select label="Source" value={search.source} onChange={v => change({ source: v })} options={facets.sources} />
        <select aria-label="Posted" value={search.date_posted} onChange={e => change({ date_posted: e.target.value })}>
          <option value="">Posted: any time</option><option value="24h">Last 24 hours</option><option value="7d">Last 7 days</option><option value="30d">Last 30 days</option>
        </select>
        <button type="button" className="text-button" onClick={clear}>Clear all</button>
        <label className="sort-select">Sort
          <select value={search.sort} onChange={e => change({ sort: e.target.value })}>
            {search.query && <option value="relevance">Relevance</option>}<option value="latest">Latest</option>{!search.query && <option value="recommended">For my profile</option>}
          </select>
        </label>
      </div>
    </form>
    <div className="results-heading" aria-live="polite">
      <div>{result && <><strong>{result.capped ? 'Top ' : ''}{result.total.toLocaleString()} roles</strong><span>{search.query ? ` matching “${search.query}”` : ''}</span></>}</div>
    </div>
    {result?.profile_levels && <p className="hint">Showing {result.profile_levels.filter(l => l !== 'unknown').map(l => levelLabel(l, true).toLowerCase()).join(', ')} roles based on your profile. Choose an experience filter to change this.</p>}
    <div className="search-results">
      {error ? <EmptyState title="Search failed"><p role="alert">{error}</p><button className="secondary-button" onClick={load}>Try again</button></EmptyState>
        : loading ? <Loading label="Searching…" />
        : result.items.length ? result.items.map(job => <JobCard key={job.id} job={job} onSave={onSave} savedIds={savedIds} />)
        : <EmptyState icon={Search} title="No matching roles"><p>Nothing matches this search and these filters. Try fewer words or remove a filter.</p><button className="secondary-button" onClick={clear}>Clear search</button></EmptyState>}
    </div>
    {result && pages > 1 && <nav className="pagination" aria-label="Pages">
      <button className="secondary-button" disabled={search.page <= 1 || loading} onClick={() => setSearch(s => ({ ...s, page: s.page - 1 }))}>Previous</button>
      <span>Page {search.page} of {pages.toLocaleString()}</span>
      <button className="secondary-button" disabled={search.page >= Math.min(pages, 1000) || loading} onClick={() => setSearch(s => ({ ...s, page: s.page + 1 }))}>Next</button>
    </nav>}
    <SourceHealth sources={sources} />
  </main>
}
