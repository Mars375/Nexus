import { Fragment } from 'react'
import { segments } from './snippet'

/** A masked secret: a badge read « secret masqué », never the `[REDACTED]` text. */
export function RedactedBadge() {
  return (
    <span className="mx-0.5 inline-block rounded-sm border border-line-strong px-1 font-data text-2xs leading-tight text-muted">
      secret masqué
    </span>
  )
}

/**
 * Conversation text rendered through React text nodes only: never `dangerouslySetInnerHTML`
 * (spec §10). `marks` turns the `\x02`/`\x03` of a search snippet into `<mark>`.
 */
export function Highlighted({ text, marks }: { text: string; marks: boolean }) {
  return (
    <>
      {segments(text, { marks }).map((segment, i) => {
        const inner = segment.kind === 'text' ? segment.text : <RedactedBadge />
        return segment.hit ? (
          <mark key={i} className="rounded-[2px] bg-accent-soft text-ink underline decoration-accent decoration-2 underline-offset-2">
            {inner}
          </mark>
        ) : (
          <Fragment key={i}>{inner}</Fragment>
        )
      })}
    </>
  )
}
