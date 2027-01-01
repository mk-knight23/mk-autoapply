// Private operator API for the intake inbox — GET/POST /api/operator.
// Auth: HttpOnly session cookie issued by POST {action:"session", token} (HMAC signed,
// 12 h) OR `Authorization: Bearer <CAREERS_OPERATOR_TOKEN>`. No token is ever accepted
// from the URL. Every action is audit-logged in the record history.

import { createHmac, randomUUID, timingSafeEqual } from 'node:crypto'
import { STATUSES, clean } from './core.js'

const COOKIE = 'mk_ops'
const SESSION_TTL_MS = 12 * 60 * 60 * 1000

function json(res, status, payload, extraHeaders = {}, { head = false } = {}) {
  res.statusCode = status
  res.setHeader('Content-Type', 'application/json; charset=utf-8')
  res.setHeader('Cache-Control', 'no-store')
  res.setHeader('X-Content-Type-Options', 'nosniff')
  res.setHeader('Referrer-Policy', 'no-referrer')
  res.setHeader('X-Robots-Tag', 'noindex, nofollow')
  for (const [k, v] of Object.entries(extraHeaders)) res.setHeader(k, v)
  res.end(head ? undefined : JSON.stringify(payload))
}

function parseCookies(header) {
  const out = {}
  for (const part of String(header || '').split(';')) {
    const idx = part.indexOf('=')
    if (idx > 0) out[part.slice(0, idx).trim()] = decodeURIComponent(part.slice(idx + 1).trim())
  }
  return out
}

function safeEqual(a, b) {
  const ba = Buffer.from(String(a))
  const bb = Buffer.from(String(b))
  if (ba.length !== bb.length) return false
  return timingSafeEqual(ba, bb)
}

function parseBody(req) {
  if (req.body && typeof req.body === 'object') return req.body
  if (typeof req.body === 'string' && req.body.length) {
    try {
      const parsed = JSON.parse(req.body)
      return parsed && typeof parsed === 'object' ? parsed : null
    } catch {
      return null
    }
  }
  return null
}

function publicRecord(record) {
  if (!record) return null
  const { resume, receipt, ...rest } = record
  return { ...rest, resume: resume ? { filename: resume.filename, ext: resume.ext, bytes: resume.bytes, content_type: resume.content_type } : null }
}

