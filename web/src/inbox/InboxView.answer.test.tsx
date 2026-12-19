// Answering from the Inbox: the list refreshes, no stale row, no lost draft, no stolen focus.
import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { approval, inboxReads, lapsed, pending, refusal, section, serve, show } from './testSupport'

afterEach(() => vi.unstubAllGlobals())

const decided = { decided_by: 'loic' as const, decided_at: new Date().toISOString() }

async function openCard(subject: string) {
  const header = await screen.findByRole('button', { name: subject })
  if (header.getAttribute('aria-expanded') !== 'true') fireEvent.click(header)
  return header
}

test('réponse envoyée : la liste est relue, la carte part, le statut le dit et reçoit le focus', async () => {
  const srv = serve({ asks: section({ items: [pending(1), pending(2)] }) }); show()
  await openCard('Demande 1')
  fireEvent.change(screen.getByRole('textbox', { name: 'Ta réponse' }), { target: { value: 'oui' } })
  const reads = inboxReads(srv)
  srv.reply = () => {
    srv.page = { asks: section({ items: [pending(2)] }) }
    return Response.json({ ok: true })
  }
  const send = screen.getByRole('button', { name: 'Répondre' })
  send.focus() // a click focuses the button in a browser
  fireEvent.click(send)
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Demande 1' })).toBeNull())
  expect(inboxReads(srv)).toBeGreaterThan(reads)
  expect(srv.posts).toEqual([{ url: '/api/approvals/nx-appr-1/answer', body: { text: 'oui' } }])
  const status = screen.getByText('Réponse envoyée : « Demande 1 ».')
  await waitFor(() => expect(status).toHaveFocus())
  expect(screen.getByRole('button', { name: 'Demande 2' })).toBeInTheDocument()
})

