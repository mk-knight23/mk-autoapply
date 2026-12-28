// Shared, dependency-free logic for the MK Careers intake API (Node serverless functions).
// Every rule here mirrors the local intake server (scripts/careers/intake_server.py) so a
// registration accepted in production would also be accepted locally and vice versa.

import { createHash, randomInt } from 'node:crypto'

export const MAX_RESUME_BYTES = 5 * 1024 * 1024
export const MAX_UPLOAD_BODY_BYTES = 2.5 * 1024 * 1024 // base64 inline path (Vercel body limit ~4.5 MB)
export const REF_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
export const WORK_ARRANGEMENTS = ['Remote', 'Hybrid', 'On-site', 'Flexible']
export const CONSENT_VERSION_DEFAULT = 'privacy-2026-12-28'

// Registration review lifecycle (operator inbox tabs).
export const STATUSES = [
  'new',
  'under_review',
  'shortlisted',
  'waitlist',
  'missing_info',
  'authorization_pending',
  'ready_for_import',
  'imported',
  'closed',
]
export const STATUS_LABELS = {
  new: 'New registrations',
  under_review: 'Under review',
  shortlisted: 'Shortlisted',
  waitlist: 'Waiting list',
  missing_info: 'Missing information',
  authorization_pending: 'Authorization pending',
  ready_for_import: 'Ready for import',
  imported: 'Imported',
  closed: 'Closed',
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/
const SUBMISSION_ID_RE = /^[A-Za-z0-9_-]{8,80}$/
const EMAIL_SIMPLE_RE = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/

export function clean(value, limit = 200) {
  return String(value ?? '').replace(/\s+/g, ' ').trim().slice(0, limit)
}

export function newReference() {
  let out = 'MK-C-'
  for (let i = 0; i < 6; i += 1) out += REF_ALPHABET[randomInt(0, REF_ALPHABET.length)]
  return out
}

export function sha256(text) {
  return createHash('sha256').update(String(text)).digest('hex')
}

export function isValidEmail(value) {
  return EMAIL_RE.test(value) && EMAIL_SIMPLE_RE.test(value)
}

export function hasPdfMagic(buffer) {
  return Buffer.isBuffer(buffer) && buffer.subarray(0, 5).toString('latin1') === '%PDF-'
}

export function hasDocxMagic(buffer) {
  return Buffer.isBuffer(buffer) && buffer.length > 4 && buffer[0] === 0x50 && buffer[1] === 0x4b && buffer[2] === 0x03 && buffer[3] === 0x04
}

/**
 * Validate and normalise an intake payload.
 * @returns {{ clean: object, errors: Record<string,string> }}
 */
export function validateSubmission(payload) {
  const errors = {}
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
    return { clean: {}, errors: { _: 'payload must be a JSON object' } }
  }

  const submissionId = clean(payload.submission_id, 80)
  if (!SUBMISSION_ID_RE.test(submissionId)) errors.submission_id = 'missing or malformed submission id'

  const fullName = clean(payload.full_name, 120)
  if (fullName.length < 2) errors.full_name = 'full name is required'

  const email = clean(payload.email, 200)
  if (!isValidEmail(email)) errors.email = 'a valid email address is required'

  const phone = clean(payload.phone, 40)
  const digits = phone.replace(/\D/g, '')
  if (digits.length < 7 || digits.length > 15) errors.phone = 'phone number with country code is required'

  const city = clean(payload.city, 80)
  const country = clean(payload.country, 80)
  if (city.length < 2) errors.city = 'city is required'
  if (country.length < 2) errors.country = 'country is required'

  const employmentStatus = clean(payload.employment_status, 60)
  if (!employmentStatus) errors.employment_status = 'current situation is required'

  const yearsRaw = payload.years_experience
  const years = typeof yearsRaw === 'number' ? yearsRaw : Number(yearsRaw)
  if (yearsRaw === '' || yearsRaw === null || yearsRaw === undefined || Number.isNaN(years)) {
    errors.years_experience = 'years of experience must be a number'
  } else if (years < 0 || years > 50) {
    errors.years_experience = 'years of experience must be between 0 and 50'
  }

  const desiredRoles = clean(payload.desired_roles, 200)
  if (desiredRoles.length < 2) errors.desired_roles = 'desired roles are required'

  const workArrangement = clean(payload.work_arrangement, 20)
  if (!WORK_ARRANGEMENTS.includes(workArrangement)) {
    errors.work_arrangement = 'work arrangement must be Remote, Hybrid, On-site or Flexible'
  }

  for (const key of ['linkedin', 'github', 'portfolio']) {
    const val = clean(payload[key], 300)
    if (val && !/^https?:\/\/[^\s]+$/i.test(val)) errors[key] = `${key} must be a full http(s) link`
  }

  if (payload.consent !== true) errors.consent = 'explicit consent is required to register'

  // Résumé: either inline base64 or a direct-upload reference (pathname) — exactly one.
  const resume = payload.resume && typeof payload.resume === 'object' ? payload.resume : {}
  const filename = clean(resume.filename, 160)
  let ext = ''
  if (filename.toLowerCase().endsWith('.pdf')) ext = 'pdf'
  else if (filename.toLowerCase().endsWith('.docx')) ext = 'docx'
  if (!ext) errors.resume = 'a PDF or DOCX résumé is required'

  let resumeBytes = null
  let uploadPathname = ''
  if (ext && typeof resume.base64 === 'string' && resume.base64.length > 0) {
    if (resume.base64.length > Math.ceil((MAX_UPLOAD_BODY_BYTES * 4) / 3) + 64) {
      errors.resume = 'résumé is too large for inline upload — use the direct upload step'
    } else {
      try {
        resumeBytes = Buffer.from(resume.base64, 'base64')
      } catch {
        errors.resume = 'résumé upload could not be read'
      }
      if (resumeBytes) {
        if (resumeBytes.length > MAX_RESUME_BYTES) errors.resume = 'résumé must be 5 MB or smaller'
        else if (resumeBytes.length === 0) errors.resume = 'résumé file is empty'
        else if (ext === 'pdf' && !hasPdfMagic(resumeBytes)) errors.resume = 'that file is not a valid PDF'
        else if (ext === 'docx' && !hasDocxMagic(resumeBytes)) errors.resume = 'that file is not a valid DOCX'
      }
    }
  } else if (ext && typeof resume.pathname === 'string' && resume.pathname.length > 0) {
    uploadPathname = clean(resume.pathname, 300)
    if (!/^intake\/v1\/uploads\/[A-Za-z0-9-]{8,64}\.(pdf|docx)$/.test(uploadPathname)) {
      errors.resume = 'résumé upload reference is not valid'
    } else if (!uploadPathname.toLowerCase().endsWith('.' + ext)) {
      errors.resume = 'résumé upload reference does not match the file type'
    }
  } else if (ext) {
    errors.resume = 'a PDF or DOCX résumé is required'
  }

  const cleanData = {
    submission_id: submissionId,
    full_name: fullName,
    email,
    email_norm: email.toLowerCase(),
    phone,
    city,
    country,
    employment_status: employmentStatus,
    years_experience: years,
    current_role: clean(payload.current_role, 120),
    desired_roles: desiredRoles,
    work_arrangement: workArrangement,
    linkedin: clean(payload.linkedin, 300),
    github: clean(payload.github, 300),
    portfolio: clean(payload.portfolio, 300),
    consent: payload.consent === true,
    consent_version: clean(payload.consent_version, 60) || CONSENT_VERSION_DEFAULT,
    resume_filename: filename,
    resume_ext: ext,
    resume_bytes: resumeBytes,
    resume_pathname: uploadPathname,
  }
  return { clean: cleanData, errors }
}