export function createOperatorHandler({ store, env = process.env } = {}) {
  const operatorToken = (env.CAREERS_OPERATOR_TOKEN || '').trim()
  const sessionSecret = createHmac('sha256', operatorToken || 'unconfigured').update('mk-ops-session-v1').digest('hex')

  function signSession(exp) {
    return createHmac('sha256', sessionSecret).update(String(exp)).digest('hex')
  }

  function sessionCookieValue(exp) {
    return `${exp}.${signSession(exp)}`
  }

  function isValidSession(req) {
    if (!operatorToken) return false
    const cookies = parseCookies(req.headers.cookie)
    const raw = cookies[COOKIE] || ''
    if (raw) {
      const [exp, sig] = raw.split('.')
      const expNum = Number(exp)
      if (expNum && expNum > Date.now() && sig && safeEqual(sig, signSession(expNum))) return true
    }
    const auth = String(req.headers.authorization || '')
    if (auth.toLowerCase().startsWith('bearer ')) {
      return safeEqual(auth.slice(7).trim(), operatorToken)
    }
    return false
  }

  const cookieAttrs = `Path=/; HttpOnly; Secure; SameSite=Strict`

  return async function handler(req, res) {
    const requestId = clean(req.headers['x-request-id'], 64) || randomUUID()
    res.setHeader('x-request-id', requestId)
    const url = new URL(req.url || '/api/operator', 'http://localhost')
    const action = clean(url.searchParams.get('action') || '', 40)
    const started = Date.now()
    const log = (evt, extra = {}) => console.log(JSON.stringify({ svc: 'mk-careers-operator', evt, requestId, ms: Date.now() - started, ...extra }))

    try {
      if (!operatorToken) {
        return json(res, 503, { ok: false, error: 'Operator console is not configured (CAREERS_OPERATOR_TOKEN missing).' })
      }
      if (!store) {
        return json(res, 503, { ok: false, error: 'Intake storage is not configured.' })
      }

      // ---- unauthenticated endpoints
      if ((req.method === 'GET' || req.method === 'HEAD') && (action === 'session' || action === 'health' || url.pathname.endsWith('/health'))) {
        return json(res, 200, { ok: true, configured: true, authed: isValidSession(req) }, {}, { head: req.method === 'HEAD' })
      }
      if (req.method === 'POST') {
        const body = parseBody(req)
        if (!body) return json(res, 400, { ok: false, error: 'request body must be a JSON object' })
        if (body.action === 'session') {
          if (!safeEqual(clean(body.token, 200), operatorToken)) {
            log('login_failed')
            return json(res, 401, { ok: false, error: 'Invalid operator token.' })
          }
          const exp = Date.now() + SESSION_TTL_MS
          log('login_ok')
          return json(res, 200, { ok: true, authed: true }, {
            'Set-Cookie': `${COOKIE}=${sessionCookieValue(exp)}; ${cookieAttrs}; Max-Age=${Math.floor(SESSION_TTL_MS / 1000)}`,
          })
        }
        if (body.action === 'logout') {
          return json(res, 200, { ok: true, authed: false }, { 'Set-Cookie': `${COOKIE}=; ${cookieAttrs}; Max-Age=0` })
        }
      }

      if (!isValidSession(req)) {
        return json(res, 401, { ok: false, error: 'unauthorized' })
      }

      // ---- authenticated GET
      if (req.method === 'GET') {
        if (action === 'session') return json(res, 200, { ok: true, authed: true, configured: true })
        if (action === 'contacts') {
          const cursor = url.searchParams.get('cursor') || undefined
          return json(res, 200, { ok: true, ...await store.contacts(cursor) })
        }
        if (action === 'list') {
          const status = clean(url.searchParams.get('status') || '', 40)
          if (status && !STATUSES.includes(status)) return json(res, 400, { ok: false, error: 'unknown status filter' })
          const items = await store.list({ status })
          const stats = {}
          for (const s of STATUSES) stats[s] = 0
          const all = status ? items : items
          for (const item of all) stats[item.status] = (stats[item.status] || 0) + 1
          return json(res, 200, { ok: true, items: items.map(publicRecord), stats })
        }
        if (action === 'item') {
          const reference = clean(url.searchParams.get('reference'), 40)
          const record = await store.get(reference)
          if (!record) return json(res, 404, { ok: false, error: 'registration not found' })
          const outcome = await store.getOutcome(reference).catch(() => null)
          return json(res, 200, { ok: true, item: publicRecord(record), outcome: outcome || null })
        }
        if (action === 'resume') {
          const reference = clean(url.searchParams.get('reference'), 40)
          const record = await store.get(reference)
          if (!record?.resume) return json(res, 404, { ok: false, error: 'résumé not found' })
          const grant = await store.presignResume(reference, 60)
          if (!grant?.url) return json(res, 404, { ok: false, error: 'résumé link unavailable' })
          log('resume_link', { reference })
          res.statusCode = 302
          res.setHeader('Location', grant.url)
          res.setHeader('Cache-Control', 'no-store')
          res.setHeader('Referrer-Policy', 'no-referrer')
          return res.end()
        }
        if (action === 'outcome') {
          const reference = clean(url.searchParams.get('reference'), 40)
          const outcome = await store.getOutcome(reference)
          return json(res, 200, { ok: true, outcome: outcome || null })
        }
        return json(res, 400, { ok: false, error: 'unknown action' })
      }

      // ---- authenticated POST actions
      if (req.method === 'POST') {
        const body = parseBody(req)
        if (!body) return json(res, 400, { ok: false, error: 'request body must be a JSON object' })
        const reference = clean(body.reference, 40)
        if (!reference && body.action !== 'cleanup') return json(res, 400, { ok: false, error: 'registration reference required' })
        const record = reference ? await store.get(reference) : null
        if (reference && !record) return json(res, 404, { ok: false, error: 'registration not found' })

        if (body.action === 'status') {
          const status = clean(body.status, 40)
          if (!STATUSES.includes(status)) return json(res, 400, { ok: false, error: 'unknown status' })
          const note = clean(body.note, 500)
          const patch = { status }
          const notes = Array.isArray(record.operator_notes) ? [...record.operator_notes] : []
          if (note) notes.push({ at: new Date().toISOString(), text: note })
          if (notes.length) patch.operator_notes = notes.slice(-100)
          const updated = await store.update(reference, patch, { type: 'status', detail: `${record.status} -> ${status}${note ? ` · ${note}` : ''}` })
          log('status', { reference, from: record.status, to: status })
          return json(res, 200, { ok: true, item: publicRecord(updated) })
        }

        if (body.action === 'note') {
          const note = clean(body.note, 500)
          if (!note) return json(res, 400, { ok: false, error: 'note is empty' })
          const notes = Array.isArray(record.operator_notes) ? [...record.operator_notes] : []
          notes.push({ at: new Date().toISOString(), text: note })
          const updated = await store.update(reference, { operator_notes: notes.slice(-100) }, { type: 'note', detail: note })
          return json(res, 200, { ok: true, item: publicRecord(updated) })
        }

        if (body.action === 'outcome') {
          const outcome = await store.putOutcome(reference, body.outcome || body)
          await store.update(reference, {}, { type: 'outcome', detail: 'outcome tracker updated' })
          return json(res, 200, { ok: true, outcome })
        }

        if (body.action === 'imported') {
          const candidateId = clean(body.candidate_id, 16)
          if (!/^MK-\d{4}$/.test(candidateId)) return json(res, 400, { ok: false, error: 'candidate_id must look like MK-0004' })
          const nowIso = new Date().toISOString()
          const updated = await store.update(
            reference,
            { status: 'imported', import: { state: 'imported', candidate_id: candidateId, imported_at: nowIso } },
            { type: 'imported', detail: `workspace ${candidateId}` },
          )
          log('imported', { reference, candidate: candidateId })
          return json(res, 200, { ok: true, item: publicRecord(updated) })
        }

        if (body.action === 'cleanup') {
          const hours = Math.max(1, Math.min(720, Number(body.older_than_hours) || 24))
          const result = await store.cleanupOrphans({ olderThanHours: hours })
          log('cleanup', result)
          return json(res, 200, { ok: true, ...result })
        }

        if (body.action === 'delete') {
          if (body.confirm !== 'yes') return json(res, 400, { ok: false, error: 'confirm:"yes" is required to delete a registration' })
          const done = await store.deleteIntake(reference)
          log('deleted', { reference, done })
          return json(res, 200, { ok: true, deleted: reference })
        }

        return json(res, 400, { ok: false, error: 'unknown action' })
      }

      return json(res, 405, { ok: false, error: 'method not allowed' })
    } catch (error) {
      console.error(JSON.stringify({ svc: 'mk-careers-operator', evt: 'error', requestId, error: String(error?.name || error).slice(0, 100) }))
      return json(res, 500, { ok: false, error: 'operator request failed' })
    }
  }
}
