import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { lapsed, pending, section, serve, show } from './testSupport'

afterEach(() => vi.unstubAllGlobals())

const list = () => screen.getByRole('region', { name: 'Questions et validations' })

test('rien en attente : la vue le dit, sans « tout va bien »', async () => {
  serve({ asks: section() }); show()
  expect(await screen.findByText('Rien n\'attend de réponse.')).toBeInTheDocument()
  expect(screen.queryByText(/tout va bien/i)).toBeNull()
  expect(screen.getByText(/source : nexus\.db · mesuré/)).toBeInTheDocument()
})

test('chargement, puis la liste des demandes avec AskCard', async () => {
  serve({ asks: section({ items: [pending(1), pending(2, { kind: 'needs_human', subject: 'Publier ?' })] }) }); show()
  expect(screen.getByText('Lecture de l\'Inbox…')).toBeInTheDocument()
  expect(await screen.findByRole('button', { name: 'Demande 1' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Publier ?' })).toBeInTheDocument()
  expect(list().querySelectorAll('[data-ask]')).toHaveLength(2)
  expect(within(list()).getByRole('heading', { name: /Questions et validations/ })).toHaveTextContent('2')
})

test('serveur injoignable avant toute lecture : une erreur, pas un état vide', async () => {
  serve('fail'); show()
  expect(await screen.findByText(/L'Inbox n'a pas pu être lue/)).toBeInTheDocument()
  expect(screen.queryByText('Rien n\'attend de réponse.')).toBeNull()
})

test('relecture ratée : la dernière liste reste affichée, signalée périmée', async () => {
  const srv = serve({ asks: section({ items: [pending(1)] }) })
  const client = show()
  expect(await screen.findByRole('button', { name: 'Demande 1' })).toBeInTheDocument()
  srv.page = 'fail'
  await act(() => client.refetchQueries({ queryKey: ['inbox'] }))
  expect(await screen.findByText('dernière lecture réussie affichée')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Demande 1' })).toBeInTheDocument()
})

test('section unknown : sa cause en français, jamais le code brut ni « rien n\'attend »', async () => {
  serve({ asks: section({ state: 'unknown', code: 'db_busy' }) }); show()
  expect(await screen.findByText(/La base de Nexus est occupée/)).toBeInTheDocument()
  expect(screen.queryByText(/db_busy/)).toBeNull()
  expect(screen.queryByText('Rien n\'attend de réponse.')).toBeNull()
  expect(screen.getByText(/source : nexus\.db/)).toBeInTheDocument()
})

test('section unknown sur erreur de base : cause dite, et l\'absence de demande n\'est pas affirmée', async () => {
  serve({ asks: section({ state: 'unknown', code: 'db_error' }) }); show()
  expect(await screen.findByText(/n'a pas pu être lue/)).toBeInTheDocument()
  expect(screen.getByText(/ne veut pas dire qu'il n'y en a pas/)).toBeInTheDocument()
  expect(screen.queryByText(/db_error/)).toBeNull()
})

test.each([
  ['disabled', null, /désactivée/],
  ['unavailable', 'gog_missing', /indisponible/],
  ['unknown', 'code_futur', /cause non reconnue/],
  ['etat_futur', null, /État de la section non reconnu/],
])('état %s (code %s) : un texte lisible, jamais la valeur brute', async (state, code, text) => {
  serve({ asks: section({ state, code }) }); show()
  expect(await screen.findByText(text)).toBeInTheDocument()
  if (code) expect(screen.queryByText(new RegExp(code))).toBeNull()
  expect(screen.queryByText(/etat_futur/)).toBeNull()
  expect(screen.queryByText('Rien n\'attend de réponse.')).toBeNull()
})

test('section absente de la réponse : pas encore offerte par ce serveur, sans plantage', async () => {
  serve({}); show()
  expect(await screen.findByText(/ne fournit pas encore les demandes/)).toBeInTheDocument()
})

test('réponse coupée : « N de plus » d\'après total', async () => {
  serve({ asks: section({ items: [pending(1), pending(2)], total: 205, truncated: true }) }); show()
  expect(await screen.findByText(/203 de plus/)).toBeInTheDocument()
})

test('expirées : un groupe à part, replié, en lecture seule', async () => {
  serve({ asks: section({ items: [pending(1)], expired: [lapsed(2, { subject: 'Trop tard' })] }) }); show()
  const group = (await screen.findByText(/Expirées \(1\)/)).closest('details')!
  expect(group).not.toHaveAttribute('open')
  expect(list().contains(group)).toBe(false)
  fireEvent.click(within(group).getByText(/Expirées/))
  fireEvent.click(within(group).getByRole('button', { name: 'Trop tard' }))
  expect(within(group).queryByRole('button', { name: 'Répondre' })).toBeNull()
  expect(within(group).getByText('expirée', { exact: true })).toBeInTheDocument()
})

test('expirées coupées : « N de plus » d\'après expired_total', async () => {
  serve({ asks: section({ expired: [lapsed(2)], expired_total: 9, expired_truncated: true }) }); show()
  expect(await screen.findByText(/Expirées \(9\)/)).toBeInTheDocument()
  expect(screen.getByText(/8 de plus/)).toBeInTheDocument()
})

test('aucune en attente mais des expirées : l\'état vide reste vrai, le groupe reste là', async () => {
  serve({ asks: section({ expired: [lapsed(2)] }) }); show()
  expect(await screen.findByText('Rien n\'attend de réponse.')).toBeInTheDocument()
  expect(screen.getByText(/Expirées \(1\)/)).toBeInTheDocument()
})

test('une demande qui arrive à la relecture s\'ajoute sans perdre la saisie en cours', async () => {
  const srv = serve({ asks: section({ items: [pending(1)] }) })
  const client = show()
  fireEvent.click(await screen.findByRole('button', { name: 'Demande 1' }))
  const box = screen.getByRole('textbox', { name: 'Ta réponse' })
  fireEvent.change(box, { target: { value: 'en cours' } })
  srv.page = { asks: section({ items: [pending(3, { subject: 'Nouvelle' }), pending(1)] }) }
  await act(() => client.refetchQueries({ queryKey: ['inbox'] }))
  expect(await screen.findByRole('button', { name: 'Nouvelle' })).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Ta réponse' })).toHaveValue('en cours')
})

test('la vue se relit d\'elle-même', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  try {
    const srv = serve({ asks: section() }); show()
    await screen.findByText('Rien n\'attend de réponse.')
    const before = srv.reads.length
    await act(() => vi.advanceTimersByTimeAsync(60_000))
    await waitFor(() => expect(srv.reads.length).toBeGreaterThan(before))
  } finally {
    vi.useRealTimers()
  }
})
