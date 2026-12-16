import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markUnlocked, setToken } from '@/auth'
import { deferred, json, mount, refusal } from '../testSupport'
import { useChatDrafts } from './chatDrafts'
import { chatChannel, chatMessage, chatMessagePage, chatThreadApi } from './chatTestSupport'
import type { ChatChannel } from './chatsApi'
import { ChatThread } from './ChatThread'

const TOKEN = ['nxt', 'A'.repeat(43)].join('_')
const KEY = /^[A-Za-z0-9_-]{8,64}$/
const SHA = 'a'.repeat(64)
const thread = (channel?: ChatChannel) => <ChatThread chat="nx-chat-1" enabled channel={channel} />
const box = () => screen.getByRole('textbox', { name: 'Message à Helios' })
const send = () => screen.getByRole('button', { name: 'Envoyer' })
const posts = (calls: { method: string; body: unknown }[]) => calls.filter((c) => c.method === 'POST')
const type = (text: string) => fireEvent.change(box(), { target: { value: text } })
const idle = () => json(200, chatMessagePage([chatMessage(1), chatMessage(2)]))

beforeEach(() => {
  setToken(TOKEN)
  markUnlocked()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  clearToken()
})

test('Enter sends {text, client_key}, the box empties and the new message is read', async () => {
  let sent = false
  const calls = chatThreadApi({
    messages: () => (sent ? json(200, chatMessagePage([chatMessage(1), chatMessage(2), chatMessage(3, { state: 'queued', body: 'salut' })])) : idle()),
    send: () => { sent = true; return json(202, chatMessage(3, { state: 'queued', body: 'salut' })) },
  })
  mount(thread())
  await screen.findByText('corps 2')
  type('salut')
  fireEvent.keyDown(box(), { key: 'Enter' })
  expect(await screen.findByText('En file')).toBeInTheDocument()
  expect(posts(calls)).toHaveLength(1)
  expect(posts(calls)[0].body).toEqual({ text: 'salut', client_key: expect.stringMatching(KEY) })
  expect(box()).toHaveValue('')
})

test('Shift+Enter is a new line, never a send; a blank text cannot be sent', async () => {
  const calls = chatThreadApi({ messages: idle })
  mount(thread())
  await screen.findByText('corps 2')
  expect(send()).toBeDisabled()
  type('   \n ')
  expect(send()).toBeDisabled()
  type('une ligne')
  fireEvent.keyDown(box(), { key: 'Enter', shiftKey: true })
  expect(posts(calls)).toHaveLength(0)
  expect(send()).toBeEnabled()
})

test('a double click is one request, and the button waits for the answer', async () => {
  const held = deferred<Response>()
  const calls = chatThreadApi({ messages: idle, send: () => held.promise })
  mount(thread())
  await screen.findByText('corps 2')
  type('salut')
  fireEvent.click(send())
  fireEvent.click(send())
  fireEvent.keyDown(box(), { key: 'Enter' })
  await waitFor(() => expect(send()).toBeDisabled())
  held.resolve(json(202, chatMessage(3, { state: 'queued' })))
  await waitFor(() => expect(box()).toHaveValue(''))
  expect(posts(calls)).toHaveLength(1)
})

test('a lost answer keeps the text and the same key for the next try; an edited text gets a new key', async () => {
  let down = true
  const calls = chatThreadApi({
    messages: idle,
    send: () => { if (down) throw new TypeError('network'); return json(200, chatMessage(3, { state: 'queued' })) },
  })
  mount(thread())
  await screen.findByText('corps 2')
  type('salut')
  fireEvent.click(send())
  expect(await screen.findByRole('alert')).toHaveTextContent('Le serveur Nexus ne répond pas.')
  expect(box()).toHaveValue('salut')
  down = false
  fireEvent.click(send())
  await waitFor(() => expect(box()).toHaveValue(''))
  const [first, second] = posts(calls)
  expect((first.body as { client_key: string }).client_key).toBe((second.body as { client_key: string }).client_key)

  down = true
  type('autre')
  fireEvent.click(send())
  await screen.findByRole('alert')
  type('autre chose')
  down = false
  fireEvent.click(send())
  await waitFor(() => expect(box()).toHaveValue(''))
  const keys = posts(calls).map((c) => (c.body as { client_key: string }).client_key)
  expect(keys[2]).not.toBe(keys[3])
})

