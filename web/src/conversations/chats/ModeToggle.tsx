import clsx from 'clsx'

export type Mode = 'chats' | 'sessions'

const MODES: ReadonlyArray<{ mode: Mode; label: string }> = [
  { mode: 'chats', label: 'Discussions' },
  { mode: 'sessions', label: 'Sessions lues' },
]

/** « Discussions » (native chat, truth) against « Sessions lues » (the lot 1 index, a dated cache): two lists, never merged. */
export function ModeToggle({ mode, onChange }: { mode: Mode; onChange: (mode: Mode) => void }) {
  return (
    <div role="group" aria-label="Type de conversations" className="flex gap-1">
      {MODES.map((m) => (
        <button
          key={m.mode}
          type="button"
          aria-pressed={mode === m.mode}
          onClick={() => onChange(m.mode)}
          className={clsx(
            'rounded-sm border px-2 py-1 text-xs focus-visible:outline-2 focus-visible:outline-accent',
            mode === m.mode ? 'border-accent bg-sunken font-semibold text-ink' : 'border-line text-muted hover:text-ink',
          )}
        >
          {m.label}
        </button>
      ))}
    </div>
  )
}
