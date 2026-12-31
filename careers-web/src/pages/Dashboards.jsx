import React, { useEffect, useState } from 'react'
import { Link } from '../router.jsx'
import { Check, ArrowLeft, ArrowRight } from 'lucide-react'

const metrics = {
  applications_submitted: 'Applications submitted',
  recruiter_responses: 'Recruiter responses',
  interviews_scheduled: 'Interviews scheduled',
  offers_received: 'Offers received',
}

export function RegistrationStatus({ accepted }) {
  const [receipt, setReceipt] = useState(null)
  const [state, setState] = useState('loading')
  useEffect(() => {
    const controller = new AbortController()
    async function read() {
      try {
        const response = await fetch('/api/intake?action=status', {
          cache: 'no-store', credentials: 'same-origin', signal: controller.signal,
        })
        if (controller.signal.aborted) return
        if (response.status === 401) return setState('locked')
        if (!response.ok) throw new Error()
        const data = await response.json()
        if (!data?.ok || !data.reference || (accepted && data.reference !== accepted)) throw new Error()
        if (!controller.signal.aborted) {
          setReceipt(data)
          setState('verified')
        }
      } catch {
        if (!controller.signal.aborted) setState('error')
      }
    }
    read()
    return () => controller.abort()
  }, [accepted])

  // A verified 201 still counts if cookies are blocked or the follow-up read fails.
  // Keep only the new reference in transient React state. It cannot unlock any data.
  if (!receipt && accepted && state !== 'loading') return (
    <section className="band ambient">
      <div className="container success">
        <h1>Registration received</h1>
        <p className="success__ref">Reference <b>{accepted}</b></p>
        <p className="lede" style={{ margin: '16px auto' }}>
          Save this reference. Private status is unavailable in this browser.
        </p>
        <Link to="/contact">Contact me about your registration</Link>
      </div>
    </section>
  )

  if (!receipt) return (
    <section className="band ambient">
      <div className="container success">
        <p className="eyebrow" style={{ justifyContent: 'center' }}>Private access</p>
        <h1>Registration status</h1>
        <p className="lede" role="status" style={{ margin: '16px auto 24px' }}>
          {state === 'loading' ? 'Checking this browser for your registration…'
            : state === 'error' ? 'The registration service is unavailable. Please try again or contact me to check your status.'
            : 'Open this page in the browser you used to register within seven days. If you changed devices or cleared cookies, contact me for help.'}
        </p>
        {state !== 'loading' && <>
          <Link className="btn btn--gold" to="/contact">Contact me</Link>
          <p style={{ marginTop: 16 }}>New here? <Link to="/apply">Apply for the free pilot</Link></p>
        </>}
      </div>
    </section>
  )
  const totals = Object.entries(receipt.totals || {}).filter(([key]) => Object.hasOwn(metrics, key))
  return (
    <section className="band ambient">
      <div className="container success">
        <div className="success__mark" aria-hidden="true"><Check size={28} /></div>
        <p className="eyebrow" style={{ justifyContent: 'center' }}>Registration received</p>
        <h1>{receipt.status === 'New registrations' ? 'Thank you for registering.' : receipt.status}</h1>
        <p className="success__ref" aria-label="Your registration reference">Reference <b>{receipt.reference}</b></p>
        <p className="small muted" style={{ marginTop: 18 }}>
          Received {new Date(receipt.created_at).toLocaleDateString()} · {receipt.email === 'sent'
            ? 'Confirmation email accepted by the mail provider.' : 'Save this reference. Email confirmation is unverified.'}
        </p>
        {totals.length > 0 && (
          <div className="kpis" style={{ marginTop: 24 }}>
            {totals.map(([key, count]) => <div key={key} className="kpi"><span>{metrics[key]}</span><b>{count}</b></div>)}
          </div>
        )}
        {receipt.status === 'New registrations' && (
        <ol className="numberlist next-steps" style={{ textAlign: 'left', marginTop: 34 }}>
          <li><div><h3>I review your registration</h3><p>Your details and résumé are read by Musharraf, not scored by software.</p></div></li>
          <li><div><h3>Selected candidates are contacted</h3><p>If a pilot place is available and your profile is a fit, you’ll get an email to book a short call.</p></div></li>
          <li><div><h3>We may ask for a little more</h3><p>Sometimes a clarification on your roles, salary range or notice period is needed before we start.</p></div></li>
          <li><div><h3>You decide what happens next</h3><p>Applications are only submitted after a separate approval from you. Registration does not guarantee employment.</p></div></li>
        </ol>
        )}
        <p className="small muted" style={{ marginTop: 26 }}>
          Your latest registration is available in this browser for seven days. On a shared device, clear this site’s cookies when you finish.
          {' '}<Link to="/contact">Contact me</Link> with any questions.
        </p>
        <Link to="/" style={{ marginTop: 18 }} className="btn btn--ghost btn--sm"><ArrowLeft size={15} aria-hidden="true" /> Back to the homepage</Link>
      </div>
    </section>
  )
}

export function NotFound() {
  return (
    <section className="band">
      <div className="container" style={{ maxWidth: 620 }}>
        <p className="eyebrow">404</p>
        <h1>That page isn’t here.</h1>
        <p className="lede" style={{ marginTop: 12 }}>The link may be old or mistyped. Try the homepage, or register for the free pilot.</p>
        <div className="hero__actions">
          <Link to="/" className="btn btn--gold">Go to the homepage <ArrowRight size={16} aria-hidden="true" /></Link>
          <Link to="/apply" className="btn btn--ghost">Apply for the free pilot</Link>
        </div>
      </div>
    </section>
  )
}
