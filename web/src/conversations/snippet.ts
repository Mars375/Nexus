/*
 * Safe rendering of conversation text (ADR-025, spec §10). A search snippet carries `\x02`/`\x03`
 * highlight marks from SQLite `snippet()`; every text carries `[REDACTED]` where the scanner masked
 * a secret. Both become segments that React renders as text nodes, `<mark>` and a badge: never HTML.
 * The redaction atom is matched first (marks inside its brackets included, as `search._ATOM` does
 * on the server), then the marks. A lone `\x03` is dropped, an unclosed `\x02` runs to the end,
 * and no mark ever reaches the rendered text.
 */

export type Segment = { kind: 'text'; text: string; hit: boolean } | { kind: 'redacted'; hit: boolean }

// eslint-disable-next-line no-control-regex -- the highlight marks are control characters by design
const ATOM_WITH_MARKS =/\[\x02?REDACTED\x03?\]/g
const ATOM_PLAIN = /\[REDACTED\]/g
const OPEN = '\x02'
const CLOSE = '\x03'

function pushText(out: Segment[], text: string, hit: boolean) {
  if (!text) return
  const last = out[out.length - 1]
  if (last?.kind === 'text' && last.hit === hit) last.text += text
  else out.push({ kind: 'text', text, hit })
}

export function segments(text: string, { marks }: { marks: boolean }): Segment[] {
  const out: Segment[] = []
  let open = false
  // Splits plain text on the marks; in a body (`marks: false`) they are only dropped.
  const plain = (piece: string) => {
    let current = ''
    for (const char of piece) {
      if (char === OPEN || char === CLOSE) {
        if (!marks) continue
        if (char === OPEN ? open : !open) continue // a mark that opens twice or closes nothing
        pushText(out, current, open)
        current = ''
        open = char === OPEN
        continue
      }
      current += char
    }
    pushText(out, current, open)
  }
  const atom = marks ? ATOM_WITH_MARKS : ATOM_PLAIN
  atom.lastIndex = 0
  let from = 0
  for (let found = atom.exec(text); found; found = atom.exec(text)) {
    plain(text.slice(from, found.index))
    // A mark inside the brackets opens or closes the highlight around the badge, as a bare one would.
    if (found[0].includes(OPEN)) open = true
    out.push({ kind: 'redacted', hit: open })
    if (found[0].includes(CLOSE)) open = false
    from = found.index + found[0].length
  }
  plain(text.slice(from))
  return out
}
