import React, { useMemo, useState } from 'react'
import { Link } from '../router.jsx'
import { Check, ArrowRight, ArrowLeft, LayoutDashboard, Users, FileText, Send, MessagesSquare, CalendarCheck, Award, LifeBuoy, ShieldCheck, Settings, Inbox } from 'lucide-react'

export function RegistrationSuccess() {
  const ref = useMemo(() => {
    try {
      return new URLSearchParams(window.location.search).get('ref') || ''
    } catch {
      return ''
    }
  }, [])
  return (
    <section className="band ambient">
      <div className="container success">
        <div className="success__mark" aria-hidden="true"><Check size={28} /></div>
        <p className="eyebrow" style={{ justifyContent: 'center' }}>Registration received</p>
        <h1>Thank you for registering.</h1>
        <p className="lede" style={{ marginInline: 'auto', marginTop: 14 }}>
          We have received your information. Your profile will be reviewed personally — usually within two working days.
        </p>
        {ref ? (
          <p className="success__ref" aria-label="Your registration reference">
            Reference <b>{ref}</b>
          </p>
        ) : null}
        <ol className="numberlist next-steps" style={{ textAlign: 'left', marginTop: 34 }}>
          <li><div><h3>I review your registration</h3><p>Your details and résumé are read by Musharraf, not scored by software.</p></div></li>
          <li><div><h3>Selected candidates are contacted</h3><p>If a pilot place is available and your profile is a fit, you’ll get an email to book a short call.</p></div></li>
          <li><div><h3>We may ask for a little more</h3><p>Sometimes a clarification on your roles, salary range or notice period is needed before we start.</p></div></li>
          <li><div><h3>You decide what happens next</h3><p>Applications are only submitted after a separate approval from you. Registration does not guarantee employment.</p></div></li>
        </ol>
        <p className="small muted" style={{ marginTop: 26 }}>
          Nothing else to do right now. Questions? <Link to="/contact">Contact me</Link> — quote your reference.
        </p>
        <p style={{ marginTop: 18 }}>
          <Link to="/" className="btn btn--ghost btn--sm"><ArrowLeft size={15} aria-hidden="true" /> Back to the homepage</Link>
        </p>
      </div>
    </section>
  )
}

/* ---------------- Candidate dashboard (synthetic preview) ---------------- */

const CAND_NAV = [
  ['Overview', LayoutDashboard], ['My profile', Users], ['My resumes', FileText], ['Job preferences', Settings],
  ['Applications', Send], ['Recruiter responses', MessagesSquare], ['Interviews', CalendarCheck],
  ['Offers', Award], ['Documents', FileText], ['Support', LifeBuoy], ['Privacy & settings', ShieldCheck],
]

const SAMPLE_APPS = [
  { company: 'Northwind Labs', title: 'AI Engineer', date: '20 Dec', platform: 'Employer site', status: 'Confirmed', tone: 'ok' },
  { company: 'Contoso AI', title: 'Machine Learning Engineer', date: '20 Dec', platform: 'Employer site', status: 'Confirmed', tone: 'ok' },
  { company: 'Fabrikam', title: 'Senior AI Engineer', date: '21 Dec', platform: 'Portal', status: 'Confirmed', tone: 'ok' },
  { company: 'Litware', title: 'AI Platform Engineer', date: '21 Dec', platform: 'Job board', status: 'Awaiting reply', tone: 'info' },
  { company: 'Adventure Works', title: 'LLM Engineer', date: '21 Dec', platform: 'Job board', status: 'Confirmed', tone: 'ok' },
  { company: 'Tailspin', title: 'Applied AI Engineer', date: '21 Dec', platform: 'Employer site', status: 'Under review', tone: 'warn' },
]

const SAMPLE_INTERVIEWS = [
  { company: 'Northwind Labs', role: 'AI Engineer', when: 'Mon 5 Jan · 10:30 IST', round: 'Round 1 — screening', state: 'Confirmed', tone: 'ok' },
  { company: 'Contoso AI', role: 'Machine Learning Engineer', when: 'Wed 7 Jan · 15:00 IST', round: 'Technical conversation', state: 'To confirm', tone: 'warn' },
]

