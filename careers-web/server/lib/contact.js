// Contact messages remain in the private operator inbox. They never trigger a send.
import { isValidEmail, sha256 } from './core.js'

export function contactRecord(payload, timestamp) {
  const text = (v) => typeof v === 'string' ? v.trim() : ''
  const name = text(payload.name)
  const email = text(payload.email)
  const message = text(payload.message)
  const id = text(payload.submission_id)
  if (!name || name.length > 120 || email.length > 200 || !isValidEmail(email)
      || !message || message.length > 3000 || !/^[a-f0-9-]{36}$/i.test(id)) return null
  // Bind retries to both the submission and its content. No address in the blob key.
  const reference = sha256(JSON.stringify([id, name, email, message]))
  return { reference, name, email, message, created_at: new Date(timestamp).toISOString() }
}
