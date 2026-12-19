import { useEffect, useRef, useState } from 'react'
import type { NowAsk } from '@/api'
import { hasDraft, type AskDraft } from '@/now/askDrafts'
import type { InboxAsks } from './inboxApi'
import { useHeldApprovals } from './queries'

/** One card of the list: the ask to show, and why its form is read only while its state is read. */
export type Row = { ask: NowAsk; held: boolean; holdNote?: string }

const READING = 'Cette demande a quitté l\'Inbox : relecture de son état…'
const UNREADABLE = 'Cette demande a quitté l\'Inbox et son état n\'a pas pu être relu : rien n\'est envoyé d\'ici.'
const NOT_REREAD = 'État non relu : la dernière relecture a échoué, l\'état affiché est celui de la lecture précédente.'
const SECTION_UNREAD = 'L\'Inbox n\'a pas pu être relue : cette carte garde son dernier état connu, rien n\'est envoyé d\'ici.'

const refOf = (a: NowAsk) => a.approval?.ref ?? a.event

/** A send under way, or a failed one (with its time): either pins its row. */
type Pin = { at: number; sending: boolean }

/**
 * The rows of the list: the pending asks in the server's order, then the asks that left it while
 * their card still matters (a draft, a send under way or failed: a 409 is explained on the card,
 * review checklist §6). A held row shows its real state, from `expired` or from its approval read
 * again, never the old « en attente »; it goes once its draft is cleared and no send pins it. It
 * stays in the same list under the same key, so its card keeps its state (error, open detail) and
 * never drops into the collapsed « Expirées » group. `asks` undefined: no list read yet; a section
 * that is not `ok` is no usable read either: nothing is forgotten and no approval is read, the
 * held rows stay as last known, read only.
 */
export function useHeldAsks(asks: InboxAsks | undefined, dataUpdatedAt: number, drafts: Readonly<Record<string, AskDraft>>) {
  // Every ask seen in the list, by reference: what a held row shows. Read and pruned during render,
  // so a row that leaves the list is held in the same render (an effect would unmount its card once).
  const seen = useRef(new Map<string, NowAsk>())
  // Pinned from the start of a send, so a re-read that drops the row before a 409 arrives keeps it.
  const [pins, setPins] = useState<ReadonlyMap<string, Pin>>(new Map())

  const readable = asks !== undefined && asks.state === 'ok'
  const items = readable ? asks.items : []
  const listed = new Set(items.map(refOf))
  for (const a of items) seen.current.set(refOf(a), a)
  const expiredByRef = new Map((readable ? asks.expired : []).map((a) => [refOf(a), a]))
  const keep = (ref: string) => {
    const d = drafts[ref]
    return (d !== undefined && hasDraft(d)) || pins.has(ref)
  }
  const heldRefs = asks === undefined ? [] : [...seen.current.keys()].filter((ref) => !listed.has(ref) && keep(ref))
  if (readable) for (const ref of [...seen.current.keys()]) if (!listed.has(ref) && !heldRefs.includes(ref)) seen.current.delete(ref)

  const toRead = readable ? heldRefs.filter((ref) => !expiredByRef.has(ref)) : []
  const reads = useHeldApprovals(toRead)
  const readOf = new Map(toRead.map((ref, i) => [ref, reads[i]]))

  const held: Row[] = heldRefs.map((ref) => {
    const last = seen.current.get(ref)!
    if (!readable) return { ask: last, held: true, holdNote: SECTION_UNREAD }
    const lapsed = expiredByRef.get(ref)
    if (lapsed) {
      seen.current.set(ref, lapsed) // keep the newest known state for a later unreadable section
      return { ask: lapsed, held: true }
    }
    const read = readOf.get(ref)
    if (read?.data) {
      const ask = { ...last, approval: read.data }
      seen.current.set(ref, ask)
      return read.isError ? { ask, held: true, holdNote: NOT_REREAD } : { ask, held: true }
    }
    return { ask: last, held: true, holdNote: read?.isError ? UNREADABLE : READING }
  })

  // A failed send's pin goes once a read newer than the failure lists the ask again (still
  // pending); a send under way keeps its pin whatever the reads say.
  useEffect(() => {
    if (!readable) return
    setPins((all) => {
      const next = new Map([...all].filter(([ref, p]) => p.sending || !(listed.has(ref) && dataUpdatedAt > p.at)))
      return next.size === all.size ? all : next
    })
    // `listed` and `readable` come from the read that `dataUpdatedAt` stamps.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dataUpdatedAt])

  const pin = (ref: string, sending: boolean) => setPins((all) => new Map(all).set(ref, { at: Date.now(), sending }))
  const unpin = (ref: string) => setPins((all) => {
    if (!all.has(ref)) return all
    const next = new Map(all)
    next.delete(ref)
    return next
  })

  const rows: Row[] = [...items.map((ask) => ({ ask, held: false })), ...held]
  /** The expired asks to show in their own group: not those held in the list. */
  const expired = (readable ? asks.expired : []).filter((a) => !heldRefs.includes(refOf(a)))
  return { rows, expired, pin, unpin }
}
