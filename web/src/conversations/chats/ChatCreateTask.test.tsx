// « Créer une tâche » from a native message (spec lot 2 §7.3): the lot 1 flow, on the chat route.
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { toast } from 'sonner'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markLocked, markUnlocked, setToken } from '@/auth'
import { ConversationsView } from '../ConversationsView'
import { parseConversationsHash } from '../route'
import { conversation, deferred, json, mount, refusal, serve, sourcesPage, type Call } from '../testSupport'
import { chat, chatChannel, chatMessage, chatMessagePage } from './chatTestSupport'

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }))

const TOKEN = ['nxt', 'A'.repeat(43)].join('_')
const TASK = { id: 'nx-task-12', title: 'Relancer' }

type Answer = () => Response | Promise<Response>

/** Two discussions of one exchange each; `answer` answers every task creation. */
function api(answer: Answer = () => json(201, TASK)) {
  return serve((path, _params, call) => {
    if (path.endsWith('/tasks') && call.method === 'POST') return answer()
    if (path === '/api/conversation-sources') return json(200, sourcesPage())
    if (path === '/api/chat-channels') return json(200, { channels: [chatChannel()] })
    if (path === '/api/chats/nx-chat-1/messages') return json(200, chatMessagePage([chatMessage(1, { body: '<b>corps</b> privé' }), chatMessage(2)]))
    if (path === '/api/chats/nx-chat-2/messages') return json(200, chatMessagePage([chatMessage(3, { thread: 'nx-chat-2' })], { thread: chat(2) }))
    if (path === '/api/chats') return json(200, { chats: [chat(1), chat(2)], next_cursor: null })
    if (path === '/api/conversations') return json(200, { conversations: [conversation(1)], next_cursor: null })
    return json(404, {})
  })
}

const view = (hash = '#/conversations/nx-chat-1') => <ConversationsView route={parseConversationsHash(hash)} />
const posts = (calls: Call[]) => calls.filter((c) => c.method === 'POST')
const items = () => within(screen.getByRole('list', { name: 'Messages' })).getAllByRole('listitem')
const create = (item: HTMLElement) => within(item).getByRole('button', { name: /^Créer une tâche depuis ce message/ })
const dialog = () => screen.queryByRole('dialog', { name: 'Tâche depuis un message' })
const field = (label: string) => within(dialog()!).getByLabelText(label) as HTMLInputElement
const send = () => fireEvent.submit(within(dialog()!).getByRole('button', { name: 'Créer la tâche' }).closest('form')!)

async function open(n = 1) {
  await screen.findByRole('list', { name: 'Messages' })
  fireEvent.click(create(items()[n - 1]))
  return screen.findByRole('dialog', { name: 'Tâche depuis un message' })
}

function fill(title = 'Relancer', objective = 'Le correctif est fusionné') {
  fireEvent.change(field('Titre'), { target: { value: title } })
  fireEvent.change(field('Objectif'), { target: { value: objective } })
}

beforeEach(() => {
  setToken(TOKEN)
  markUnlocked()
  window.location.hash = ''
  vi.mocked(toast.success).mockClear()
})
afterEach(() => {
  vi.unstubAllGlobals()
  clearToken()
})

test('every message offers it, whichever side and state; the dialog shows the text and prefills nothing', async () => {
  api()
  mount(view())
  await screen.findByRole('list', { name: 'Messages' })
  expect(items().map((item) => create(item).textContent)).toEqual(['Créer une tâche', 'Créer une tâche'])
  await open(1)
  expect(within(dialog()!).getByText('<b>corps</b> privé')).toBeInTheDocument()
  expect(dialog()!.querySelector('b')).toBeNull()
  expect(dialog()).toHaveTextContent('nx-chatmsg-1')
  expect(field('Titre').value).toBe('')
  expect(field('Objectif').value).toBe('')
})

