import clsx from 'clsx'
import { age, formatDateTime } from '@/format'
import { useNow } from '@/useNow'
import { ChannelLine } from './chats/ChannelLine'
import type { ChatChannel } from './chats/chatsApi'
import type { SourceInfo, SourcesPage } from './conversationsApi'
import { DISABLED_HELP, isLate, plural, sourceLabel, stateLabel, TONE_CLASS } from './vocabulary'

function StateText({ source, poll }: { source: SourceInfo; poll: number }) {
  const { label, tone } = stateLabel(source.state, poll)
  return <span className={clsx('font-medium', TONE_CLASS[tone])}>{label}</span>
}

/** Why a source is off or failing: the server's fixed message, else the setting to make. */
function detail(source: SourceInfo): string | null {
  if (source.message) return source.message
  return source.state === 'disabled' ? DISABLED_HELP : null
}

const bytes = (n: number) => (n < 1024 ? `${n} o` : n < 1 << 20 ? `${Math.round(n / 1024)} Kio` : `${(n / (1 << 20)).toFixed(1)} Mio`)

export function SourcesPanel({ page, stale, channel, channelFailed = false }: { page: SourcesPage; stale: boolean; channel?: ChatChannel; channelFailed?: boolean }) {
  const now = useNow(10_000)
  const poll = page.poll_seconds
  const enabled = page.sources.filter((s) => s.enabled)
  return (
    <section aria-label="Sources des conversations" className="grid gap-1 text-2xs">
      {(channel || channelFailed) && <ChannelLine channel={channel} failed={channelFailed} />}
      {stale && <p className="text-attention">État des sources non à jour : la dernière lecture a échoué.</p>}
      {enabled.length === 0 && (
        <p className="text-muted">Aucune source de conversations n'est activée. {DISABLED_HELP}</p>
      )}
      <ul className="grid gap-0.5">
        {enabled.map((s) => {
          const late = isLate(s, poll, now)
          const note = s.state === 'disabled' ? null : s.message
          return (
            <li key={s.source} className="text-muted">
              <span className="text-ink">{sourceLabel(s.source)}</span> · <StateText source={s} poll={poll} />
              {s.last_pass_at && ` · passe ${age(s.last_pass_at, now)}`}
              {` · ${plural(s.conversations, 'conversation', 'conversations')}`}
              {late && <span className="text-attention"> · lecture en retard (dernière {age(s.last_pass_at!, now)})</span>}
              {note && <span className="block">{note}</span>}
            </li>
          )
        })}
      </ul>
      <details className="text-muted">
        <summary className="cursor-pointer select-none hover:text-ink">Détail des sources</summary>
        <table className="mt-1 w-full border-collapse text-left">
          <caption className="sr-only">État de chaque source de conversations</caption>
          <thead>
            <tr className="border-b border-line">
              <th scope="col" className="py-0.5 pr-2 font-medium">Source</th>
              <th scope="col" className="py-0.5 font-medium">État et dernière passe</th>
            </tr>
          </thead>
          <tbody>
            {page.sources.map((s) => (
              <tr key={s.source} className="border-b border-line align-top">
                <th scope="row" className="py-1 pr-2 font-medium text-ink">{sourceLabel(s.source)}</th>
                <td className="py-1">
                  <StateText source={s} poll={poll} />
                  {detail(s) && <span className="block">{detail(s)}</span>}
                  {s.last_pass_at && (
                    <span className="block" title={formatDateTime(s.last_pass_at)}>
                      dernière passe {age(s.last_pass_at, now)} · {plural(s.files_read, 'fichier lu', 'fichiers lus')} ·{' '}
                      {plural(s.messages_written, 'message écrit', 'messages écrits')} · {bytes(s.bytes_read)} lus ·{' '}
                      {plural(s.lines_judged, 'ligne jugée', 'lignes jugées')}
                    </span>
                  )}
                  <span className="block">
                    index : {plural(s.conversations, 'conversation', 'conversations')},{' '}
                    {plural(s.messages, 'message', 'messages')}
                  </span>
                  {Object.keys(s.codes).length > 0 && (
                    <span className="block">
                      détail technique :{' '}
                      {Object.entries(s.codes).map(([code, n], i) => (
                        <span key={code}>{i > 0 && ', '}<code className="font-data">{code}</code> × {n}</span>
                      ))}
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-1">
          fenêtre {page.window_days} j · rétention {page.retention_days} j · lecture toutes les {poll} s
        </p>
      </details>
    </section>
  )
}
