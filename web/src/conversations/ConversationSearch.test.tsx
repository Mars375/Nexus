import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markLocked, markUnlocked, setToken } from '@/auth'
import type { SearchHit } from './conversationsApi'
import { ConversationsView } from './ConversationsView'
import { parseConversationsHash } from './route'
import { conversation, hit, json, mount, refusal, serve, sourcesPage, type Call } from './testSupport'

const TOKEN = 'nxt_' + 'A'.repeat(43)

function api(search: (params: URLSearchParams) => Response = () => json(200, { hits: [hit(5)] })) {
  return serve((path, params) => {
    if (path === '/api/conversation-sources') return json(200, sourcesPage())
    if (path === '/api/conversations/search') return search(params)
    if (path === '/api/conversations') return json(200, { conversations: [conversation(1)], next_cursor: null })
    return json(404, {})
  })
}

const searchCalls = (calls: Call[]) => calls.filter((c) => c.path === '/api/conversations/search')
const field = () => screen.getByRole('searchbox', { name: 'Chercher dans les conversations' })
const submit = (q: string) => {
  fireEvent.change(field(), { target: { value: q } })
  fireEvent.submit(field().closest('form') as HTMLFormElement)
}
const results = () => within(screen.getByRole('list', { name: 'Résultats de la recherche' })).getAllByRole('listitem')

beforeEach(() => {
  setToken(TOKEN)
  markUnlocked()
  window.location.hash = '#/conversations'
})
afterEach(() => {
  vi.unstubAllGlobals()
  clearToken()
  window.location.hash = ''
})

test('a search runs on submit only, never per key, and its text never reaches the hash', async () => {
  const calls = api()
  mount(<ConversationsView route={parseConversationsHash('#/conversations')} />)
  fireEvent.change(field(), { target: { value: 'cib' } })
  fireEvent.change(field(), { target: { value: 'cible' } })
  expect(searchCalls(calls)).toHaveLength(0)
  submit('cible secrète')
  await screen.findByText('1 résultat')
  expect(searchCalls(calls)).toHaveLength(1)
  expect(searchCalls(calls)[0].params.get('q')).toBe('cible secrète')
  expect(window.location.hash).not.toContain('cible')
})

test('submitting a query run earlier asks the server again (A, then B, then A)', async () => {
  const calls = api()
  mount(<ConversationsView route={parseConversationsHash('#/conversations')} />)
  submit('alpha')
  await waitFor(() => expect(searchCalls(calls)).toHaveLength(1))
  submit('beta')
  await waitFor(() => expect(searchCalls(calls)).toHaveLength(2))
  submit('alpha')
  await waitFor(() => expect(searchCalls(calls)).toHaveLength(3))
  expect(searchCalls(calls).map((c) => c.params.get('q'))).toEqual(['alpha', 'beta', 'alpha'])
})

test('a result: highlighted term, masked secret as a badge, author, source, link to the message', async () => {
  const snippet = 'clé \x02cible\x03 puis [\x02REDACTED\x03] et <b>gras</b>'
  api(() => json(200, { hits: [hit(5, { snippet, author: 'unknown' })] }))
  const { container } = mount(<ConversationsView route={parseConversationsHash('#/conversations')} />)
  submit('cible')
  const [row] = await waitFor(() => results())
  expect(within(row).getByText('cible').tagName).toBe('MARK')
  expect(within(row).getByText('secret masqué').closest('mark')).not.toBeNull()
  expect(row).not.toHaveTextContent('REDACTED')
  expect(row).toHaveTextContent('<b>gras</b>')
  expect(container.querySelector('b')).toBeNull()
  expect(row).toHaveTextContent('auteur non vérifié')
  expect(row).toHaveTextContent('Claude Code')
  const href = within(row).getByRole('link').getAttribute('href') as string
  expect(parseConversationsHash(href)).toEqual({
    conversation: 'nx-conv-1', anchor: { after: 'm1.2026-11-27T10:00:00+00:00.4', msg: 'nx-msg-5' }, lost: false,
  })
})

