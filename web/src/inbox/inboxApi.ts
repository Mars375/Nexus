// `GET /api/inbox` (VIEWS §4, ADR-028): one key per section, each with its provenance and state.
import { request, type Actor, type ApprovalStatus, type NowApproval, type NowAsk } from '@/api'

/** `disabled`: offered, not set up; `unavailable`: a fixed code; `unknown`: the read failed (I3). */
export type SectionState = 'ok' | 'disabled' | 'unavailable' | 'unknown'

/** Fields every section carries (plan A1a, A2). `state` and `code` may grow: unknown values get a fallback label. */
export type InboxSection<T> = {
  source: string
  measured_at: string
  state: SectionState | (string & {})
  code: string | null
  items: T[]
  total: number
  truncated: boolean
}

/** Asks addressed to the reader and still pending; `expired` keeps 7 days of the lapsed ones, read only. */
export type InboxAsks = InboxSection<NowAsk> & {
  expired: NowAsk[]
  expired_total: number
  expired_truncated: boolean
}

/** A section absent from the answer is not offered by this server yet (plan A1a, A2). */
export type InboxPage = { asks?: InboxAsks }

/** What `GET /api/approvals/{ref}` returns that a card needs (a held row's real state). */
type ApprovalRead = {
  id: string
  status: ApprovalStatus
  expires_at: string | null
  decided_by: Actor | null
  decided_at: string | null
}

export const inboxApi = {
  get: (limit?: number, signal?: AbortSignal) =>
    request<InboxPage>(limit === undefined ? '/api/inbox' : `/api/inbox?limit=${limit}`, { signal }),
  approval: async (ref: string, signal?: AbortSignal): Promise<NowApproval> => {
    const a = await request<ApprovalRead>(`/api/approvals/${encodeURIComponent(ref)}`, { signal })
    return { ref: a.id, status: a.status, expires_at: a.expires_at, decided_by: a.decided_by, decided_at: a.decided_at }
  },
}
