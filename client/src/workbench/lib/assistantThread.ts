// The FDE's assistant thread, stored on the server per user and project (GET / PUT /projects/{id}/assistant-thread with
// If-Match), so the same account sees the same chat on every device and browser. It used to live only in this tab's
// sessionStorage: a second device saw an empty chat, and a second user signing in on the same tab saw the first one's.
// Text only: attachments hold File objects and stay in the browser that added them.
import { ExportedMessageRepository, type ThreadMessage } from '@assistant-ui/react'

import type { AssistantMessage, AssistantThread } from '@/contracts'

import { ApiFailure, getJson, putJson } from '../http/http'

const path = (project: string) => `projects/${project}/assistant-thread`
const etags = new Map<string, string | null>()

const textOf = (m: ThreadMessage) => m.content.map(p => (p.type === 'text' ? p.text : '')).join('')

/** The thread as the server stores it: the current branch, oldest first, text only. */
export function toServer(exp: ExportedMessageRepository): AssistantMessage[] {
  // An edited message forks a branch; only the one on screen (head back to the root) is kept.
  const byId = new Map(exp.messages.map(item => [item.message.id, item]))
  const branch: ThreadMessage[] = []
  for (let id = exp.headId ?? exp.messages.at(-1)?.message.id ?? null; id; id = byId.get(id)?.parentId ?? null) {
    const item = byId.get(id)
    if (!item) break
    branch.unshift(item.message)
  }
  return branch
    .filter(m => m.role === 'user' || m.role === 'assistant')
    .map(m => ({ id: m.id, role: m.role as AssistantMessage['role'], text: textOf(m), created_at: m.createdAt.toISOString() }))
}

export const fromServer = (messages: AssistantMessage[]): ExportedMessageRepository =>
  ExportedMessageRepository.fromArray(
    messages.map(m => ({ id: m.id, role: m.role, content: m.text, ...(m.created_at ? { createdAt: new Date(m.created_at) } : {}) })),
  )

/** The caller's thread for the project, or null when it could not be read (the chat still works, unsaved). */
export async function loadServerThread(project: string): Promise<ExportedMessageRepository | null> {
  try {
    const { body, etag } = await getJson<AssistantThread>(path(project))
    etags.set(project, etag)
    return body.messages.length ? fromServer(body.messages) : null
  } catch {
    return null
  }
}

/** Replaces the server's thread. This device holds the newest chat (it is the one typing), so a stale ETag (another
 *  device saved first) is refreshed and the save tried once more. */
export async function saveServerThread(project: string, exp: ExportedMessageRepository, retry = true): Promise<void> {
  try {
    const { etag } = await putJson<AssistantThread>(path(project), { messages: toServer(exp) }, { 'if-match': etags.get(project) ?? '"0"' })
    etags.set(project, etag)
  } catch (e) {
    if (retry && e instanceof ApiFailure && (e.statusCode === 412 || e.statusCode === 428)) {
      const { etag } = await getJson<AssistantThread>(path(project))
      etags.set(project, etag)
      return saveServerThread(project, exp, false)
    }
    throw e
  }
}
