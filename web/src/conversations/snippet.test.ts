import { expect, test } from 'vitest'
import { segments, type Segment } from './snippet'

const O = '\x02'
const C = '\x03'
const t = (text: string, hit = false): Segment => ({ kind: 'text', text, hit })
const r = (hit = false): Segment => ({ kind: 'redacted', hit })

test('a highlighted term becomes a hit between plain text', () => {
  expect(segments(`avant ${O}cible${C} après`, { marks: true })).toEqual([t('avant '), t('cible', true), t(' après')])
})

test('a redaction mark with a highlight inside its brackets is one highlighted badge', () => {
  expect(segments(`clé [${O}REDACTED${C}] fin`, { marks: true })).toEqual([t('clé '), r(true), t(' fin')])
})

test('a plain redaction mark is a badge without highlight', () => {
  expect(segments('password=[REDACTED]', { marks: true })).toEqual([t('password='), r()])
})

test('a highlight followed by a lone bracket keeps the bracket as text', () => {
  expect(segments(`${O}cible${C} [`, { marks: true })).toEqual([t('cible', true), t(' [')])
})

test('a snippet cut inside a redaction mark shows what is left as text, marks removed', () => {
  expect(segments(`…${O}REDACTED${C}] y`, { marks: true })).toEqual([t('…'), t('REDACTED', true), t('] y')])
})

test('a closing mark without an opening one is dropped', () => {
  expect(segments(`a${C}b`, { marks: true })).toEqual([t('ab')])
})

test('an opening mark never closed runs to the end', () => {
  expect(segments(`a ${O}b c`, { marks: true })).toEqual([t('a '), t('b c', true)])
})

test('two marks side by side make a single highlight', () => {
  expect(segments(`${O}ab${C}${O}cd${C}`, { marks: true })).toEqual([t('abcd', true)])
})

test('a redaction mark inside an open highlight is highlighted', () => {
  expect(segments(`${O}x [REDACTED] y${C}`, { marks: true })).toEqual([t('x ', true), r(true), t(' y', true)])
})

test('HTML stays text', () => {
  const html = '<img src=x onerror=alert(1)>'
  expect(segments(`${O}${html}${C}`, { marks: true })).toEqual([t(html, true)])
})

test('a body has no highlight: control marks are dropped, redaction marks still become badges', () => {
  expect(segments(`a ${O}b${C} [REDACTED] c`, { marks: false })).toEqual([t('a b '), r(), t(' c')])
  // In a body, a mark inside the brackets is not a redaction atom.
  expect(segments(`[${O}REDACTED${C}]`, { marks: false })).toEqual([t('[REDACTED]')])
})

test('the ellipsis of a cut stays text, empty input gives nothing', () => {
  expect(segments('…fin', { marks: true })).toEqual([t('…fin')])
  expect(segments('', { marks: true })).toEqual([])
})

test('consecutive redaction marks stay separate badges', () => {
  expect(segments('[REDACTED][REDACTED]', { marks: true })).toEqual([r(), r()])
})

test('a closing mark inside the brackets of a redaction mark ends the highlight', () => {
  expect(segments(`${O}bar [REDACTED${C}] baz`, { marks: true })).toEqual([t('bar ', true), r(true), t(' baz')])
})

test('an opening mark inside the brackets of a redaction mark starts the highlight', () => {
  expect(segments(`[${O}REDACTED] bar${C} baz`, { marks: true })).toEqual([r(true), t(' bar', true), t(' baz')])
})
