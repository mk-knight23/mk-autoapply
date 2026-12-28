// Private operator API — GET/POST /api/operator (session cookie or Bearer token).
import { createBlobStore } from '../server/lib/blobstore.js'
import { createOperatorHandler } from '../server/lib/operator-handler.js'

let cached = null

function getHandler() {
  if (!cached) {
    const store = (process.env.BLOB_READ_WRITE_TOKEN || '').trim() ? createBlobStore() : null
    cached = createOperatorHandler({ store })
  }
  return cached
}

export default async function handler(req, res) {
  return getHandler()(req, res)
}
