import clsx from 'clsx'
import { useEffect, useRef, useState, type ReactNode, type Ref } from 'react'
import type { NowAsk } from '@/api'
import { Provenance } from '@/Provenance'
import { Button } from '@/ui'
import { useNow } from '@/useNow'
import { AskCard } from '@/now/AskCard'
import { EMPTY_DRAFT, hasDraft, useAskDrafts, type AskDraft } from '@/now/askDrafts'
import { AGE_TICK_MS } from '@/now/model'
import { useInbox } from './queries'
import { useHeldAsks } from './useHeldAsks'
import { sectionStateText } from './vocabulary'

const LIST_TITLE = 'Questions et validations'

function Heading({ children, headingRef }: { children: ReactNode; headingRef?: Ref<HTMLHeadingElement> }) {
  return (
    <h2 ref={headingRef} tabIndex={-1}
      className="m-0 mb-1.5 font-orbital-display text-xs font-semibold uppercase tracking-[0.22em] text-attention outline-none">
      {children}
    </h2>
  )
}

/** « N de plus » under a list the server cut (plan A1a, A6). */
function More({ shown, total }: { shown: number; total: number }) {
  const more = total - shown
  return more > 0 ? <p className="m-0 mt-1 text-xs text-muted">{more} de plus, non affichées : la réponse est coupée à {shown}.</p> : null
}

/**
 * Inbox (VIEWS §4): what waits for an action from Loïc. Lot A shows the asks of the agents, with
 * the same AskCard and drafts as Maintenant (ADR-028 I6); the sections of lots B and C will come
 * below this one.
 */
export function InboxView() {
  const now = useNow(AGE_TICK_MS)
  const inbox = useInbox()
  const drafts = useAskDrafts()
  const asks = inbox.data?.asks
  const { rows, expired, pin, unpin } = useHeldAsks(asks, inbox.dataUpdatedAt, drafts.drafts)
  const [said, setSaid] = useState<string | null>(null)
  const headingRef = useRef<HTMLHeadingElement>(null)
  const statusRef = useRef<HTMLParagraphElement>(null)
  // The element of the list that last had the focus: when its card leaves, the focus is not left on the page.
  const lastFocus = useRef<HTMLElement | null>(null)
  const refocusStatus = useRef(false)

  const rowKeys = rows.map((r) => r.ask.event).join(' ')
  useEffect(() => {
    const wantStatus = refocusStatus.current
    refocusStatus.current = false // consumed now: a later, unrelated removal must not reuse a stale request
    const gone = lastFocus.current
    if (!gone || gone.isConnected) return
    lastFocus.current = null
    const active = document.activeElement
    if (active !== null && active !== document.body) return // the focus is elsewhere: never steal it
    const target = wantStatus && said ? statusRef.current : headingRef.current
    target?.focus()
  }, [rowKeys, said])

  const outcome = (ask: NowAsk, result: 'sending' | 'failed' | 'sent') => {
    const ref = ask.approval?.ref
    if (!ref) return
    if (result !== 'sent') return pin(ref, result === 'sending')
    unpin(ref)
    refocusStatus.current = true
    setSaid(`${ask.kind === 'question' ? 'Réponse envoyée' : 'Décision envoyée'} : « ${ask.subject} ».`)
  }
  const clear = (ref: string, sent?: AskDraft) => {
    unpin(ref)
    drafts.clear(ref, sent)
  }

  if (!inbox.data) {
    return (
      <div className="orbital flex h-full items-center justify-center bg-paper font-orbital text-muted">
        {inbox.isError ? 'L\'Inbox n\'a pas pu être lue : le serveur Nexus ne répond pas.' : 'Lecture de l\'Inbox…'}
      </div>
    )
  }

  const stateText = asks ? sectionStateText(asks.state, asks.code, 'les demandes') : null
  // The expired asks held in the main list are not counted twice, nor shown in an empty group.
  const expiredLeft = asks ? Math.max(0, asks.expired_total - (asks.expired.length - expired.length)) : 0
  // One wrapper per row, always: a row that becomes held keeps the same card instance (its error, its open detail).
  const card = (ask: NowAsk, held = false, holdNote?: string) => (
    <div key={ask.event}>
      <AskCard ask={ask} now={now} fresh={false} holdNote={holdNote}
        draft={ask.approval ? drafts.drafts[ask.approval.ref] : undefined} onDraft={drafts.patch} onSent={clear}
        onOutcome={(_ref, result) => outcome(ask, result)} />
      {held && ask.approval && (
        <Button variant="ghost" className="-mt-1 mb-1.5 px-1.5 py-0.5 text-xs" onClick={() => clear(ask.approval!.ref)}>
          Retirer de la liste{hasDraft(drafts.drafts[ask.approval.ref] ?? EMPTY_DRAFT) ? ' (le brouillon est effacé)' : ''}
        </Button>
      )}
    </div>
  )

  return (
    <div className="orbital h-full min-h-0 overflow-auto bg-paper font-orbital text-[13px]">
      <div className="flex max-w-3xl flex-col gap-4 px-7 pt-5 pb-8">
        <header className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <h1 className="m-0 font-orbital-display text-2xl font-semibold uppercase tracking-[0.12em]">Inbox</h1>
          {asks && <Provenance source={asks.source} measuredAt={asks.measured_at} kind="inbox" className="font-data" />}
          {inbox.isError && <span className="font-data text-[11px] text-attention">dernière lecture réussie affichée</span>}
        </header>
        <p ref={statusRef} tabIndex={-1} role="status" className={clsx('m-0 text-xs text-muted outline-none', !said && 'sr-only')}>{said ?? ''}</p>
        {!asks ? (
          <p className="m-0 text-muted">Ce serveur Nexus ne fournit pas encore les demandes de l'Inbox : mets-le à jour pour les voir ici.</p>
        ) : (
          <>
            <section aria-label={LIST_TITLE}
              onFocus={(e) => { lastFocus.current = e.target }}>
              <Heading headingRef={headingRef}>
                {LIST_TITLE}{asks.state === 'ok' && asks.total > 0 ? ` ${asks.total}` : ''}
              </Heading>
              {stateText !== null && (
                <p className={clsx('m-0 text-xs', asks.state === 'unknown' ? 'text-unknown' : 'text-muted')}>{stateText}</p>
              )}
              {stateText === null && rows.length === 0 && <p className="m-0 text-muted">Rien n'attend de réponse.</p>}
              {/* Always the same place, so a card keeps its state across reads; held rows survive a section
                  that cannot be read (their draft or 409 is not dropped). */}
              <div>{rows.map((r) => card(r.ask, r.held, r.holdNote))}</div>
              {stateText === null && <More shown={asks.items.length} total={asks.total} />}
            </section>
            {stateText === null && expiredLeft > 0 && (
              <details className="border-t border-line pt-3">
                <summary className="cursor-pointer select-none font-orbital-display text-xs font-semibold uppercase tracking-[0.22em] text-muted hover:text-ink">
                  Expirées ({expiredLeft})
                </summary>
                <p className="m-0 my-1.5 text-xs text-muted">Leur échéance est passée : l'agent n'attend plus de réponse, il doit redemander.</p>
                {expired.map((a) => card(a))}
                <More shown={expired.length} total={expiredLeft} />
              </details>
            )}
          </>
        )}
      </div>
    </div>
  )
}
