import { describe, expect, test } from 'vitest'
import { allSectionsRead, cronEntry, cronShown, placeCron } from './cronModel'
import { cronSectionText, cronStateLabel, lastRunText, tickerText } from './cronVocabulary'
import { groupByDay } from './model'
import { asksSection, cronJob, cronOff, cronSection, item, tasksSection, window14 } from './testSupport'

const TODAY = '2026-12-19'
const job = (id: string, over: Parameters<typeof cronJob>[0] = {}) => cronJob({ ref: `hermes-cron:${id.padEnd(12, '0')}`, ...over })

describe('placement des jobs', () => {
  test('dans la fenêtre d\'après le day du serveur : premier et dernier jour inclus, from + days exclu', () => {
    const placed = placeCron(cronSection({ window: window14('2026-12-19', 14), items: [
      job('a', { day: '2026-12-19', next_run_at: '2026-12-19T20:00:00+01:00' }),
      job('b', { day: '2027-01-01', next_run_at: '2027-01-01T09:00:00+01:00' }),
      job('c', { day: '2027-01-02', next_run_at: '2027-01-02T09:00:00+01:00' }),
      job('d', { day: '2026-12-18', next_run_at: '2026-12-18T23:30:00+01:00' }),
    ] }))
    expect(placed.dated.map((e) => e.job.ref)).toEqual(['hermes-cron:a00000000000', 'hermes-cron:b00000000000'])
    expect(placed.outside).toBe(2)
    expect(placed.late).toEqual([])
    expect(placed.apart).toEqual([])
  })

  test('un job en retard va dans son groupe, quelle que soit la fenêtre, et jamais aussi dans un jour', () => {
    const inside = job('a', { late: true, day: '2026-12-19', next_run_at: '2026-12-19T08:00:00+01:00' })
    const before = job('b', { late: true, day: '2026-11-03', next_run_at: '2026-11-03T08:00:00+01:00' })
    const placed = placeCron(cronSection({ window: window14('2027-01-02'), items: [inside, before] }))
    expect(placed.late).toEqual([inside, before])
    expect(placed.dated).toEqual([])
    expect(placed.outside).toBe(0)
  })

  test('sans prochain passage (next_run_at ou day nul) : à part, jamais perdu', () => {
    const paused = job('a', { state: 'paused', next_run_at: null, day: null })
    const noDay = job('b', { state: 'completed', next_run_at: '2026-12-20T09:00:00+01:00', day: null })
    const placed = placeCron(cronSection({ items: [paused, noDay] }))
    expect(placed.apart).toEqual([paused, noDay])
    expect(placed.dated).toEqual([])
  })

  test('hors de la fenêtre, seul un job planifié est compté « passe hors » ; pause, erreur ou inconnu : à part, avec sa date', () => {
    const paused = job('a', { state: 'paused', day: '2026-12-18', next_run_at: '2026-12-18T09:00:00+01:00' })
    const broken = job('b', { state: 'error', day: '2026-12-18', next_run_at: '2026-12-18T09:00:00+01:00' })
    const odd = job('c', { state: 'unknown', day: '2027-02-01', next_run_at: '2027-02-01T09:00:00+01:00' })
    const later = job('d', { day: '2027-02-01', next_run_at: '2027-02-01T09:00:00+01:00' })
    const placed = placeCron(cronSection({ items: [paused, broken, odd, later] }))
    expect(placed.apart).toEqual([paused, broken, odd])
    expect(placed.outside).toBe(1)
  })

  test('fusion avec les tâches et les demandes : instants comparés en instants, la tâche planifiée après la demande à égalité', () => {
    const at = '2026-12-21T10:00:00+01:00'
    const cron = [
      job('b', { next_run_at: at, day: '2026-12-21' }),
      job('a', { next_run_at: at, day: '2026-12-21' }),
      // Heure repliée : 02:15+01:00 vient après 02:30+02:00.
      job('c', { next_run_at: '2027-10-31T02:15:00+01:00', day: '2027-10-31' }),
    ].map((j) => cronEntry(j, j.next_run_at!, j.day!))
    const groups = groupByDay([
      ...cron,
      item({ ref: 'nx-appr-1', kind: 'ask_due', at, day: '2026-12-21' }),
      item({ ref: 'nx-task-2', kind: 'due', at, day: '2026-12-21' }),
      item({ ref: 'nx-task-3', at: '2027-10-31T02:30:00+02:00', day: '2027-10-31' }),
    ])
    expect(groups.map((g) => g.day)).toEqual(['2026-12-21', '2027-10-31'])
    expect(groups[0].items.map((i) => i.ref)).toEqual(['nx-task-2', 'nx-appr-1', 'hermes-cron:a00000000000', 'hermes-cron:b00000000000'])
    expect(groups[1].items.map((i) => i.ref)).toEqual(['nx-task-3', 'hermes-cron:c00000000000'])
  })
})

