// French texts of the Inbox (ADR-009). A state or code the server may send later gets a fallback
// text, never its raw value in a sentence (VIEWS §9: no data, all is well and unknown stay apart).

/** Why a section in state `unknown` could not be read, by its code. */
const UNKNOWN_CAUSE: Record<string, string> = {
  db_busy: 'La base de Nexus est occupée : les demandes n\'ont pas pu être lues. Nouvelle lecture dans un instant.',
  db_error: 'La base de Nexus n\'a pas pu être lue : les demandes sont inconnues, ce qui ne veut pas dire qu\'il n\'y en a pas.',
}

/**
 * The sentence shown in place of a section's list when its state is not `ok`; `null` when it is.
 * `what` names the section's content, plural (« les demandes »).
 */
export function sectionStateText(state: string, code: string | null, what: string): string | null {
  switch (state) {
    case 'ok':
      return null
    case 'disabled':
      return `Section désactivée : aucun réglage ne l'active, ${what} ne sont pas lues.`
    case 'unavailable':
      return `Section indisponible sur ce serveur : ${what} ne sont pas lues.`
    case 'unknown':
      return code !== null && Object.hasOwn(UNKNOWN_CAUSE, code)
        ? UNKNOWN_CAUSE[code]
        : `${capitalize(what)} n'ont pas pu être lues (cause non reconnue par cette version de l'interface) : leur absence n'est pas établie.`
    default:
      return 'État de la section non reconnu par cette version de l\'interface : son contenu n\'est pas affiché.'
  }
}

const capitalize = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)

/** « 1 demande », « 3 demandes ». */
export const asksCount = (n: number) => `${n} ${n > 1 ? 'demandes' : 'demande'}`
