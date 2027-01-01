// Unit tests for the production intake + operator API handlers (node --test).
// Run: cd careers-web && node --test server/tests/

import test from 'node:test'
import assert from 'node:assert/strict'

import { validateSubmission } from '../lib/core.js'
import { createMemoryStore } from '../lib/memorystore.js'
import { createIntakeHandler, resetRateLimit } from '../lib/intake-handler.js'
import { createOperatorHandler } from '../lib/operator-handler.js'

const PDF = Buffer.concat([Buffer.from('%PDF-1.4\n'), Buffer.from('demo resume body\n'), Buffer.from('%%EOF\n')])
const DOCX = Buffer.concat([Buffer.from([0x50, 0x4b, 0x03, 0x04]), Buffer.from('demo docx payload')])

function payload(over = {}) {
  return {
    submission_id: 'sub-0001-abcdef',
    full_name: 'Asha Demo',
    email: 'asha.demo@example.com',
    phone: '+91 98765 43210',
    city: 'Pune',
    country: 'India',
    employment_status: 'Employed',
    years_experience: 5,
    current_role: 'Software Engineer',
    desired_roles: 'AI Engineer, Backend Engineer',
    work_arrangement: 'Remote',
    linkedin: 'https://www.linkedin.com/in/asha-demo',
    github: '',
    portfolio: '',
    consent: true,
    consent_version: 'privacy-2026-12-28',
    resume: { filename: 'asha.pdf', content_type: 'application/pdf', size: PDF.length, base64: PDF.toString('base64') },
    ...over,
  }
}

function mockRes() {
  const res = {
    statusCode: 200,
    headers: {},
    body: '',
    setHeader(k, v) { this.headers[k.toLowerCase()] = v },
    getHeader(k) { return this.headers[k.toLowerCase()] },
    end(chunk) { if (chunk !== undefined) this.body += chunk },
    json() { return JSON.parse(this.body) },
  }
  return res
}

async function call(handler, { method = 'POST', url = '/api/intake', body, headers = {} } = {}) {
  const req = { method, url, headers, body, socket: { remoteAddress: '203.0.113.5' } }
  const res = mockRes()
  await handler(req, res)
  return res
}

function makeStack(env = {}) {
  const store = createMemoryStore()
  const handler = createIntakeHandler({ store, env })
  const op = createOperatorHandler({ store, env: { CAREERS_OPERATOR_TOKEN: 'ops-secret-token', ...env } })
  return { store, handler, op }
}

test('validation rejects bad email, missing consent and out-of-range experience', () => {
  const { errors } = validateSubmission(payload({ email: 'nope', consent: false, years_experience: 99 }))
  assert.ok(errors.email)
  assert.ok(errors.consent)
  assert.ok(errors.years_experience)
})

test('validation rejects non-PDF magic bytes and accepts DOCX', () => {
  const fake = { filename: 'cv.pdf', base64: Buffer.from('not a pdf').toString('base64') }
  assert.ok(validateSubmission(payload({ resume: fake })).errors.resume)
  const docx = { filename: 'cv.docx', base64: DOCX.toString('base64') }
  const { errors, clean } = validateSubmission(payload({ resume: docx }))
  assert.deepEqual(errors, {})
  assert.equal(clean.resume_ext, 'docx')
})

test('health returns 200 on GET and HEAD with a store and 503 without one', async () => {
  const { handler, op } = makeStack()
  const res = await call(handler, { method: 'GET', url: '/api/intake/health' })
  assert.equal(res.statusCode, 200)
  assert.equal(res.json().ok, true)
  assert.equal(res.json().storage, 'ready')
  assert.equal(res.json().direct_upload, true)

  const headRes = await call(handler, { method: 'HEAD', url: '/api/intake/health' })
  assert.equal(headRes.statusCode, 200)
  assert.equal(headRes.body, '')

  const opHead = await call(op, { method: 'HEAD', url: '/api/operator?action=health' })
  assert.equal(opHead.statusCode, 200)
  assert.equal(opHead.body, '')

  const noStore = createIntakeHandler({ store: null, env: {} })
  const res2 = await call(noStore, { method: 'GET', url: '/api/intake/health' })
  assert.equal(res2.statusCode, 503)
  assert.equal(res2.json().ok, false)
})

