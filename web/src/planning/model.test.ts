import { describe, expect, test } from 'vitest'
import { addDays, groupByDay, itemHref, parisDay } from './model'
import { dayHeading, kindLabel, sectionStateText, statusLabel, timeOf, agentLabel, windowText } from './vocabulary'
import { item } from './testSupport'

describe('jours de Paris', () => {
  test('le jour de Paris d\'un instant, pas celui du navigateur ni d\'UTC', () => {
    expect(parisDay('2026-12-19T23:30:00Z')).toBe('2026-12-20') // déjà le lendemain à Paris
    expect(parisDay('2026-07-01T22:30:00Z')).toBe('2026-07-02') // heure d'été : UTC+2
    expect(parisDay('2026-07-01T21:59:00Z')).toBe('2026-07-01')
  })

  test('ajout de jours sur une date, à travers un changement d\'heure et une année', () => {
    expect(addDays('2027-03-27', 1)).toBe('2027-03-28')
    expect(addDays('2027-03-28', 1)).toBe('2027-03-29')
    expect(addDays('2026-12-31', 1)).toBe('2027-01-01')
    expect(addDays('2026-12-19', -14)).toBe('2026-12-05')
  })

  test('l\'heure affichée est celle de Paris, les deux 02:30 du jour de 25 h compris', () => {
    expect(timeOf('2027-10-31T02:30:00+02:00')).toBe('02:30')
    expect(timeOf('2027-10-31T02:30:00+01:00')).toBe('02:30')
    expect(timeOf('2026-12-19T13:05:00Z')).toBe('14:05')
  })
})

describe('groupes par jour', () => {
  test('les jours viennent du champ day du serveur, jamais recalculés', () => {
    // Un `day` volontairement différent du jour de Paris de `at` : la vue le garde.
    const groups = groupByDay([item({ ref: 'nx-task-1', at: '2026-12-20T23:30:00Z', day: '2026-12-20' })])
    expect(groups.map((g) => g.day)).toEqual(['2026-12-20'])
  })

  test('jours dans l\'ordre, éléments dans l\'ordre des instants (comparés en instants, pas en texte)', () => {
    const groups = groupByDay([
      item({ ref: 'nx-task-3', day: '2026-12-21', at: '2026-12-21T10:00:00+01:00' }),
      // Heure repliée : 02:15+01:00 vient après 02:30+02:00.
      item({ ref: 'nx-task-2', day: '2027-10-31', at: '2027-10-31T02:15:00+01:00' }),
      item({ ref: 'nx-task-1', day: '2027-10-31', at: '2027-10-31T02:30:00+02:00' }),
      item({ ref: 'nx-appr-9', kind: 'ask_due', day: '2026-12-21', at: '2026-12-21T09:00:00+01:00' }),
    ])
    expect(groups.map((g) => g.day)).toEqual(['2026-12-21', '2027-10-31'])
    expect(groups[0].items.map((i) => i.ref)).toEqual(['nx-appr-9', 'nx-task-3'])
    expect(groups[1].items.map((i) => i.ref)).toEqual(['nx-task-1', 'nx-task-2'])
  })

  test('à instant égal : échéance, relance, demande, puis le numéro', () => {
    const at = '2026-12-21T10:00:00+01:00'
    const groups = groupByDay([
      item({ ref: 'nx-appr-1', kind: 'ask_due', at }),
      item({ ref: 'nx-task-12', kind: 'follow_up', at }),
      item({ ref: 'nx-task-9', kind: 'follow_up', at }),
      item({ ref: 'nx-task-12', kind: 'due', at }),
    ])
    expect(groups[0].items.map((i) => `${i.kind} ${i.ref}`)).toEqual(
      ['due nx-task-12', 'follow_up nx-task-9', 'follow_up nx-task-12', 'ask_due nx-appr-1'])
  })

  test('aucun élément : aucun groupe', () => {
    expect(groupByDay([])).toEqual([])
  })
})

describe('liens', () => {
  test.each([
    ['nx-task-12', '#/travail/nx-task-12'],
    ['nx-appr-4', '#/inbox'],
    ['nx-task-12/x', null],
    ['nx-autre-1', null],
    ['', null],
  ])('%s → %s', (ref, href) => {
    expect(itemHref(ref)).toBe(href)
  })
})

describe('textes', () => {
  test('genres connus ; une relance est « prévue », jamais « sera relancé » ; genre inconnu : un texte de repli', () => {
    expect(kindLabel('due')).toBe('Échéance')
    expect(kindLabel('follow_up')).toBe('Relance prévue')
    expect(kindLabel('ask_due')).toBe('Réponse attendue')
    expect(kindLabel('cron_next')).toBe('Date')
  })

  test('statuts : celui de la tâche en français, la demande en attente, un statut futur sans sa valeur brute', () => {
    expect(statusLabel('blocked')).toBe('Bloqué')
    expect(statusLabel('pending')).toBe('En attente de ta réponse')
    expect(statusLabel('etat_futur')).toBe('Statut non reconnu')
  })

  test('agent : son nom, « Agent inconnu » pour un nom futur, rien quand il n\'y en a pas', () => {
    expect(agentLabel('helios')).toBe('Helios')
    expect(agentLabel('nouvel_agent')).toBe('Agent inconnu')
    expect(agentLabel(null)).toBeNull()
  })

  test('titres de jour : Aujourd\'hui, Demain, puis la date en clair', () => {
    expect(dayHeading('2026-12-19', '2026-12-19')).toBe('Aujourd\'hui · samedi 19 décembre')
    expect(dayHeading('2026-12-20', '2026-12-19')).toBe('Demain · dimanche 20 décembre')
    expect(dayHeading('2026-12-21', '2026-12-19')).toBe('lundi 21 décembre')
    expect(dayHeading('2027-01-02', '2026-12-19')).toBe('samedi 2 janvier 2027')
  })

  test('fenêtre : du premier au dernier jour, fin exclue', () => {
    expect(windowText({ from: '2026-12-19', days: 14, start: '', end: '' }, '2026-12-19')).toBe('Du samedi 19 décembre au vendredi 1 janvier 2027')
    expect(windowText({ from: '2026-12-19', days: 1, start: '', end: '' }, '2026-12-19')).toBe('Le samedi 19 décembre')
  })

  test.each([
    ['ok', null, null],
    ['unknown', 'db_busy', /La base de Nexus est occupée/],
    ['unknown', 'db_error', /ne veut pas dire qu'il n'y en a pas/],
    ['unknown', 'code_futur', /cause non reconnue/],
    ['disabled', null, /désactivée/],
    ['unavailable', 'x', /indisponible/],
    ['etat_futur', null, /non reconnu/],
  ])('état %s (%s) : un texte, jamais le code brut', (state, code, text) => {
    const said = sectionStateText(state, code, 'les échéances des demandes')
    if (text === null) expect(said).toBeNull()
    else {
      expect(said).toMatch(text)
      if (code) expect(said).not.toContain(code)
      expect(said).not.toContain(state)
    }
  })
})
