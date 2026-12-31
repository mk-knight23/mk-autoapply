// Durable production store for MK Careers intakes, backed by a private Vercel Blob store.
// One object layout:
//   intake/v1/records/<ref>.json          registration record (no résumé bytes)
//   intake/v1/resumes/<ref>/<rand>.<ext>  private résumé blob
//   intake/v1/uploads/<rand>.<ext>        direct-upload staging (validated then referenced)
//   intake/v1/idx/submission/<sha>.json   idempotency marker (allowOverwrite:false = atomic claim)
//   intake/v1/idx/email/<sha>.json        duplicate-email marker
//   intake/v1/outcomes/<ref>.json         operator outcome tracker
//
// Every write uses allowOverwrite:false unless it is an intentional update, so a duplicate
// submission cannot create a second record.

import { put, get, head, list, del, issueSignedToken, presignUrl } from '@vercel/blob'
import {
  MAX_RESUME_BYTES,
  emailMarkerPath,
  markerPaths,
  newReference,
  normaliseOutcome,
  outcomePath,
  recordPath,
  resumePathFor,
  uploadPathFor,
} from './core.js'

const JSON_CT = 'application/json'
const MIME_BY_EXT = {
  pdf: 'application/pdf',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
}

function opts(token) {
  return token ? { token } : {}
}

// @vercel/blob throws BlobError subclasses whose `name` is just "Error" — detect by
// constructor name and message so a duplicate marker is recognised as a 409, not a 503.
function isPrecondition(error) {
  if (!error) return false
  const msg = String(error.message || '')
  return (
    error.code === 'precondition_failed' ||
    error.constructor?.name === 'BlobPreconditionFailedError' ||
    /precondition/i.test(msg) ||
    /already exists/i.test(msg)
  )
}

function isNotFound(error) {
  if (!error) return false
  const msg = String(error.message || '')
  return (
    error.constructor?.name === 'BlobNotFoundError' ||
    error.code === 'not_found' ||
    error.statusCode === 404 ||
    /does not exist|could not be found|not found/i.test(msg)
  )
}

async function readStream(stream) {
  if (!stream) return Buffer.alloc(0)
  const chunks = []
  for await (const chunk of stream) chunks.push(Buffer.from(chunk))
  return Buffer.concat(chunks)
}