const SAMPLE_OFFERS = [
  { company: '—', role: 'No offers yet', detail: 'When an offer arrives it will appear here with the date, compensation (if shared) and your decision.', tone: 'mute' },
]

export function CandidatePreview() {
  const [view, setView] = useState('Overview')
  return (
    <section className="band">
      <div className="container">
        <span className="preview-ribbon">Preview · sample data only</span>
        <h1 style={{ fontSize: 'var(--fs-2xl)' }}>Candidate dashboard</h1>
        <p className="lede" style={{ marginTop: 10, marginBottom: 24 }}>
          The candidate-side view we will build once secure candidate logins are enabled. Every number
          on this page is sample data for layout review — no real candidate is shown.
        </p>
        <div className="dash">
          <aside className="dash__side">
            <b>My search</b>
            <nav aria-label="Candidate navigation">
              {CAND_NAV.map(([label, Icon]) => (
                <a
                  key={label}
                  href={`#${label}`}
                  aria-current={view === label ? 'true' : undefined}
                  onClick={(e) => { e.preventDefault(); setView(label) }}
                >
                  <Icon size={15} aria-hidden="true" /> {label}
                </a>
              ))}
            </nav>
          </aside>
          <div className="dash__main">
            <div className="dash__top">
              <div>
                <p className="tiny muted" style={{ letterSpacing: '0.1em', textTransform: 'uppercase' }}>{view}</p>
                <h2 className="serif">Good morning, Demo Candidate</h2>
              </div>
              <span className="badge badge--ok">Search active</span>
            </div>

            {view === 'Overview' && (
              <>
                <div className="kpis">
                  <div className="kpi"><span>Profile readiness</span><b>100%</b><small>Ready for applications</small></div>
                  <div className="kpi"><span>Applications</span><b>6</b><small>All confirmed</small></div>
                  <div className="kpi"><span>Recruiter replies</span><b>2</b><small>1 awaiting your OK</small></div>
                  <div className="kpi"><span>Interviews</span><b>2</b><small>Next: 5 Jan</small></div>
                </div>
                <div className="panel" style={{ marginBottom: 16 }}>
                  <h3 style={{ marginBottom: 8 }}>Needs your attention</h3>
                  <ul className="featurelist">
                    <li><span className="icon" aria-hidden="true"><MessagesSquare size={15} /></span><div><p className="small"><b>Contoso AI</b> asked for a 15-minute call — reply draft is ready for your approval.</p></div></li>
                    <li><span className="icon" aria-hidden="true"><FileText size={15} /></span><div><p className="small">Your résumé has not been refreshed since September. A one-line summary update is suggested.</p></div></li>
                  </ul>
                </div>
                <div className="tablewrap">
                  <table className="data">
                    <caption>Recent applications</caption>
                    <thead><tr><th scope="col">Company</th><th scope="col">Role</th><th scope="col">Date</th><th scope="col">Status</th></tr></thead>
                    <tbody>
                      {SAMPLE_APPS.slice(0, 4).map((a) => (
                        <tr key={a.company}>
                          <td>{a.company}</td><td>{a.title}</td><td className="num">{a.date}</td>
                          <td><span className={`badge badge--${a.tone}`}>{a.status}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}

            {view === 'Applications' && (
              <div className="tablewrap">
                <table className="data">
                  <caption>Applications — sample data</caption>
                  <thead><tr><th scope="col">Company</th><th scope="col">Job title</th><th scope="col">Applied</th><th scope="col">Source</th><th scope="col">Status</th></tr></thead>
                  <tbody>
                    {SAMPLE_APPS.map((a) => (
                      <tr key={a.company + a.title}>
                        <td>{a.company}</td><td>{a.title}</td><td className="num">{a.date}</td><td>{a.platform}</td>
                        <td><span className={`badge badge--${a.tone}`}>{a.status}</span></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {view === 'Interviews' && (
              <div className="tablewrap">
                <table className="data">
                  <caption>Upcoming interviews — sample data</caption>
                  <thead><tr><th scope="col">Company</th><th scope="col">Role</th><th scope="col">When</th><th scope="col">Round</th><th scope="col">Status</th></tr></thead>
                  <tbody>
                    {SAMPLE_INTERVIEWS.map((i) => (
                      <tr key={i.company}>
                        <td>{i.company}</td><td>{i.role}</td><td>{i.when}</td><td>{i.round}</td>
                        <td><span className={`badge badge--${i.tone}`}>{i.state}</span></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {view === 'Offers' && (
              <div className="panel">
                <h3>Offers</h3>
                <p className="small muted" style={{ marginTop: 6 }}>
                  When an offer arrives it appears here with the date, compensation (if shared), your decision
                  and the expected joining date. Sample data only.
                </p>
                <div className="tablewrap" style={{ marginTop: 14 }}>
                  <table className="data">
                    <thead><tr><th scope="col">Company</th><th scope="col">Role</th><th scope="col">Offer date</th><th scope="col">Decision</th><th scope="col">Joining</th></tr></thead>
                    <tbody><tr><td>—</td><td>No offers yet</td><td>—</td><td><span className="badge badge--mute">Pending</span></td><td>—</td></tr></tbody>
                  </table>
                </div>
              </div>
            )}

            {!['Overview', 'Applications', 'Interviews', 'Offers'].includes(view) && (
              <div className="panel">
                <h3>{view}</h3>
                <p className="small muted" style={{ marginTop: 6 }}>
                  This section is part of the candidate dashboard design but is not built in this preview.
                  The preview covers Overview, Applications, Interviews and Offers.
                </p>
              </div>
            )}
          </div>
        </div>
        <p className="small muted" style={{ marginTop: 18 }}>
          <Link to="/" className="btn btn--ghost btn--sm"><ArrowLeft size={15} aria-hidden="true" /> Back to the website</Link>
        </p>
      </div>
    </section>
  )
}

/* ---------------- Admin dashboard (synthetic preview) ---------------- */

const ADMIN_NAV = [
  ['Overview', LayoutDashboard], ['Candidate intake', Inbox], ['Candidates', Users], ['Campaigns', Send],
  ['Applications', FileText], ['Answer intelligence', MessagesSquare], ['Recruiter responses', MessagesSquare],
  ['Interviews', CalendarCheck], ['Offers & placements', Award], ['Platform health', ShieldCheck],
  ['Reports', FileText], ['Settings', Settings],
]

const INTAKE_ROWS = [
  { ref: 'MK-C-7Q4K2M', name: 'Sample Candidate A', roles: 'AI Engineer, ML Engineer', place: 'Pune, India', received: 'Today 09:14', state: 'Awaiting review', tone: 'warn' },
  { ref: 'MK-C-2H9ZXA', name: 'Sample Candidate B', roles: 'Data Analyst', place: 'Hyderabad, India', received: 'Yesterday 18:02', state: 'Call booked', tone: 'info' },
  { ref: 'MK-C-5T1PRD', name: 'Sample Candidate C', roles: 'Backend Engineer', place: 'Remote, India', received: '27 Dec 11:30', state: 'Needs résumé', tone: 'err' },
  { ref: 'MK-C-8M3VQE', name: 'Sample Candidate D', roles: 'Frontend Engineer', place: 'Mumbai, India', received: '26 Dec 16:45', state: 'Approved', tone: 'ok' },
]

const QUEUE = [
  { when: '09:14', text: 'Sample Candidate A registered — review profile and résumé', tone: 'warn', action: 'Open intake' },
  { when: '08:40', text: 'Interview confirmed: Northwind Labs, 5 Jan 10:30 IST — prep note due', tone: 'info', action: 'Prepare note' },
  { when: 'Yesterday', text: 'Sample Candidate C: résumé missing — request from candidate', tone: 'err', action: 'Send request' },
  { when: 'Yesterday', text: 'Authorization pending for Sample Candidate D', tone: 'warn', action: 'Review' },
]

const ADMIN_APPS = [
  { cand: 'MK-0004', company: 'Northwind Labs', title: 'AI Engineer', platform: 'Employer site', date: '20 Dec', state: 'Verified', tone: 'ok' },
  { cand: 'MK-0004', company: 'Contoso AI', title: 'ML Engineer', platform: 'Employer site', date: '20 Dec', state: 'Verified', tone: 'ok' },
  { cand: 'MK-0005', company: 'Litware', title: 'AI Platform Engineer', platform: 'Job board', date: '21 Dec', state: 'Awaiting reply', tone: 'info' },
  { cand: 'MK-0005', company: 'Tailspin', title: 'Applied AI Engineer', platform: 'Employer site', date: '21 Dec', state: 'Under review', tone: 'warn' },
  { cand: 'MK-0005', company: 'Wingtip Toys', title: 'AI Engineer', platform: 'Employer site', date: '21 Dec', state: 'Needs answer', tone: 'err' },
]

const PLATFORM_BARS = [
  { name: 'Employer sites', n: 18, pct: 72 },
  { name: 'ZipRecruiter', n: 9, pct: 36 },
  { name: 'MyGreenhouse', n: 6, pct: 24 },
  { name: 'Wellfound', n: 4, pct: 16 },
  { name: 'Indeed', n: 2, pct: 8 },
]

export function AdminPreview() {
  const [view, setView] = useState('Overview')
  return (
    <section className="band">
      <div className="container">
        <span className="preview-ribbon">Preview · sample data only</span>
        <h1 style={{ fontSize: 'var(--fs-2xl)' }}>Operator console — golden refresh</h1>
        <p className="lede" style={{ marginTop: 10, marginBottom: 24 }}>
          A design preview of the upgraded operator console: the same actions as the existing private
          console, restyled on the golden system with an intake inbox and an action queue.
        </p>
        <div className="dash">
          <aside className="dash__side">
            <b>MK Careers Ops</b>
            <nav aria-label="Operator navigation">
              {ADMIN_NAV.map(([label, Icon]) => (
                <a
                  key={label}
                  href={`#${label}`}
                  aria-current={view === label ? 'true' : undefined}
                  onClick={(e) => { e.preventDefault(); setView(label) }}
                >
                  <Icon size={15} aria-hidden="true" /> {label}
                </a>
              ))}
            </nav>
          </aside>
          <div className="dash__main">
            <div className="dash__top">
              <div>
                <p className="tiny muted" style={{ letterSpacing: '0.1em', textTransform: 'uppercase' }}>Overview · last 30 days</p>
                <h2 className="serif">Good morning, Musharraf</h2>
              </div>
              <span className="badge badge--warn">4 items need attention</span>
            </div>

            <div className="kpis">
              <div className="kpi"><span>New registrations</span><b>4</b><small>2 awaiting review</small></div>
              <div className="kpi"><span>Candidate intake</span><b>2</b><small>1 not yet contacted</small></div>
              <div className="kpi"><span>Active candidates</span><b>3</b><small>2 live, 1 dry run</small></div>
              <div className="kpi"><span>Verified applications</span><b>12</b><small>0 duplicates</small></div>
              <div className="kpi"><span>Recruiter responses</span><b>5</b><small>2 need approval</small></div>
              <div className="kpi"><span>Interviews</span><b>2</b><small>Next: 5 Jan</small></div>
            </div>

            {view === 'Overview' && (
              <>
                <div className="split split--even" style={{ gap: 16, marginBottom: 16 }}>
                  <div className="panel">
                    <h3 style={{ marginBottom: 8 }}>Action queue</h3>
                    <ul className="featurelist">
                      {QUEUE.map((q) => (
                        <li key={q.text} style={{ gridTemplateColumns: '1fr' }}>
                          <div>
                            <p className="small"><span className={`badge badge--${q.tone}`}>{q.when}</span> {q.text}</p>
                          </div>
                        </li>
                      ))}
                    </ul>
                  </div>
                  <div className="panel">
                    <h3 style={{ marginBottom: 10 }}>Applications by platform</h3>
                    <div className="chart" role="img" aria-label="Applications by platform: Employer sites 18, ZipRecruiter 9, MyGreenhouse 6, Wellfound 4, Indeed 2">
                      {PLATFORM_BARS.map((b) => (
                        <div className="chart__row" key={b.name}>
                          <span>{b.name}</span>
                          <span className="chart__bar"><i style={{ width: `${b.pct}%` }} /></span>
                          <span className="chart__val num">{b.n}</span>
                        </div>
                      ))}
                    </div>
                    <table className="data" style={{ marginTop: 12, minWidth: 0 }}>
                      <caption style={{ fontSize: '0.78rem' }}>Underlying values (accessible table)</caption>
                      <thead><tr><th scope="col">Platform</th><th scope="col">Applications</th></tr></thead>
                      <tbody>
                        {PLATFORM_BARS.map((b) => (<tr key={b.name}><td>{b.name}</td><td className="num">{b.n}</td></tr>))}
                      </tbody>
                    </table>
                  </div>
                </div>
                <div className="panel">
                  <h3 style={{ marginBottom: 10 }}>Conversion (sample)</h3>
                  <div className="funnel">
                    {[
                      ['Applications', 39, '100%'],
                      ['Recruiter replies', 5, '13%'],
                      ['Interviews', 2, '5%'],
                      ['Offers', 0, '0%'],
                    ].map(([label, n, pct], i) => (
                      <div className="funnel__step" key={label}>
                        <span>{label}</span>
                        <span className="funnel__bar" style={{ width: `${100 - i * 12}%` }}><i style={{ width: '100%' }} /><span>{n} · {pct}</span></span>
                        <span className="num muted" style={{ textAlign: 'right' }}>{n}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </>
            )}

            {view === 'Candidate intake' && (
              <>
                <div className="tablewrap">
                  <table className="data">
                    <caption>Registration inbox — sample data</caption>
                    <thead><tr><th scope="col">Reference</th><th scope="col">Candidate</th><th scope="col">Target roles</th><th scope="col">Location</th><th scope="col">Received</th><th scope="col">Status</th><th scope="col">Action</th></tr></thead>
                    <tbody>
                      {INTAKE_ROWS.map((r) => (
                        <tr key={r.ref}>
                          <td><span className="num">{r.ref}</span></td><td>{r.name}</td><td>{r.roles}</td><td>{r.place}</td><td className="num">{r.received}</td>
                          <td><span className={`badge badge--${r.tone}`}>{r.state}</span></td>
                          <td><span className="btn btn--ghost btn--sm" aria-hidden="true">Review</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <p className="small muted" style={{ marginTop: 10 }}>
                  In production this list is read from the private intake store; “Review” opens the submission and lets you
                  import it as a candidate workspace (authorization stays pending until you approve it).
                </p>
              </>
            )}

            {view === 'Applications' && (
              <div className="tablewrap">
                <table className="data">
                  <caption>Applications — sample data</caption>
                  <thead><tr><th scope="col">Candidate</th><th scope="col">Company</th><th scope="col">Title</th><th scope="col">Platform</th><th scope="col">Applied</th><th scope="col">Status</th></tr></thead>
                  <tbody>
                    {ADMIN_APPS.map((a) => (
                      <tr key={a.cand + a.company}>
                        <td className="num">{a.cand}</td><td>{a.company}</td><td>{a.title}</td><td>{a.platform}</td><td className="num">{a.date}</td>
                        <td><span className={`badge badge--${a.tone}`}>{a.state}</span></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {!['Overview', 'Candidate intake', 'Applications'].includes(view) && (
              <div className="panel">
                <h3>{view}</h3>
                <p className="small muted" style={{ marginTop: 6 }}>
                  This section exists in the existing private operator console (candidates, campaign controls,
                  platform health, reports). The golden refresh preview demonstrates Overview, Candidate intake
                  and Applications.
                </p>
              </div>
            )}
          </div>
        </div>
        <p className="small muted" style={{ marginTop: 18 }}>
          <Link to="/" className="btn btn--ghost btn--sm"><ArrowLeft size={15} aria-hidden="true" /> Back to the website</Link>
        </p>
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