test('one POST for a double submit, on the chat route, with the four fields and nothing of the body', async () => {
  const held = deferred<Response>()
  const calls = api(() => held.promise)
  mount(view())
  await open(2)
  fill('  Relancer  ')
  send()
  send()
  await waitFor(() => expect(posts(calls)).toHaveLength(1))
  expect(posts(calls)[0].path).toBe('/api/chats/messages/nx-chatmsg-2/tasks')
  expect(posts(calls)[0].body).toEqual({ title: 'Relancer', objective: 'Le correctif est fusionné', next_action: null, priority: 'normal' })
  await act(async () => { held.resolve(json(201, TASK)) })
  await waitFor(() => expect(dialog()).toBeNull())
  expect(toast.success).toHaveBeenCalledWith('Tâche créée : Relancer', expect.anything())
  await open(2)
  expect(field('Titre').value).toBe('')
})

test.each([
  ['refused', refusal(422, 'x', 'titre refusé'), 'titre refusé'],
  ['gone', refusal(404, 'not_found', 'message introuvable'), 'Ce message n’existe plus (discussion supprimée) : la tâche n’a pas été créée.'],
  ['server error', refusal(500, 'x', 'erreur'), 'erreur. La tâche a peut-être été créée : vérifie le tableau avant de renvoyer.'],
] as const)('%s: said in the dialog, the draft is kept through a close', async (_name, reply, text) => {
  api(() => reply.clone())
  mount(view())
  await open()
  fill()
  send()
  expect(await within(dialog()!).findByRole('alert')).toHaveTextContent(text)
  fireEvent.click(within(dialog()!).getByRole('button', { name: 'Annuler' }))
  await open()
  expect(field('Titre').value).toBe('Relancer')
  expect(within(dialog()!).getByRole('alert')).toHaveTextContent(text)
})

test('drafts and a send on its way survive another discussion; its dialog never follows', async () => {
  const held = deferred<Response>()
  const calls = api(() => held.promise)
  const { rerenderWith } = mount(view())
  await open()
  fill()
  send()
  await waitFor(() => expect(posts(calls)).toHaveLength(1))
  rerenderWith(view('#/conversations/nx-chat-2'))
  await screen.findByText('corps 3')
  expect(dialog()).toBeNull()
  rerenderWith(view())
  await screen.findByText('corps 2')
  expect(dialog()).toBeNull()
  await open()
  expect(field('Titre').value).toBe('Relancer')
  expect(within(dialog()!).getByRole('button', { name: 'Créer la tâche' })).toBeDisabled()
  send()
  expect(posts(calls)).toHaveLength(1)
})

test('locked: the dialog, its body and the draft go; a send on its way stays locked', async () => {
  const held = deferred<Response>()
  const calls = api(() => held.promise)
  mount(view())
  await open()
  fill()
  send()
  await waitFor(() => expect(posts(calls)).toHaveLength(1))
  act(() => markLocked('invalid_token'))
  expect(screen.queryByText('<b>corps</b> privé')).toBeNull()
  expect(dialog()).toBeNull()
  act(() => markUnlocked())
  await open()
  expect(field('Titre').value).toBe('')
  fill('Encore', 'Encore')
  expect(within(dialog()!).getByRole('button', { name: 'Créer la tâche' })).toBeDisabled()
  send()
  expect(posts(calls)).toHaveLength(1)
})

test('a send on its way stays locked when the view is left and opened again', async () => {
  const gate = deferred<Response>()
  const calls = api(() => gate.promise)
  const { rerenderWith } = mount(view())
  await open()
  fill()
  send()
  await waitFor(() => expect(posts(calls)).toHaveLength(1))
  rerenderWith(<p>Travail</p>)
  rerenderWith(view())
  await open()
  fill()
  await act(async () => send())
  expect(within(dialog()!).getByRole('button', { name: 'Créer la tâche' })).toBeDisabled()
  expect(posts(calls)).toHaveLength(1)
  await act(async () => gate.resolve(json(201, TASK)))
  await waitFor(() => expect(within(dialog()!).getByRole('button', { name: 'Créer la tâche' })).toBeEnabled())
})