export function createBlobStore({ token } = {}) {
  const o = opts(token)

  async function putJson(pathname, obj, { overwrite, ifMatch } = {}) {
    const base = {
      access: 'private',
      addRandomSuffix: false,
      contentType: JSON_CT,
      // Mutable JSON objects must never be served from a CDN cache (default is 1 month).
      cacheControlMaxAge: 0,
      ...o,
    }
    if (ifMatch) {
      // Conditional write: only succeeds if the blob is still at this ETag (implies allowOverwrite).
      return put(pathname, JSON.stringify(obj), { ...base, ifMatch })
    }
    return put(pathname, JSON.stringify(obj), { ...base, allowOverwrite: Boolean(overwrite) })
  }

  async function readJson(pathname) {
    try {
      // useCache:false bypasses the CDN so a read after a write is always the latest record.
      const res = await get(pathname, { access: 'private', useCache: false, ...o })
      if (!res) return null
      const buf = await readStream(res.stream)
      if (!buf.length) return null
      return JSON.parse(buf.toString('utf8'))
    } catch (error) {
      if (isNotFound(error)) return null
      throw error
    }
  }

  async function delQuiet(pathnames) {
    try {
      await del(pathnames.filter(Boolean), o)
    } catch {
      /* best effort cleanup */
    }
  }

  const store = {
    kind: 'blob',

    async saveContact(record) {
      const path = 'intake/v1/contact/' + record.reference + '.json'
      try {
        await putJson(path, record)
      } catch (error) {
        if (!isPrecondition(error) || !(await readJson(path))) throw error
      }
    },

    async contacts(cursor) {
      const page = await list({ prefix: 'intake/v1/contact/', limit: 25, cursor, ...o })
      const items = await Promise.all(page.blobs.map((blob) => readJson(blob.pathname)))
      return { items: items.filter(Boolean), cursor: page.hasMore ? page.cursor : null }
    },

    async createIntake(cleanData, { userAgent = '', source = 'website' } = {}) {
      const reference = newReference()
      const markers = markerPaths(cleanData)
      const now = new Date().toISOString()

      // 1) idempotency marker for the client submission id
      try {
        await putJson(markers.submission, { reference, created_at: now }, { overwrite: false })
      } catch (error) {
        if (isPrecondition(error)) {
          const existing = await readJson(markers.submission)
          return { ok: false, duplicate: 'submission', reference: existing?.reference || '' }
        }
        throw error
      }

      // 2) duplicate-email marker (an active registration already exists for this address)
      try {
        await putJson(markers.email, { reference, created_at: now }, { overwrite: false })
      } catch (error) {
        if (isPrecondition(error)) {
          const existing = await readJson(markers.email)
          await delQuiet([markers.submission])
          return { ok: false, duplicate: 'email', reference: existing?.reference || '' }
        }
        await delQuiet([markers.submission])
        throw error
      }

      // 3) résumé + record. A failure here releases the markers so the candidate can retry.
      let resumePathname = cleanData.resume_pathname || ''
      let resumeBytes = 0
      let createdResume = false
      try {
        if (cleanData.resume_bytes) {
          resumePathname = resumePathFor(reference, cleanData.resume_ext)
          await put(resumePathname, cleanData.resume_bytes, {
            access: 'private',
            addRandomSuffix: false,
            allowOverwrite: false,
            contentType: MIME_BY_EXT[cleanData.resume_ext] || 'application/octet-stream',
            ...o,
          })
          resumeBytes = cleanData.resume_bytes.length
          createdResume = true
        } else if (resumePathname) {
          const meta = await head(resumePathname, o)
          resumeBytes = meta.size || 0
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
          consent: {
            granted: true,
            version: cleanData.consent_version,
            at: now,
            text_version: cleanData.consent_version,
          },
          resume: {
            filename: cleanData.resume_filename,
            ext: cleanData.resume_ext,
            bytes: resumeBytes,
            content_type: MIME_BY_EXT[cleanData.resume_ext] || 'application/octet-stream',
            pathname: resumePathname,
          },
          email_confirmation: { status: 'queued', attempts: 0 },
          import: { state: 'not_imported', candidate_id: '', imported_at: '' },
          operator_notes: [],
          history: [{ at: now, event: 'received', detail: 'registration stored', actor: 'system' }],
          meta: { user_agent: String(userAgent).slice(0, 200) },
        }
        await putJson(recordPath(reference), record, { overwrite: false })
        return { ok: true, reference, record }
      } catch (error) {
        await delQuiet([createdResume ? resumePathname : '', markers.submission, markers.email])
        throw error
      }
    },

    async get(reference) {
      if (!/^MK-C-[A-Z0-9]{6}$/.test(String(reference || ''))) return null
      return readJson(recordPath(reference))
    },

    async list({ status = '' } = {}) {
      let cursor
      const records = []
      for (let page = 0; page < 10; page += 1) {
        const res = await list({ prefix: 'intake/v1/records/', limit: 500, cursor, ...o })
        const names = (res.blobs || []).map((b) => b.pathname)
        // Read record objects in small parallel batches (bounded concurrency).
        for (let i = 0; i < names.length; i += 10) {
          const chunk = names.slice(i, i + 10)
          const loaded = await Promise.all(chunk.map((name) => readJson(name).catch(() => null)))
          for (const rec of loaded) {
            if (rec && rec.complete !== false && (!status || rec.status === status)) records.push(rec)
          }
        }
        if (!res.hasMore || !res.cursor) break
        cursor = res.cursor
      }
      records.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))
      return records
    },

    async update(reference, patch, event = null, actor = 'operator') {
      // Optimistic concurrency: read the fresh record + its ETag, then write with ifMatch.
      // A concurrent operator edit fails the precondition and is retried on fresh data, so
      // one update can never silently revert another (observed with cached reads before).
      for (let attempt = 0; attempt < 4; attempt += 1) {
        const record = await store.get(reference)
        if (!record) return null
        let meta = null
        try {
          meta = await head(recordPath(reference), { ...o, useCache: false })
        } catch {
          meta = null
        }
        const now = new Date().toISOString()
        const next = { ...record, ...patch, updated_at: now }
        if (!Array.isArray(next.history)) next.history = []
        if (event) next.history.push({ at: now, event: event.type || 'update', detail: event.detail || '', actor })
        if (next.history.length > 200) next.history = next.history.slice(-200)
        try {
          await putJson(recordPath(reference), next, meta?.etag ? { ifMatch: meta.etag } : { overwrite: true })
          return next
        } catch (error) {
          if (!isPrecondition(error) || attempt === 3) throw error
          await new Promise((resolve) => setTimeout(resolve, 60 * (attempt + 1)))
        }
      }
      return null
    },

    async getOutcome(reference) {
      return readJson(outcomePath(reference))
    },

    async putOutcome(reference, input) {
      const clean = normaliseOutcome(input)
      await putJson(outcomePath(reference), { reference, ...clean }, { overwrite: true })
      return { reference, ...clean }
    },

    async presignResume(reference, ttlSeconds = 60) {
      const record = await store.get(reference)
      if (!record?.resume?.pathname) return null
      const pathname = record.resume.pathname
      const validUntil = Date.now() + ttlSeconds * 1000
      const signed = await issueSignedToken({ pathname, operations: ['get'], validUntil, ...o })
      const { presignedUrl } = await presignUrl(signed, { operation: 'get', pathname, access: 'private', validUntil })
      return { url: presignedUrl, expires_at: new Date(validUntil).toISOString(), filename: record.resume.filename }
    },

    async getResumeBytes(reference) {
      const record = await store.get(reference)
      if (!record?.resume?.pathname) return null
      const res = await get(record.resume.pathname, { access: 'private', useCache: false, ...o })
      if (!res) return null
      const bytes = await readStream(res.stream)
      return { bytes, content_type: record.resume.content_type, filename: record.resume.filename }
    },

    async presignUpload(ext) {
      const pathname = uploadPathFor(ext)
      const validUntil = Date.now() + 10 * 60 * 1000
      const contentType = MIME_BY_EXT[ext] || 'application/octet-stream'
      const signed = await issueSignedToken({
        pathname,
        operations: ['put'],
        validUntil,
        allowedContentTypes: [contentType],
        maximumSizeInBytes: MAX_RESUME_BYTES,
        ...o,
      })
      const { presignedUrl } = await presignUrl(signed, {
        operation: 'put',
        pathname,
        access: 'private',
        validUntil,
        allowedContentTypes: [contentType],
        maximumSizeInBytes: MAX_RESUME_BYTES,
        addRandomSuffix: false,
        allowOverwrite: false,
      })
      return { pathname, uploadUrl: presignedUrl, expires_at: new Date(validUntil).toISOString(), contentType }
    },

    async verifyUpload(pathname, ext) {
      let meta
      try {
        meta = await head(pathname, o)
      } catch (error) {
        if (isNotFound(error)) return { ok: false, error: 'uploaded résumé was not found' }
        throw error
      }
      if (!meta || !meta.size) return { ok: false, error: 'uploaded résumé is empty' }
      if (meta.size > MAX_RESUME_BYTES) return { ok: false, error: 'résumé must be 5 MB or smaller' }
      const res = await get(pathname, { access: 'private', useCache: false, ...o })
      if (!res) return { ok: false, error: 'uploaded résumé was not found' }
      const bytes = await readStream(res.stream)
      const head5 = bytes.subarray(0, 5).toString('latin1')
      if (ext === 'pdf' && head5 !== '%PDF-') return { ok: false, error: 'that file is not a valid PDF' }
      if (ext === 'docx' && !(bytes[0] === 0x50 && bytes[1] === 0x4b && bytes[2] === 0x03 && bytes[3] === 0x04)) {
        return { ok: false, error: 'that file is not a valid DOCX' }
      }
      return { ok: true, size: meta.size, contentType: meta.contentType || MIME_BY_EXT[ext] }
    },

    async deleteIntake(reference) {
      const record = await store.get(reference)
      if (!record) return false
      // Release the duplicate-email marker only when it still points at this reference,
      // then remove the record, its résumé and the outcome object.
      const emailMarker = emailMarkerPath(record.email)
      const marker = await readJson(emailMarker)
      const cleanup = [recordPath(reference), record.resume?.pathname, outcomePath(reference)]
      if (marker && marker.reference === reference) cleanup.push(emailMarker)
      await delQuiet(cleanup)
      return true
    },

    async cleanupOrphans({ olderThanHours = 24 } = {}) {
      const cutoff = Date.now() - olderThanHours * 3600 * 1000
      const records = await store.list({})
      const referenced = new Set(records.map((r) => r?.resume?.pathname).filter(Boolean))
      let removedUploads = 0
      let cursor
      for (let page = 0; page < 10; page += 1) {
        const res = await list({ prefix: 'intake/v1/uploads/', limit: 500, cursor, ...o })
        for (const blob of res.blobs || []) {
          if (referenced.has(blob.pathname)) continue
          const ts = blob.uploadedAt ? new Date(blob.uploadedAt).getTime() : 0
          if (ts && ts < cutoff) {
            await delQuiet([blob.pathname])
            removedUploads += 1
          }
        }
        if (!res.hasMore || !res.cursor) break
        cursor = res.cursor
      }
      return { removed_uploads: removedUploads }
    },

    async health() {
      try {
        await list({ prefix: 'intake/v1/records/', limit: 1, ...o })
        return { ok: true }
      } catch (error) {
        return { ok: false, error: String(error?.name || 'storage_error') }
      }
    },
  }

  return store
}
