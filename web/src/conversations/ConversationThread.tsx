import { useCallback, useLayoutEffect, useRef } from 'react'
import { age, formatDateTime } from '@/format'
import { useNow } from '@/useNow'
import { Button } from '@/ui'
import { CreateTaskFromMessage } from './CreateTaskFromMessage'
import { useMessageDrafts } from './messageDrafts'
import { MessageItem } from './MessageItem'
import { conversationHash, type Anchor } from './route'
import { useThread } from './useThread'
import { goneText, plural } from './vocabulary'

/** Within this distance of the end, the reader is « at the bottom » and stays there (plan §4). */
const BOTTOM_PX = 48

type Props = {
  conversation: string
  anchor: Anchor | null
  positionLost: boolean
  enabled: boolean
  pollMs: number
  retentionDays: number
}

const Note = ({ children }: { children: React.ReactNode }) => <p className="text-xs text-attention">{children}</p>

export function ConversationThread({ conversation, anchor, positionLost, enabled, pollMs, retentionDays }: Props) {
  const scroller = useRef<HTMLDivElement>(null)
  const found = useRef<HTMLElement>(null)
  const goneHeading = useRef<HTMLHeadingElement>(null)
  const stuck = useRef(true)
  const fromBottom = useRef(0)
  const seen = useRef({ openings: 0, prepends: 0, tails: 0 })
  const isAtBottom = useCallback(() => {
    const el = scroller.current
    return !el || el.scrollHeight - el.scrollTop - el.clientHeight <= BOTTOM_PX
  }, [])
  const thread = useThread({ ref: conversation, anchor, enabled, pollMs, isAtBottom })
  const { state, markSeen } = thread
  const busy = state.busy
  const now = useNow(30_000)
  // Drafts and the open dialog go with the lock and with the thread (PR 7 T14).
  const drafts = useMessageDrafts(enabled && state.status !== 'gone')

  // Scroll follows real changes only, never animated: opening, older page, live messages at the end.
  // A page asked by « Messages suivants » never moves the reader: it is read from where they are.
  useLayoutEffect(() => {
    const el = scroller.current
    const before = seen.current
    seen.current = { openings: state.openings, prepends: state.prepends, tails: state.tails }
    if (!el) return
    if (state.openings !== before.openings) {
      if (state.highlight && found.current) {
        found.current.scrollIntoView?.({ block: 'start' })
        found.current.focus({ preventScroll: true })
        stuck.current = false
      } else if (!anchor || state.cursorLost) {
        el.scrollTop = el.scrollHeight
        stuck.current = true
      } else {
        // Opened past a purged found message: the reader stays where the thread starts.
        stuck.current = isAtBottom()
      }
    } else if (state.prepends !== before.prepends) {
      el.scrollTop = el.scrollHeight - fromBottom.current
    } else if (state.tails !== before.tails && stuck.current) {
      el.scrollTop = el.scrollHeight
    }
  }, [state.openings, state.prepends, state.tails, state.highlight, state.cursorLost, anchor, isAtBottom])

  // A thread gone while Loïc reads it: focus moves to the notice that replaces it.
  useLayoutEffect(() => {
    if (state.status === 'gone') goneHeading.current?.focus()
  }, [state.status])

  const onScroll = () => {
    stuck.current = isAtBottom()
    if (stuck.current) markSeen()
  }
  const toBottom = () => {
    const el = scroller.current
    if (el) el.scrollTop = el.scrollHeight
    stuck.current = true
    markSeen()
  }
  const older = () => {
    const el = scroller.current
    if (el) fromBottom.current = el.scrollHeight - el.scrollTop
    void thread.loadBefore()
  }

  if (!enabled) return null
  if (state.status === 'gone') {
    return (
      <div className="grid content-start gap-2 p-5">
        <h2 ref={goneHeading} tabIndex={-1} className="font-orbital-display text-lg font-semibold outline-none">
          Conversation partie
        </h2>
        <p className="text-sm">{goneText(retentionDays)}</p>
        <a href={conversationHash(null)} className="text-sm text-accent underline">Retour à la liste</a>
      </div>
    )
  }
  if (state.status === 'idle') return <p role="status" className="p-5 text-sm text-muted">Chargement du fil…</p>
  if (state.status === 'error') {
    return (
      <div role="status" className="grid content-start gap-2 p-5 text-sm">
        <p className="text-danger">Impossible de lire le fil : {state.stale}</p>
        <Button className="justify-self-start" onClick={thread.reload}>Réessayer</Button>
      </div>
    )
  }

  const c = state.conversation!
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <header className="grid gap-0.5 border-b border-line px-5 pt-4 pb-3">
        <h2 className="font-orbital-display text-lg font-semibold tracking-[0.04em]">{c.title ?? 'Session sans titre'}</h2>
        <p className="text-2xs text-muted">
          source : {c.source} · <span className="font-data">{c.external_ref}</span> ·{' '}
          <span title={formatDateTime(c.measured_at)}>indexée {age(c.measured_at, now)}</span>
        </p>
        <p className="text-2xs text-muted">
          {c.workspace && <span className="font-data wrap-anywhere">{c.workspace}</span>}
          {c.git_branch && <> · <span className="font-data">{c.git_branch}</span></>}
          {c.started_at && <> · début {formatDateTime(c.started_at)}</>}
          {' · '}{plural(c.message_count, 'message', 'messages')}
        </p>
        {c.missing_since && (
          <Note>Session absente de la source depuis {formatDateTime(c.missing_since)} : elle quittera l'index après 24 h.</Note>
        )}
        {(positionLost || state.cursorLost) && <Note>Position du message perdue : fil ouvert à la fin.</Note>}
        {state.anchorMissing && state.messages.length > 0 && (
          <Note>Le message trouvé n'est plus dans l'index : le fil s'ouvre juste après sa place.</Note>
        )}
        {state.stale && (
          <p role="status" className="flex items-center gap-2 text-xs text-attention">
            Fil non à jour : {state.stale}
            <Button variant="ghost" className="px-1 py-0.5 text-xs" onClick={thread.reload}>Réessayer</Button>
          </p>
        )}
        {state.countChanged && (
          <p role="status" className="flex items-center gap-2 text-xs text-attention">
            Le fil a changé à la source.
            <Button variant="secondary" className="px-2 py-0.5 text-xs" onClick={thread.reload}>Recharger le fil</Button>
          </p>
        )}
      </header>
      <div ref={scroller} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto px-5 py-3">
        {state.moreBefore && state.messages.length > 0 && (
          <Button variant="ghost" className="mb-2 text-xs" disabled={busy !== null} onClick={older}>
            {busy === 'before' ? 'Chargement…' : 'Messages précédents'}
          </Button>
        )}
        {state.messages.length === 0 && (
          <p className="text-sm text-muted">
            Aucun message après cette place.{' '}
            <a href={conversationHash(conversation)} className="text-accent underline">Ouvrir le fil à sa fin</a>
          </p>
        )}
        <ol aria-label="Messages" className="grid gap-2">
          {state.messages.map((m) => (
            <li key={m.id} className="min-w-0">
              <MessageItem
                message={m}
                highlighted={m.id === state.highlight}
                ref={m.id === state.highlight ? found : undefined}
                onCreateTask={drafts.open}
              />
            </li>
          ))}
        </ol>
        {state.moreAfter && (
          <Button variant="ghost" className="mt-2 text-xs" disabled={busy !== null} onClick={() => void thread.loadAfter()}>
            {busy === 'after' ? 'Chargement…' : 'Messages suivants'}
          </Button>
        )}
      </div>
      <div aria-live="polite" className="flex justify-center empty:hidden">
        {state.unseen > 0 && (
          <Button variant="primary" className="my-2 text-xs" onClick={toBottom}>
            {state.unseen === 1 ? '1 nouveau message' : `${state.unseen} nouveaux messages`}
          </Button>
        )}
      </div>
      <CreateTaskFromMessage
        message={drafts.target}
        draft={drafts.target ? drafts.drafts[drafts.target.id] : undefined}
        onDraft={drafts.setDraft}
        onClose={() => drafts.open(null)}
        pending={drafts.target ? drafts.pending.has(drafts.target.id) : false}
        error={drafts.target ? (drafts.errors[drafts.target.id] ?? null) : null}
        onSend={drafts.send}
      />
    </div>
  )
}
