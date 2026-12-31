import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from '../router.jsx'
import { ArrowLeft, KeyRound, RefreshCw, FileText, LogOut, Check, Clock, MessageSquare } from 'lucide-react'

const STATUS_ORDER = [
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
const STATUS_LABEL = {
  new: 'New',
  under_review: 'Under review',
  shortlisted: 'Shortlisted',
  waitlist: 'Waiting list',
  missing_info: 'Missing info',
  authorization_pending: 'Auth pending',
  ready_for_import: 'Ready to import',
  imported: 'Imported',
  closed: 'Closed',
}
const STATUS_TONE = {
  new: 'warn',
  under_review: 'warn',
  shortlisted: 'info',
  waitlist: 'mute',
  missing_info: 'err',
  authorization_pending: 'warn',
  ready_for_import: 'info',
  imported: 'ok',
  closed: 'mute',
}
const OUTCOME_FIELDS = [
  ['registration_date', 'Registration date', 'date'],
  ['onboarding_date', 'Onboarding date', 'date'],
  ['campaign_start_date', 'Campaign start date', 'date'],
  ['applications_submitted', 'Applications submitted', 'number'],
  ['recruiter_responses', 'Recruiter responses', 'number'],
  ['interviews_scheduled', 'Interviews scheduled', 'number'],
  ['interviews_completed', 'Interviews completed', 'number'],
  ['offers_received', 'Offers received', 'number'],
  ['offer_accepted', 'Offer accepted', 'checkbox'],
  ['joining_completed', 'Joining completed', 'checkbox'],
  ['candidate_feedback', 'Candidate feedback', 'text'],
  ['referral_source', 'Referral source', 'text'],
]

async function api(path, opts = {}) {
  const res = await fetch(path, { credentials: 'same-origin', ...opts, headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) } })
  let body = null
  try {
    body = await res.json()
  } catch {
    body = null
  }
  if (res.status === 401) {
    const err = new Error('unauthorized')
    err.code = 401
    throw err
  }
  if (!res.ok || body?.ok === false) {
    const err = new Error(body?.error || `Request failed (HTTP ${res.status})`)
    err.body = body
    err.status = res.status
    throw err
  }
  return body
}

