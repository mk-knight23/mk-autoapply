// Loopback-only integration test service. No production data, environment or outbound mail.
import { createServer } from 'node:http'
import { readFile } from 'node:fs/promises'
import { randomUUID } from 'node:crypto'
import { createMemoryStore } from '../server/lib/memorystore.js'
import { createIntakeHandler } from '../server/lib/intake-handler.js'
import { createOperatorHandler } from '../server/lib/operator-handler.js'

const store = createMemoryStore()
const grant = store.presignUpload
store.presignUpload = async (ext) => {
  const result = await grant(ext)
  return { ...result, uploadUrl: '/uploads/' + result.pathname }
}
const token = randomUUID()
const intake = createIntakeHandler({ store, env: {} })
const operator = createOperatorHandler({ store, env: { CAREERS_OPERATOR_TOKEN: token } })
const types = { js: 'text/javascript', css: 'text/css', woff2: 'font/woff2' }
const server = createServer(async (req, res) => {
  try {
    const { pathname } = new URL(req.url, 'http://localhost')
    if (req.method === 'PUT' && pathname.startsWith('/uploads/')) {
      const chunks = []
      for await (const part of req) chunks.push(part)
      store.putUpload(pathname.slice('/uploads/'.length), Buffer.concat(chunks))
      return res.writeHead(200).end()
    }
    if (pathname.startsWith('/api/')) {
      req.body = ''
      for await (const part of req) req.body += part
      return await (pathname === '/api/operator' ? operator : intake)(req, res)
    }
    const file = /^\/(assets|fonts)\/[a-zA-Z0-9_.-]+$/.test(pathname) ? pathname : '/index.html'
    const content = await readFile(new URL('../dist' + file, import.meta.url))
    res.setHeader('Content-Type', types[file.split('.').pop()] || 'text/html')
    res.end(content)
  } catch {
    res.writeHead(500).end()
  }
})
server.listen(0, '127.0.0.1', () => {
  console.log(JSON.stringify({ token, site: 'http://127.0.0.1:' + server.address().port }))
})
