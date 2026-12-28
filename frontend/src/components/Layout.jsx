import { Bookmark, ChevronRight, Home, MessageSquareText, Search, UserRound } from 'lucide-react'

export const navItems = [
  { id: 'overview', label: 'Overview', icon: Home, path: '/' },
  { id: 'search', label: 'Job search', icon: Search, path: '/search' },
  { id: 'assistant', label: 'AI assistant', icon: MessageSquareText, path: '/assistant' },
  { id: 'saved', label: 'Saved jobs', icon: Bookmark, path: '/saved' },
  { id: 'profile', label: 'My profile', icon: UserRound, path: '/profile' },
]

export function Sidebar({ active, setActive, savedCount }) {
  return <aside className="sidebar">
    <div className="brand"><div className="brand-mark" aria-hidden="true"><span /> <span /></div><div><strong>JobMatch</strong><small>Agent</small></div></div>
    <nav aria-label="Main">{navItems.map(({ id, label, icon: Icon }) => <button key={id} className={`nav-item ${active === id ? 'active' : ''}`} onClick={() => setActive(id)} aria-current={active === id ? 'page' : undefined} aria-label={label}>
      <Icon size={18} /><span>{label}</span>{id === 'saved' && savedCount > 0 && <em>{savedCount}</em>}
    </button>)}</nav>
  </aside>
}

export function Topbar({ active, name, setActive }) {
  const initials = (name || '?').split(/\s+/).map(part => part[0]).join('').slice(0, 2).toUpperCase()
  return <header className="topbar">
    <div className="breadcrumb"><span>Workspace</span><ChevronRight size={14} /><strong>{navItems.find(n => n.id === active)?.label}</strong></div>
    <button className="user-chip" onClick={() => setActive('profile')} aria-label="Open my profile"><div className="avatar">{initials}</div><div><strong>{name || 'Your profile'}</strong></div></button>
  </header>
}
