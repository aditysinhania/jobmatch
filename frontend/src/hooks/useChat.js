import { useState } from 'react'
import { api } from '../services/api'

const greeting = { role: 'assistant', content: 'Tell me what you’re looking for. I can search the collected listings, compare roles, save them, or show which listed skills are missing from your profile.' }

// Lives above the pages so a conversation survives navigation.
export function useChat(onSavedIds) {
  const [messages, setMessages] = useState([greeting])
  const [conversation, setConversation] = useState(null)
  const [thinking, setThinking] = useState(false)

  const send = async text => {
    const message = text.trim()
    if (!message || thinking) return
    setMessages(m => [...m.filter(x => !x.retry), { role: 'user', content: message }])
    setThinking(true)
    try {
      const response = await api.chat(message, conversation)
      setConversation(response.conversation_id)
      setMessages(m => [...m, { role: 'assistant', content: response.answer, jobs: response.jobs, trace: response.tool_trace }])
      await onSavedIds(response.saved_job_ids)
    } catch (e) {
      setMessages(m => [...m, { role: 'assistant', content: e.message, retry: message }])
    } finally {
      setThinking(false)
    }
  }
  const reset = () => { setMessages([greeting]); setConversation(null) }
  const open = async id => {
    const data = await api.conversation(id)
    setMessages(data.messages.length ? data.messages : [greeting])
    setConversation(data.id)
  }
  return { messages, conversation, thinking, send, reset, open }
}
