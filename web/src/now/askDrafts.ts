import { createContext, createElement, useCallback, useContext, useState, type ReactNode } from 'react'

/** What Loïc has typed or ticked on an ask and not sent yet. */
export type AskDraft = { text: string; note: string; choice: number | null }

export const EMPTY_DRAFT: AskDraft = { text: '', note: '', choice: null }

/** True once the draft holds something worth warning about if the ask changes under it. */
export const hasDraft = (d: AskDraft): boolean => d.text.trim() !== '' || d.note.trim() !== '' || d.choice !== null

export type AskDrafts = {
  drafts: Readonly<Record<string, AskDraft>>
  patch: (ref: string, change: Partial<AskDraft>) => void
  /** Drops a draft; with `sent`, only if it still is what was sent (a newer typing, in either view, stays). */
  clear: (ref: string, sent?: AskDraft) => void
}

function useDraftState(): AskDrafts {
  const [drafts, setDrafts] = useState<Readonly<Record<string, AskDraft>>>({})
  const patch = useCallback((ref: string, change: Partial<AskDraft>) => {
    setDrafts((all) => ({ ...all, [ref]: { ...(all[ref] ?? EMPTY_DRAFT), ...change } }))
  }, [])
  const clear = useCallback((ref: string, sent?: AskDraft) => {
    setDrafts((all) => {
      const now = all[ref]
      if (sent && now && (now.text !== sent.text || now.note !== sent.note || now.choice !== sent.choice)) return all
      const { [ref]: _gone, ...rest } = all
      return rest
    })
  }, [])
  return { drafts, patch, clear }
}

const Shared = createContext<AskDrafts | null>(null)

/**
 * Holds the drafts above the views, so Maintenant and the Inbox share them (ADR-028 I6): a draft
 * begun in one view is there in the other, and switching views never discards it.
 */
export function AskDraftsProvider({ children }: { children: ReactNode }) {
  return createElement(Shared.Provider, { value: useDraftState() }, children)
}

/**
 * Drafts by approval reference, kept above the cards: a refetch, a live update or a reordered
 * list never discards what is being typed (review checklist §6). The shared store when a
 * provider is mounted (the app), else the caller's own. Plain React state: nothing is stored by
 * the browser.
 */
export function useAskDrafts(): AskDrafts {
  const shared = useContext(Shared)
  const own = useDraftState()
  return shared ?? own
}
