// GET /api/intake        → health
// POST /api/intake       → registration (inline base64 résumé up to 2.5 MB)
// POST /api/intake {action:"upload-url"} → short-lived direct-upload grant for large résumés
import { createBlobStore } from '../../server/lib/blobstore.js'
import { createIntakeHandler } from '../../server/lib/intake-handler.js'

let cached = null

function getHandler() {
  if (!cached) {
    const store = (process.env.BLOB_READ_WRITE_TOKEN || '').trim() ? createBlobStore() : null
    cached = createIntakeHandler({ store })
  }
  return cached
}

export default async function handler(req, res) {
  return getHandler()(req, res)
}
