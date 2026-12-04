import { expect, test } from 'vitest'
import { QUERY_MAX, queryProblem } from './searchRules'

test('a query with at least one word passes', () => {
  expect(queryProblem('cobalt')).toBeNull()
  expect(queryProblem('  été  2026 ')).toBeNull()
  expect(queryProblem('a -- b')).toBeNull() // `--` is dropped by the server, `a` and `b` remain
})

test('no letter nor digit: refused, as the server would', () => {
  expect(queryProblem('')).toBe('Écris au moins un mot (lettre ou chiffre).')
  expect(queryProblem('   ')).toBe('Écris au moins un mot (lettre ou chiffre).')
  expect(queryProblem('-- _ !!')).toBe('Écris au moins un mot (lettre ou chiffre).')
})

test('more than 8 words: refused', () => {
  expect(queryProblem('un deux trois quatre cinq six sept huit')).toBeNull()
  expect(queryProblem('un deux trois quatre cinq six sept huit neuf')).toBe('8 mots au plus.')
  // Separators the server splits on (Unicode spaces) count too.
  expect(queryProblem('a\u00a0b\u2003c\u3000d e f g h i')).toBe('8 mots au plus.')
})

test('a control character: refused (tab, newline and carriage return are blanks)', () => {
  expect(queryProblem('a\u0000b')).toBe('Caractère de contrôle interdit.')
  expect(queryProblem('a\u007fb')).toBe('Caractère de contrôle interdit.')
  expect(queryProblem('a\u0085b')).toBe('Caractère de contrôle interdit.')
  expect(queryProblem('a\tb\nc\rd')).toBeNull()
})

test('past 200 characters: refused', () => {
  expect(QUERY_MAX).toBe(200)
  expect(queryProblem('a'.repeat(200))).toBeNull()
  expect(queryProblem('a'.repeat(201))).toBe('200 caractères au plus.')
})
