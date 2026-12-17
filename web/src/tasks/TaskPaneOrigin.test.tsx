import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { Task } from '@/api'
import { OriginLine } from './TaskPaneOrigin'

const REF = 'claude-session:00000000-0000-4000-8000-000000000001/00000000-0000-4000-8000-000000000007'

const task = (over: Partial<Task>): Task => ({
  id: 'nx-task-1', title: 'Relancer', objective: 'Fusionné', status: 'backlog', human_owner: 'loic', lead_agent: null,
  collaborators: [], next_action: null, due_at: null, follow_up_at: null, block_cause: null, block_plan: null,
  drop_reason: null, expected_evidence: null, evidence: [], priority: 'normal', operation_role: null, origin: REF,
  context: [], depends_on: [], follows: null, origin_message_ref: REF, origin_message: 'nx-msg-7', created_by: 'loic',
  created_at: '2026-12-06T10:00:00+01:00', updated_at: '2026-12-06T10:00:00+01:00', source: 'nexus.db',
  measured_at: '2026-12-06T10:00:00+01:00', ...over,
})

test('a message still indexed: a link to its place in the thread', () => {
  render(<OriginLine task={task({})} />)
  const link = screen.getByRole('link', { name: `Née de ${REF}` })
  expect(link).toHaveAttribute('href', '#/conversations/nx-msg-7')
})

test('a message gone from the index: the reference alone', () => {
  const { container } = render(<OriginLine task={task({ origin_message: null })} />)
  expect(screen.queryByRole('link')).toBeNull()
  expect(container).toHaveTextContent(`Née de ${REF} — message parti de l'index`)
})

test('a task not born from a message: nothing, even with an origin', () => {
  const { container } = render(<OriginLine task={task({ origin_message_ref: null, origin_message: null, origin: 'note' })} />)
  expect(container).toBeEmptyDOMElement()
})

test('born in the native chat: a link the Conversations view resolves, whatever `origin_message` says', () => {
  const { container } = render(<OriginLine task={task({ origin_message_ref: 'nx-chatmsg-3', origin_message: null })} />)
  expect(screen.getByRole('link', { name: 'Née de nx-chatmsg-3' })).toHaveAttribute('href', '#/conversations/nx-chatmsg-3')
  expect(container).not.toHaveTextContent('index')
})

test.each(['nx-chatmsg-0', 'nx-chatmsg-3x', `nx-chatmsg-${'1'.repeat(13)}`])('%s is not a chat reference: no link', (ref) => {
  render(<OriginLine task={task({ origin_message_ref: ref, origin_message: null })} />)
  expect(screen.queryByRole('link')).toBeNull()
})
