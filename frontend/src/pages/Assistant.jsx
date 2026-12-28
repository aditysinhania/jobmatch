import { useCallback, useEffect, useRef, useState } from 'react'
import { MessageSquareText, Plus, Send, Sparkles, Zap } from 'lucide-react'
import { api } from '../services/api'
import JobCard from '../components/JobCard'
import Markdown from '../components/Markdown'
import { SectionEyebrow } from '../components/common'
import { timeAgo } from '../lib/format'

const suggestions = ['Find internship or entry-level Python roles', 'What skills am I missing for backend roles?', 'Recommend jobs for my profile']

export default function Assistant({ chat, onSave, savedIds, onError }) {
  const { messages, conversation, thinking, send, reset, open } = chat
  const [draft, setDraft] = useState('')
  const [threads, setThreads] = useState([])
  const end = useRef(null)
  const loadThreads = useCallback(() => api.history().then(r => setThreads(r.items)).catch(() => {}), [])
  useEffect(() => { loadThreads() }, [loadThreads, messages.length])
  useEffect(() => { end.current?.scrollIntoView({ block: 'nearest' }) }, [messages.length, thinking])

  const submit = e => { e.preventDefault(); if (!thinking && draft.trim()) { send(draft); setDraft('') } }
  const clearAll = async () => {
    if (!window.confirm('Delete all your conversations?')) return
    try { await api.clearHistory(); reset(); setThreads([]) } catch (e) { onError(e.message) }
  }

  return <main className="page assistant-page">
    <div className="page-heading"><div><SectionEyebrow>Agent workspace</SectionEyebrow><h1>Let’s make a <em>next move.</em></h1><p>Job details come straight from stored listings; skill gaps are compared with your saved profile.</p></div></div>
    <div className="assistant-layout">
      <section className="chat-card">
        <div className="chat-toolbar"><div className="agent-avatar"><Sparkles size={18} /></div><div><strong>JobMatch Agent</strong><span>Uses your profile and collected listings</span></div></div>
        <div className="messages" aria-live="polite">
          {messages.map((m, i) => <div key={i} className={`message-row ${m.role}`}>
            <div className={`message-avatar ${m.role}`} aria-hidden="true">{m.role === 'assistant' ? <Sparkles size={14} /> : 'You'}</div>
            <div className="message-body">
              <div className="message-bubble">{m.role === 'assistant' ? <Markdown source={m.content} /> : m.content}
                {m.retry && <button className="text-button" onClick={() => send(m.retry)} disabled={thinking}>Try again</button>}
              </div>
              {m.jobs?.length > 0 && <div className="chat-jobs">{m.jobs.map(job => <JobCard key={job.id} job={job} compact onSave={onSave} savedIds={savedIds} />)}</div>}
              {m.trace?.length > 0 && <div className="tool-trace">{m.trace.map((t, k) => <span key={k}><Zap size={12} /> {t.replaceAll('_', ' ')}</span>)}</div>}
            </div>
          </div>)}
          {thinking && <div className="message-row assistant"><div className="message-avatar assistant"><Sparkles size={14} /></div><div className="message-bubble thinking" role="status" aria-label="The assistant is replying"><span /><span /><span /></div></div>}
          <div ref={end} />
        </div>
        <div className="suggestion-row">{suggestions.map(s => <button key={s} onClick={() => send(s)} disabled={thinking}>{s}</button>)}</div>
        <form className="chat-input" onSubmit={submit}>
          <input aria-label="Message" maxLength={4000} value={draft} onChange={e => setDraft(e.target.value)} placeholder="Ask about roles or skills…" />
          <button className="primary-button" type="submit" aria-label="Send" disabled={thinking || !draft.trim()}><Send size={17} /></button>
        </form>
      </section>
      <aside className="assistant-rail"><div className="rail-card">
        <SectionEyebrow>Recent conversations</SectionEyebrow>
        {threads.length === 0 && <p className="privacy-copy">No conversations yet.</p>}
        {threads.slice(0, 8).map(t => <button className={`thread ${t.id === conversation ? 'active' : ''}`} key={t.id} onClick={() => open(t.id).catch(e => onError(e.message))} disabled={thinking}>
          <div className="thread-icon"><MessageSquareText size={15} /></div><div><strong>{t.title}</strong><span>{timeAgo(/[Z+]/.test(t.updated_at) ? t.updated_at : `${t.updated_at}Z`)}</span></div>
        </button>)}
        <button className="new-thread" onClick={reset} disabled={thinking}><Plus size={15} /> New conversation</button>
        {threads.length > 0 && <button className="new-thread" onClick={clearAll} disabled={thinking}>Clear history</button>}
      </div></aside>
    </div>
  </main>
}
