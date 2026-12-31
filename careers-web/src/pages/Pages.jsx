import React, { useRef, useState } from 'react'
import { ArrowRight, Check, Mail, ExternalLink } from 'lucide-react'
import { Link } from '../router.jsx'
import { SUPPORT_EMAIL } from '../config.js'

export function HowItWorks() {
  const steps = [
    {
      when: 'Step 1',
      title: 'Register in about two minutes',
      body: 'Four short sections: who you are, your experience and target roles, your résumé and links, and a consent checkbox. You can go back and edit anything before you submit.',
    },
    {
      when: 'Step 2',
      title: 'A personal review, then a short call',
      body: 'I read every registration myself. If your profile is a fit for the pilot, we book a 15–20 minute call to review your experience, agree the roles and locations worth targeting, and talk through salary and notice period.',
    },
    {
      when: 'Step 3',
      title: 'A shortlist we agree on',
      body: 'I bring you a short list of roles that match what we agreed. You say yes or no to each one. Only the ones you approve move forward.',
    },
    {
      when: 'Step 4',
      title: 'Applications handled and confirmed',
      body: 'Applications go out with the details and answers we prepared together. You get a confirmation for every submission — company, role, date and the reference we hold.',
    },
    {
      when: 'Step 5',
      title: 'Replies, follow-ups and interviews',
      body: 'When a recruiter writes back, I draft the reply for your approval and follow up when a thread goes quiet. Before an interview you get a short preparation note for that specific role.',
    },
  ]
  return (
    <section className="band ambient">
      <div className="container">
        <p className="eyebrow">How it works</p>
        <h1 style={{ maxWidth: '20ch' }}>A calm process, from first message to offer.</h1>
        <p className="lede" style={{ marginTop: 16 }}>
          You will always know what is happening, what needs your decision, and what comes next.
        </p>
        <div className="split" style={{ marginTop: 40 }}>
          <div>
            <ol className="timeline">
              {steps.map((s) => (
                <li key={s.title} className="timeline__item">
                  <span className="timeline__when">{s.when}</span>
                  <h3>{s.title}</h3>
                  <p>{s.body}</p>
                </li>
              ))}
            </ol>
          </div>
          <aside className="glass" style={{ padding: 26 }}>
            <p className="eyebrow" style={{ marginBottom: 7 }}>Your control</p>
            <h3 className="serif" style={{ fontSize: '1.5rem', fontWeight: 400 }}>What you approve, and what you never have to hand over</h3>
            <ul className="featurelist" style={{ marginTop: 14 }}>
              <li><span className="icon" aria-hidden="true"><Check size={15} /></span><div><p className="small"><b>You approve</b> every role before it is submitted and every recruiter reply before it is sent.</p></div></li>
              <li><span className="icon" aria-hidden="true"><Check size={15} /></span><div><p className="small"><b>You decide</b> salary expectations and notice period; we record them once and use the same answers everywhere.</p></div></li>
              <li><span className="icon" aria-hidden="true"><Check size={15} /></span><div><p className="small"><b>You never share</b> email or job-portal passwords, one-time codes, or bank details. Registration does not authorise any application.</p></div></li>
            </ul>
            <div className="hero__actions" style={{ marginTop: 20 }}>
              <Link to="/apply" className="btn btn--gold btn--sm">Apply for the free pilot <ArrowRight size={15} aria-hidden="true" /></Link>
            </div>
          </aside>
        </div>
      </div>
    </section>
  )
}

export function Services() {
  const services = [
    {
      name: 'Profile and résumé review',
      detail: 'Your résumé and LinkedIn read against the roles you want, with the specific edits that make the difference — ordering, wording, and what to leave out.',
    },
    {
      name: 'Job discovery and shortlisting',
      detail: 'Roles gathered from employer career pages, ATS boards and major job sites, filtered for what actually fits your experience, location and salary range.',
    },
    {
      name: 'Application management',
      detail: 'Applications completed with your real details and approved answers, submitted after your approval, and confirmed back to you with a record of every submission.',
    },
    {
      name: 'Recruiter communication support',
      detail: 'Incoming recruiter messages read, summarised and answered with a draft for your approval. Follow-ups when a thread goes quiet; reminders when a reply is due.',
    },
    {
      name: 'Interview preparation',
      detail: 'A short, role-specific brief before each interview: what the team is likely to probe, how to talk about your experience, and the questions worth asking.',
    },
    {
      name: 'Offer and joining support',
      detail: 'Help comparing offers, understanding the timeline, and keeping track of documents and start-date conversations.',
    },
  ]
  return (
    <section className="band ambient">
      <div className="container">
        <p className="eyebrow">Services</p>
        <h1 style={{ maxWidth: '18ch' }}>Everything between “I need a job” and “I got one” — handled with care.</h1>
        <p className="lede" style={{ marginTop: 16 }}>
          One service, six parts. You can use all of it, or start with the part that is slowing you down.
        </p>
        <ul className="numberlist" style={{ marginTop: 36 }}>
          {services.map((s) => (
            <li key={s.name}>
              <div>
                <h3>{s.name}</h3>
                <p>{s.detail}</p>
              </div>
            </li>
          ))}
        </ul>
        <p className="small muted" style={{ marginTop: 22 }}>
          The pilot is free for the first ten candidates. Where a role or country has rules about
          who can be represented, we follow them.
        </p>
      </div>
    </section>
  )
}

