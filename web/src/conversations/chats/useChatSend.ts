/*
 * The send of one message (spec §3.4, §7.1). One request at a time (a guard by reference, the
 * button's `disabled` lags a render); the key is made once per text and kept until the send
 * succeeds, so a retry after a lost answer is a replay the server recognises. A refusal keeps the
 * text. The masking confirmation is held here, never in the query cache.
 */
import { useEffect, useRef, useState } from 'react'
import { ApiError } from '@/api'
import { type ChatDraft, newSendKey } from './chatDrafts'
import { REFRESH_AFTER, sendRefusal } from './chatSendErrors'
import { chatsApi } from './chatsApi'

export type Confirmation = { text: string; sha: string }

const SHA = /^[0-9a-f]{64}$/

type Options = { chat: string; draft: ChatDraft; setDraft: (draft: ChatDraft) => void; onChanged: () => void }

export function useChatSend({ chat, draft, setDraft, onChanged }: Options) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<Confirmation | null>(null)
  const busy = useRef(false)
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  async function submit(sha?: string) {
    const text = draft.text
    if (busy.current || text.trim() === '') return
    busy.current = true
    setPending(true)
    setError(null)
    const key = draft.key && draft.key.text === text ? draft.key.value : newSendKey()
    setDraft({ text, key: { value: key, text } })
    try {
      await chatsApi.send(chat, { text, client_key: key, ...(sha ? { confirm_redacted_sha256: sha } : {}) })
      setDraft({ text: '', key: null })
      if (mounted.current) setConfirm(null)
      onChanged()
    } catch (failure) {
      if (!mounted.current) return
      if (failure instanceof ApiError && failure.code === 'redaction_confirm_required') {
        const shown = failure.detail?.redacted_text
        const echo = failure.detail?.redacted_sha256
        if (typeof shown === 'string' && shown !== '' && typeof echo === 'string' && SHA.test(echo)) {
          setConfirm({ text: shown, sha: echo })
          return
        }
        setConfirm(null)
        setError('Le texte masqué n’a pas pu être lu : rien n’a été envoyé.')
        return
      }
      setConfirm(null)
      if (failure instanceof ApiError && failure.code === 'client_key_reused') setDraft({ text, key: null })
      if (failure instanceof ApiError && REFRESH_AFTER.has(failure.code)) onChanged()
      setError(sendRefusal(failure))
    } finally {
      busy.current = false
      if (mounted.current) setPending(false)
    }
  }

  return { pending, error, confirm, submit, dismiss: () => setConfirm(null) }
}
