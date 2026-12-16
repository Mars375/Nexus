// Builders of the native chat tests: invented data shaped like `chats/schemas.py`.
import { AT, NOW_ISO } from '../testSupport'
import type { ChatChannel, ChatThread } from './chatsApi'

export const chat = (n: number, over: Partial<ChatThread> = {}): ChatThread => ({
  id: `nx-chat-${n}`, channel: 'hermes-gateway', agent: 'helios', title: `Discussion ${n}`, created_by: 'loic',
  created_at: AT, last_message_at: AT, message_count: 2, source: 'nexus.db', measured_at: AT, ...over,
})

export const chatChannel = (over: Partial<ChatChannel> = {}): ChatChannel => ({
  channel: 'hermes-gateway', agents: ['helios'], enabled: true, state: 'ok', code: null, last_check_at: NOW_ISO(),
  source: 'hermes-gateway', measured_at: NOW_ISO(), ...over,
})
