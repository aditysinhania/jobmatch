import { parseMarkdown } from '../lib/markdown'

const inline = nodes => nodes.map((node, i) => {
  if (typeof node === 'string') return node
  if (node.type === 'br') return <br key={i} />
  if (node.type === 'code') return <code key={i}>{node.text}</code>
  if (node.type === 'link') return <a key={i} href={node.href} target="_blank" rel="noreferrer noopener">{inline(node.children)}</a>
  const Tag = node.type
  return <Tag key={i}>{inline(node.children)}</Tag>
})

export default function Markdown({ source }) {
  return <div className="markdown">{parseMarkdown(source).map((block, i) => {
    if (block.type === 'heading') return <h4 key={i}>{inline(block.children)}</h4>
    if (block.type === 'table') return <div className="table-scroll" key={i}><table>
      <thead><tr>{block.head.map((c, j) => <th key={j}>{inline(c)}</th>)}</tr></thead>
      <tbody>{block.rows.map((row, r) => <tr key={r}>{row.map((c, j) => <td key={j}>{inline(c)}</td>)}</tr>)}</tbody>
    </table></div>
    if (block.type === 'list') {
      const Tag = block.ordered ? 'ol' : 'ul'
      return <Tag key={i} start={block.ordered ? block.start : undefined}>{block.items.map((item, j) => <li key={j}>
        {inline(item.children)}
        {item.sub.length > 0 && <ul>{item.sub.map((s, k) => <li key={k}>{inline(s)}</li>)}</ul>}
      </li>)}</Tag>
    }
    return <p key={i}>{inline(block.children)}</p>
  })}</div>
}
