import test from 'node:test'
import assert from 'node:assert/strict'
import { parseInline, parseMarkdown } from '../src/lib/markdown.js'
import { mergeExtracted, sameIds } from '../src/lib/format.js'

const flat = nodes => nodes.map(n => typeof n === 'string' ? n : n.type === 'br' ? '\n' : n.text ?? flat(n.children)).join('')

test('HTML is never passed through', () => {
  const [p] = parseMarkdown('<img src=x onerror=alert(1)>a<br>b<script>x</script>')
  assert.equal(flat(p.children), 'a\nbx')
  assert.ok(p.children.every(n => typeof n === 'string' || n.type === 'br'))
})

test('only http links become links', () => {
  assert.equal(parseInline('[x](javascript:alert(1))').some(n => n.type === 'link'), false)
  assert.equal(parseInline('[x](https://a.example/j)')[0].href, 'https://a.example/j')
})

test('escaped listing text stays literal', () => {
  assert.deepEqual(parseInline('\\*\\*Dev\\*\\* \\[x\\](y) \\<br\\>'), ['**Dev** [x](y) <br>'])
})

test('tables and nested lists', () => {
  const [table, list] = parseMarkdown('| A | B |\n|---|---|\n| 1<br>2 | **3** |\n\n1. one\n   - sub\n2. two')
  assert.equal(table.rows.length, 1)
  assert.equal(flat(table.rows[0][0]), '1\n2')
  assert.equal(list.items.length, 2)
  assert.equal(flat(list.items[0].sub[0]), 'sub')
})

test('resume suggestions only add', () => {
  const form = { technical_skills: 'python, Kafka', preferred_roles: ['SDE'], work_experience: 'mine', resume_text: '' }
  const out = mergeExtracted(form, { technical_skills: ['Python', 'SQL'], preferred_roles: [], work_experience: 'theirs', resume_text: 'r' })
  assert.deepEqual(out.technical_skills, ['python', 'Kafka', 'SQL'])
  assert.equal(out.work_experience, 'mine')
})

test('saved ids are compared as sets', () => {
  assert.ok(sameIds([1, 2], [2, 1]))
  assert.equal(sameIds([1], []), false)
})