function fmt(iso) {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString(undefined, { year: 'numeric', month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' })
  } catch {
    return iso
  }
}

function ContactInbox({ onExpired }) {
  const [items, setItems] = useState([])
  const [cursor, setCursor] = useState(null)
  const [state, setState] = useState('idle')
  async function loadPage(next) {
    setState('loading')
    try {
      const suffix = next ? '&cursor=' + encodeURIComponent(next) : ''
      const result = await api('/api/operator?action=contacts' + suffix)
      setItems((old) => [...(next ? old : []), ...result.items].sort((a, b) => b.created_at.localeCompare(a.created_at)))
      setCursor(result.cursor)
      setState('ready')
    } catch (error) {
      if (error.code === 401) onExpired()
      setState('error')
    }
  }
  return (
    <details className="panel" style={{ marginTop: 22 }} onToggle={(e) => {
      if (e.currentTarget.open && state === 'idle') loadPage()
    }}>
      <summary style={{ cursor: 'pointer' }}>Contact inbox</summary>
      <div style={{ marginTop: 14 }}>
        {state === 'error' && <p role="alert">Messages could not be loaded. Please refresh.</p>}
        {state === 'ready' && !items.length && <p>No enquiries yet.</p>}
        {state === 'loading' && <p role="status">Loading enquiries…</p>}
        {items.map((item) => (
          <article style={{ borderTop: '1px solid var(--line)', paddingBlock: 16, overflowWrap: 'anywhere' }} key={item.reference}>
            <p><strong>{item.name}</strong> · {fmt(item.created_at)}</p>
            <a href={`mailto:${encodeURIComponent(item.email).replace('%40', '@')}`}>{item.email}</a>
            <p style={{ whiteSpace: 'pre-wrap', marginTop: 8 }}>{item.message}</p>
          </article>
        ))}
        <button type="button" className="btn btn--ghost btn--sm" disabled={state === 'loading'} onClick={() => loadPage()}>Refresh enquiries</button>
        {cursor && <button type="button" className="btn btn--gold btn--sm" disabled={state === 'loading'} onClick={() => loadPage(cursor)}>Load more</button>}
      </div>
    </details>
  )
}

export default function Ops() {
  const [authed, setAuthed] = useState(null)
  const [token, setToken] = useState('')
  const [loginError, setLoginError] = useState('')
  const [items, setItems] = useState([])
  const [tab, setTab] = useState('new')
  const [selected, setSelected] = useState(null)
  const [outcome, setOutcome] = useState({})
  const [statusDraft, setStatusDraft] = useState('')
  const [noteDraft, setNoteDraft] = useState('')
  const [candidateId, setCandidateId] = useState('')
  const [busy, setBusy] = useState('')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    document.title = 'Candidate intake — Careers by Musharraf (operator)'
    let meta = document.querySelector('meta[name="robots"]')
    if (!meta) {
      meta = document.createElement('meta')
      meta.setAttribute('name', 'robots')
      document.head.appendChild(meta)
    }
    meta.setAttribute('content', 'noindex,nofollow')
    return () => meta && meta.setAttribute('content', 'index,follow')
  }, [])

  useEffect(() => {
    fetch('/api/operator?action=session', { credentials: 'same-origin' })
      .then((r) => r.json())
      .then((d) => setAuthed(Boolean(d?.authed)))
      .catch(() => setAuthed(false))
  }, [])

  const load = useCallback(async () => {
    try {
      const d = await api('/api/operator?action=list')
      setItems(d.items || [])
      setError('')
    } catch (e) {
      if (e.code === 401) setAuthed(false)
      else setError(e.message)
    }
  }, [])

  useEffect(() => {
    if (authed) load()
  }, [authed, load])

  const counts = useMemo(() => {
    const c = {}
    for (const s of STATUS_ORDER) c[s] = 0
    for (const it of items) c[it.status] = (c[it.status] || 0) + 1
    return c
  }, [items])

  const visible = useMemo(() => items.filter((it) => (tab === 'all' ? true : it.status === tab)), [items, tab])

  const openItem = useCallback(async (ref) => {
    setBusy('open')
    setMessage('')
    try {
      const d = await api(`/api/operator?action=item&reference=${encodeURIComponent(ref)}`)
      setSelected(d.item)
      setOutcome(d.outcome || {})
      setStatusDraft(d.item.status)
      setNoteDraft('')
      setCandidateId(d.item?.import?.candidate_id || '')
    } catch (e) {
      if (e.code === 401) setAuthed(false)
      else setError(e.message)
    } finally {
      setBusy('')
    }
  }, [])

  const login = async (e) => {
    e.preventDefault()
    setLoginError('')
    try {
      await api('/api/operator', { method: 'POST', body: JSON.stringify({ action: 'session', token }) })
      setToken('')
      setAuthed(true)
      await load()
    } catch (err) {
      setLoginError(err.message === 'unauthorized' ? 'That token was not accepted.' : err.message)
    }
  }

  const logout = async () => {
    try {
      await api('/api/operator', { method: 'POST', body: JSON.stringify({ action: 'logout' }) })
    } catch {
      /* ignore */
    }
    setAuthed(false)
    setItems([])
    setSelected(null)
  }

  const act = async (label, body, after) => {
    setBusy(label)
    setError('')
    setMessage('')
    try {
      const res = await api('/api/operator', { method: 'POST', body: JSON.stringify(body) })
      if (res.item) setSelected(res.item)
      if (res.outcome) setOutcome(res.outcome)
      if (after) after(res)
      await load()
      return res
    } catch (e) {
      if (e.code === 401) setAuthed(false)
      else setError(e.message)
      return null
    } finally {
      setBusy('')
    }
  }

  const saveStatus = async () => {
    if (!selected) return
    const res = await act('status', { action: 'status', reference: selected.reference, status: statusDraft, note: noteDraft.trim() })
    if (res) {
      setMessage(`Status saved: ${STATUS_LABEL[res.item.status]}`)
      setNoteDraft('')
    }
  }

  const saveOutcome = async () => {
    if (!selected) return
    const res = await act('outcome', { action: 'outcome', reference: selected.reference, outcome })
    if (res) setMessage('Outcome saved')
  }

  const markImported = async () => {
    if (!selected) return
    const res = await act('imported', { action: 'imported', reference: selected.reference, candidate_id: candidateId.trim() })
    if (res) setMessage(`Marked imported as ${res.item.import.candidate_id}`)
  }

  const remove = async () => {
    if (!selected) return
    if (!window.confirm(`Delete registration ${selected.reference} and its résumé? This cannot be undone.`)) return
    const res = await act('delete', { action: 'delete', reference: selected.reference, confirm: 'yes' })
    if (res) {
      setMessage(`Deleted ${selected.reference}`)
      setSelected(null)
    }
  }

  return (
    <section className="band">
      <div className="container">
        <span className="preview-ribbon">Private · operator only</span>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', gap: 16, flexWrap: 'wrap' }}>
          <div>
            <h1 style={{ fontSize: 'var(--fs-2xl)' }}>Candidate intake</h1>
            <p className="lede" style={{ marginTop: 8 }}>
              Registrations from the public website. Résumés open through short-lived private links.
            </p>
          </div>
          {authed ? (
            <div style={{ display: 'flex', gap: 8 }}>
              <button type="button" className="btn btn--ghost btn--sm" onClick={() => load()} disabled={busy === 'refresh'}>
                <RefreshCw size={15} aria-hidden="true" /> Refresh
              </button>
              <button type="button" className="btn btn--ghost btn--sm" onClick={logout}>
                <LogOut size={15} aria-hidden="true" /> Sign out
              </button>
            </div>
          ) : null}
        </div>

        {authed === null && <p className="muted" style={{ marginTop: 20 }}>Checking session…</p>}

        {authed === false && (
          <div className="panel" style={{ maxWidth: 460, marginTop: 24 }}>
            <p className="eyebrow" style={{ marginBottom: 6 }}><KeyRound size={14} aria-hidden="true" /> Operator sign in</p>
            <h2 className="serif" style={{ fontSize: '1.4rem', fontWeight: 400 }}>Enter your operator token</h2>
            <p className="small muted" style={{ marginTop: 6 }}>
              Your session lasts up to 12 hours. Sign out before leaving a shared device.
            </p>
            <form onSubmit={login} style={{ marginTop: 14 }}>
              <div className="field">
                <label htmlFor="ops-token">Operator token</label>
                <input
                  id="ops-token" type="password" autoComplete="current-password" value={token}
                  onChange={(e) => setToken(e.target.value)} required
                />
              </div>
              {loginError && <div className="alert alert--error" role="alert" style={{ marginBottom: 12 }}>{loginError}</div>}
              <button type="submit" className="btn btn--gold">Sign in</button>
            </form>
          </div>
        )}

        {authed === true && (
          <>
            <ContactInbox onExpired={() => setAuthed(false)} />
            <div className="ops-tabs" role="tablist" aria-label="Registration status">
              <button type="button" role="tab" aria-selected={tab === 'all'} className="chipbtn" onClick={() => setTab('all')}>
                All <b className="num">{items.length}</b>
              </button>
              {STATUS_ORDER.map((s) => (
                <button key={s} type="button" role="tab" aria-selected={tab === s} className="chipbtn" onClick={() => setTab(s)}>
                  {STATUS_LABEL[s]} <b className="num">{counts[s] ?? 0}</b>
                </button>
              ))}
            </div>

            {message && <div className="alert alert--success" role="status" style={{ marginBottom: 12 }}>{message}</div>}
            {error && <div className="alert alert--error" role="alert" style={{ marginBottom: 12 }}>{error}</div>}

            <div className="ops-grid">
              <div>
                <div className="tablewrap">
                  <table className="data">
                    <caption>
                      {tab === 'all' ? 'All registrations' : STATUS_LABEL[tab]} · {visible.length}
                    </caption>
                    <thead>
                      <tr><th scope="col">Reference</th><th scope="col">Candidate</th><th scope="col">Roles</th><th scope="col">Received</th><th scope="col">Status</th><th scope="col">Email</th></tr>
                    </thead>
                    <tbody>
                      {visible.length === 0 && (
                        <tr><td colSpan={6} className="muted">No registrations in this view yet.</td></tr>
                      )}
                      {visible.map((it) => (
                        <tr key={it.reference} style={{ cursor: 'pointer', background: selected?.reference === it.reference ? '#FBF3DA' : undefined }} onClick={() => openItem(it.reference)}>
                          <td><span className="ref">{it.reference}</span></td>
                          <td><b>{it.full_name}</b><br /><small className="muted">{it.email}</small></td>
                          <td>{it.desired_roles}</td>
                          <td className="num">{fmt(it.created_at)}</td>
                          <td><span className={`badge badge--${STATUS_TONE[it.status] || 'mute'}`}>{STATUS_LABEL[it.status] || it.status}</span></td>
                          <td><span className={`badge badge--${it.email_confirmation?.status === 'sent' ? 'ok' : 'mute'}`}>{it.email_confirmation?.status || 'pending'}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div>
                {!selected && <div className="panel"><p className="muted small">Select a registration to review it.</p></div>}
                {selected && (
                  <div className="panel" style={{ position: 'sticky', top: 88 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 10 }}>
                      <h2 className="serif" style={{ fontSize: '1.35rem', fontWeight: 400 }}>{selected.full_name}</h2>
                      <span className="ref">{selected.reference}</span>
                    </div>
                    <p className="small muted" style={{ marginTop: 2 }}>
                      {selected.desired_roles} · {selected.city}, {selected.country} · {selected.years_experience} yrs
                    </p>

                    <dl className="kv">
                      <dt>Email</dt><dd>{selected.email}</dd>
                      <dt>Phone</dt><dd>{selected.phone}</dd>
                      <dt>Situation</dt><dd>{selected.employment_status}{selected.current_role ? ` · ${selected.current_role}` : ''}</dd>
                      <dt>Arrangement</dt><dd>{selected.work_arrangement}</dd>
                      {selected.linkedin ? (<><dt>LinkedIn</dt><dd><a href={selected.linkedin} target="_blank" rel="noreferrer">profile</a></dd></>) : null}
                      {selected.github ? (<><dt>GitHub</dt><dd><a href={selected.github} target="_blank" rel="noreferrer">profile</a></dd></>) : null}
                      {selected.portfolio ? (<><dt>Portfolio</dt><dd><a href={selected.portfolio} target="_blank" rel="noreferrer">site</a></dd></>) : null}
                      <dt>Consent</dt><dd>{selected.consent?.version} · {fmt(selected.consent?.at)}</dd>
                      <dt>Received</dt><dd>{fmt(selected.created_at)}</dd>
                      <dt>Résumé</dt>
                      <dd>
                        <a className="btn btn--ghost btn--sm" href={`/api/operator?action=resume&reference=${encodeURIComponent(selected.reference)}`} target="_blank" rel="noreferrer">
                          <FileText size={14} aria-hidden="true" /> {selected.resume?.filename} ({(selected.resume?.bytes ?? 0) < 1024 ? `${selected.resume?.bytes ?? 0} B` : `${Math.round((selected.resume?.bytes ?? 0) / 1024)} KB`})
                        </a>
                      </dd>
                    </dl>

                    <div className="hairline" style={{ margin: '14px 0' }} />

                    <div className="field">
                      <label htmlFor="ops-status">Review status</label>
                      <select id="ops-status" value={statusDraft} onChange={(e) => setStatusDraft(e.target.value)}>
                        {STATUS_ORDER.map((s) => (<option key={s} value={s}>{STATUS_LABEL[s]}</option>))}
                      </select>
                    </div>
                    <div className="field">
                      <label htmlFor="ops-note">Add a note <span className="hint">(optional)</span></label>
                      <textarea id="ops-note" value={noteDraft} onChange={(e) => setNoteDraft(e.target.value)} rows={2} />
                    </div>
                    <div className="hero__actions" style={{ marginTop: 4 }}>
                      <button type="button" className="btn btn--gold btn--sm" onClick={saveStatus} disabled={busy === 'status'}>
                        <Check size={15} aria-hidden="true" /> Save status
                      </button>
                      <button type="button" className="btn btn--ghost btn--sm" onClick={() => act('shortlist', { action: 'status', reference: selected.reference, status: 'shortlisted', note: 'shortlisted' })}>
                        Shortlist
                      </button>
                      <button type="button" className="btn btn--ghost btn--sm" onClick={() => act('missing', { action: 'status', reference: selected.reference, status: 'missing_info', note: 'missing information requested' })}>
                        Request missing info
                      </button>
                      <button type="button" className="btn btn--ghost btn--sm" onClick={() => act('ready', { action: 'status', reference: selected.reference, status: 'ready_for_import', note: 'ready for import' })}>
                        Ready for import
                      </button>
                    </div>

                    <div className="hairline" style={{ margin: '16px 0' }} />

                    <p className="eyebrow" style={{ marginBottom: 6 }}>Import</p>
                    {selected.import?.state === 'imported' ? (
                      <p className="small">Imported as <b>{selected.import.candidate_id}</b> on {fmt(selected.import.imported_at)}. Authorization stays <b>pending</b> in the workspace.</p>
                    ) : (
                      <>
                        <p className="small muted">
                          After importing locally with <code>intake_remote.py</code> → <code>candidates.py import-intake</code>, record the workspace id here.
                        </p>
                        <div style={{ display: 'flex', gap: 8, alignItems: 'flex-end', marginTop: 8 }}>
                          <div className="field" style={{ marginBottom: 0, flex: 1 }}>
                            <label htmlFor="ops-cid">Candidate workspace</label>
                            <input id="ops-cid" type="text" placeholder="MK-0004" value={candidateId} onChange={(e) => setCandidateId(e.target.value)} />
                          </div>
                          <button type="button" className="btn btn--ghost btn--sm" onClick={markImported} disabled={!candidateId.trim()}>
                            Mark imported
                          </button>
                        </div>
                      </>
                    )}

                    <div className="hairline" style={{ margin: '16px 0' }} />

                    <p className="eyebrow" style={{ marginBottom: 8 }}>Outcomes <span className="hint" style={{ textTransform: 'none', letterSpacing: 0 }}>(manual)</span></p>
                    <div className="grid-2">
                      {OUTCOME_FIELDS.map(([key, label, type]) => (
                        <div className="field" key={key} style={{ marginBottom: 10 }}>
                          {type === 'checkbox' ? (
                            <label className="check" htmlFor={`o-${key}`} style={{ fontSize: '0.86rem' }}>
                              <input
                                id={`o-${key}`} type="checkbox"
                                checked={Boolean(outcome[key])}
                                onChange={(e) => setOutcome((o) => ({ ...o, [key]: e.target.checked }))}
                              />
                              <span>{label}</span>
                            </label>
                          ) : (
                            <>
                              <label htmlFor={`o-${key}`} style={{ fontSize: '0.82rem' }}>{label}</label>
                              <input
                                id={`o-${key}`}
                                type={type === 'number' ? 'number' : type === 'date' ? 'date' : 'text'}
                                min={type === 'number' ? 0 : undefined}
                                value={outcome[key] ?? ''}
                                onChange={(e) => setOutcome((o) => ({ ...o, [key]: type === 'number' ? e.target.value : e.target.value }))}
                              />
                            </>
                          )}
                        </div>
                      ))}
                    </div>
                    <button type="button" className="btn btn--gold btn--sm" onClick={saveOutcome} disabled={busy === 'outcome'}>
                      Save outcomes
                    </button>

                    <div className="hairline" style={{ margin: '16px 0' }} />

                    <details>
                      <summary className="small" style={{ cursor: 'pointer' }}><Clock size={13} aria-hidden="true" style={{ display: 'inline', verticalAlign: '-2px' }} /> History ({selected.history?.length || 0})</summary>
                      <ul className="small muted" style={{ marginTop: 8, display: 'grid', gap: 4 }}>
                        {(selected.history || []).slice().reverse().map((h, i) => (
                          <li key={i}>{fmt(h.at)} — <b>{h.event}</b> {h.detail ? `· ${h.detail}` : ''} <span>({h.actor})</span></li>
                        ))}
                      </ul>
                    </details>

                    {(selected.operator_notes || []).length > 0 && (
                      <>
                        <div className="hairline" style={{ margin: '14px 0' }} />
                        <p className="eyebrow" style={{ marginBottom: 6 }}><MessageSquare size={13} aria-hidden="true" /> Notes</p>
                        <ul className="small" style={{ display: 'grid', gap: 6 }}>
                          {selected.operator_notes.slice().reverse().map((n, i) => (
                            <li key={i}><span className="muted">{fmt(n.at)}</span> — {n.text}</li>
                          ))}
                        </ul>
                      </>
                    )}

                    <div className="hairline" style={{ margin: '16px 0' }} />
                    <button type="button" className="btn btn--quiet btn--sm" onClick={remove} disabled={busy === 'delete'}>
                      Delete registration &amp; résumé (data deletion request)
                    </button>
                  </div>
                )}
              </div>
            </div>
          </>
        )}

        <p className="small muted" style={{ marginTop: 20 }}>
          <Link to="/" className="btn btn--ghost btn--sm"><ArrowLeft size={15} aria-hidden="true" /> Back to the website</Link>
        </p>
      </div>
    </section>
  )
}