export function About() {
  return (
    <section className="band ambient">
      <div className="container">
        <p className="eyebrow">About</p>
        <h1 style={{ maxWidth: '18ch' }}>A personal service, run by one engineer.</h1>
        <div className="split" style={{ marginTop: 30 }}>
          <div className="prose">
            <p className="lede">
              I’m Musharraf Kazi, an AI and software engineer. I started Careers by Musharraf because I
              kept seeing capable people lose good opportunities to something much smaller: an
              unread résumé, an unanswered recruiter message, an application sent to the wrong role.
            </p>
            <h2>What I bring</h2>
            <ul>
              <li>Software engineering experience in enterprise delivery, including time at Wipro.</li>
              <li>Independent consulting and freelance work for international clients.</li>
              <li>Hands-on experience with AI engineering, automation and modern web development.</li>
              <li>A habit of building small, reliable tools that keep work organised — which is how the
                application tracking behind this service started.</li>
            </ul>
            <h2>How I work</h2>
            <p>
              I take a small number of candidates at a time. That is deliberate: your profile gets read
              by a person, not a bot, and every application or reply that carries your name is approved
              by you first. I would rather do careful work for ten people than send a thousand
              applications into the dark.
            </p>
            <h2>What I will not do</h2>
            <ul>
              <li>I will not promise a job or quote placement rates I cannot evidence.</li>
              <li>I will not ask for your email password, job-portal passwords, authentication cookies
                or one-time codes.</li>
              <li>I will not submit an application you have not approved.</li>
              <li>I will not share your details with anyone outside the service.</li>
            </ul>
            <p className="small muted" style={{ marginTop: 20 }}>
              Careers by Musharraf is an independent initiative. My engineering work continues
              separately and is not a part of this service.
            </p>
          </div>
          <aside>
            <div className="panel founder">
              <div className="seal" aria-hidden="true">MK<small>Founder</small></div>
              <div className="bio">
                <h3 className="serif" style={{ fontSize: '1.4rem', fontWeight: 400 }}>Musharraf Kazi</h3>
                <p className="small muted">AI Engineer · Full-stack Engineer · Independent consultant</p>
                <p className="small">Founder of the employment assistance initiative Careers by Musharraf.</p>
              </div>
            </div>
            <div className="panel" style={{ marginTop: 16 }}>
              <p className="eyebrow" style={{ marginBottom: 6 }}>Contact</p>
              <p className="small"><Mail size={14} aria-hidden="true" style={{ display: 'inline', verticalAlign: '-2px' }} /> <a href={`mailto:${SUPPORT_EMAIL}`}>{SUPPORT_EMAIL}</a></p>
              <p className="small muted" style={{ marginTop: 6 }}>Replies usually within one working day.</p>
              <p style={{ marginTop: 12 }}><Link to="/contact" className="btn btn--ghost btn--sm">Send a message <ArrowRight size={14} aria-hidden="true" /></Link></p>
            </div>
          </aside>
        </div>
      </div>
    </section>
  )
}

