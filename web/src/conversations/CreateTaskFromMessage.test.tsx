import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { toast } from 'sonner'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markUnlocked } from '@/auth'
import { ConversationThread } from './ConversationThread'
import type { Anchor } from './route'
import { deferred, json, message, messagePage, mount, refusal, serve, type Call } from './testSupport'

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }))

const TASK = { id: 'nx-task-12', title: 'Relancer' }
const thread = (anchor: Anchor | null = null) => (
  <ConversationThread conversation="nx-conv-1" anchor={anchor} positionLost={false} enabled pollMs={60_000} retentionDays={31} />
)
/** Another anchor on the same thread: it reopens (`idle`), the dialog component unmounts. */
const MOVED: Anchor = { after: 'm1.2026-11-27T10:00:00+00:00.0', msg: 'nx-msg-1' }
const posts = (calls: Call[]) => calls.filter((c) => c.method === 'POST')

/** Serves the thread (messages 1 and 2) and answers each POST with `answer`. */
function serveThread(answer: () => Response | Promise<Response>, page = messagePage([1, 2])) {
  return serve((path) => (path.endsWith('/tasks') ? answer() : json(200, page)))
}

async function open(n = 1) {
  const article = (await screen.findAllByRole('article'))[n - 1]
  fireEvent.click(within(article).getByRole('button', { name: /Créer une tâche depuis ce message/ }))
  return screen.findByRole('dialog', { name: 'Tâche depuis un message' })
}

const field = (dialog: HTMLElement, label: string) => within(dialog).getByLabelText(label) as HTMLInputElement
const submit = (dialog: HTMLElement) => within(dialog).getByRole('button', { name: 'Créer la tâche' })

function fill(dialog: HTMLElement, title = 'Relancer', objective = 'Le correctif est fusionné') {
  fireEvent.change(field(dialog, 'Titre'), { target: { value: title } })
  fireEvent.change(field(dialog, 'Objectif'), { target: { value: objective } })
}

beforeEach(() => {
  clearToken()
  markUnlocked()
  vi.mocked(toast.success).mockClear()
})
afterEach(() => {
  vi.unstubAllGlobals()
})

test('the dialog shows the message as text and prefills nothing', async () => {
  serveThread(() => json(201, TASK), messagePage([], { messages: [message(1, { body: '<b>gras</b> brut' })] }, 1))
  const { container } = mount(thread())
  const dialog = await open()
  expect(within(dialog).getByText('<b>gras</b> brut')).toBeInTheDocument()
  expect(container.ownerDocument.querySelector('[role="dialog"] b')).toBeNull()
  expect(dialog).toHaveTextContent(message(1).external_ref!)
  expect(dialog).toHaveTextContent('Rien du message n\'est recopié')
  expect(field(dialog, 'Titre').value).toBe('')
  expect(field(dialog, 'Objectif').value).toBe('')
  expect(field(dialog, 'Prochaine action (facultatif)').value).toBe('')
  expect(field(dialog, 'Priorité').value).toBe('normal')
  expect(submit(dialog)).toBeDisabled()
  fireEvent.change(field(dialog, 'Titre'), { target: { value: 'Relancer' } })
  expect(submit(dialog)).toBeDisabled()
  fireEvent.change(field(dialog, 'Objectif'), { target: { value: '   ' } })
  expect(submit(dialog)).toBeDisabled()
})

test('only the four fields are sent, once, and the form freezes while sending', async () => {
  const answer = deferred<Response>()
  const calls = serveThread(() => answer.promise)
  mount(thread())
  const dialog = await open()
  fill(dialog, '  Relancer  ')
  const form = submit(dialog).closest('form')!
  fireEvent.submit(form)
  fireEvent.submit(form)
  await waitFor(() => expect(posts(calls)).toHaveLength(1))
  expect(posts(calls)[0].path).toBe('/api/conversations/messages/nx-msg-1/tasks')
  expect(posts(calls)[0].body).toEqual({
    title: 'Relancer', objective: 'Le correctif est fusionné', next_action: null, priority: 'normal',
  })
  expect(field(dialog, 'Titre')).toHaveAttribute('readonly')
  expect(submit(dialog)).toBeDisabled()
  expect(within(dialog).getByRole('status')).toHaveTextContent('Envoi en cours…')
  answer.resolve(json(201, TASK))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(posts(calls)).toHaveLength(1)
})

