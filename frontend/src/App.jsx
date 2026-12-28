import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { X } from 'lucide-react'
import { api } from './services/api'
import { Sidebar, Topbar, navItems } from './components/Layout'
import { Loading } from './components/common'
import { useChat } from './hooks/useChat'
import { sameIds } from './lib/format'
import Overview from './pages/Overview'
import SearchPage, { emptySearch } from './pages/Search'
import Assistant from './pages/Assistant'
import Saved from './pages/Saved'
import Profile, { emptyProfile } from './pages/Profile'

const pageFromPath = () => navItems.find(item => item.path === window.location.pathname)?.id || 'overview'

export default function App() {
  const [active, setActiveState] = useState(pageFromPath)
  const [savedJobs, setSavedJobs] = useState([])
  const [profile, setProfile] = useState(emptyProfile)
  const [ready, setReady] = useState(false)
  const [error, setError] = useState('')
  const [search, setSearch] = useState(emptySearch)
  const savedIds = useMemo(() => new Set(savedJobs.map(j => j.id)), [savedJobs])
  const savedRef = useRef(savedIds)
  savedRef.current = savedIds

  // The server is the source of truth for saved jobs, including saves made by the agent.
  const refreshSaved = useCallback(() => api.saved().then(setSavedJobs).catch(e => setError(e.message)), [])
  const onSavedIds = useCallback(async ids => { if (!sameIds(ids, [...savedRef.current])) await refreshSaved() }, [refreshSaved])
  const chat = useChat(onSavedIds)

  const setActive = id => { setActiveState(id); window.history.pushState({}, '', navItems.find(i => i.id === id)?.path || '/') }
  useEffect(() => {
    const onPop = () => setActiveState(pageFromPath())
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])
  useEffect(() => {
    (async () => {
      try {
        await api.bootstrap()
        const [saved, stored] = await Promise.all([api.saved(), api.profile()])
        setSavedJobs(saved)
        setProfile(stored)
      } catch (e) {
        setError(e.message)
      } finally {
        setReady(true)
      }
    })()
  }, [])

  const pending = useRef(new Set())
  const toggleSave = async job => {
    if (pending.current.has(job.id)) return
    pending.current.add(job.id)
    try {
      await (savedRef.current.has(job.id) ? api.unsave(job.id) : api.save(job.id))
      await refreshSaved()
    } catch (e) {
      setError(e.message)
    } finally {
      pending.current.delete(job.id)
    }
  }

  const shared = { onSave: toggleSave, savedIds }
  const pages = {
    overview: <Overview {...shared} setActive={setActive} onError={setError} />,
    search: <SearchPage {...shared} search={search} setSearch={setSearch} />,
    assistant: <Assistant {...shared} chat={chat} onError={setError} />,
    saved: <Saved {...shared} savedJobs={savedJobs} loading={!ready} />,
    profile: <Profile profile={profile} onSaved={setProfile} />,
  }
  return <div className="app-shell">
    <Sidebar active={active} setActive={setActive} savedCount={savedIds.size} />
    <div className="main-shell">
      <Topbar active={active} name={profile.full_name === 'Your profile' ? '' : profile.full_name} setActive={setActive} />
      <div className="page-scroll">
        {error && <div className="error-toast" role="alert">{error}<button onClick={() => setError('')} aria-label="Dismiss"><X size={14} /></button></div>}
        {ready ? pages[active] : <main className="page"><Loading label="Loading…" /></main>}
      </div>
    </div>
  </div>
}
