import clsx from 'clsx'
import type { ReactNode } from 'react'
import { explain } from '../conversationsApi'
import type { MessageDrafts } from '../messageDrafts'
import type { ConversationsRoute } from '../route'
import { conversationHash } from '../route'
import { ChannelLine } from './ChannelLine'
import { ChatMessageLocator } from './ChatMessageLocator'
import { ChatList } from './ChatList'
import { useChatList } from './chatQueries'
import type { ChatChannel } from './chatsApi'
import { ChatThread } from './ChatThread'
import type { ChatDrafts } from './chatDrafts'
import { NewChat } from './NewChat'

type Props = {
  route: ConversationsRoute
  /** Locked or no token: no body, no request. */
  hidden: boolean
  channel: ChatChannel | undefined
  /** The last read of the channel failed (its last good state, if any, is in `channel`). */
  channelFailed: boolean
  /** The list's refresh period (the server's pass period, bounded). */
  interval: number
  /** Held by the view: what was typed survives a mode switch and a lock. */
  drafts: ChatDrafts
  /** Task drafts of the messages, held by the view too: a send on its way stays locked. */
  tasks: MessageDrafts
  /** The mode switch, drawn by the view under its heading. */
  toggle: ReactNode
  /** The view's search box, shared by both modes. */
  search: ReactNode
  /** What was found; takes the place of the list, else null. */
  results: ReactNode
}

/** The « Discussions » mode of the Conversations view: the chats on the left, the open one on the right. */
export function ChatsScreen({ route, hidden, channel, channelFailed, interval, drafts, tasks, toggle, search, results }: Props) {
  const list = useChatList(!hidden, interval)
  const open = route.chat ?? null
  // « Née de »: a message to resolve into its discussion takes the right pane too.
  const locating = route.chatMessage ?? null
  const right = open ?? locating
  return (
    <div className="orbital flex min-h-0 flex-1 bg-paper font-orbital">
      <section
        aria-label="Liste des discussions"
        className={clsx('w-full min-h-0 flex-col border-line lg:flex lg:w-96 lg:shrink-0 lg:border-r', right ? 'max-lg:hidden' : 'flex')}
      >
        <header className="grid gap-2 px-3 pt-5 pb-3">
          <h1 className="font-orbital-display text-2xl font-semibold uppercase tracking-[0.12em]">Conversations</h1>
          {toggle}
          {search}
          {!hidden && <ChannelLine channel={channel} failed={channelFailed} withReason={false} />}
          {!hidden && <NewChat channel={channel} failed={channelFailed} />}
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto pb-4">
          {hidden ? null : (results ?? (
            <ChatList
              rows={list.data}
              pending={list.isPending && list.fetchStatus !== 'idle'}
              failed={list.isError ? explain(list.error) : null}
              hasMore={list.hasNextPage}
              loadingMore={list.isFetchingNextPage}
              onMore={() => void list.fetchNextPage()}
              open={open}
            />
          ))}
        </div>
      </section>
      <section
        aria-label="Fil de la discussion"
        className={clsx('min-h-0 min-w-0 flex-1 flex-col', right ? 'flex' : 'max-lg:hidden lg:flex')}
      >
        {right && <a href={conversationHash(null)} className="px-5 pt-3 text-xs text-accent underline lg:hidden">← Discussions</a>}
        {hidden ? null : locating ? (
          <ChatMessageLocator key={locating} msg={locating} enabled={!hidden} />
        ) : open ? (
          <ChatThread key={open} chat={open} enabled={!hidden} channel={channel} drafts={drafts} tasks={tasks} />
        ) : (
          <p className="p-5 text-sm text-muted">Choisis une discussion ou commence-en une avec Helios.</p>
        )}
      </section>
    </div>
  )
}
