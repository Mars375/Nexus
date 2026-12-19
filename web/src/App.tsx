import clsx from 'clsx'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { Toaster } from 'sonner'
import { ConversationsView } from './conversations/ConversationsView'
import { conversationsKey } from './conversations/queries'
import { isConversationsHash, parseConversationsHash } from './conversations/route'
import { clearToken, onUnlockedElsewhere, takeFocusToRestore, useAuth } from './auth'
import { HealthStatus } from './HealthStatus'
import { InboxNavLabel } from './inbox/InboxNavLabel'
import { InboxView } from './inbox/InboxView'
import { LockScreen } from './LockScreen'
import { useLiveUpdates } from './liveUpdates'
import { AskDraftsProvider } from './now/askDrafts'
import { NowView } from './now/NowView'
import { PlanningView } from './planning/PlanningView'
import { WorkView } from './tasks/WorkView'
import { Button } from './ui'

type View = 'maintenant' | 'inbox' | 'planning' | 'travail' | 'conversations'

const VIEWS: { id: View; label: string }[] = [
  { id: 'maintenant', label: 'Maintenant' },
  { id: 'inbox', label: 'Inbox' },
  { id: 'planning', label: 'Planning' },
  { id: 'travail', label: 'Travail' },
  { id: 'conversations', label: 'Conversations' },
]

function currentView(): View {
  const hash = window.location.hash
  if (isConversationsHash(hash)) return 'conversations'
  if (hash === '#/inbox') return 'inbox'
  if (hash === '#/planning') return 'planning'
  return hash === '#/travail' || hash.startsWith('#/travail/') ? 'travail' : 'maintenant'
}

function openTaskFromHash(): string | null {
  return /^#\/travail\/(nx-task-\d+)$/.exec(window.location.hash)?.[1] ?? null
}

export default function App() {
  const [view, setView] = useState<View>(currentView)
  const [open, setOpen] = useState<string | null>(openTaskFromHash)
  const [conversation, setConversation] = useState(() => parseConversationsHash(window.location.hash))
  const live = useLiveUpdates() // reste actif sous l'écran verrouillé : la connexion continue après le déverrouillage
  const { locked, hasToken } = useAuth()
  const client = useQueryClient()
  const mainRef = useRef<HTMLElement>(null)
  const wasLocked = useRef(false)

  // After an unlock has rendered (the app is no longer inert), focus goes back where it was, else to the main area.
  useEffect(() => {
    if (locked) {
      wasLocked.current = true
      return
    }
    if (!wasLocked.current) return
    wasLocked.current = false
    const before = takeFocusToRestore()
    if (before instanceof HTMLElement && before.isConnected && before !== document.body) before.focus()
    else mainRef.current?.focus()
  }, [locked])

  useEffect(() => {
    const onHash = () => {
      setView(currentView())
      setOpen(openTaskFromHash())
      setConversation(parseConversationsHash(window.location.hash))
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  // Locked, or the token forgotten (here or in another tab), from any view: conversation titles,
  // snippets and bodies leave the cache at once (O6).
  useEffect(() => {
    if (locked || !hasToken) client.removeQueries({ queryKey: conversationsKey })
  }, [locked, hasToken, client])

  // Another tab stored a token while this one was locked: the views re-read their data.
  useEffect(() => onUnlockedElsewhere(() => { void client.invalidateQueries() }), [client])

  return (
    <>
      {/* The app stays mounted under the lock screen so drafts survive; `inert` blocks focus and clicks, `aria-hidden` hides it from screen readers. */}
      <div inert={locked} aria-hidden={locked || undefined} className="flex h-full flex-col">
        <div className="flex min-h-0 flex-1">
          <nav aria-label="Vues" className="orbital flex w-44 shrink-0 flex-col gap-0.5 border-r border-line bg-surface p-2">
            <p className="px-2.5 pt-1.5 pb-3 font-display text-base font-semibold tracking-tight">Nexus</p>
            {VIEWS.map(({ id, label }) => (
              <a
                key={id}
                href={`#/${id}`}
                aria-current={view === id ? 'page' : undefined}
                className={clsx(
                  'relative rounded-md px-2.5 py-1.5 text-sm transition-colors duration-100',
                  view === id ? 'bg-sunken font-medium text-ink' : 'text-muted hover:bg-sunken hover:text-ink',
                )}
              >
                {view === id && (
                  <span aria-hidden className="absolute inset-y-1.5 left-0 w-[3px] rounded-r bg-accent" />
                )}
                {id === 'inbox' ? <InboxNavLabel label={label} /> : label}
              </a>
            ))}
            {hasToken && (
              <Button
                variant="ghost"
                className="mt-auto justify-start px-2.5 text-xs"
                onClick={() => {
                  // Conversation bodies never outlive the token that read them (O6).
                  client.removeQueries({ queryKey: conversationsKey })
                  clearToken()
                  void client.invalidateQueries()
                }}
              >
                Oublier le jeton
              </Button>
            )}
          </nav>
          <main ref={mainRef} tabIndex={-1} className="flex min-w-0 flex-1 flex-col outline-none">
            {/* Maintenant and the Inbox share the drafts of the asks (ADR-028 I6): held here, above both. */}
            <AskDraftsProvider>
            {view === 'travail' ? (
              <WorkView openTask={open} />
            ) : view === 'conversations' ? (
              <ConversationsView route={conversation} />
            ) : view === 'inbox' ? (
              <InboxView />
            ) : view === 'planning' ? (
              <PlanningView />
            ) : (
              <NowView />
            )}
            </AskDraftsProvider>
          </main>
        </div>
        <HealthStatus live={live} />
        <Toaster
          position="bottom-center"
          offset={40}
          theme="dark"
          richColors
          closeButton
          // sonner sets its own font stack on the toaster element: override it with the theme font.
          style={{ fontFamily: 'var(--font-orbital)' }}
        />
      </div>
      {locked && <LockScreen />}
    </>
  )
}