test('POST /api/intake stores a record + private resume, then rejects duplicates', async () => {
  resetRateLimit()
  const { handler, store } = makeStack()
  const r1 = await call(handler, { body: payload() })
  assert.equal(r1.statusCode, 201)
  const body1 = r1.json()
  assert.equal(body1.ok, true)
  assert.match(body1.reference, /^MK-C-[A-Z0-9]{6}$/)

  const record = await store.get(body1.reference)
  assert.equal(record.status, 'new')
  assert.equal(record.full_name, 'Asha Demo')
  assert.equal(record.resume.bytes, PDF.length)
  assert.ok(record.resume.pathname.startsWith(`intake/v1/resumes/${body1.reference}/`))
  assert.equal(record.consent.granted, true)
  assert.equal(record.consent.version, 'privacy-2026-12-28')
  const resume = await store.getResumeBytes(body1.reference)
  assert.equal(resume.bytes.toString('latin1').slice(0, 5), '%PDF-')

  // same submission id → duplicate_submission, no public reference leak, still one record
  const r2 = await call(handler, { body: payload() })
  assert.equal(r2.statusCode, 409)
  assert.equal(r2.json().reference, undefined)
  assert.equal(r2.json().duplicate, true)
  assert.equal((await store.list({})).length, 1)

  // new submission id, same email → duplicate_email
  const r3 = await call(handler, { body: payload({ submission_id: 'sub-0002-abcdef' }) })
  assert.equal(r3.statusCode, 409)
  assert.equal(r3.json().reference, undefined)
  assert.equal((await store.list({})).length, 1)
})

test('validation failures return 400 with field errors and store nothing', async () => {
  resetRateLimit()
  const { handler, store } = makeStack()
  const res = await call(handler, { body: payload({ submission_id: 'sub-xyz-000001', email: 'bad', consent: false }) })
  assert.equal(res.statusCode, 400)
  assert.ok(res.json().fields.email)
  assert.ok(res.json().fields.consent)
  assert.equal((await store.list({})).length, 0)
})

test('storage failure returns 503, never success, and releases markers for retry', async () => {
  resetRateLimit()
  const store = createMemoryStore()
  const original = store.createIntake
  let fail = true
  store.createIntake = async (...args) => {
    if (fail) {
      fail = false
      throw new Error('storage_unavailable')
    }
    return original.apply(store, args)
  }
  const handler = createIntakeHandler({ store, env: {} })
  const r1 = await call(handler, { body: payload() })
  assert.equal(r1.statusCode, 503)
  assert.equal(r1.json().ok, false)
  assert.equal((await store.list({})).length, 0)
  // retry with the same payload succeeds (markers were released — this fake throws before claiming)
  const r2 = await call(handler, { body: payload() })
  assert.equal(r2.statusCode, 201)
})

test('direct upload: presign → upload → metadata POST, wrong file rejected', async () => {
  resetRateLimit()
  const { handler, store } = makeStack()
  const grant = await call(handler, { body: { action: 'upload-url', filename: 'cv.pdf', size: PDF.length } })
  assert.equal(grant.statusCode, 200)
  const g = grant.json()
  assert.match(g.pathname, /^intake\/v1\/uploads\/[a-f0-9]{32}\.pdf$/)
  assert.ok(g.upload_url)

  const tooBig = await call(handler, { body: { action: 'upload-url', filename: 'cv.pdf', size: 6 * 1024 * 1024 } })
  assert.equal(tooBig.statusCode, 413)

  // simulate a bad upload (wrong magic bytes) → rejected server-side
  store.putUpload(g.pathname, Buffer.from('definitely not a pdf'))
  const bad = await call(handler, {
    body: payload({ submission_id: 'sub-big-000001', resume: { filename: 'cv.pdf', pathname: g.pathname } }),
  })
  assert.equal(bad.statusCode, 400)
  assert.ok(bad.json().fields.resume)

  // good upload → accepted
  const grant2 = await call(handler, { body: { action: 'upload-url', filename: 'cv.pdf', size: PDF.length } })
  const g2 = grant2.json()
  store.putUpload(g2.pathname, PDF)
  const ok = await call(handler, {
    body: payload({ submission_id: 'sub-big-000002', email: 'big.file@example.com', resume: { filename: 'cv.pdf', pathname: g2.pathname } }),
  })
  assert.equal(ok.statusCode, 201)
  const record = await store.get(ok.json().reference)
  assert.equal(record.resume.pathname, g2.pathname)
})

