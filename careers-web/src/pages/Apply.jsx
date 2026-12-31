import React, { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Check, FileUp, ShieldCheck, X } from 'lucide-react'
import { Link, useRouter } from '../router.jsx'
import { SUPPORT_EMAIL, INLINE_UPLOAD_LIMIT, MAX_RESUME_BYTES } from '../config.js'

const STEPS = ['Personal', 'Career', 'Profile', 'Review']

const EMPTY = {
  fullName: '',
  email: '',
  phone: '',
  city: '',
  country: '',
  employmentStatus: '',
  yearsExperience: '',
  currentRole: '',
  desiredRoles: '',
  workArrangement: '',
  resumeFile: null,
  linkedin: '',
  github: '',
  portfolio: '',
  consent: false,
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/
const URL_RE = /^https?:\/\/[^\s]+\.[^\s]+$/i
const ALLOWED_TYPES = ['application/pdf', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document']
const ALLOWED_EXT = /\.(pdf|docx)$/i
const MAX_BYTES = MAX_RESUME_BYTES

function validateStep(step, data) {
  const errors = {}
  if (step === 0) {
    if (!data.fullName.trim() || data.fullName.trim().length < 2) errors.fullName = 'Enter your full name.'
    if (!EMAIL_RE.test(data.email.trim())) errors.email = 'Enter a valid email address, like name@example.com.'
    const digits = data.phone.replace(/[^\d]/g, '')
    if (digits.length < 7 || digits.length > 15) errors.phone = 'Enter a phone number with country code (7–15 digits).'
    if (!data.city.trim()) errors.city = 'Enter your city.'
    if (!data.country.trim()) errors.country = 'Enter your country.'
  }
  if (step === 1) {
    if (!data.employmentStatus) errors.employmentStatus = 'Choose your current situation.'
    const years = Number(data.yearsExperience)
    if (data.yearsExperience === '' || Number.isNaN(years) || years < 0 || years > 50) {
      errors.yearsExperience = 'Enter years of experience as a number between 0 and 50.'
    }
    if (!data.desiredRoles.trim()) errors.desiredRoles = 'Tell us the roles you want, e.g. “Backend Engineer, Data Analyst”.'
    if (!data.workArrangement) errors.workArrangement = 'Choose the work arrangement you prefer.'
  }
  if (step === 2) {
    if (!data.resumeFile) errors.resumeFile = 'Attach your résumé as a PDF or DOCX file (up to 5 MB).'
    for (const key of ['linkedin', 'github', 'portfolio']) {
      const v = data[key].trim()
      if (v && !URL_RE.test(v)) errors[key] = 'Enter a full link starting with https://'
    }
  }
  if (step === 3) {
    if (!data.consent) errors.consent = 'Please tick the consent box so I can review your registration.'
  }
  return errors
}

const FIELD_LABELS = {
  fullName: 'Full name',
  email: 'Email',
  phone: 'Phone or WhatsApp',
  city: 'City',
  country: 'Country',
  employmentStatus: 'Current situation',
  yearsExperience: 'Years of experience',
  desiredRoles: 'Desired roles',
  workArrangement: 'Preferred work arrangement',
  resumeFile: 'Résumé',
  linkedin: 'LinkedIn',
  github: 'GitHub',
  portfolio: 'Portfolio',
  consent: 'Consent',
}

function FieldError({ id, children }) {
  if (!children) return null
  return (
    <p className="error" id={id} role="alert">
      <X size={14} aria-hidden="true" style={{ marginTop: 3, flex: 'none' }} /> {children}
    </p>
  )
}


function putWithProgress(url, file, contentType, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', url)
    xhr.setRequestHeader('Content-Type', contentType || file.type || 'application/octet-stream')
    xhr.timeout = 90000
    xhr.ontimeout = () => reject(new Error('Résumé upload timed out. Please try again.'))
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100))
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve()
      else reject(new Error(`Résumé upload failed (HTTP ${xhr.status}). Please try again.`))
    }
    xhr.onerror = () => reject(new Error('Résumé upload failed — check your connection and try again.'))
    xhr.send(file)
  })
}

