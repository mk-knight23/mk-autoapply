// In-memory implementation of the intake store contract, used by the unit tests and by
// `vercel dev` fallback when no Blob token is configured. Mirrors blobstore.js semantics:
// atomic marker claims (allowOverwrite:false), complete flag, history, outcomes, presigned
// upload verification.

import {
  MAX_RESUME_BYTES,
  emailMarkerPath,
  hasDocxMagic,
  hasPdfMagic,
  markerPaths,
  newReference,
  normaliseOutcome,
  submissionMarkerPath,
  uploadPathFor,
  resumePathFor,
} from './core.js'

export function createMemoryStore() {
  const messages = new Map()
  const records = new Map() // ref -> record
  const blobs = new Map() // pathname -> { bytes, contentType, uploadedAt }
  const markers = new Map() // pathname -> { reference }

  const store = {
    kind: 'memory',

    async saveContact(record) {
      if (!messages.has(record.reference)) messages.set(record.reference, record)
    },

    async contacts() {
      return { items: [...messages.values()], cursor: null }
    },

    async createIntake(cleanData, { userAgent = '', source = 'website' } = {}) {
      const reference = newReference()
      const now = new Date().toISOString()
      const paths = markerPaths(cleanData)

      if (markers.has(paths.submission)) {
        return { ok: false, duplicate: 'submission', reference: markers.get(paths.submission).reference }
      }
      markers.set(paths.submission, { reference })
      if (markers.has(paths.email)) {
        const existing = markers.get(paths.email).reference
        markers.delete(paths.submission)
        return { ok: false, duplicate: 'email', reference: existing }
      }
      markers.set(paths.email, { reference })

      let resumePathname = cleanData.resume_pathname || ''
      let resumeBytes = 0
      try {
        if (cleanData.resume_bytes) {
          resumePathname = resumePathFor(reference, cleanData.resume_ext)
          blobs.set(resumePathname, { bytes: cleanData.resume_bytes, contentType: cleanData.resume_ext === 'pdf' ? 'application/pdf' : 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', uploadedAt: now })
          resumeBytes = cleanData.resume_bytes.length
        } else if (blobs.has(resumePathname)) {
          resumeBytes = blobs.get(resumePathname).bytes.length
        } else {
          throw new Error('resume missing')
        }
        const record = {
          reference,
          version: 1,
          status: 'new',
          complete: true,
          created_at: now,
          updated_at: now,
          source,
          receipt: cleanData.receipt,
          full_name: cleanData.full_name,
          email: cleanData.email,
          phone: cleanData.phone,
          city: cleanData.city,
          country: cleanData.country,
          employment_status: cleanData.employment_status,
          years_experience: cleanData.years_experience,
          current_role: cleanData.current_role,
          desired_roles: cleanData.desired_roles,
          work_arrangement: cleanData.work_arrangement,
          linkedin: cleanData.linkedin,
          github: cleanData.github,
          portfolio: cleanData.portfolio,
          consent: { granted: true, version: cleanData.consent_version, at: now, text_version: cleanData.consent_version },
          resume: {
            filename: cleanData.resume_filename,
            ext: cleanData.resume_ext,
            bytes: resumeBytes,
            content_type: cleanData.resume_ext === 'pdf' ? 'application/pdf' : 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            pathname: resumePathname,
          },
          email_confirmation: { status: 'queued', attempts: 0 },
          import: { state: 'not_imported', candidate_id: '', imported_at: '' },
          operator_notes: [],
          history: [{ at: now, event: 'received', detail: 'registration stored', actor: 'system' }],
          meta: { user_agent: String(userAgent).slice(0, 200) },
        }
        records.set(reference, record)
        return { ok: true, reference, record }
      } catch (error) {
        markers.delete(paths.submission)
        markers.delete(paths.email)
        throw error
      }
    },

    async get(reference) {
      if (!/^MK-C-[A-Z0-9]{6}$/.test(String(reference || ''))) return null
      return records.get(reference) || null
    },

    async list({ status = '' } = {}) {
      return [...records.values()]
        .filter((r) => r.complete !== false && (!status || r.status === status))
        .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))
    },

    async update(reference, patch, event = null, actor = 'operator') {
      const record = records.get(reference)
      if (!record) return null
      const now = new Date().toISOString()
      const next = { ...record, ...patch, updated_at: now }
      if (!Array.isArray(next.history)) next.history = []
      if (event) next.history.push({ at: now, event: event.type || 'update', detail: event.detail || '', actor })
      records.set(reference, next)
      return next
    },

    async getOutcome(reference) {
      return records.has(`outcome:${reference}`) ? records.get(`outcome:${reference}`) : null
    },

    async putOutcome(reference, input) {
      const clean = normaliseOutcome(input)
      const value = { reference, ...clean }
      records.set(`outcome:${reference}`, value)
      return value
    },

    async presignResume(reference, ttlSeconds = 60) {
      const record = records.get(reference)
      if (!record?.resume?.pathname) return null
      return {
        url: `memory://resume/${reference}?expires=${Date.now() + ttlSeconds * 1000}`,
        expires_at: new Date(Date.now() + ttlSeconds * 1000).toISOString(),
        filename: record.resume.filename,
      }
    },

    async getResumeBytes(reference) {
      const record = records.get(reference)
      if (!record?.resume?.pathname) return null
      const blob = blobs.get(record.resume.pathname)
      if (!blob) return null
      return { bytes: blob.bytes, content_type: record.resume.content_type, filename: record.resume.filename }
    },

    async presignUpload(ext) {
      const pathname = uploadPathFor(ext)
      return { pathname, uploadUrl: `memory://upload/${pathname}`, expires_at: new Date(Date.now() + 600000).toISOString(), ext }
    },

    // Test helper: simulate the browser PUT to a presigned URL.
    putUpload(pathname, bytes) {
      blobs.set(pathname, { bytes, contentType: pathname.endsWith('.pdf') ? 'application/pdf' : 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', uploadedAt: new Date().toISOString() })
    },

    async verifyUpload(pathname, ext) {
      const blob = blobs.get(pathname)
      if (!blob) return { ok: false, error: 'uploaded résumé was not found' }
      if (!blob.bytes.length) return { ok: false, error: 'uploaded résumé is empty' }
      if (blob.bytes.length > MAX_RESUME_BYTES) return { ok: false, error: 'résumé must be 5 MB or smaller' }
      if (ext === 'pdf' && !hasPdfMagic(blob.bytes)) return { ok: false, error: 'that file is not a valid PDF' }
      if (ext === 'docx' && !hasDocxMagic(blob.bytes)) return { ok: false, error: 'that file is not a valid DOCX' }
      return { ok: true, size: blob.bytes.length, contentType: blob.contentType }
    },

    async deleteIntake(reference) {
      const record = records.get(reference)
      if (!record) return false
      const emailMarker = emailMarkerPath(record.email)
      if (markers.get(emailMarker)?.reference === reference) markers.delete(emailMarker)
      if (record.resume?.pathname) blobs.delete(record.resume.pathname)
      records.delete(`outcome:${reference}`)
      records.delete(reference)
      return true
    },

    async cleanupOrphans({ olderThanHours = 24 } = {}) {
      const referenced = new Set([...records.values()].map((r) => r?.resume?.pathname).filter(Boolean))
      const cutoff = Date.now() - olderThanHours * 3600 * 1000
      let removed = 0
      for (const [pathname, blob] of [...blobs.entries()]) {
        if (!pathname.startsWith('intake/v1/uploads/') || referenced.has(pathname)) continue
        if (new Date(blob.uploadedAt || 0).getTime() < cutoff) {
          blobs.delete(pathname)
          removed += 1
        }
      }
      return { removed_uploads: removed }
    },

    async health() {
      return { ok: true }
    },

    // introspection for tests
    _dump() {
      return { records: [...records.values()], blobs: [...blobs.keys()], markers: [...markers.keys()] }
    },
  }
  return store
}

export { submissionMarkerPath }