test('rate limit returns 429 after 20 submissions from one IP', async () => {
  resetRateLimit()
  const { handler } = makeStack()
  for (let i = 0; i < 20; i += 1) {
    const res = await call(handler, { body: payload({ submission_id: `sub-rate-${String(i).padStart(4, '0')}`, email: `rate${i}@example.com` }) })
    assert.equal(res.statusCode, 201, `submission ${i} should succeed`)
  }
  const limited = await call(handler, { body: payload({ submission_id: 'sub-rate-final1', email: 'late@example.com' }) })
  assert.equal(limited.statusCode, 429)
})

test('confirmation email: recorded as pending without provider, sent with a mock provider', async () => {
  resetRateLimit()
  const { handler, store } = makeStack()
  const r = await call(handler, { body: payload() })
  const rec = await store.get(r.json().reference)
  assert.equal(rec.email_confirmation.status, 'pending')
  assert.equal(rec.email_confirmation.reason, 'email_not_configured')

  let sent = null
  const fakeFetch = async (url, init) => {
    sent = { url, body: JSON.parse(init.body) }
    return { ok: true, status: 200, json: async () => ({ id: 'email_123' }) }
  }
  const sentHandler = createIntakeHandler({
    store,
    env: { RESEND_API_KEY: 're_test', EMAIL_FROM: 'Careers <hello@mkazi.live>' },
    sendEmail: (record, env) => import('../lib/email.js').then((m) => m.sendConfirmationEmail(record, env, fakeFetch)),
  })
  const r2 = await call(sentHandler, { body: payload({ submission_id: 'sub-mail-000001', email: 'mail.test@example.com' }) })
  assert.equal(r2.statusCode, 201)
  assert.equal(r2.json().email.status, 'sent')
  const rec2 = await store.get(r2.json().reference)
  assert.equal(rec2.email_confirmation.status, 'sent')
  assert.ok(sent && sent.url === 'https://api.resend.com/emails')
  assert.ok(sent.body.subject.includes(r2.json().reference))
  assert.ok(!JSON.stringify(sent.body).includes('base64'))
})

