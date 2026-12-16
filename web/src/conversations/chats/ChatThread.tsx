import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Button } from '@/ui'
import { CreateTaskFromMessage } from '../CreateTaskFromMessage'
import { useMessageDrafts, type MessageDrafts } from '../messageDrafts'
import { conversationHash } from '../route'
import { authorLabel, plural } from '../vocabulary'
import { ChatComposer } from './ChatComposer'
import { ChatGestures } from './ChatGestures'
import { useChatDrafts, type ChatDrafts } from './chatDrafts'
import { ChatMessageItem } from './ChatMessageItem'
import { composerLock } from './chatStates'
import type { ChatChannel } from './chatsApi'
import { latestOutgoing } from './chatThreadModel'
import { DeleteChatDialog } from './DeleteChatDialog'
import { useChatGestures } from './useChatGestures'
import { useChatSend } from './useChatSend'
import { useChatThread } from './useChatThread'

/** Within this distance of the end, the reader is « at the bottom » and stays there. */
const BOTTOM_PX = 48

type Props = { chat: string; enabled: boolean; channel: ChatChannel | undefined; drafts?: ChatDrafts; tasks?: MessageDrafts }

const CHANNEL_OFF = 'Le canal du chat est éteint : tu peux relire cette discussion, pas écrire.'

/** The open native discussion. Disabled (lock): nothing is drawn, nothing is read, the typed text lives above. */
export function ChatThread({ chat, enabled, channel, drafts, tasks }: Props) {
  const own = useChatDrafts()
  const ownTasks = useMessageDrafts(enabled)
  if (!enabled) return null
  return <Open chat={chat} channel={channel} drafts={drafts ?? own} tasks={tasks ?? ownTasks} />
}