test('a full page of results says the search should be narrowed; none says so too', async () => {
  let hits: SearchHit[] = Array.from({ length: 20 }, (_, i) => hit(i + 2))
  api(() => json(200, { hits }))
  mount(<ConversationsView route={parseConversationsHash('#/conversations')} />)
  submit('cible')
  expect(await screen.findByText('20 premiers résultats, les mieux classés : précise la recherche pour voir les autres.')).toBeInTheDocument()
  hits = []
  fireEvent.click(screen.getByRole('button', { name: 'Relancer' }))
  expect(await screen.findByText('Aucun message trouvé.')).toBeInTheDocument()
})

test.each([
  ['un deux trois quatre cinq six sept huit neuf', '8 mots au plus.'],
  ['--', 'Écris au moins un mot (lettre ou chiffre).'],
  ['a\u0000b', 'Caractère de contrôle interdit.'],
])('« %s » is refused before any request', async (q, reason) => {
  const calls = api()
  mount(<ConversationsView route={parseConversationsHash('#/conversations')} />)
  submit(q)
  expect(screen.getByText(reason)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Chercher' })).toBeDisabled()
  expect(searchCalls(calls)).toHaveLength(0)
})

test('the field mirrors the server limit of 200 characters', () => {
  api()
  mount(<ConversationsView route={parseConversationsHash('#/conversations')} />)
  expect(field()).toHaveAttribute('maxLength', '200')
})

test('a refusal of the server shows its fixed message', async () => {
  api(() => refusal(422, 'query_empty', 'q : au moins un mot (lettre ou chiffre) attendu'))
  mount(<ConversationsView route={parseConversationsHash('#/conversations')} />)
  submit('été')
  expect(await screen.findByText('q : au moins un mot (lettre ou chiffre) attendu')).toBeInTheDocument()
})

test('the source filter applies to the search; the project filter does not, and says so', async () => {
  const calls = api()
  mount(<ConversationsView route={parseConversationsHash('#/conversations')} />)
  await screen.findByRole('button', { name: 'Filtrer sur le projet Exemple' })
  fireEvent.click(screen.getByRole('button', { name: 'Filtrer sur le projet Exemple' }))
  fireEvent.change(screen.getByRole('combobox', { name: 'Filtrer par source' }), { target: { value: 'codex' } })
  expect(screen.getByText(/Le filtre de projet ne s’applique pas à la recherche\./)).toBeInTheDocument()
  submit('cible')
  await screen.findByText('1 résultat')
  expect(searchCalls(calls)[0].params.get('source')).toBe('codex')
  expect(searchCalls(calls)[0].params.get('workspace')).toBeNull()
})

test('« Retirer les filtres » also unfilters the search: results always match the select', async () => {
  const calls = api()
  mount(<ConversationsView route={parseConversationsHash('#/conversations')} />)
  await screen.findByRole('option', { name: 'Codex' })
  fireEvent.change(screen.getByRole('combobox', { name: 'Filtrer par source' }), { target: { value: 'codex' } })
  submit('cible')
  await screen.findByText('1 résultat')
  expect(searchCalls(calls).at(-1)?.params.get('source')).toBe('codex')
  fireEvent.click(screen.getByRole('button', { name: 'Retirer les filtres' }))
  await waitFor(() => expect(searchCalls(calls).at(-1)?.params.get('source')).toBeNull())
  expect(screen.getByRole('combobox', { name: 'Filtrer par source' })).toHaveValue('')
})

test('clearing the search goes back to the list, which kept its rows', async () => {
  api()
  mount(<ConversationsView route={parseConversationsHash('#/conversations')} />)
  await screen.findByRole('list', { name: 'Conversations' })
  submit('cible')
  await screen.findByText('1 résultat')
  expect(screen.queryByRole('list', { name: 'Conversations' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Effacer la recherche' }))
  expect(screen.getByRole('list', { name: 'Conversations' })).toBeInTheDocument()
  expect(field()).toHaveValue('')
})

test('locked: the results go, the typed text stays', async () => {
  api()
  mount(<ConversationsView route={parseConversationsHash('#/conversations')} />)
  submit('cible')
  await screen.findByText('1 résultat')
  markLocked('invalid_token')
  await waitFor(() => expect(screen.queryByText('1 résultat')).toBeNull())
  expect(field()).toHaveValue('cible')
  markUnlocked()
  await screen.findByRole('list', { name: 'Conversations' })
  expect(screen.queryByText('1 résultat')).toBeNull()
})
