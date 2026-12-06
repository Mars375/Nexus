import { fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { clearToken, markUnlocked } from '@/auth'
import { MessageLocator } from './MessageLocator'
import { AT, json, mount, refusal, serve } from './testSupport'

const PLACE = {
  message: 'nx-msg-12', conversation: 'nx-conv-3', thread_cursor: 'm1.2026-11-27T10:00:00+00:00.11',
  external_ref: 'claude-session:x/y', source: 'claude-code', measured_at: AT,
}

const TARGET = '#/conversations/nx-conv-3?depuis=m1.2026-11-27T10%3A00%3A00%2B00%3A00.11&msg=nx-msg-12'
const START = '#/conversations/nx-msg-12'

beforeEach(() => {
  clearToken()
  markUnlocked()
  window.location.hash = START
})
afterEach(() => {
  vi.unstubAllGlobals()
  window.location.hash = ''
})

test('found: the hash is replaced by the thread opened on the message', async () => {
  const calls = serve(() => json(200, PLACE))
  const entries = window.history.length
  mount(<MessageLocator msg="nx-msg-12" enabled retentionDays={31} />)
  await waitFor(() => expect(window.location.hash).toBe(TARGET))
  expect(window.history.length).toBe(entries)
  expect(calls.map((c) => c.path)).toEqual(['/api/conversations/messages/nx-msg-12'])
})

test('gone: « Message introuvable » with the possible causes and a way back', async () => {
  const calls = serve(() => refusal(404, 'not_found', 'message introuvable'))
  mount(<MessageLocator msg="nx-msg-12" enabled retentionDays={31} />)
  expect(await screen.findByRole('heading', { name: 'Message introuvable' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Retour à la liste' })).toHaveAttribute('href', '#/conversations')
  expect(calls).toHaveLength(1)
  expect(window.location.hash).toBe(START)
})

test('another error: told, with a retry', async () => {
  let answer = refusal(403, 'human_only', 'réservé aux humains')
  const calls = serve(() => answer)
  mount(<MessageLocator msg="nx-msg-12" enabled retentionDays={31} />)
  expect(await screen.findByText(/Impossible de retrouver le message : réservé aux humains/)).toBeInTheDocument()
  answer = json(200, PLACE)
  fireEvent.click(screen.getByRole('button', { name: 'Réessayer' }))
  await waitFor(() => expect(window.location.hash).toBe(TARGET))
  expect(calls.length).toBeGreaterThan(1)
})

test('locked: no request, nothing shown', () => {
  const calls = serve(() => json(200, PLACE))
  const { container } = mount(<MessageLocator msg="nx-msg-12" enabled={false} retentionDays={31} />)
  expect(container).toBeEmptyDOMElement()
  expect(calls).toHaveLength(0)
})
