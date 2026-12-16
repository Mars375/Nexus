import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { chat } from './chatTestSupport'
import { ChatList } from './ChatList'

const props = { pending: false, failed: null, hasMore: false, loadingMore: false, onMore: () => {}, open: null }

test('a row: title or « Discussion sans titre », Helios, age, message count; the open one is current', () => {
  render(<ChatList {...props} rows={[chat(1), chat(2, { title: null, message_count: 1 })]} open="nx-chat-1" />)
  const [first, second] = within(screen.getByRole('list', { name: 'Discussions' })).getAllByRole('listitem')
  expect(within(first).getByRole('link')).toHaveAttribute('href', '#/conversations/nx-chat-1')
  expect(within(first).getByRole('link')).toHaveAttribute('aria-current', 'page')
  expect(first).toHaveTextContent('Discussion 1')
  expect(first).toHaveTextContent('Helios')
  expect(first).toHaveTextContent('2 messages')
  expect(second).toHaveTextContent('Discussion sans titre')
  expect(second).toHaveTextContent('1 message')
  expect(second).not.toHaveTextContent('1 messages')
  expect(within(second).getByRole('link')).not.toHaveAttribute('aria-current')
})

test('a title is plain text, never markup', () => {
  render(<ChatList {...props} rows={[chat(1, { title: '<img src=x onerror=alert(1)> **gras**' })]} />)
  expect(screen.getByRole('link')).toHaveTextContent('<img src=x onerror=alert(1)> **gras**')
  expect(document.querySelector('img')).toBeNull()
})

test('an empty list says how to begin', () => {
  render(<ChatList {...props} rows={[]} />)
  expect(screen.getByText('Aucune discussion. Commence-en une avec Helios.')).toBeInTheDocument()
})

test('loading, and a failed read with or without a list already read', () => {
  const { rerender } = render(<ChatList {...props} rows={undefined} pending />)
  expect(screen.getByRole('status')).toHaveTextContent('Chargement des discussions…')
  rerender(<ChatList {...props} rows={undefined} failed="Le serveur Nexus ne répond pas." />)
  expect(screen.getByRole('status')).toHaveTextContent('Impossible de lire les discussions : Le serveur Nexus ne répond pas.')
  rerender(<ChatList {...props} rows={[chat(1)]} failed="Le serveur Nexus ne répond pas." />)
  expect(screen.getByRole('status')).toHaveTextContent('Liste non à jour : Le serveur Nexus ne répond pas.')
  expect(screen.getByRole('list', { name: 'Discussions' })).toBeInTheDocument()
})

test('older discussions are asked for once, while loading the button waits', () => {
  const onMore = vi.fn()
  const { rerender } = render(<ChatList {...props} rows={[chat(1)]} hasMore onMore={onMore} />)
  fireEvent.click(screen.getByRole('button', { name: 'Discussions plus anciennes' }))
  expect(onMore).toHaveBeenCalledTimes(1)
  rerender(<ChatList {...props} rows={[chat(1)]} hasMore loadingMore onMore={onMore} />)
  expect(screen.getByRole('button', { name: 'Chargement…' })).toBeDisabled()
})
