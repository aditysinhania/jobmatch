// A small Markdown subset parsed into data. Nothing here ever produces HTML, so model or
// listing text cannot inject markup. Unknown HTML tags are dropped and <br> becomes a break.
const INLINE = /\\([\\`*_[\]<>|#])|<br\s*\/?>|<\/?[a-zA-Z][^>]*>|\*\*((?:\\.|[^\\])+?)\*\*|`([^`]+)`|\[((?:\\.|[^\]\\])+)\]\((https?:\/\/[^\s)]+)\)|\*((?:\\.|[^*\\\s])(?:(?:\\.|[^*\\])*(?:\\.|[^*\\\s]))?)\*/g

export function parseInline(text) {
  const out = []
  const push = value => {
    if (!value) return
    if (typeof out.at(-1) === 'string') out[out.length - 1] += value
    else out.push(value)
  }
  let last = 0
  for (const m of text.matchAll(INLINE)) {
    push(text.slice(last, m.index))
    last = m.index + m[0].length
    if (m[1]) push(m[1])
    else if (/^<br/i.test(m[0])) out.push({ type: 'br' })
    else if (m[2]) out.push({ type: 'strong', children: parseInline(m[2]) })
    else if (m[3]) out.push({ type: 'code', text: m[3] })
    else if (m[4]) out.push({ type: 'link', href: m[5], children: parseInline(m[4]) })
    else if (m[6]) out.push({ type: 'em', children: parseInline(m[6]) })
  }
  push(text.slice(last))
  return out
}

const LIST = /^(\s*)(?:([-*•])|(\d+)[.)])\s+(.*)$/
const cells = line => line.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map(c => parseInline(c.trim()))

export function parseMarkdown(source) {
  const lines = (source || '').replace(/\r/g, '').split('\n')
  const blocks = []
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    if (!line.trim()) continue
    const heading = line.match(/^#{1,6}\s+(.*)$/)
    const item = line.match(LIST)
    if (heading) blocks.push({ type: 'heading', children: parseInline(heading[1]) })
    else if (line.trim().startsWith('|') && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1] || '') && lines[i + 1].includes('-')) {
      const table = { type: 'table', head: cells(line), rows: [] }
      for (i += 2; i < lines.length && lines[i].trim().startsWith('|'); i++) table.rows.push(cells(lines[i]))
      i--
      blocks.push(table)
    } else if (item) {
      const list = { type: 'list', ordered: Boolean(item[3]), start: Number(item[3] || 1), items: [] }
      for (; i < lines.length; i++) {
        const next = lines[i].match(LIST)
        if (!next) break
        if (next[1].length > item[1].length && list.items.length) list.items.at(-1).sub.push(parseInline(next[4]))
        else if (Boolean(next[3]) === list.ordered) list.items.push({ children: parseInline(next[4]), sub: [] })
        else break
      }
      i--
      blocks.push(list)
    } else {
      const previous = blocks.at(-1)
      if (previous?.type === 'paragraph' && lines[i - 1].trim()) previous.children.push({ type: 'br' }, ...parseInline(line))
      else blocks.push({ type: 'paragraph', children: parseInline(line) })
    }
  }
  return blocks
}