export function emailMarkerPath(emailNorm) {
  return `intake/v1/idx/email/${sha256(String(emailNorm || '').toLowerCase())}.json`
}

export function submissionMarkerPath(submissionId) {
  return `intake/v1/idx/submission/${sha256(submissionId)}.json`
}

/** Marker pathnames used for idempotency (submission id) and duplicate-email detection. */
export function markerPaths(cleanData) {
  return {
    submission: `intake/v1/idx/submission/${sha256(cleanData.submission_id)}.json`,
    email: `intake/v1/idx/email/${sha256(cleanData.email_norm)}.json`,
  }
}

export function recordPath(reference) {
  return `intake/v1/records/${reference}.json`
}

export function outcomePath(reference) {
  return `intake/v1/outcomes/${reference}.json`
}

export function resumePathFor(reference, ext) {
  const rand = sha256(`${reference}-${Date.now()}-${Math.random()}`).slice(0, 8)
  return `intake/v1/resumes/${reference}/${rand}.${ext}`
}

export function uploadPathFor(ext) {
  const rand = sha256(`${Date.now()}-${Math.random()}-${Math.random()}`).slice(0, 32)
  return `intake/v1/uploads/${rand}.${ext}`
}

export const OUTCOME_FIELDS = [
  'registration_date',
  'onboarding_date',
  'campaign_start_date',
  'applications_submitted',
  'recruiter_responses',
  'interviews_scheduled',
  'interviews_completed',
  'offers_received',
  'offer_accepted',
  'joining_completed',
  'candidate_feedback',
  'referral_source',
]

export function normaliseOutcome(input) {
  const out = {}
  for (const field of OUTCOME_FIELDS) {
    const raw = input?.[field]
    if (raw === undefined || raw === null) continue
    if (['applications_submitted', 'recruiter_responses', 'interviews_scheduled', 'interviews_completed', 'offers_received'].includes(field)) {
      const n = Number(raw)
      out[field] = Number.isFinite(n) && n >= 0 ? Math.round(n) : 0
    } else if (['offer_accepted', 'joining_completed'].includes(field)) {
      out[field] = Boolean(raw)
    } else {
      out[field] = clean(raw, 300)
    }
  }
  out.updated_at = new Date().toISOString()
  return out
}