test('operator API: auth, list, status, notes, outcome, resume redirect, delete', async () => {
  resetRateLimit()
  const env = { CAREERS_OPERATOR_TOKEN: 'ops-secret-token' }
  const { handler, op, store } = makeStack(env)
  const created = await call(handler, { body: payload() })
  const ref = created.json().reference

  // unauthenticated
  const unauth = await call(op, { method: 'GET', url: '/api/operator?action=list' })
  assert.equal(unauth.statusCode, 401)
  const session = await call(op, { method: 'GET', url: '/api/operator?action=session' })
  assert.equal(session.json().authed, false)

  // wrong token
  const badLogin = await call(op, { method: 'POST', url: '/api/operator', body: { action: 'session', token: 'nope' } })
  assert.equal(badLogin.statusCode, 401)

  // login sets HttpOnly cookie
  const login = await call(op, { method: 'POST', url: '/api/operator', body: { action: 'session', token: 'ops-secret-token' } })
  assert.equal(login.statusCode, 200)
  const cookie = String(login.headers['set-cookie'] || '')
  assert.ok(cookie.includes('mk_ops='))
  assert.ok(cookie.toLowerCase().includes('httponly'))
  assert.ok(cookie.toLowerCase().includes('samesite=strict'))
  const cookieHeader = cookie.split(';')[0]

  // session check
  const sess2 = await call(op, { method: 'GET', url: '/api/operator?action=session', headers: { cookie: cookieHeader } })
  assert.equal(sess2.json().authed, true)

  // list with cookie
  const list = await call(op, { method: 'GET', url: '/api/operator?action=list', headers: { cookie: cookieHeader } })
  assert.equal(list.statusCode, 200)
  assert.equal(list.json().items.length, 1)
  assert.equal(list.json().items[0].reference, ref)
  assert.equal(list.json().items[0].resume.pathname, undefined, 'storage pathname is not exposed')

  // list with bearer token
  const listBearer = await call(op, { method: 'GET', url: '/api/operator?action=list', headers: { authorization: 'Bearer ops-secret-token' } })
  assert.equal(listBearer.statusCode, 200)

  // status update + note
  const upd = await call(op, {
    method: 'POST', url: '/api/operator', headers: { cookie: cookieHeader },
    body: { action: 'status', reference: ref, status: 'shortlisted', note: 'strong profile' },
  })
  assert.equal(upd.statusCode, 200)
  assert.equal(upd.json().item.status, 'shortlisted')
  assert.equal(upd.json().item.operator_notes.length, 1)
  const badStatus = await call(op, {
    method: 'POST', url: '/api/operator', headers: { cookie: cookieHeader },
    body: { action: 'status', reference: ref, status: 'whatever' },
  })
  assert.equal(badStatus.statusCode, 400)

  // outcome tracker
  const out = await call(op, {
    method: 'POST', url: '/api/operator', headers: { cookie: cookieHeader },
    body: { action: 'outcome', reference: ref, outcome: { applications_submitted: 4, interviews_scheduled: 1, joining_completed: false, referral_source: 'linkedin' } },
  })
  assert.equal(out.json().outcome.applications_submitted, 4)
  assert.equal(out.json().outcome.joining_completed, false)

  // resume → 302 with a short-lived URL that contains no operator token
  const res = await call(op, { method: 'GET', url: `/api/operator?action=resume&reference=${ref}`, headers: { cookie: cookieHeader } })
  assert.equal(res.statusCode, 302)
  assert.ok(res.headers.location.startsWith('memory://resume/'))
  assert.ok(!res.headers.location.includes('ops-secret-token'))

  // imported requires a candidate id
  const impBad = await call(op, {
    method: 'POST', url: '/api/operator', headers: { cookie: cookieHeader },
    body: { action: 'imported', reference: ref, candidate_id: 'nope' },
  })
  assert.equal(impBad.statusCode, 400)
  const imp = await call(op, {
    method: 'POST', url: '/api/operator', headers: { cookie: cookieHeader },
    body: { action: 'imported', reference: ref, candidate_id: 'MK-0004' },
  })
  assert.equal(imp.json().item.status, 'imported')
  assert.equal(imp.json().item.import.candidate_id, 'MK-0004')

  // delete requires confirm
  const delBad = await call(op, { method: 'POST', url: '/api/operator', headers: { cookie: cookieHeader }, body: { action: 'delete', reference: ref } })
  assert.equal(delBad.statusCode, 400)
  const del = await call(op, { method: 'POST', url: '/api/operator', headers: { cookie: cookieHeader }, body: { action: 'delete', reference: ref, confirm: 'yes' } })
  assert.equal(del.statusCode, 200)
  assert.equal(await store.get(ref), null)
})

test('operator API refuses to run without an operator token', async () => {
  const store = createMemoryStore()
  const op = createOperatorHandler({ store, env: {} })
  const res = await call(op, { method: 'GET', url: '/api/operator?action=list' })
  assert.equal(res.statusCode, 503)
})

