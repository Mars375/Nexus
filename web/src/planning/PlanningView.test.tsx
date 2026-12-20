import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { asksSection, cronOff, cronSection, item, planningReads, serve, show, tasksSection, window14 } from './testSupport'

afterEach(() => vi.unstubAllGlobals())

const EMPTY = 'Rien de prévu dans cette fenêtre.'
const group = (name: RegExp | string) => screen.getByRole('region', { name })

test('fenêtre vide, sections ok : la vue le dit, avec la provenance', async () => {
  serve({ tasks: tasksSection(), asks: asksSection(), cron: cronOff() }); show()
  expect(await screen.findByText(EMPTY)).toBeInTheDocument()
  expect(screen.getByRole('heading', { level: 1, name: 'Planning' })).toBeInTheDocument()
  expect(screen.getByText(/source : nexus\.db · mesuré/)).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: /En retard/ })).toBeNull()
})

test('par défaut : aujourd\'hui (choisi par le serveur) et 14 jours, sans copie gardée par le navigateur', async () => {
  const srv = serve({ tasks: tasksSection(), asks: asksSection(), cron: cronOff() }); show()
  await screen.findByText(EMPTY)
  expect(planningReads(srv)[0]).toBe('/api/planning?days=14')
  expect(srv.inits[0]?.cache).toBe('no-store')
  expect(screen.getByText('Du samedi 19 décembre au vendredi 1 janvier 2027')).toBeInTheDocument()
})

test('chargement : un texte, et le sélecteur de fenêtre déjà là', async () => {
  serve(() => new Promise<never>(() => {})); show()
  expect(screen.getByText('Lecture du planning…')).toBeInTheDocument()
  expect(screen.getByRole('combobox', { name: 'Durée' })).toBeInTheDocument()
  expect(screen.queryByText(EMPTY)).toBeNull()
})

