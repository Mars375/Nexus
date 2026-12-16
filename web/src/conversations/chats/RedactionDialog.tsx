import { Button, Dialog } from '@/ui'
import type { Confirmation } from './useChatSend'

/** Spec §3.4: the full masked text that will leave; the go is on exactly that text (its SHA-256 goes back with it). */
export function RedactionDialog({ confirmation, pending, onConfirm, onCancel }: {
  confirmation: Confirmation | null
  pending: boolean
  onConfirm: (sha: string) => void
  onCancel: () => void
}) {
  return (
    <Dialog open={confirmation !== null} onOpenChange={(open) => { if (!open && !pending) onCancel() }} title="Texte masqué avant l’envoi">
      {confirmation && (
        <div className="grid gap-3">
          <p className="text-sm">
            Helios recevra exactement ce texte : chaque [REDACTED] remplace une valeur qui ressemble à un secret.
          </p>
          <p className="max-h-72 overflow-y-auto rounded-sm border border-line bg-sunken px-2 py-1.5 text-sm whitespace-pre-wrap wrap-anywhere">
            {confirmation.text}
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" disabled={pending} onClick={onCancel}>Modifier</Button>
            <Button variant="primary" disabled={pending} onClick={() => onConfirm(confirmation.sha)}>Envoyer ce texte</Button>
          </div>
        </div>
      )}
    </Dialog>
  )
}
