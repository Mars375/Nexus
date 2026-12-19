// Rows held after they left the list (PR 263 reviews): read only while unread, real state, no lost explanation.
import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { approval, lapsed, pending, refusal, section, serve, show } from './testSupport'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

const decided = { decided_by: 'loic' as const, decided_at: new Date().toISOString() }

const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 20)))

async function openCard(subject: string) {
  const header = await screen.findByRole('button', { name: subject })
  if (header.getAttribute('aria-expanded') !== 'true') fireEvent.click(header)
}

/** Ask 1 with a draft, then a read without it: the row is held. */
async function holdWithDraft(text = 'brouillon') {
  const srv = serve({ asks: section({ items: [pending(1), pending(2)] }) })
  const client = show()
  await openCard('Demande 1')
  fireEvent.change(screen.getByRole('textbox', { name: 'Ta réponse' }), { target: { value: text } })
  srv.page = { asks: section({ items: [pending(2)] }) }
  await act(() => client.refetchQueries({ queryKey: ['inbox', 'page'] }))
  return { srv, client }
}

test('A1 : état relu en échec, la carte retenue est en lecture seule et ne s\'envoie pas', async () => {
  const { srv } = await holdWithDraft()
  expect(await screen.findByText(/son état n'a pas pu être relu/)).toBeInTheDocument()
  const box = screen.getByRole('textbox', { name: 'Ta réponse' })
  expect(box).toHaveAttribute('readonly')
  expect(screen.queryByText(/Écris une réponse/)).toBeNull()
  expect(screen.getByText(/Envoi suspendu/)).toBeInTheDocument()
  fireEvent.submit(box.closest('form')!)
  expect(srv.posts).toEqual([])
})

test('C4 : relecture ratée après une réussie, l\'état précédent reste affiché en lecture seule avec « non relu »', async () => {
  const srv = serve({ asks: section({ items: [pending(1)] }) })
  srv.approvals['nx-appr-1'] = approval({ ref: 'nx-appr-1', status: 'answered', ...decided })
  const client = show()
  await openCard('Demande 1')
  fireEvent.change(screen.getByRole('textbox', { name: 'Ta réponse' }), { target: { value: 'x' } })
  srv.page = { asks: section() }
  await act(() => client.refetchQueries({ queryKey: ['inbox', 'page'] }))
  expect(await screen.findByText(/Traitée entre-temps par Loïc/)).toBeInTheDocument()
  delete srv.approvals['nx-appr-1']
  await act(() => client.refetchQueries({ queryKey: ['inbox', 'approval'] }))
  expect(await screen.findByText(/non relu/)).toBeInTheDocument()
  expect(screen.getByText(/Traitée entre-temps par Loïc/)).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Ta réponse' })).toHaveAttribute('readonly')
})

test('C3 : une carte « illisible » se répare seule à la relecture périodique', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const { srv } = await holdWithDraft()
  expect(await screen.findByText(/son état n'a pas pu être relu/)).toBeInTheDocument()
  srv.approvals['nx-appr-1'] = approval({ ref: 'nx-appr-1', status: 'answered', ...decided })
  await act(() => vi.advanceTimersByTimeAsync(60_000))
  expect(await screen.findByText(/Traitée entre-temps par Loïc/)).toBeInTheDocument()
})

test('A3 + C2 : section unknown, son message s\'affiche et la carte retenue reste, sans relecture d\'approbation', async () => {
  const srv = serve({ asks: section({ items: [pending(1), pending(2)] }) })
  const client = show()
  await openCard('Demande 1')
  fireEvent.change(screen.getByRole('textbox', { name: 'Ta réponse' }), { target: { value: 'garde' } })
  srv.page = { asks: section({ state: 'unknown', code: 'db_busy' }) }
  await act(() => client.refetchQueries({ queryKey: ['inbox', 'page'] }))
  expect(await screen.findByText(/La base de Nexus est occupée/)).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Ta réponse' })).toHaveValue('garde')
  expect(screen.getByRole('textbox', { name: 'Ta réponse' })).toHaveAttribute('readonly')
  expect(screen.queryByRole('button', { name: 'Demande 2' })).toBeNull()
  expect(screen.queryByText('Rien n\'attend de réponse.')).toBeNull()
  expect(srv.reads.some((u) => u.startsWith('/api/approvals/'))).toBe(false)
  // Readable again: the row is a normal pending card again, nothing was lost.
  srv.page = { asks: section({ items: [pending(1), pending(2)] }) }
  await act(() => client.refetchQueries({ queryKey: ['inbox', 'page'] }))
  expect(await screen.findByRole('button', { name: 'Demande 2' })).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Ta réponse' })).not.toHaveAttribute('readonly')
  expect(screen.getByRole('textbox', { name: 'Ta réponse' })).toHaveValue('garde')
})

test('A2 : la seule expirée est retenue dans la liste, pas de groupe « Expirées » vide', async () => {
  const srv = serve({ asks: section({ items: [pending(1)] }) })
  const client = show()
  await openCard('Demande 1')
  fireEvent.change(screen.getByRole('textbox', { name: 'Ta réponse' }), { target: { value: 'tard' } })
  srv.page = { asks: section({ expired: [lapsed(1), lapsed(3, { subject: 'Autre' })] }) }
  await act(() => client.refetchQueries({ queryKey: ['inbox', 'page'] }))
  expect(await screen.findByText(/Expirées \(1\)/)).toBeInTheDocument()
  srv.page = { asks: section({ expired: [lapsed(1)] }) }
  await act(() => client.refetchQueries({ queryKey: ['inbox', 'page'] }))
  await waitFor(() => expect(screen.queryByText(/Expirées/)).toBeNull())
  expect(screen.getByText('Expirée entre-temps : ta réponse n\'a pas été envoyée')).toBeInTheDocument()
})

test('C5 : pendant l\'envoi, une relecture qui liste encore la demande ne lève pas la retenue', async () => {
  const srv = serve({ asks: section({ items: [pending(1, { kind: 'needs_human', subject: 'Publier ?' })] }) })
  const client = show()
  await openCard('Publier ?')
  srv.approvals['nx-appr-1'] = approval({ ref: 'nx-appr-1', status: 'rejected', ...decided })
  let answer: (r: Response) => void = () => {}
  srv.reply = () => new Promise<Response>((resolve) => { answer = resolve })
  fireEvent.click(screen.getByRole('button', { name: 'Refuser' }))
  await waitFor(() => expect(srv.posts).toHaveLength(1))
  await act(() => client.refetchQueries({ queryKey: ['inbox', 'page'] })) // still listed
  await settle() // react-query notifies on a timer: let this read render before the next one
  srv.page = { asks: section() }
  await act(() => client.refetchQueries({ queryKey: ['inbox', 'page'] })) // gone
  await waitFor(() => expect(screen.getByRole('heading', { name: /Questions et validations/ })).toHaveTextContent(/validations$/i))
  expect(screen.getByRole('button', { name: 'Publier ?' })).toBeInTheDocument()
  await act(async () => answer(refusal('approval_already_decided', 'déjà refusée par loic')))
  expect(await screen.findByRole('alert')).toHaveTextContent('déjà refusée par loic')
})

test('C6 : l\'échec d\'une carte n\'arrache pas le focus de la saisie dans une autre, l\'erreur reste annoncée', async () => {
  const srv = serve({ asks: section({ items: [pending(1, { kind: 'needs_human', subject: 'Publier ?' }), pending(2)] }) })
  show()
  await openCard('Publier ?')
  await openCard('Demande 2')
  let answer: (r: Response) => void = () => {}
  srv.reply = () => new Promise<Response>((resolve) => { answer = resolve })
  fireEvent.click(screen.getByRole('button', { name: 'Refuser' }))
  await waitFor(() => expect(srv.posts).toHaveLength(1))
  const box = screen.getByRole('textbox', { name: 'Ta réponse' })
  box.focus()
  await act(async () => answer(refusal('approval_concurrent_update', 'la demande a changé')))
  expect(await screen.findByRole('alert')).toHaveTextContent('la demande a changé')
  expect(box).toHaveFocus()
})