test.each<[number, string, string, RegExp]>([
  [409, 'chat_capacity', 'x', /Helios traite déjà quatre discussions ; réessayez dans un instant/],
  [409, 'reply_pending', 'x', /Helios n’a pas encore répondu/],
  [409, 'turn_unsettled', 'x', /issue inconnue/],
  [409, 'channel_disabled', 'x', /canal du chat est éteint/],
  [409, 'profile_changed', 'x', /nouvelle discussion/],
  [422, 'text_too_long', 'x', /8 000 caractères/],
  [422, 'text_empty', 'x', /vide/],
  [422, 'text_invalid', 'x', /caractère de contrôle/],
])('refusal %i %s says why in French and keeps the text', async (status, code, text, shown) => {
  chatThreadApi({ messages: idle, send: () => refusal(status, code, 'texte du serveur à ne pas répéter') })
  mount(thread())
  await screen.findByText('corps 2')
  type(text)
  fireEvent.click(send())
  expect(await screen.findByRole('alert')).toHaveTextContent(shown)
  expect(screen.getByRole('alert')).not.toHaveTextContent('texte du serveur')
  expect(box()).toHaveValue(text)
})

test('a rate limit says when to try again, from Retry-After', async () => {
  chatThreadApi({
    messages: idle,
    send: () => new Response(JSON.stringify({ detail: { code: 'chat_rate_limited', message: 'x' } }), { status: 429, headers: { 'Retry-After': '125', 'content-type': 'application/json' } }),
  })
  mount(thread())
  await screen.findByText('corps 2')
  type('salut')
  fireEvent.click(send())
  expect(await screen.findByRole('alert')).toHaveTextContent('Trente envois par heure au plus ; réessayez dans 3 min.')
  expect(box()).toHaveValue('salut')
})

test.each([['queued'], ['submitting'], ['admitted']])('a %s message locks the composer: the reply is awaited', async (state) => {
  chatThreadApi({ messages: () => json(200, chatMessagePage([chatMessage(1, { state })])), place: () => json(404, {}) })
  mount(thread())
  await screen.findByText('corps 1')
  expect(box()).toBeDisabled()
  expect(send()).toBeDisabled()
  expect(screen.getByText('Helios n’a pas encore répondu au message précédent.')).toBeInTheDocument()
})

test.each([['reply_pending', 'unknown', 'reply_timeout'], ['lost turn', 'unknown', 'turn_lost']])('%s: an unsettled turn locks the composer and says why, the typed text stays', async (_n, state, code) => {
  chatThreadApi({ messages: () => json(200, chatMessagePage([chatMessage(1, { state, state_code: code })])), place: () => json(404, {}) })
  mount(thread())
  await screen.findByText('corps 1')
  expect(box()).toBeDisabled()
  expect(screen.getByText('Le tour précédent a une issue inconnue : relis-le, arrête-le ou abandonne-le avant d’écrire.')).toBeInTheDocument()
})

test('the channel off disables the composer with its reason; any other state leaves it to the server', async () => {
  chatThreadApi({ messages: idle })
  const { rerenderWith } = mount(thread(chatChannel({ enabled: false, state: 'disabled', code: 'channel_off' })))
  await screen.findByText('corps 2')
  expect(box()).toBeDisabled()
  expect(screen.getByText(/Le canal du chat est éteint/)).toBeInTheDocument()
  rerenderWith(thread(chatChannel({ state: 'unavailable', code: 'gateway_down' })))
  expect(box()).toBeEnabled()
})

test('a draft held while a reply is awaited is still there when the composer frees', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let state = 'admitted'
  chatThreadApi({
    messages: (params) => json(200, chatMessagePage(params.get('after') ? [] : [chatMessage(1, { state })])),
    place: () => json(200, { message: 'nx-chatmsg-1', thread: 'nx-chat-1', thread_cursor: 'x', direction: 'out', state, state_code: null, actions: [], source: 'nexus.db', measured_at: '2026-12-16T10:00:00+00:00' }),
  })
  const drafts = { get: () => ({ text: 'brouillon', key: null }), set: () => {}, update: () => {} }
  mount(<ChatThread chat="nx-chat-1" enabled channel={undefined} drafts={drafts} />)
  await screen.findByText('corps 1')
  expect(box()).toBeDisabled()
  expect(box()).toHaveValue('brouillon')
  state = 'answered'
  await act(() => vi.advanceTimersByTimeAsync(2_100))
  await waitFor(() => expect(box()).toBeEnabled())
  expect(box()).toHaveValue('brouillon')
})

