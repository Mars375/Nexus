import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { REFRESH_MS } from '@/freshness'
import {
  ApiError,
  tasksApi,
  type StatusChange,
  type Task,
  type TaskChanges,
  type TaskDraft,
} from '@/api'
import { getAuthState } from '@/auth'

export const tasksKey = ['tasks'] as const
export const taskDetailKey = (id: string, part: 'comments' | 'history') => ['tasks', id, part]

// Serveur local : toujours tenter la requête, jamais de pause « hors ligne ».
const local = { networkMode: 'always' } as const

function explain(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Le serveur Nexus ne répond pas.'
}

/**
 * A 401 that locked the app is told by the lock screen, which covers the toasts. A stale 401
 * (the stored token changed while the request was in flight) does not lock: it keeps its toast.
 */
function notifyError(error: unknown) {
  if (error instanceof ApiError && error.status === 401 && getAuthState().locked) return
  toast.error(explain(error))
}

/** Relecture régulière, gardée comme filet à côté du temps réel (#5) : un message peut se perdre. */
export const TASKS_REFRESH_MS = REFRESH_MS.tasks

export function useTasks() {
  return useQuery({
    queryKey: tasksKey,
    queryFn: ({ signal }) => tasksApi.list(signal),
    refetchInterval: TASKS_REFRESH_MS,
    ...local,
  })
}

export function useComments(id: string) {
  return useQuery({
    queryKey: taskDetailKey(id, 'comments'),
    queryFn: ({ signal }) => tasksApi.comments(id, signal),
    refetchInterval: TASKS_REFRESH_MS,
    ...local,
  })
}

export function useHistory(id: string) {
  return useQuery({
    queryKey: taskDetailKey(id, 'history'),
    queryFn: ({ signal }) => tasksApi.history(id, signal),
    refetchInterval: TASKS_REFRESH_MS,
    ...local,
  })
}

/** Invalidates every task query (list, detail, history): shared with the Conversations view (PR 7). */
export function useRefresh() {
  const client = useQueryClient()
  return () => client.invalidateQueries({ queryKey: tasksKey })
}

export function useCreateTask() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: (draft: TaskDraft) => tasksApi.create(draft),
    onSuccess: (task) => toast.success(`Tâche créée : ${task.title}`),
    onError: notifyError,
    onSettled: refresh,
    ...local,
  })
}

export function useUpdateTask() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: ({ id, changes }: { id: string; changes: TaskChanges }) =>
      tasksApi.update(id, changes),
    onSuccess: () => toast.success('Modifications enregistrées'),
    onError: notifyError,
    onSettled: refresh,
    ...local,
  })
}

/**
 * Déplacement optimiste : la carte change de colonne tout de suite ; si le serveur refuse,
 * elle revient à sa place et la raison s'affiche.
 */
export function useMoveTask() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ id, change }: { id: string; change: StatusChange }) => tasksApi.move(id, change),
    onMutate: async ({ id, change }) => {
      await client.cancelQueries({ queryKey: tasksKey })
      const previous = client.getQueryData<Task[]>(tasksKey)
      client.setQueryData<Task[]>(tasksKey, (tasks) =>
        tasks?.map((t) => (t.id === id ? { ...t, status: change.status } : t)),
      )
      return { previous }
    },
    onSuccess: (task, { change }) => {
      if (task.status !== change.status) {
        toast.warning('Preuve attendue manquante : la tâche passe « À vérifier ».')
      }
    },
    onError: (error, _vars, context) => {
      if (context?.previous) client.setQueryData(tasksKey, context.previous)
      notifyError(error)
    },
    onSettled: () => client.invalidateQueries({ queryKey: tasksKey }),
    ...local,
  })
}

export function useAddComment(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: string) => tasksApi.comment(id, body),
    onError: notifyError,
    onSettled: () => client.invalidateQueries({ queryKey: ['tasks', id] }),
    ...local,
  })
}

export function useLink(id: string) {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: ({ other, remove }: { other: string; remove?: boolean }) =>
      remove ? tasksApi.unlink(id, other) : tasksApi.link(id, other),
    onError: notifyError,
    onSettled: refresh,
    ...local,
  })
}

/**
 * « Joindre une preuve » : ajout seul, sur une tâche de tout statut. L'erreur reste dans la
 * mutation : le panneau l'affiche sous le formulaire, sans toast, pour garder le texte saisi.
 * `tasksKey` couvre aussi l'historique de la tâche (même préfixe).
 */
export function useAttachEvidence(id: string) {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: (evidence: string[]) => tasksApi.attachEvidence(id, evidence),
    onSuccess: () => toast.success('Preuve jointe'),
    onSettled: refresh,
    ...local,
  })
}