export default function Apply({ onAccepted }) {
  const { navigate } = useRouter()
  const [step, setStep] = useState(0)
  const [data, setData] = useState(EMPTY)
  const [errors, setErrors] = useState({})
  const [showSummary, setShowSummary] = useState(false)
  const [sending, setSending] = useState(false)
  const [progress, setProgress] = useState(0)
  const [submitError, setSubmitError] = useState('')
  const [done, setDone] = useState(null)
  const [apiAvailable, setApiAvailable] = useState(null)
  const [directUpload, setDirectUpload] = useState(false)
  const summaryRef = useRef(null)
  const firstFieldRef = useRef(null)

  const set = (key, value) => {
    setData((d) => ({ ...d, [key]: value }))
    setErrors((e) => {
      if (!e[key]) return e
      const next = { ...e }
      delete next[key]
      return next
    })
  }

  const onPickFile = (file) => {
    setSubmitError('')
    if (!file) {
      set('resumeFile', null)
      return
    }
    const okType = ALLOWED_TYPES.includes(file.type) || ALLOWED_EXT.test(file.name)
    if (!okType) {
      set('resumeFile', null)
      setErrors((e) => ({ ...e, resumeFile: 'Please attach a PDF or DOCX file.' }))
      return
    }
    if (file.size > MAX_BYTES) {
      set('resumeFile', null)
      setErrors((e) => ({ ...e, resumeFile: 'That file is larger than 5 MB. Please upload a smaller PDF or DOCX.' }))
      return
    }
    setErrors((e) => {
      const next = { ...e }
      delete next.resumeFile
      return next
    })
    set('resumeFile', file)
  }

  const focusFirstError = (errs) => {
    const first = Object.keys(errs)[0]
    if (!first) return
    window.requestAnimationFrame(() => {
      const el = document.getElementById(`f-${first}`)
      if (el) el.focus()
    })
  }

  const next = () => {
    const errs = validateStep(step, data)
    if (Object.keys(errs).length) {
      setErrors(errs)
      setShowSummary(true)
      focusFirstError(errs)
      return
    }
    setErrors({})
    setShowSummary(false)
    setStep((s) => Math.min(s + 1, STEPS.length - 1))
    window.scrollTo({ top: 0 })
  }

  const back = () => {
    setErrors({})
    setShowSummary(false)
    setStep((s) => Math.max(s - 1, 0))
  }

  const goto = (target) => {
    setErrors({})
    setShowSummary(false)
    setStep(target)
    window.scrollTo({ top: 0 })
  }

  useEffect(() => {
    let cancelled = false
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), 4000)
    fetch('/api/intake/health', { signal: ctrl.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (!cancelled) { setApiAvailable(Boolean(d && d.ok)); setDirectUpload(Boolean(d && d.direct_upload)) } })
      .catch(() => { if (!cancelled) setApiAvailable(false) })
      .finally(() => clearTimeout(timer))
    return () => { cancelled = true; clearTimeout(timer); ctrl.abort() }
  }, [])

  const submissionId = useMemo(() => {
    const KEY = 'mk-careers-submission-id'
    try {
      let id = window.sessionStorage.getItem(KEY)
      if (!id) {
        id = window.crypto?.randomUUID ? window.crypto.randomUUID() : `s-${Date.now()}-${Math.random().toString(36).slice(2)}`
        window.sessionStorage.setItem(KEY, id)
      }
      return id
    } catch {
      return `s-${Date.now()}`
    }
  }, [])

  const submit = async () => {
    const errs = validateStep(3, data)
    if (Object.keys(errs).length) {
      setErrors(errs)
      setShowSummary(true)
      return
    }
    setSending(true)
    setSubmitError('')
    setProgress(5)
    try {
      // Résumé: direct-to-private-storage upload when the API offers it (supports files up
      // to 5 MB, above the inline JSON limit), otherwise inline base64 for small files.
      let resumePayload = null
      if (directUpload) {
        const grantRes = await fetch('/api/intake', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'upload-url', filename: data.resumeFile.name, size: data.resumeFile.size, content_type: data.resumeFile.type || '' }),
        })
        let grant = null
        try {
          grant = await grantRes.json()
        } catch {
          grant = null
        }
        if (grantRes.ok && grant?.ok) {
          setProgress(10)
          await putWithProgress(grant.upload_url, data.resumeFile, grant.content_type, (pct) => setProgress(10 + Math.round(pct * 0.7)))
          resumePayload = {
            filename: data.resumeFile.name,
            content_type: grant.content_type || data.resumeFile.type,
            size: data.resumeFile.size,
            pathname: grant.pathname,
          }
        } else if (data.resumeFile.size > INLINE_UPLOAD_LIMIT) {
          throw new Error(grant?.error || 'Résumé upload is unavailable right now. Please try again in a moment.')
        }
      }
      if (!resumePayload) {
        // Read the résumé into base64 with readable progress before posting.
        const base64 = await new Promise((resolve, reject) => {
          const reader = new FileReader()
          reader.onprogress = (ev) => {
            if (ev.lengthComputable) setProgress(Math.min(60, Math.round((ev.loaded / ev.total) * 55) + 5))
          }
          reader.onload = () => {
            const s = String(reader.result || '')
            resolve(s.includes(',') ? s.split(',')[1] : s)
          }
          reader.onerror = () => reject(new Error('Could not read the résumé file.'))
          reader.readAsDataURL(data.resumeFile)
        })
        resumePayload = {
          filename: data.resumeFile.name,
          content_type: data.resumeFile.type || (ALLOWED_EXT.test(data.resumeFile.name) ? 'application/pdf' : ''),
          size: data.resumeFile.size,
          base64,
        }
      }
      setProgress(85)
      const payload = {
        submission_id: submissionId,
        full_name: data.fullName.trim(),
        email: data.email.trim(),
        phone: data.phone.trim(),
        city: data.city.trim(),
        country: data.country.trim(),
        employment_status: data.employmentStatus,
        years_experience: Number(data.yearsExperience),
        current_role: data.currentRole.trim(),
        desired_roles: data.desiredRoles.trim(),
        work_arrangement: data.workArrangement,
        linkedin: data.linkedin.trim(),
        github: data.github.trim(),
        portfolio: data.portfolio.trim(),
        consent: Boolean(data.consent),
        consent_version: 'privacy-2026-12-28',
        resume: resumePayload,
      }
      const res = await fetch('/api/intake', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      setProgress(95)
      let body = null
      try {
        body = await res.json()
      } catch {
        body = null
      }
      if (res.status === 409) {
        throw new Error('Registration already exists. Check your registration status on the original browser or contact support.')
      }
      if (res.status !== 201 || !body?.ok || !/^MK-C-[A-Z0-9]{6}$/.test(body.reference)) {
        if ([404, 405, 501, 502, 503].includes(res.status)) {
          throw new Error(
            `Online registration is temporarily unavailable. Please email ${SUPPORT_EMAIL} and we will register you by hand.`,
          )
        }
        throw new Error(body?.error || `The server could not accept the registration (HTTP ${res.status}).`)
      }
      setProgress(100)
      setDone({ reference: body.reference })
      try {
        window.sessionStorage.removeItem('mk-careers-submission-id')
      } catch {
        /* ignore */
      }
    } catch (err) {
      setSubmitError(
        err?.message ||
          'We could not send your registration. Check your connection and try again — nothing has been lost.',
      )
    } finally {
      setSending(false)
    }
  }

  useEffect(() => {
    if (done) {
      onAccepted(done.reference)
      navigate('/registration-success', { replace: true })
    }
  }, [done, navigate, onAccepted])

  const errKeys = Object.keys(errors)

  if (done) return null

  return (
    <section className="band ambient">
      <div className="container">
        <div className="form-shell">
          <aside className="form-side">
            <p className="eyebrow">Free pilot registration</p>
            <h1 style={{ fontSize: 'var(--fs-2xl)', maxWidth: '14ch' }}>Let’s get the details right.</h1>
            <p className="lede" style={{ fontSize: '1rem', marginTop: 14 }}>
              About two minutes. You can go back and change anything before submitting.
            </p>
            <ul className="featurelist" style={{ marginTop: 22 }}>
              <li>
                <span className="icon" aria-hidden="true"><ShieldCheck size={16} /></span>
                <div><p className="small">Registration does <b>not</b> authorise job applications. You approve every application separately.</p></div>
              </li>
              <li>
                <span className="icon" aria-hidden="true"><ShieldCheck size={16} /></span>
                <div><p className="small">Never enter passwords or one-time codes. We only need the information on this form.</p></div>
              </li>
              <li>
                <span className="icon" aria-hidden="true"><ShieldCheck size={16} /></span>
                <div><p className="small">Your résumé is stored privately and used only to prepare your profile.</p></div>
              </li>
            </ul>
            <p className="small muted" style={{ marginTop: 18 }}>
              See the <Link to="/privacy">privacy notice</Link>.
            </p>
          </aside>

          <div className="form-card">
            <ol className="steps" aria-label="Registration progress">
              {STEPS.map((label, i) => (
                <li key={label} data-state={i === step ? 'current' : i < step ? 'done' : 'todo'}>
                  <b aria-hidden="true">{i < step ? '✓' : i + 1}</b>
                  <span>{label}</span>
                </li>
              ))}
            </ol>
            <div className="progress" role="progressbar" aria-valuemin={1} aria-valuemax={4} aria-valuenow={step + 1} aria-label="Step">
              <i style={{ width: `${((step + 1) / STEPS.length) * 100}%` }} />
            </div>

            {showSummary && errKeys.length > 0 && (
              <div className="error-summary" role="alert" ref={summaryRef} tabIndex={-1}>
                <h3>Please fix {errKeys.length === 1 ? '1 thing' : `${errKeys.length} things`} before continuing</h3>
                {errKeys.map((k) => (
                  <a
                    key={k}
                    href={`#f-${k}`}
                    onClick={(e) => {
                      e.preventDefault()
                      const el = document.getElementById(`f-${k}`)
                      if (el) el.focus()
                    }}
                  >
                    {FIELD_LABELS[k] || k}: {errors[k]}
                  </a>
                ))}
              </div>
            )}

            {apiAvailable === false && (
              <div className="alert alert--info" role="status" style={{ marginBottom: 16 }}>
                Online registration is temporarily unavailable. Email{' '}
                <a href={`mailto:${SUPPORT_EMAIL}`}>{SUPPORT_EMAIL}</a> and we will add you to the waiting list by hand.
              </div>
            )}

            {submitError && (
              <div className="alert alert--error" role="alert" style={{ marginBottom: 16 }}>
                {submitError}
              </div>
            )}

            {step === 0 && (
              <form noValidate onSubmit={(e) => { e.preventDefault(); next() }}>
                <div className="field">
                  <label htmlFor="f-fullName">Full name<span className="req" aria-hidden="true">*</span></label>
                  <input
                    id="f-fullName" name="fullName" type="text" autoComplete="name" required
                    placeholder="As it appears on your résumé"
                    value={data.fullName} onChange={(e) => set('fullName', e.target.value)}
                    aria-invalid={errors.fullName ? 'true' : undefined} aria-describedby={errors.fullName ? 'e-fullName' : undefined}
                  />
                  <FieldError id="e-fullName">{errors.fullName}</FieldError>
                </div>
                <div className="grid-2">
                  <div className="field">
                    <label htmlFor="f-email">Email<span className="req" aria-hidden="true">*</span></label>
                    <input
                      id="f-email" name="email" type="email" autoComplete="email" required placeholder="you@example.com"
                      value={data.email} onChange={(e) => set('email', e.target.value)}
                      aria-invalid={errors.email ? 'true' : undefined} aria-describedby={errors.email ? 'e-email' : undefined}
                    />
                    <FieldError id="e-email">{errors.email}</FieldError>
                  </div>
                  <div className="field">
                    <label htmlFor="f-phone">Phone or WhatsApp<span className="req" aria-hidden="true">*</span></label>
                    <input
                      id="f-phone" name="phone" type="tel" autoComplete="tel" required placeholder="+91 90000 00000"
                      value={data.phone} onChange={(e) => set('phone', e.target.value)}
                      aria-invalid={errors.phone ? 'true' : undefined} aria-describedby={errors.phone ? 'e-phone' : undefined}
                    />
                    <FieldError id="e-phone">{errors.phone}</FieldError>
                  </div>
                </div>
                <div className="grid-2">
                  <div className="field">
                    <label htmlFor="f-city">City<span className="req" aria-hidden="true">*</span></label>
                    <input
                      id="f-city" name="city" type="text" autoComplete="address-level2" required placeholder="Pune"
                      value={data.city} onChange={(e) => set('city', e.target.value)}
                      aria-invalid={errors.city ? 'true' : undefined} aria-describedby={errors.city ? 'e-city' : undefined}
                    />
                    <FieldError id="e-city">{errors.city}</FieldError>
                  </div>
                  <div className="field">
                    <label htmlFor="f-country">Country<span className="req" aria-hidden="true">*</span></label>
                    <input
                      id="f-country" name="country" type="text" autoComplete="country-name" required placeholder="India"
                      value={data.country} onChange={(e) => set('country', e.target.value)}
                      aria-invalid={errors.country ? 'true' : undefined} aria-describedby={errors.country ? 'e-country' : undefined}
                    />
                    <FieldError id="e-country">{errors.country}</FieldError>
                  </div>
                </div>
                <div className="form-actions">
                  <span />
                  <button type="submit" className="btn btn--gold">Continue <ArrowRight size={16} aria-hidden="true" /></button>
                </div>
              </form>
            )}

            {step === 1 && (
              <form noValidate onSubmit={(e) => { e.preventDefault(); next() }}>
                <div className="grid-2">
                  <div className="field">
                    <label htmlFor="f-employmentStatus">Current situation<span className="req" aria-hidden="true">*</span></label>
                    <select
                      id="f-employmentStatus" name="employmentStatus" required
                      value={data.employmentStatus} onChange={(e) => set('employmentStatus', e.target.value)}
                      aria-invalid={errors.employmentStatus ? 'true' : undefined}
                      aria-describedby={errors.employmentStatus ? 'e-employmentStatus' : undefined}
                    >
                      <option value="">Choose one…</option>
                      <option value="Employed">Employed</option>
                      <option value="Open to opportunities">Employed, open to opportunities</option>
                      <option value="Between roles">Between roles</option>
                      <option value="Student or recent graduate">Student or recent graduate</option>
                      <option value="Career switcher">Changing career</option>
                      <option value="Freelance or consulting">Freelance or consulting</option>
                    </select>
                    <FieldError id="e-employmentStatus">{errors.employmentStatus}</FieldError>
                  </div>
                  <div className="field">
                    <label htmlFor="f-yearsExperience">Years of experience<span className="req" aria-hidden="true">*</span></label>
                    <input
                      id="f-yearsExperience" name="yearsExperience" type="number" inputMode="numeric" min="0" max="50" step="0.5" required placeholder="5"
                      value={data.yearsExperience} onChange={(e) => set('yearsExperience', e.target.value)}
                      aria-invalid={errors.yearsExperience ? 'true' : undefined}
                      aria-describedby={errors.yearsExperience ? 'e-yearsExperience' : undefined}
                    />
                    <FieldError id="e-yearsExperience">{errors.yearsExperience}</FieldError>
                  </div>
                </div>
                <div className="field">
                  <label htmlFor="f-currentRole">Current or most recent role <span className="hint">(optional)</span></label>
                  <input
                    id="f-currentRole" name="currentRole" type="text" autoComplete="organization-title" placeholder="Senior Software Engineer"
                    value={data.currentRole} onChange={(e) => set('currentRole', e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="f-desiredRoles">Roles you are targeting<span className="req" aria-hidden="true">*</span></label>
                  <input
                    id="f-desiredRoles" name="desiredRoles" type="text" required placeholder="AI Engineer, Backend Engineer"
                    value={data.desiredRoles} onChange={(e) => set('desiredRoles', e.target.value)}
                    aria-invalid={errors.desiredRoles ? 'true' : undefined} aria-describedby={errors.desiredRoles ? 'e-desiredRoles' : 'h-desiredRoles'}
                  />
                  <p className="hint" id="h-desiredRoles">Separate with commas. One or two role titles work best.</p>
                  <FieldError id="e-desiredRoles">{errors.desiredRoles}</FieldError>
                </div>
                <fieldset aria-describedby={errors.workArrangement ? 'e-workArrangement' : undefined}>
                  <legend>Preferred work arrangement<span className="req" aria-hidden="true">*</span></legend>
                  <div className="choice-row" style={{ marginTop: 8 }} id="f-workArrangement" tabIndex={-1}>
                    {['Remote', 'Hybrid', 'On-site', 'Flexible'].map((opt) => (
                      <label key={opt} className="choice">
                        <input
                          type="radio" name="workArrangement" value={opt} checked={data.workArrangement === opt}
                          onChange={() => set('workArrangement', opt)}
                        />
                        {opt}
                      </label>
                    ))}
                  </div>
                  <FieldError id="e-workArrangement">{errors.workArrangement}</FieldError>
                </fieldset>
                <div className="form-actions">
                  <button type="button" className="btn btn--ghost" onClick={back}><ArrowLeft size={16} aria-hidden="true" /> Back</button>
                  <button type="submit" className="btn btn--gold">Continue <ArrowRight size={16} aria-hidden="true" /></button>
                </div>
              </form>
            )}

            {step === 2 && (
              <form noValidate onSubmit={(e) => { e.preventDefault(); next() }}>
                <div className="field">
                  <label htmlFor="f-resumeFile">Résumé<span className="req" aria-hidden="true">*</span></label>
                  <div className="upload">
                    <label htmlFor="f-resumeFile" className="upload__file" style={{ cursor: 'pointer' }}>
                      <FileUp size={17} aria-hidden="true" /> {data.resumeFile ? 'Replace file' : 'Choose PDF or DOCX (up to 5 MB)'}
                    </label>
                    <input
                      id="f-resumeFile" name="resumeFile" type="file" accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                      required
                      onChange={(e) => onPickFile(e.target.files && e.target.files[0])}
                      aria-invalid={errors.resumeFile ? 'true' : undefined}
                      aria-describedby={errors.resumeFile ? 'e-resumeFile' : 'h-resumeFile'}
                    />
                    {data.resumeFile && (
                      <div className="upload__file">
                        <Check size={15} aria-hidden="true" /> {data.resumeFile.name} · {(data.resumeFile.size / 1024).toFixed(0)} KB
                      </div>
                    )}
                    <p className="hint" id="h-resumeFile">PDF (preferred) or DOCX. Stored privately; never shared publicly.</p>
                  </div>
                  <FieldError id="e-resumeFile">{errors.resumeFile}</FieldError>
                </div>
                <div className="field">
                  <label htmlFor="f-linkedin">LinkedIn <span className="hint">(optional)</span></label>
                  <input
                    id="f-linkedin" name="linkedin" type="url" inputMode="url" placeholder="https://www.linkedin.com/in/your-name"
                    value={data.linkedin} onChange={(e) => set('linkedin', e.target.value)}
                    aria-invalid={errors.linkedin ? 'true' : undefined} aria-describedby={errors.linkedin ? 'e-linkedin' : undefined}
                  />
                  <FieldError id="e-linkedin">{errors.linkedin}</FieldError>
                </div>
                <div className="grid-2">
                  <div className="field">
                    <label htmlFor="f-github">GitHub <span className="hint">(optional)</span></label>
                    <input
                      id="f-github" name="github" type="url" inputMode="url" placeholder="https://github.com/you"
                      value={data.github} onChange={(e) => set('github', e.target.value)}
                      aria-invalid={errors.github ? 'true' : undefined} aria-describedby={errors.github ? 'e-github' : undefined}
                    />
                    <FieldError id="e-github">{errors.github}</FieldError>
                  </div>
                  <div className="field">
                    <label htmlFor="f-portfolio">Portfolio <span className="hint">(optional)</span></label>
                    <input
                      id="f-portfolio" name="portfolio" type="url" inputMode="url" placeholder="https://your-site.dev"
                      value={data.portfolio} onChange={(e) => set('portfolio', e.target.value)}
                      aria-invalid={errors.portfolio ? 'true' : undefined} aria-describedby={errors.portfolio ? 'e-portfolio' : undefined}
                    />
                    <FieldError id="e-portfolio">{errors.portfolio}</FieldError>
                  </div>
                </div>
                <div className="form-actions">
                  <button type="button" className="btn btn--ghost" onClick={back}><ArrowLeft size={16} aria-hidden="true" /> Back</button>
                  <button type="submit" className="btn btn--gold">Review <ArrowRight size={16} aria-hidden="true" /></button>
                </div>
              </form>
            )}

            {step === 3 && (
              <form noValidate onSubmit={(e) => { e.preventDefault(); submit() }}>
                <h2 className="serif" style={{ fontSize: '1.4rem', fontWeight: 400, marginBottom: 12 }}>Check your details</h2>
                <dl className="review">
                  {[
                    ['Full name', data.fullName, 0],
                    ['Email', data.email, 0],
                    ['Phone', data.phone, 0],
                    ['City, country', `${data.city}, ${data.country}`, 0],
                    ['Situation', data.employmentStatus, 1],
                    ['Experience', `${data.yearsExperience} years${data.currentRole ? ` · ${data.currentRole}` : ''}`, 1],
                    ['Target roles', data.desiredRoles, 1],
                    ['Work arrangement', data.workArrangement, 1],
                    ['Résumé', data.resumeFile ? data.resumeFile.name : '—', 2],
                    ['Links', [data.linkedin, data.github, data.portfolio].filter(Boolean).join(' · ') || 'None', 2],
                  ].map(([label, value, target]) => (
                    <div className="review__row" key={label}>
                      <dt>{label}</dt>
                      <dd>{value || '—'}</dd>
                      <button type="button" onClick={() => goto(target)} aria-label={`Edit ${label}`}>Edit</button>
                    </div>
                  ))}
                </dl>

                <label className="check" htmlFor="f-consent" style={{ marginTop: 8 }}>
                  <input
                    id="f-consent" name="consent" type="checkbox" required
                    checked={data.consent} onChange={(e) => set('consent', e.target.checked)}
                    aria-invalid={errors.consent ? 'true' : undefined} aria-describedby={errors.consent ? 'e-consent' : 'h-consent'}
                  />
                  <span>
                    I consent to Careers by Musharraf reviewing the information and résumé I have submitted for the
                    purpose of assessing my registration for the free pilot. I understand that registration does
                    not authorise any job application and that I can ask for my data to be corrected or deleted
                    at any time. See the <Link to="/privacy">privacy notice</Link>.
                  </span>
                </label>
                <p className="hint" id="h-consent" style={{ marginTop: 6 }}>
                  This is the only consent needed to register. Application authorisation is asked for separately, later.
                </p>
                <FieldError id="e-consent">{errors.consent}</FieldError>

                {sending && (
                  <div style={{ marginTop: 16 }}>
                    <div className="upload__bar" aria-hidden="true"><i style={{ width: `${progress}%` }} /></div>
                    <p className="hint" role="status" aria-live="polite" style={{ marginTop: 6 }}>
                      {progress < 65 ? 'Reading your résumé…' : progress < 95 ? 'Sending your registration…' : 'Finishing…'}
                    </p>
                  </div>
                )}

                <div className="form-actions">
                  <button type="button" className="btn btn--ghost" onClick={back} disabled={sending}>
                    <ArrowLeft size={16} aria-hidden="true" /> Back
                  </button>
                  <button type="submit" className="btn btn--gold" disabled={sending} aria-busy={sending}>
                    {sending ? 'Submitting…' : 'Submit registration'} <ArrowRight size={16} aria-hidden="true" />
                  </button>
                </div>
              </form>
            )}
          </div>
        </div>
      </div>
    </section>
  )
}