// Masking confirmation (spec §3.4).
const confirmRequired = (text = 'mon jeton [REDACTED]') =>
  new Response(JSON.stringify({ detail: { code: 'redaction_confirm_required', message: 'm', redacted_text: text, redacted_sha256: SHA } }), { status: 409, headers: { 'content-type': 'application/json' } })

test('masking: the dialog shows the full masked text; confirming repeats the send with its SHA-256 and the same key', async () => {
  const calls = chatThreadApi({
    messages: idle,
    send: (body) => ((body as { confirm_redacted_sha256?: string }).confirm_redacted_sha256 ? json(202, chatMessage(3, { state: 'queued', redacted: true })) : confirmRequired()),
  })
  mount(thread())
  await screen.findByText('corps 2')
  type('mon jeton secret')
  fireEvent.click(send())
  const dialog = await screen.findByRole('dialog')
  expect(dialog).toHaveTextContent('mon jeton [REDACTED]')
  expect(dialog).toHaveTextContent('Helios recevra exactement ce texte : chaque [REDACTED] remplace une valeur qui ressemble à un secret')
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer ce texte' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  const [first, second] = posts(calls)
  expect(second.body).toEqual({ text: 'mon jeton secret', client_key: (first.body as { client_key: string }).client_key, confirm_redacted_sha256: SHA })
  await waitFor(() => expect(box()).toHaveValue(''))
})

test('masking: « Modifier » closes the dialog, keeps the text and sends nothing more', async () => {
  const calls = chatThreadApi({ messages: idle, send: () => confirmRequired() })
  mount(thread())
  await screen.findByText('corps 2')
  type('mon jeton secret')
  fireEvent.click(send())
  await screen.findByRole('dialog')
  fireEvent.click(screen.getByRole('button', { name: 'Modifier' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(box()).toHaveValue('mon jeton secret')
  expect(posts(calls)).toHaveLength(1)
})

test('masking: a second confirmation request (text changed meanwhile) shows the new masked text', async () => {
  let n = 0
  chatThreadApi({ messages: idle, send: () => confirmRequired(n++ === 0 ? 'premier [REDACTED]' : 'second [REDACTED]') })
  mount(thread())
  await screen.findByText('corps 2')
  type('x')
  fireEvent.click(send())
  expect(await screen.findByRole('dialog')).toHaveTextContent('premier [REDACTED]')
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer ce texte' }))
  await waitFor(() => expect(screen.getByRole('dialog')).toHaveTextContent('second [REDACTED]'))
})

test('masking: a confirmation without a readable masked text never opens an empty dialog', async () => {
  chatThreadApi({ messages: idle, send: () => new Response(JSON.stringify({ detail: { code: 'redaction_confirm_required', message: 'm' } }), { status: 409, headers: { 'content-type': 'application/json' } }) })
  mount(thread())
  await screen.findByText('corps 2')
  type('x')
  fireEvent.click(send())
  expect(await screen.findByRole('alert')).toBeInTheDocument()
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('a send that lands after the box was edited again does not wipe the newer text', async () => {
  const held = deferred<Response>()
  chatThreadApi({ messages: idle, send: () => held.promise })
  const Switching = ({ open }: { open: boolean }) => {
    const drafts = useChatDrafts()
    return open ? <ChatThread chat="nx-chat-1" enabled channel={undefined} drafts={drafts} /> : null
  }
  const { rerenderWith } = mount(<Switching open />)
  await screen.findByText('corps 2')
  type('bonjour')
  fireEvent.click(send())
  // Away and back while the POST is in flight: the new composer is editable.
  rerenderWith(<Switching open={false} />)
  rerenderWith(<Switching open />)
  await screen.findByText('corps 2')
  type('bonjour, suite')
  await act(async () => { held.resolve(json(202, chatMessage(3, { state: 'queued' }))) })
  expect(box()).toHaveValue('bonjour, suite')
})

test('the masking dialog cannot be dismissed while the confirmed send is in flight', async () => {
  const held = deferred<Response>()
  let n = 0
  chatThreadApi({ messages: idle, send: () => (n++ === 0 ? confirmRequired() : held.promise) })
  mount(thread())
  await screen.findByText('corps 2')
  type('mon jeton secret')
  fireEvent.click(send())
  await screen.findByRole('dialog')
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer ce texte' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Modifier' })).toBeDisabled())
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  expect(screen.getByRole('dialog')).toBeInTheDocument()
  await act(async () => { held.resolve(json(202, chatMessage(3, { state: 'queued' }))) })
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})