function Open({ chat, channel, drafts, tasks }: { chat: string; channel: ChatChannel | undefined; drafts: ChatDrafts; tasks: MessageDrafts }) {
  const thread = useChatThread(chat, true)
  const scroller = useRef<HTMLDivElement>(null)
  const stuck = useRef(true)
  // Where the reader is, and where the first message sat, as of the last commit or scroll.
  const top = useRef(0)
  const seen = useRef({ first: '', last: '', firstTop: 0 })
  const draft = drafts.get(chat)
  const setDraft = useCallback((next: typeof draft) => drafts.set(chat, next), [drafts, chat])
  const updateDraft = useCallback((change: (now: typeof draft) => typeof draft) => drafts.update(chat, change), [drafts, chat])
  const send = useChatSend({ chat, draft, setDraft, updateDraft, onChanged: thread.refresh })
  const gestures = useChatGestures({ onChanged: thread.refresh })
  const [deleting, setDeleting] = useState(false)
  const { messages } = thread
  const channelOff = channel?.state === 'disabled'
  // What the server served, only while the message is still in the state it was read in. With
  // the channel off it refuses every gesture but Abandonner.
  const actionsOf = (m: (typeof messages)[number]) => {
    const now = thread.served[m.id]
    if (!now || now.state !== m.state || now.code !== m.state_code) return []
    return channelOff ? now.actions.filter((action) => action === 'abandon') : now.actions
  }
  const latest = latestOutgoing(messages)
  const lock = channelOff ? CHANNEL_OFF : (composerLock(latest?.state ?? null)?.text ?? null)

  // The drafts outlive this thread; the dialog does not: it never follows to another discussion.
  const openTask = tasks.open
  useEffect(() => () => openTask(null), [openTask])

  // Scroll follows real changes only: the end when opened or when the reader was there. An older
  // page landing above keeps the reader on the same message: what was added above it is added to
  // where they are now (absolute, so a browser that anchors by itself is not corrected twice).
  useLayoutEffect(() => {
    const el = scroller.current
    const before = seen.current
    const items = el ? [...el.querySelectorAll<HTMLElement>('li[data-id]')] : []
    const offset = (id: string) => items.find((item) => item.dataset.id === id)?.offsetTop ?? 0
    const first = messages[0]?.id ?? ''
    seen.current = { first, last: messages.at(-1)?.id ?? '', firstTop: offset(first) }
    if (!el) return
    if (before.first !== '' && first !== before.first) {
      el.scrollTop = top.current + offset(before.first) - before.firstTop
    } else if (seen.current.last !== before.last && (before.last === '' || stuck.current)) {
      el.scrollTop = el.scrollHeight
    }
    top.current = el.scrollTop
  })

  // A read may see the 404 before the DELETE is answered: the dialog stays until it is.
  if (thread.status === 'gone' && !deleting) {
    return (
      <div className="grid content-start gap-2 p-5">
        <h2 className="font-orbital-display text-lg font-semibold">Discussion introuvable</h2>
        <p className="text-sm">Cette discussion n’existe plus : elle a été supprimée.</p>
        <a href={conversationHash(null)} className="text-sm text-accent underline">Retour à la liste</a>
      </div>
    )
  }
  if (thread.status === 'loading') return <p role="status" className="p-5 text-sm text-muted">Chargement de la discussion…</p>
  if (thread.status === 'error') {
    return (
      <div role="status" className="grid content-start gap-2 p-5 text-sm">
        <p className="text-danger">Impossible de lire la discussion : {thread.error}</p>
        <Button className="justify-self-start" onClick={thread.reload}>Réessayer</Button>
      </div>
    )
  }

  const meta = thread.thread!
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <header className="grid gap-0.5 border-b border-line px-5 pt-4 pb-3">
        <h2 className="font-orbital-display text-lg font-semibold tracking-[0.04em]">{meta.title ?? 'Discussion sans titre'}</h2>
        <p className="text-2xs text-muted">{authorLabel(meta.agent)} · {plural(meta.message_count, 'message', 'messages')}</p>
        <DeleteChatDialog
          chat={chat}
          busy={messages.some((m) => m.direction === 'out' && (m.state === 'submitting' || m.state === 'admitted'))}
          gesturing={Object.values(gestures.pending).some(Boolean)}
          onPending={setDeleting}
          onGone={thread.markGone}
          onFailed={thread.refresh}
        />
        {thread.stale && (
          <p role="status" className="flex items-center gap-2 text-xs text-attention">
            Fil non à jour : {thread.stale}
            <Button variant="ghost" className="px-1 py-0.5 text-xs" onClick={thread.reload}>Réessayer</Button>
          </p>
        )}
      </header>
      <div
        ref={scroller}
        onScroll={() => {
          const el = scroller.current
          stuck.current = !el || el.scrollHeight - el.scrollTop - el.clientHeight <= BOTTOM_PX
          if (el) top.current = el.scrollTop
        }}
        className="min-h-0 flex-1 overflow-y-auto px-5 py-3"
      >
        {thread.moreBefore && (
          <Button variant="ghost" className="mb-2 text-xs" disabled={thread.loadingOlder} onClick={() => void thread.loadOlder()}>
            {thread.loadingOlder ? 'Chargement…' : 'Messages précédents'}
          </Button>
        )}
        {thread.olderError && <p role="status" className="mb-2 text-xs text-attention">Messages précédents non lus : {thread.olderError}</p>}
        {messages.length === 0 && <p className="text-sm text-muted">Aucun message : écris le premier à Helios.</p>}
        <ol aria-label="Messages" className="grid gap-2">
          {messages.map((m) => (
            <li key={m.id} data-id={m.id} className="min-w-0">
              <ChatMessageItem
                message={m}
                onCreateTask={tasks.open}
                gestures={
                  <ChatGestures
                    message={m}
                    actions={actionsOf(m)}
                    pending={gestures.pending[m.id] === true}
                    note={gestures.notes[m.id]}
                    onRun={(action) => gestures.run(m, action)}
                  />
                }
              />
            </li>
          ))}
        </ol>
      </div>
      <ChatComposer draft={draft} onText={(text) => setDraft({ ...draft, text })} lock={lock} send={send} />
      <CreateTaskFromMessage
        message={tasks.target}
        draft={tasks.target ? tasks.drafts[tasks.target.id] : undefined}
        onDraft={tasks.setDraft}
        onClose={() => tasks.open(null)}
        pending={tasks.target ? tasks.pending.has(tasks.target.id) : false}
        error={tasks.target ? (tasks.errors[tasks.target.id] ?? null) : null}
        onSend={tasks.send}
      />
    </div>
  )
}