test('409 avec un brouillon : la carte reste, son vrai état et le brouillon s\'affichent', async () => {
  const srv = serve({ asks: section({ items: [pending(1)] }) }); show()
  await openCard('Demande 1')
  fireEvent.change(screen.getByRole('textbox', { name: 'Ta réponse' }), { target: { value: 'B' } })
  srv.approvals['nx-appr-1'] = approval({ ref: 'nx-appr-1', status: 'answered', ...decided })
  srv.reply = () => {
    srv.page = { asks: section() }
    return refusal('approval_already_decided', 'déjà répondue par loic')
  }
  fireEvent.click(screen.getByRole('button', { name: 'Répondre' }))
  expect(await screen.findByText('Traitée entre-temps par Loïc : ta réponse n\'a pas été envoyée')).toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('déjà répondue par loic')
  expect(screen.getByRole('textbox', { name: 'Ta réponse' })).toHaveValue('B')
  expect(screen.getByRole('button', { name: 'Répondre' })).toBeDisabled()
  expect(screen.queryByText('Rien n\'attend de réponse.')).toBeNull()
  // Discarding the draft lets the row go.
  fireEvent.click(screen.getByRole('button', { name: 'Effacer le brouillon' }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Demande 1' })).toBeNull())
  expect(await screen.findByText('Rien n\'attend de réponse.')).toBeInTheDocument()
})

test('409 sur « Refuser » sans rien saisir : l\'explication reste sur la carte, avec son vrai état', async () => {
  const srv = serve({ asks: section({ items: [pending(1, { kind: 'needs_human', subject: 'Publier ?' })] }) }); show()
  await openCard('Publier ?')
  srv.approvals['nx-appr-1'] = approval({ ref: 'nx-appr-1', status: 'approved', ...decided })
  srv.reply = () => {
    srv.page = { asks: section() }
    return refusal('approval_already_decided', 'déjà validée par loic')
  }
  fireEvent.click(screen.getByRole('button', { name: 'Refuser' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('déjà validée par loic')
  expect(await screen.findByText('validée', { exact: true })).toBeInTheDocument()
  expect(screen.queryByText('en attente', { exact: true })).toBeNull()
  // Nothing typed, so no « Effacer le brouillon »: the row is dismissed by hand.
  fireEvent.click(screen.getByRole('button', { name: 'Retirer de la liste' }))
  expect(await screen.findByText('Rien n\'attend de réponse.')).toBeInTheDocument()
})

test('une relecture qui retire la ligne avant la réponse 409 ne fait pas disparaître l\'explication', async () => {
  const srv = serve({ asks: section({ items: [pending(1, { kind: 'needs_human', subject: 'Publier ?' })] }) })
  const client = show()
  await openCard('Publier ?')
  srv.approvals['nx-appr-1'] = approval({ ref: 'nx-appr-1', status: 'rejected', ...decided })
  let answer: (r: Response) => void = () => {}
  srv.reply = () => new Promise<Response>((resolve) => { answer = resolve })
  fireEvent.click(screen.getByRole('button', { name: 'Refuser' }))
  await waitFor(() => expect(srv.posts).toHaveLength(1))
  srv.page = { asks: section() }
  await act(() => client.refetchQueries({ queryKey: ['inbox', 'page'] })) // a live re-read lands first
  // The new list has rendered (no count in the heading) before the card is looked for.
  await waitFor(() => expect(screen.getByRole('heading', { name: /Questions et validations/ })).toHaveTextContent(/validations$/i))
  expect(screen.getByRole('button', { name: 'Publier ?' })).toBeInTheDocument()
  await act(async () => answer(refusal('approval_already_decided', 'déjà refusée par loic')))
  expect(await screen.findByRole('alert')).toHaveTextContent('déjà refusée par loic')
  expect(await screen.findByText('refusée', { exact: true })).toBeInTheDocument()
})

test('expirée pendant la saisie : la carte reste dans la liste, pas dans le groupe replié', async () => {
  const srv = serve({ asks: section({ items: [pending(1)] }) })
  const client = show()
  await openCard('Demande 1')
  fireEvent.change(screen.getByRole('textbox', { name: 'Ta réponse' }), { target: { value: 'tard' } })
  srv.page = { asks: section({ expired: [lapsed(1)] }) }
  await act(() => client.refetchQueries({ queryKey: ['inbox'] }))
  expect(await screen.findByText('Expirée entre-temps : ta réponse n\'a pas été envoyée')).toBeInTheDocument()
  const region = screen.getByRole('region', { name: 'Questions et validations' })
  expect(region.querySelectorAll('[data-ask="nx-evt-1"]')).toHaveLength(1)
  expect(screen.getAllByRole('textbox', { name: 'Ta réponse' })[0]).toHaveValue('tard')
  expect(document.querySelectorAll('[data-ask="nx-evt-1"]')).toHaveLength(1) // not also in « Expirées »
})

test('tranchée ailleurs sans brouillon : la carte part, sans plantage ni vol du focus', async () => {
  const srv = serve({ asks: section({ items: [pending(1), pending(2)] }) })
  const client = show()
  await openCard('Demande 2')
  const box = screen.getByRole('textbox', { name: 'Ta réponse' })
  box.focus()
  fireEvent.change(box, { target: { value: 'je tape' } })
  srv.page = { asks: section({ items: [pending(2)] }) }
  await act(() => client.refetchQueries({ queryKey: ['inbox'] }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Demande 1' })).toBeNull())
  expect(box).toHaveFocus()
  expect(box).toHaveValue('je tape')
})

test('la carte qui portait le focus disparaît : le focus revient au titre de la liste, pas sur la page', async () => {
  const srv = serve({ asks: section({ items: [pending(1), pending(2)] }) })
  const client = show()
  const header = await screen.findByRole('button', { name: 'Demande 1' })
  header.focus()
  srv.page = { asks: section({ items: [pending(2)] }) }
  await act(() => client.refetchQueries({ queryKey: ['inbox'] }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Demande 1' })).toBeNull())
  await waitFor(() => expect(screen.getByRole('heading', { name: /Questions et validations/ })).toHaveFocus())
})
