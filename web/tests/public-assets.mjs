import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
function check(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) check(path)
    else if (/\.(html|js|json|css)$/.test(entry.name)) assert(!/Kazi Musharraf|Musharraf Kazi/i.test(readFileSync(path, 'utf8')), `Candidate name found in ${path}`)
  }
}
check('dist')
