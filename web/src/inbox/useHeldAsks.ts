import { useEffect, useRef, useState } from 'react'
import type { NowAsk } from '@/api'
import { hasDraft, type AskDraft } from '@/now/askDrafts'
import type { InboxAsks } from './inboxApi'
import { useHeldApprovals } from './queries'

/** One card of the list: the ask to show, and why its form is read only while its state is read. */
export type Row = { ask: NowAsk; held: boolean; holdNote?: string }

const READING = 'Cette demande a quitté l\'Inbox : relecture de son état…'
const UNREADABLE = 'Cette demande a quitté l\'Inbox et son état n\'a pas pu être relu : rien n\'est envoyé d\'ici.'

const refOf = (a: NowAsk) => a.approval?.ref ?? a.event

/**
 * The rows of the list: the pending asks in the server's order, then the asks that left it while
 * their card still matters (a draft, or a send that failed: a 409 is explained on the card, review
 * checklist §6). A held row shows its real state, from `expired` or from its approval read again,
 * never the old « en attente »; it goes once its draft is cleared and no failure pins it. It stays
 * in the same list under the same key, so its card keeps its state (error, open detail) and never
 * drops into the collapsed « Expirées » group. `asks` undefined: no list read yet.
 */
export function useHeldAsks(asks: InboxAsks | undefined, dataUpdatedAt: number, drafts: Readonly<Record<string, AskDraft>>) {
  // Every ask seen in the list, by reference: what a held row shows. Read and pruned during render,
  // so a row that leaves the list is held in the same render (an effect would unmount its card once).
  const seen = useRef(new Map<string, NowAsk>())
  // Sends under way or failed, with their time: they pin their row until a newer read lists it again
  // (pinned from the start, so a live re-read that drops the row before a 409 arrives keeps it).
  const [pins, setPins] = useState<ReadonlyMap<string, number>>(new Map())

  const items = asks?.items ?? []
  const listed = new Set(items.map(refOf))
  for (const a of items) seen.current.set(refOf(a), a)
  const expiredByRef = new Map((asks?.expired ?? []).map((a) => [refOf(a), a]))
  const keep = (ref: string) => {
    const d = drafts[ref]
    return (d !== undefined && hasDraft(d)) || pins.has(ref)
  }
  const heldRefs = asks === undefined ? [] : [...seen.current.keys()].filter((ref) => !listed.has(ref) && keep(ref))
  for (const ref of [...seen.current.keys()]) if (!listed.has(ref) && !heldRefs.includes(ref)) seen.current.delete(ref)

  const toRead = heldRefs.filter((ref) => !expiredByRef.has(ref))
  const reads = useHeldApprovals(toRead)
  const readOf = new Map(toRead.map((ref, i) => [ref, reads[i]]))

  const held: Row[] = heldRefs.map((ref) => {
    const last = seen.current.get(ref)!
    const lapsed = expiredByRef.get(ref)
    if (lapsed) return { ask: lapsed, held: true }
    const read = readOf.get(ref)
    if (read?.data) return { ask: { ...last, approval: read.data }, held: true }
    return { ask: last, held: true, holdNote: read?.isError ? UNREADABLE : READING }
  })

  // A pin goes once a read newer than the failure lists the ask again (it is still pending).
  useEffect(() => {
    setPins((all) => {
      const next = new Map([...all].filter(([ref, at]) => !(listed.has(ref) && dataUpdatedAt > at)))
      return next.size === all.size ? all : next
    })
    // `listed` is derived from `items`; dataUpdatedAt changes with every read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dataUpdatedAt])

  const pin = (ref: string) => setPins((all) => new Map(all).set(ref, Date.now()))
  const unpin = (ref: string) => setPins((all) => {
    if (!all.has(ref)) return all
    const next = new Map(all)
    next.delete(ref)
    return next
  })

  const rows: Row[] = [...items.map((ask) => ({ ask, held: false })), ...held]
  /** The expired asks to show in their own group: not those held in the list. */
  const expired = (asks?.expired ?? []).filter((a) => !heldRefs.includes(refOf(a)))
  return { rows, expired, pin, unpin }
}