test('success: toast with « Ouvrir », dialog closed, draft cleared, tasks reloaded', async () => {
  serveThread(() => json(201, TASK))
  const { client } = mount(thread())
  const invalidate = vi.spyOn(client, 'invalidateQueries')
  const dialog = await open()
  fill(dialog)
  fireEvent.click(submit(dialog))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(toast.success).toHaveBeenCalledWith('Tâche créée : Relancer', expect.objectContaining({
    action: expect.objectContaining({ label: 'Ouvrir' }),
  }))
  const action = vi.mocked(toast.success).mock.calls[0][1] as unknown as { action: { onClick: () => void } }
  action.action.onClick()
  expect(window.location.hash).toBe('#/travail/nx-task-12')
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ['tasks'] })
  const again = await open()
  expect(field(again, 'Titre').value).toBe('')
  window.location.hash = ''
})

test.each([
  [() => refusal(404, 'not_found', 'message introuvable'),
    'Ce message n\'est plus dans l\'index (purgé, ou source désactivée) : la tâche n\'a pas été créée.'],
  [() => refusal(409, 'message_ref_invalid', 'ce message n\'a pas de référence stable : tâche non créée'),
    'ce message n\'a pas de référence stable : tâche non créée'],
  [() => Promise.reject(new TypeError('Failed to fetch')),
    'La tâche a peut-être été créée : vérifie le tableau avant de renvoyer.'],
  [() => refusal(500, 'index_error', 'index des conversations illisible'),
    'index des conversations illisible. La tâche a peut-être été créée : vérifie le tableau avant de renvoyer.'],
  [() => refusal(503, 'index_busy', 'index des conversations occupé : réessaie dans un instant'),
    'index des conversations occupé : réessaie dans un instant. La tâche a peut-être été créée : vérifie le tableau avant de renvoyer.'],
])('a refusal or a lost answer keeps the draft and says why', async (answer, text) => {
  const calls = serveThread(answer)
  mount(thread())
  const dialog = await open()
  fill(dialog)
  fireEvent.click(submit(dialog))
  expect(await within(dialog).findByText(text)).toBeInTheDocument()
  expect(field(dialog, 'Titre').value).toBe('Relancer')
  expect(field(dialog, 'Titre')).not.toHaveAttribute('readonly')
  expect(posts(calls)).toHaveLength(1)
  expect(toast.success).not.toHaveBeenCalled()
})

test('one draft per message: A kept while B opens empty', async () => {
  serveThread(() => json(201, TASK))
  mount(thread())
  let dialog = await open(1)
  fireEvent.change(field(dialog, 'Titre'), { target: { value: 'Brouillon A' } })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  dialog = await open(2)
  expect(field(dialog, 'Titre').value).toBe('')
  fireEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  dialog = await open(1)
  expect(field(dialog, 'Titre').value).toBe('Brouillon A')
})

test('a message without a stable reference: the button is disabled with the reason', async () => {
  serveThread(() => json(201, TASK), messagePage([], { messages: [message(1, { external_ref: null })] }, 1))
  mount(thread())
  const [article] = await screen.findAllByRole('article')
  const button = within(article).getByRole('button', { name: /Créer une tâche depuis ce message/ })
  expect(button).toBeDisabled()
  expect(button).toHaveAttribute('title', 'Message sans référence stable : aucune tâche possible')
  expect(article).toHaveTextContent('Message sans référence stable : aucune tâche possible')
})

test('a send still on its way blocks the same draft, even after the dialog was unmounted', async () => {
  const answer = deferred<Response>()
  const calls = serveThread(() => answer.promise)
  const { rerenderWith } = mount(thread())
  let dialog = await open()
  fill(dialog)
  fireEvent.click(submit(dialog))
  await waitFor(() => expect(posts(calls)).toHaveLength(1))
  fireEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  rerenderWith(thread(MOVED))
  dialog = await open()
  expect(field(dialog, 'Titre').value).toBe('Relancer')
  expect(submit(dialog)).toBeDisabled()
  expect(within(dialog).getByRole('status')).toHaveTextContent('Envoi en cours…')
  fireEvent.submit(submit(dialog).closest('form')!)
  await act(async () => {})
  expect(posts(calls)).toHaveLength(1)
  answer.resolve(json(201, TASK))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(posts(calls)).toHaveLength(1)
})

test('a success landing while the dialog is unmounted still clears that draft', async () => {
  const answer = deferred<Response>()
  serveThread(() => answer.promise)
  const { rerenderWith } = mount(thread())
  let dialog = await open()
  fill(dialog)
  fireEvent.click(submit(dialog))
  fireEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
  rerenderWith(thread(MOVED))
  answer.resolve(json(201, TASK))
  await waitFor(() => expect(toast.success).toHaveBeenCalled())
  await screen.findAllByRole('article')
  dialog = await open()
  expect(field(dialog, 'Titre').value).toBe('')
  expect(submit(dialog)).toBeDisabled()
})