describe('section lisible et « rien de prévu »', () => {
  test.each([
    [cronSection(), true],
    [cronSection({ state: 'unknown', code: 'jobs_invalid', stale: true }), true],
    [cronSection({ state: 'unavailable', code: 'jobs_missing', stale: true }), true],
    [cronSection({ state: 'unknown', code: 'jobs_invalid' }), false],
    [cronOff(), false],
    [cronSection({ state: 'etat_futur' }), false],
    [undefined, false],
  ])('éléments montrés : %#', (section, shown) => {
    expect(cronShown(section)).toBe(shown)
  })

  test.each([
    [cronSection(), true],
    [cronOff(), true],
    [cronSection({ state: 'unknown', code: 'jobs_invalid', stale: true }), false],
    [cronSection({ state: 'unavailable', code: 'cron_dir_missing' }), false],
    [undefined, false],
  ])('« rien de prévu » admis selon le cron : %#', (cron, read) => {
    expect(allSectionsRead({ tasks: tasksSection(), asks: asksSection(), cron })).toBe(read)
  })

  test('« rien de prévu » refusé quand les tâches ou les demandes ne sont pas lues, même cron ok', () => {
    expect(allSectionsRead({ tasks: tasksSection({ state: 'unknown' }), asks: asksSection(), cron: cronSection() })).toBe(false)
    expect(allSectionsRead({ tasks: tasksSection(), cron: cronSection() })).toBe(false)
  })
})

describe('textes des tâches planifiées', () => {
  test.each([
    ['scheduled', null, 'Planifiée'],
    ['paused', null, 'En pause'],
    ['completed', null, 'Terminée'],
    ['error', null, 'En erreur'],
    ['unknown', 'bizarre', 'État non reconnu : « bizarre »'],
    ['unknown', null, 'État non reconnu'],
    ['etat_futur', null, 'État non reconnu'],
  ])('état %s', (state, raw, text) => {
    expect(cronStateLabel(state, raw)).toBe(text)
  })

  test('valeur brute montrée seulement pour un état marqué inconnu', () => {
    expect(cronStateLabel('scheduled', 'ignoree')).toBe('Planifiée')
  })

  test('dernier passage : son issue selon Hermes, jamais « réussi » inventé', () => {
    const at = '2026-12-18T09:00:00+01:00'
    expect(lastRunText(cronJob({ last_run_at: at, last_status: 'ok' }), TODAY)).toBe('Dernier passage le 18 déc. 09:00 · selon Hermes : réussi')
    expect(lastRunText(cronJob({ last_run_at: at, last_status: 'error' }), TODAY)).toBe('Dernier passage le 18 déc. 09:00 · selon Hermes : en erreur')
    expect(lastRunText(cronJob({ last_run_at: at, last_status: null }), TODAY)).toBe('Dernier passage le 18 déc. 09:00 · issue non indiquée par Hermes')
    expect(lastRunText(cronJob({ last_run_at: null, last_status: 'delivery_failed' }), TODAY)).toBe('Dernier passage à une date non indiquée · selon Hermes : résultat non livré')
    expect(lastRunText(cronJob({ last_status: 'unknown', last_status_raw: 'zarbi' }), TODAY)).toBe('Dernier passage à une date non indiquée · selon Hermes : statut non reconnu « zarbi »')
    expect(lastRunText(cronJob({ last_status: 'statut_futur' }), TODAY)).toBe('Dernier passage à une date non indiquée · selon Hermes : statut non reconnu')
    expect(lastRunText(cronJob(), TODAY)).toBeNull()
  })

  test.each([
    ['disabled', null, false, 'Lecture des tâches planifiées de Hermes non activée.'],
    ['unavailable', 'cron_dir_missing', false, /Dossier cron de Hermes introuvable/],
    ['unavailable', 'cron_dir_refused', false, /Dossier cron de Hermes refusé/],
    ['unavailable', 'jobs_missing', false, /Fichier des tâches planifiées de Hermes absent/],
    ['unknown', 'jobs_refused', false, /refusé/],
    ['unknown', 'jobs_too_large', false, /trop gros/],
    ['unknown', 'jobs_invalid', false, /JSON invalide/],
    ['unknown', 'jobs_unreadable', false, /impossible à lire/],
    ['unknown', 'code_futur', false, /cause non reconnue/],
    ['unavailable', 'code_futur', false, /indisponibles/],
    ['etat_futur', null, false, /non reconnu par cette version/],
    ['unknown', 'jobs_invalid', true, /Dernière lecture réussie affichée, mesurée le 19 déc\. 11:30/],
  ])('section %s (%s, périmée %s) : un texte, jamais le code brut', (state, code, stale, text) => {
    const said = cronSectionText(cronSection({ state, code, stale, measured_at: '2026-12-19T11:30:00+01:00' }), TODAY)
    expect(said).toMatch(text)
    if (code) expect(said).not.toContain(code)
    expect(said).not.toContain(state)
  })

  test('section inconnue sans lecture antérieure : son absence n\'est pas établie', () => {
    expect(cronSectionText(cronSection({ state: 'unknown', code: 'jobs_invalid' }), TODAY)).toMatch(/leur absence n'est pas établie/)
  })

  test('section ok : aucun texte ; absente : pas encore fournie par ce serveur', () => {
    expect(cronSectionText(cronSection(), TODAY)).toBeNull()
    expect(cronSectionText(undefined, TODAY)).toMatch(/ne fournit pas encore les tâches planifiées de Hermes/)
  })

  test('planificateur : deux instants de Paris, « non lu » quand il manque, aucun verdict', () => {
    expect(tickerText({ heartbeat_at: '2026-12-19T11:59:00+01:00', last_success_at: null }, TODAY))
      .toBe('Planificateur de Hermes : dernier battement le 19 déc. 11:59 · dernier tour réussi non lu')
    expect(tickerText({ heartbeat_at: null, last_success_at: null }, TODAY)).not.toMatch(/OK|vivant|arrêté/i)
  })
})
