import assert from 'node:assert/strict'
import { createServer } from 'vite'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
try {
  const { default: Overview } = await server.ssrLoadModule('/src/components/OverviewSection.jsx')
  const markup = renderToStaticMarkup(createElement(Overview, { data: { totals: { submitted: 2, loggedEvents: 4 } }, onNavigate: () => {} }))
  assert(!markup.includes('undefined'), 'Missing snapshot fields must not render undefined')
} finally { await server.close() }
