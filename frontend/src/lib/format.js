export const toList = value => Array.isArray(value) ? value : (value || '').split(',').map(x => x.trim()).filter(Boolean)

const addUnique = (current, found) => {
  const have = toList(current)
  const keys = new Set(have.map(x => x.toLowerCase()))
  return [...have, ...toList(found).filter(x => !keys.has(x.toLowerCase()))]
}

// Resume suggestions only add to the form; typed values always win.
export const mergeExtracted = (form, extracted) => ({
  ...form,
  technical_skills: addUnique(form.technical_skills, extracted.technical_skills),
  preferred_roles: addUnique(form.preferred_roles, extracted.preferred_roles),
  work_experience: form.work_experience || extracted.work_experience,
  resume_text: extracted.resume_text || form.resume_text,
})

export const sameIds = (a, b) => a.length === b.length && a.every(x => b.includes(x))

export function timeAgo(value, now = Date.now()) {
  if (!value) return 'never'
  const minutes = Math.max(0, Math.round((now - new Date(value).getTime()) / 60000))
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes}m ago`
  if (minutes < 48 * 60) return `${Math.round(minutes / 60)}h ago`
  return `${Math.round(minutes / 1440)}d ago`
}

// `basis` is set once a listing is normalized; before that "mid" only meant no level was found.
export const levelLabel = (level, basis) => ({ internship: 'Internship', entry: 'Entry level', senior: 'Senior', mid: basis ? 'Mid level' : null }[level] || 'Level not stated')
export const words = value => (value || 'unknown').replaceAll('_', ' ')