const FAQS = [
  ['Is the pilot really free?', 'Yes. The first ten places are free while the service is being proven. There is no card on file and no charge during the pilot. If that changes after the pilot, you will be told before anything is billed.'],
  ['Do you apply to jobs for me?', 'Only with your approval, and only after a separate authorisation step. Registration itself does not authorise any applications.'],
  ['What does registration include?', 'Your name and contact details, city and country, employment status, years of experience, current and desired roles, preferred work arrangement, résumé and optional links.'],
  ['What do you do with my résumé?', 'It is stored privately and used only to prepare your profile and applications. You can ask for a copy or ask for it to be deleted at any time.'],
  ['What if I am not selected for the pilot?', 'You will hear from me either way. If a place is not available now, I will offer the waiting list and be honest about timing.'],
  ['Can you guarantee a job or an interview?', 'No. I can promise careful work and transparent communication, not outcomes that depend on employers.'],
  ['Which countries and roles do you support?', 'Mostly technology and professional roles, remote and on-site, in India and internationally. We will confirm on the intake call whether your target market is a good fit.'],
  ['What if I need to change or delete my data?', `Email ${SUPPORT_EMAIL} and it will be corrected or deleted. See the privacy notice for details.`],
]

export function Faq() {
  return (
    <section className="band ambient">
      <div className="container">
        <p className="eyebrow">FAQ</p>
        <h1 style={{ maxWidth: '16ch' }}>Straight answers.</h1>
        <div className="faq" style={{ marginTop: 30, maxWidth: 820 }}>
          {FAQS.map(([q, a], i) => (
            <details key={q} open={i === 0}>
              <summary>{q}</summary>
              <p>{a}</p>
            </details>
          ))}
        </div>
        <p className="small muted" style={{ marginTop: 22 }}>
          Something else? <Link to="/contact">Ask me directly</Link>.
        </p>
      </div>
    </section>
  )
}

export function Privacy() {
  return (
    <section className="band">
      <div className="container prose">
        <p className="eyebrow">Privacy notice</p>
        <h1>What we collect, why, and how long we keep it.</h1>
        <p className="small muted">Last updated 31 December 2026</p>
        <h2>Who we are</h2>
        <p>Careers by Musharraf is operated by Musharraf Kazi as an independent career assistance service. Contact: {SUPPORT_EMAIL}.</p>
        <h2>What we collect</h2>
        <ul>
          <li>Your name, email address, phone number, city and country.</li>
          <li>Your employment status, years of experience, current and desired roles, preferred work arrangement.</li>
          <li>Your résumé file and any links you choose to share (LinkedIn, GitHub, portfolio).</li>
          <li>Contact form enquiries, including your name, email address and message, so I can reply.</li>
          <li>Your registration consent record — what you agreed to and when.</li>
        </ul>
        <p>After registration, a secure cookie lets you check the latest registration from this browser for seven days. Clear this site’s cookies on a shared device after you finish.</p>
        <h2>What you should never send</h2>
        <ul>
          <li>Passwords for your email or job-portal accounts, authentication cookies or one-time codes.</li>
          <li>Bank details, payment details or government identification documents.</li>
          <li>Special-category personal data (health, ethnicity, religion, etc.).</li>
        </ul>
        <h2>Why we use it</h2>
        <ul>
          <li>To review your registration and respond to you.</li>
          <li>To prepare your profile, shortlist roles and — after your separate approval — support applications and recruiter replies.</li>
          <li>To keep a record of what was agreed, submitted and received, so nothing is duplicated or lost.</li>
        </ul>
        <h2>Who can see it</h2>
        <p>Only Musharraf Kazi. Your details are never sold or shared with employers without your approval of a specific application or reply. Storage is private, and résumé files are kept in restricted storage rather than public links.</p>
        <h2>How long we keep it</h2>
        <p>While you are an active candidate and for up to 12 months afterwards, unless you ask us to delete it sooner. If you are not selected for the pilot, your registration is kept only while the waiting list is open.</p>
        <h2>Your rights</h2>
        <p>You can ask for a copy of your data, ask for corrections, withdraw consent, or ask for deletion by emailing {SUPPORT_EMAIL}. We respond within 30 days.</p>
        <h2>Cookies and analytics</h2>
        <p>This website does not use advertising cookies or third-party tracking. A strictly necessary cookie may be used to keep your registration session working.</p>
      </div>
    </section>
  )
}