test('serveur injoignable avant toute lecture : une erreur, jamais « rien de prévu »', async () => {
  serve('fail'); show()
  expect(await screen.findByText(/Le planning n'a pas pu être lu/)).toBeInTheDocument()
  expect(screen.queryByText(EMPTY)).toBeNull()
})

test('relecture ratée : la dernière fenêtre reste affichée, signalée périmée', async () => {
  const srv = serve({ tasks: tasksSection({ items: [item({ title: 'Livrer' })] }), asks: asksSection() })
  const client = show()
  expect(await screen.findByRole('link', { name: 'Livrer' })).toBeInTheDocument()
  srv.page = 'fail'
  await act(() => client.refetchQueries({ queryKey: ['planning'] }))
  expect(await screen.findByText('dernière lecture réussie affichée')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Livrer' })).toBeInTheDocument()
})

test('jours groupés d\'après le serveur : Aujourd\'hui, Demain, puis la date ; tâche vers Travail, demande vers l\'Inbox', async () => {
  serve({
    tasks: tasksSection({ items: [
      item({ ref: 'nx-task-4', title: 'Rendre le rapport', at: '2026-12-19T18:00:00+01:00', day: '2026-12-19' }),
      item({ ref: 'nx-task-5', kind: 'follow_up', title: 'Relancer le fournisseur', status: 'blocked', agent: 'mnema', at: '2026-12-22T09:15:00+01:00', day: '2026-12-22' }),
    ] }),
    asks: asksSection({ items: [item({ ref: 'nx-appr-7', kind: 'ask_due', title: 'Choisir la version', status: 'pending', agent: 'aether', at: '2026-12-20T10:30:00+01:00', day: '2026-12-20' })] }),
  }); show()
  const today = await screen.findByRole('region', { name: 'Aujourd\'hui · samedi 19 décembre' })
  expect(within(today).getByRole('heading', { level: 2 })).toBeInTheDocument()
  expect(within(today).getByRole('link', { name: 'Rendre le rapport' })).toHaveAttribute('href', '#/travail/nx-task-4')
  expect(within(today).getByText('18:00')).toBeInTheDocument()
  expect(within(today).getByText('Échéance')).toBeInTheDocument()
  expect(within(today).getByText('À faire')).toBeInTheDocument()
  expect(within(today).getByText('Helios')).toBeInTheDocument()
  const tomorrow = group('Demain · dimanche 20 décembre')
  expect(within(tomorrow).getByRole('link', { name: 'Choisir la version' })).toHaveAttribute('href', '#/inbox')
  expect(within(tomorrow).getByText('Réponse attendue')).toBeInTheDocument()
  expect(within(tomorrow).getByText('En attente de ta réponse')).toBeInTheDocument()
  const later = group('mardi 22 décembre')
  expect(within(later).getByText('Relance prévue')).toBeInTheDocument()
  expect(within(later).getByText('Bloqué')).toBeInTheDocument()
  expect(screen.queryByText(/sera relancé/)).toBeNull()
  expect(screen.queryByText(EMPTY)).toBeNull()
  // Empty days of the window are not shown.
  expect(screen.queryByRole('region', { name: /lundi 21 décembre/ })).toBeNull()
})

test('En retard : un groupe à part, avec sa date et son nombre ; coupé, il dit « N de plus »', async () => {
  serve({
    tasks: tasksSection({
      overdue: [item({ ref: 'nx-task-2', title: 'Oubliée', at: '2026-11-03T09:00:00+01:00', day: '2026-11-03' })],
      overdue_total: 4, overdue_truncated: true,
    }),
    asks: asksSection(),
    cron: cronOff(),
  }); show()
  const late = await screen.findByRole('region', { name: /En retard/ })
  expect(within(late).getByRole('heading', { level: 2 })).toHaveTextContent('En retard 4')
  expect(within(late).getByRole('link', { name: 'Oubliée' })).toHaveAttribute('href', '#/travail/nx-task-2')
  expect(within(late).getByText(/3 nov\..*09:00/)).toBeInTheDocument()
  expect(within(late).getByText(/3 de plus/)).toBeInTheDocument()
  // Nothing in the window, but something is overdue: the empty text is about the window only.
  expect(screen.getByText(EMPTY)).toBeInTheDocument()
})

test('tâches illisibles : la cause en français, « En retard » dit qu\'il est inconnu, les demandes restent', async () => {
  serve({
    tasks: tasksSection({ state: 'unknown', code: 'db_busy' }),
    asks: asksSection({ items: [item({ ref: 'nx-appr-3', kind: 'ask_due', title: 'Valider', status: 'pending', day: '2026-12-21' })] }),
  }); show()
  expect(await screen.findByText(/La base de Nexus est occupée : les échéances et relances des tâches/)).toBeInTheDocument()
  expect(within(group(/En retard/)).getByText(/inconnu/i)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Valider' })).toBeInTheDocument()
  expect(screen.queryByText(/db_busy/)).toBeNull()
  expect(screen.queryByText(EMPTY)).toBeNull()
})

test.each([
  ['disabled', null, /désactivée/],
  ['unavailable', 'gog_missing', /indisponible/],
  ['unknown', 'code_futur', /cause non reconnue/],
  ['etat_futur', null, /non reconnu/],
])('demandes en état %s : un texte lisible, jamais la valeur brute ni « rien de prévu »', async (state, code, text) => {
  serve({ tasks: tasksSection(), asks: asksSection({ state, code }) }); show()
  expect(await screen.findByText(text)).toBeInTheDocument()
  if (code) expect(screen.queryByText(new RegExp(code))).toBeNull()
  expect(screen.queryByText(/etat_futur/)).toBeNull()
  expect(screen.queryByText(EMPTY)).toBeNull()
})

test('section absente : pas encore offerte par ce serveur, et l\'absence n\'est pas « rien de prévu »', async () => {
  serve({ tasks: tasksSection() }); show()
  expect(await screen.findByText(/ne fournit pas encore les échéances des demandes/)).toBeInTheDocument()
  expect(screen.queryByText(EMPTY)).toBeNull()
})

test('liste coupée : « N de plus », et les derniers jours peuvent manquer', async () => {
  serve({ tasks: tasksSection({ items: [item()], total: 510, truncated: true }), asks: asksSection() }); show()
  expect(await screen.findByText(/509 échéances de tâches de plus/)).toBeInTheDocument()
  expect(screen.getByText(/derniers jours affichés peuvent être incomplets/)).toBeInTheDocument()
})

test('changer la durée relit la fenêtre sans voler le focus ni montrer l\'ancienne', async () => {
  let hold = false
  const srv = serve(() => hold ? new Promise<never>(() => {})
    : { tasks: tasksSection({ items: [item({ title: 'Ancienne' })] }), asks: asksSection() })
  show()
  await screen.findByRole('link', { name: 'Ancienne' })
  hold = true
  const select = screen.getByRole('combobox', { name: 'Durée' })
  select.focus()
  fireEvent.change(select, { target: { value: '7' } })
  await waitFor(() => expect(planningReads(srv)).toContain('/api/planning?days=7'))
  expect(screen.getByText('Lecture du planning…')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Ancienne' })).toBeNull()
  expect(screen.getByRole('combobox', { name: 'Durée' })).toHaveFocus()
})

test('Suivante et Précédente décalent depuis le jour lu par le serveur ; Aujourd\'hui revient au défaut', async () => {
  const srv = serve((url) => {
    const from = new URL(url, 'http://x').searchParams.get('from') ?? '2026-12-19'
    const w = window14(from)
    return { tasks: tasksSection({ window: w }), asks: asksSection({ window: w }), cron: cronSection({ state: 'disabled', window: w }) }
  })
  show()
  await screen.findByText(EMPTY)
  expect(screen.getByRole('button', { name: 'Aujourd\'hui' })).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Fenêtre suivante' }))
  await screen.findByText('Du samedi 2 janvier 2027 au vendredi 15 janvier 2027')
  expect(planningReads(srv)).toContain('/api/planning?from=2027-01-02&days=14')
  fireEvent.click(screen.getByRole('button', { name: 'Fenêtre précédente' }))
  await waitFor(() => expect(planningReads(srv)).toContain('/api/planning?from=2026-12-19&days=14'))
  fireEvent.click(screen.getByRole('button', { name: 'Aujourd\'hui' }))
  await screen.findByText('Du samedi 19 décembre au vendredi 1 janvier 2027')
  expect(screen.getByRole('button', { name: 'Aujourd\'hui' })).toBeDisabled()
})

test('la vue se relit d\'elle-même toutes les 60 s', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  try {
    const srv = serve({ tasks: tasksSection(), asks: asksSection(), cron: cronOff() }); show()
    await screen.findByText(EMPTY)
    const before = planningReads(srv).length
    await act(() => vi.advanceTimersByTimeAsync(60_000))
    await waitFor(() => expect(planningReads(srv).length).toBeGreaterThan(before))
  } finally {
    vi.useRealTimers()
  }
})
