// Production intake API — GET /api/intake (health) and POST /api/intake.
// Framework-agnostic Node handler so the same code runs in Vercel Functions, `vercel dev`
// and the unit tests (with an in-memory store).

import { randomUUID, timingSafeEqual } from 'node:crypto'
import { clean, validateSubmission } from './core.js'
import { sendConfirmationEmail } from './email.js'

const RATE_WINDOW_MS = 60 * 60 * 1000
const RATE_LIMIT = 20
const RATE = new Map() // ip -> number[] (timestamps)

export function resetRateLimit() {
  RATE.clear()
}

function clientIp(req) {
  const fwd = String(req.headers['x-forwarded-for'] || '').split(',')[0].trim()
  return fwd || String(req.socket?.remoteAddress || 'unknown')
}

function rateOk(ip, now = Date.now()) {
  const list = (RATE.get(ip) || []).filter((t) => now - t < RATE_WINDOW_MS)
  if (list.length >= RATE_LIMIT) {
    RATE.set(ip, list)
    return false
  }
  list.push(now)
  RATE.set(ip, list)
  return true
}

function json(res, status, payload) {
  const body = JSON.stringify(payload)
  res.statusCode = status
  res.setHeader('Content-Type', 'application/json; charset=utf-8')
  res.setHeader('Cache-Control', 'no-store')
  res.setHeader('X-Content-Type-Options', 'nosniff')
  res.setHeader('Referrer-Policy', 'no-referrer')
  res.end(body)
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

function extFor(filename) {
  const name = String(filename || '').toLowerCase()
  if (name.endsWith('.pdf')) return 'pdf'
  if (name.endsWith('.docx')) return 'docx'
  return ''
}

export function createIntakeHandler({ store, env = process.env, sendEmail = sendConfirmationEmail, now = () => Date.now() } = {}) {
  const emailConfigured = Boolean((env.RESEND_API_KEY || '').trim() && (env.EMAIL_FROM || '').trim())

  return async function handler(req, res) {
    const requestId = clean(req.headers['x-request-id'], 64) || randomUUID()
    res.setHeader('x-request-id', requestId)
    const started = now()
    const log = (evt, extra = {}) =>
      console.log(JSON.stringify({ svc: 'mk-careers-intake', evt, requestId, ms: now() - started, ...extra }))

    try {
      const url = new URL(req.url || '/api/intake', 'http://localhost')
      const isHealth = req.method === 'GET' && /\/health$/.test(url.pathname)

      if (isHealth) {
        const storage = store ? await store.health().catch(() => ({ ok: false })) : { ok: false }
        const healthy = Boolean(storage.ok)
        log('health', { storage: healthy ? 'ready' : 'unavailable' })
        return json(res, healthy ? 200 : 503, {
          ok: healthy,
          service: 'mk-careers-intake',
          version: '1.0.0',
          storage: healthy ? 'ready' : 'unavailable',
          storage_kind: store?.kind || 'none',
          direct_upload: true,
          email: emailConfigured ? 'configured' : 'pending',
        })
      }

      if (req.method !== 'POST') {
        return json(res, 405, { ok: false, error: 'method not allowed' })
      }

      const payload = parseBody(req)
      if (!payload || Array.isArray(payload)) {
        return json(res, 400, { ok: false, error: 'request body must be a JSON object' })
      }

      // ---- direct-to-private-storage upload authorization (for files over the inline limit)
      if (payload.action === 'upload-url') {
        const filename = clean(payload.filename, 160)
        const ext = extFor(filename)
        const size = Number(payload.size)
        if (!ext) return json(res, 400, { ok: false, error: 'A PDF or DOCX résumé is required.' })
        if (!Number.isFinite(size) || size <= 0) return json(res, 400, { ok: false, error: 'File size is missing.' })
        if (size > 5 * 1024 * 1024) return json(res, 413, { ok: false, error: 'That file is larger than 5 MB. Please upload a smaller PDF or DOCX.' })
        if (!store) return json(res, 503, { ok: false, error: 'Registration storage is not configured.' })
        const grant = await store.presignUpload(ext)
        log('upload-url', { ext, size })
        return json(res, 200, {
          ok: true,
          pathname: grant.pathname,
          upload_url: grant.uploadUrl,
          expires_at: grant.expires_at,
          content_type: grant.contentType || (ext === 'pdf' ? 'application/pdf' : 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
          max_bytes: 5 * 1024 * 1024,
        })
      }

      // ---- rate limit (per IP, per warm instance)
      const ip = clientIp(req)
      if (!rateOk(ip, now())) {
        log('rate_limited')
        return json(res, 429, { ok: false, error: 'Too many registration attempts from this connection. Please try again later.' })
      }

      const { clean: data, errors } = validateSubmission(payload)
      if (Object.keys(errors).length) {
        log('validation_failed', { fields: Object.keys(errors) })
        return json(res, 400, { ok: false, error: 'Some details need attention.', fields: errors })
      }

      if (!store) {
        log('no_store')
        return json(res, 503, { ok: false, error: 'Registration is temporarily unavailable. Please email us and we will register you by hand.' })
      }

      // ---- server-side verification of a direct upload before accepting the registration
      if (data.resume_pathname) {
        const check = await store.verifyUpload(data.resume_pathname, data.resume_ext)
        if (!check.ok) {
          log('upload_invalid', { reason: check.error })
          return json(res, 400, { ok: false, error: check.error, fields: { resume: check.error } })
        }
      }

      const result = await store.createIntake(data, {
        userAgent: clean(req.headers['user-agent'], 200),
        source: 'website',
      })

      if (!result.ok) {
        log('duplicate', { kind: result.duplicate })
        return json(res, 409, {
          ok: false,
          duplicate: true,
          reference: result.reference,
          error:
            result.duplicate === 'email'
              ? 'A registration already exists for this email address.'
              : 'This registration was already received.',
        })
      }

      // ---- confirmation email (best effort; the registration is already durable)
      let emailResult = { status: 'pending', provider: 'resend', reason: 'email_not_configured' }
      try {
        emailResult = await sendEmail(result.record, env)
      } catch (error) {
        emailResult = { status: 'failed', provider: 'resend', reason: String(error?.name || 'error') }
      }
      const emailConfirmation = { ...emailResult, at: new Date().toISOString(), attempts: 1 }
      try {
        await store.update(result.reference, { email_confirmation: emailConfirmation }, { type: 'email', detail: `confirmation ${emailResult.status}` }, 'system')
      } catch {
        /* the registration is stored; email state can be recovered by the operator */
      }

      log('created', { reference: result.reference, email: emailResult.status })
      return json(res, 201, {
        ok: true,
        reference: result.reference,
        email: { status: emailResult.status },
      })
    } catch (error) {
      console.error(JSON.stringify({ svc: 'mk-careers-intake', evt: 'error', requestId, error: String(error?.name || error).slice(0, 120), message: String(error?.message || '').slice(0, 200) }))
      // Never report success when persistence or an unexpected step failed.
      return json(res, 503, {
        ok: false,
        error: 'We could not save your registration right now. Nothing was sent — please try again in a moment.',
      })
    }
  }
}

export function constantTimeEquals(a, b) {
  const bufA = Buffer.from(String(a))
  const bufB = Buffer.from(String(b))
  if (bufA.length !== bufB.length) return false
  return timingSafeEqual(bufA, bufB)
}