export function Terms() {
  return (
    <section className="band">
      <div className="container prose">
        <p className="eyebrow">Terms of service</p>
        <h1>The basis on which this service is provided.</h1>
        <p className="small muted">Last updated 31 December 2026</p>
        <h2>The service</h2>
        <p>Careers by Musharraf provides career assistance: profile review, job discovery, application preparation and management support, recruiter communication support and interview preparation. It is a personal service provided by Musharraf Kazi.</p>
        <h2>No guarantee of employment</h2>
        <p>The service does not guarantee interviews, offers or employment. Outcomes depend on employers, your experience and the market. We do not publish or promise placement rates.</p>
        <h2>Free pilot</h2>
        <p>The first ten places are free. We may end the pilot or change the service for future candidates; candidates already in the pilot will be told before any change affects them.</p>
        <h2>Your responsibilities</h2>
        <ul>
          <li>Provide accurate information. Applications are prepared from what you tell us.</li>
          <li>Confirm that we may act on your behalf only through the separate authorisation step.</li>
          <li>Do not use the service to misrepresent your experience, work authorization or qualifications.</li>
        </ul>
        <h2>Applications and employers</h2>
        <p>Applications are submitted only after your approval. We follow the terms of the job sites and employer application systems we use. You are responsible for your own decisions about offers.</p>
        <h2>Data</h2>
        <p>Your data is handled as described in the privacy notice. You can withdraw consent, request corrections or request deletion at any time.</p>
        <h2>Contact</h2>
        <p>Questions about these terms: {SUPPORT_EMAIL}.</p>
      </div>
    </section>
  )
}

export function Contact() {
  const [state, setState] = useState('idle')
  const [error, setError] = useState('')
  const submission = useRef(null)
  async function submit(event) {
    event.preventDefault()
    if (state === 'saving') return
    setState('saving')
    setError('')
    const fields = Object.fromEntries(new FormData(event.currentTarget))
    try {
      submission.current ||= crypto.randomUUID()
      const response = await fetch('/api/intake', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...fields, action: 'contact', submission_id: submission.current }),
        signal: AbortSignal.timeout(20000),
      })
      const result = await response.json().catch(() => null)
      if (response.status === 201 && result?.saved === true) {
        setState('saved')
        return
      }
      setError(result?.error || 'The inbox is unavailable. Please email me directly.')
    } catch {
      setError('I could not confirm receipt. Please retry here or email me directly.')
    }
    setState('idle')
  }
  return (
    <section className="band ambient">
      <div className="container split">
        <div>
          <p className="eyebrow">Contact</p>
          <h1>Ask a question before you register.</h1>
          <p className="lede" style={{ marginTop: 16 }}>
            Not sure whether the pilot is right for your situation? Send a note and I’ll reply
            personally, usually within one working day.
          </p>
          <div className="panel" style={{ marginTop: 24, maxWidth: 460 }}>
            <p className="eyebrow" style={{ marginBottom: 6 }}>Direct</p>
            <p><Mail size={15} aria-hidden="true" style={{ display: 'inline', verticalAlign: '-2px' }} /> <a href={`mailto:${SUPPORT_EMAIL}`}>{SUPPORT_EMAIL}</a></p>
            <p className="small muted" style={{ marginTop: 8 }}>
              For registration, the <Link to="/apply">two-minute form</Link> is the quickest route.
            </p>
          </div>
        </div>
        {state === 'saved' ? (
          <div className="form-card" role="status">
            <p className="eyebrow">Message received</p>
            <h2 className="serif">Thank you for getting in touch.</h2>
            <p className="lede">Your message is in my private inbox. I’ll reply to the address you provided.</p>
            <Link className="btn btn--ghost" to="/">Back to the homepage</Link>
          </div>
        ) : (
          <form className="form-card" onSubmit={submit} aria-busy={state === 'saving'}>
            <h2 className="serif" style={{ fontSize: '1.5rem', fontWeight: 400, marginBottom: 16 }}>Send a message</h2>
            <div className="field">
              <label htmlFor="c-name">Your name</label>
              <input id="c-name" name="name" autoComplete="name" maxLength={120} disabled={state === 'saving'} required />
            </div>
            <div className="field">
              <label htmlFor="c-email">Email</label>
              <input id="c-email" name="email" type="email" autoComplete="email" maxLength={200} disabled={state === 'saving'} required />
            </div>
            <div className="field">
              <label htmlFor="c-msg">What would you like to ask?</label>
              <textarea id="c-msg" name="message" maxLength={3000} disabled={state === 'saving'} required />
              <p className="small muted">Only include details needed to answer your question. See the <Link to="/privacy">privacy notice</Link>.</p>
            </div>
            {error && <p role="alert" className="alert alert--error">{error}</p>}
            <button type="submit" disabled={state === 'saving'} className="btn btn--gold">
              {state === 'saving' ? 'Saving…' : 'Send message'}
            </button>
          </form>
        )}
      </div>
    </section>
  )
}