test('cross-candidate isolation: the public API never exposes another candidate record', async () => {
  resetRateLimit()
  const { handler, store } = makeStack()
  const a = await call(handler, { body: payload({ submission_id: 'sub-iso-000001', email: 'a@example.com' }) })
  const b = await call(handler, { body: payload({ submission_id: 'sub-iso-000002', email: 'b@example.com', full_name: 'Beta Person' }) })
  const recA = await store.get(a.json().reference)
  const recB = await store.get(b.json().reference)
  assert.notEqual(recA.reference, recB.reference)
  assert.equal(recA.email, 'a@example.com')
  assert.equal(recB.email, 'b@example.com')
  // public GET on the intake endpoint never returns records
  const pub = await call(handler, { method: 'GET', url: `/api/intake?reference=${a.json().reference}` })
  assert.equal(pub.statusCode, 405)
})

const contact = {
  action: 'contact', name: 'Test', email: 'test@example.org', message: 'What is the review process?',
  submission_id: '177ad58e-b36c-4c26-a309-89a4d3e968b1',
}

test('contact is durable, idempotent and private to the operator', async () => {
  resetRateLimit()
  const { handler, store, op } = makeStack()
  const req = { method: 'GET', url: '/api/operator?action=contacts' }
  const r = await call(handler, { body: contact })
  assert.equal(r.statusCode, 201)
  assert.deepEqual(r.json(), { ok: true, saved: true })
  await call(handler, { body: contact })
  assert.equal((await store.list()).length, 0)
  assert.equal((await call(op, req)).statusCode, 401)
  const inbox = await call(op, { ...req, headers: { authorization: 'Bearer ops-secret-token' } })
  assert.equal(inbox.json().items.length, 1)
  assert.equal(inbox.json().items[0].message, contact.message)
  assert.equal(inbox.headers['cache-control'], 'no-store')
})

test('contact rejects invalid submissions and never acknowledges failed storage', async () => {
  resetRateLimit()
  const { handler, store } = makeStack()
  for (const bad of [{ message: ' ' }, { message: 'a'.repeat(3001) }, { name: [] }, { email: 'not-email' }]) {
    assert.equal((await call(handler, { body: { ...contact, ...bad } })).statusCode, 400)
  }
  store.saveContact = async () => { throw new Error('offline') }
  const result = await call(handler, { body: contact })
  assert.equal(result.statusCode, 503)
  assert.equal(result.json().ok, false)
})

test('registration status is scoped, expires, and never contains private notes or contact details', async () => {
  resetRateLimit()
  const { store, op } = makeStack()
  let time = Date.now()
  const handler = createIntakeHandler({ store, env: {}, now: () => time })
  const a = await call(handler, { body: payload() })
  const b = await call(handler, { body: payload({ email: 'b@example.org', submission_id: '1234567890' }) })
  const ref = a.json().reference
  const cookie = a.headers['set-cookie'].split(';')[0]
  assert.match(a.headers['set-cookie'], /Secure; HttpOnly; SameSite=Strict/)
  const req = { method: 'GET', url: '/api/intake?action=status&reference=' + ref }
  assert.equal((await call(handler, req)).statusCode, 401)
  const altered = cookie.replace(ref, b.json().reference)
  assert.equal((await call(handler, { ...req, headers: { cookie: altered } })).statusCode, 401)
  await store.putOutcome(ref, { applications_submitted: 19, candidate_feedback: 'internal' })
  const result = await call(handler, { ...req, headers: { cookie } })
  assert.equal(result.json().reference, ref)
  assert.deepEqual(result.json().totals, { applications_submitted: 19 })
  assert.doesNotMatch(result.body, /example.com|internal|digest|operator_notes|asha.pdf/)
  const registrations = await call(op, { method: 'GET', url: '/api/operator?action=list', headers: { authorization: 'Bearer ops-secret-token' } })
  assert.equal(registrations.statusCode, 200)
  assert.doesNotMatch(registrations.body, /digest/)
  time += 8 * 86400 * 1000
  assert.equal((await call(handler, { ...req, headers: { cookie } })).statusCode, 401)
})
