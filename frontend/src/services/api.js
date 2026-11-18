const SESSION_KEY = 'jobmatch_session'

async function ensureSession() {
  let session = localStorage.getItem(SESSION_KEY)
  if (!session) {
    const res = await fetch('/api/session', { method: 'POST' })
    if (!res.ok) throw new Error('Could not create a session')
    const data = await res.json()
    session = data.session_id
    localStorage.setItem(SESSION_KEY, session)
  }
  return session
}

async function request(path, options = {}) {
  const session = await ensureSession()
  const headers = { 'Content-Type': 'application/json', 'X-Session-Id': session, ...(options.headers || {}) }
  const res = await fetch(path, { ...options, headers })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(body.detail || 'Something went wrong')
  }
  return res.status === 204 ? null : res.json()
}

export const api = {
  bootstrap: ensureSession,
  jobs: (params = {}) => request(`/api/jobs?${new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== ''))}`),
  search: (body) => request('/api/jobs/search', { method: 'POST', body: JSON.stringify(body) }),
  job: (id) => request(`/api/jobs/${id}`),
  profile: () => request('/api/profile'),
  save: (id) => request(`/api/saved-jobs/${id}`, { method: 'POST' }),
  unsave: (id) => request(`/api/saved-jobs/${id}`, { method: 'DELETE' }),
  saved: () => request('/api/saved-jobs'),
  chat: (message, conversation_id) => request('/api/agent/chat', { method: 'POST', body: JSON.stringify({ message, conversation_id }) }),
  history: () => request('/api/agent/history'),
  updateProfile: (body) => request('/api/profile', { method: 'PUT', body: JSON.stringify(body) }),
  parseResume: (resume_text) => request('/api/profile/resume', { method: 'POST', body: JSON.stringify({ resume_text }) }),
}
