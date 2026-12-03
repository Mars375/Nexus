/*
 * Client copy of the server's rules for `q` (`conversations/search.py`, spec §8): the search button
 * stays disabled while one fails, with the reason next to it. The server stays the authority: its
 * fixed-word refusal is shown if it still says no.
 */

export const QUERY_MAX = 200
const TERMS_MAX = 8
// C0 except tab, newline and carriage return; DEL; C1 (U+0085 included): `search._CONTROL`.
// eslint-disable-next-line no-control-regex -- matching control characters is the point
const CONTROL =/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/
// What Python's `str.split()` splits on, once control characters are refused.
const BLANKS = /[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+/
// `search._ALNUM` (`[^\W_]`): a letter or a digit.
const ALNUM = /[\p{L}\p{N}]/u

export function queryProblem(q: string): string | null {
  if (q.length > QUERY_MAX) return `${QUERY_MAX} caractères au plus.`
  if (CONTROL.test(q)) return 'Caractère de contrôle interdit.'
  const terms = q.split(BLANKS).filter(Boolean)
  if (terms.length > TERMS_MAX) return `${TERMS_MAX} mots au plus.`
  if (!terms.some((term) => ALNUM.test(term))) return 'Écris au moins un mot (lettre ou chiffre).'
  return null
}
