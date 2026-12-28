import React from 'react'
import {
  ArrowRight,
  Check,
  Search,
  Send,
  MessagesSquare,
  CalendarCheck,
  ShieldCheck,
  Compass,
  FileText,
  UserRound,
  Clock,
} from 'lucide-react'
import { Link } from '../router.jsx'

const JOURNEY = [
  { label: 'Registration reviewed personally', sub: 'Your details and résumé, read by a person', time: 'Within 2 days', done: true },
  { label: 'Profile & preferences agreed', sub: 'Roles, locations, salary, notice period', time: 'Day 2–3', done: true },
  { label: 'Curated job matches shared', sub: 'Only roles that fit what we agreed', time: 'Ongoing', done: false },
  { label: 'Applications submitted & tracked', sub: 'With confirmation for every submission', time: 'Ongoing', done: false },
  { label: 'Recruiter replies & interviews', sub: 'Replies drafted for you to approve; interview prep', time: 'As they arrive', done: false },
]

const PROBLEMS = [
  {
    title: 'Applying feels like a second job',
    body: 'Hundreds of listings, each with its own form, and no way to tell which ones are worth the time. We shortlist roles that fit your experience and handle the repetitive applications.',
  },
  {
    title: 'Your profile undersells your work',
    body: 'A résumé written for a different market or role can hide good experience. We review your profile against the roles you actually want.',
  },
  {
    title: 'Recruiter messages get missed',
    body: 'Replies, scheduling threads and follow-ups arrive while you are busy. We keep the thread alive and draft answers for you to approve.',
  },
  {
    title: 'Interviews arrive before you feel ready',
    body: 'We help you prepare with the specific context of the role — what they will probe, what you should be ready to explain, and the questions to ask.',
  },
]

export default function Home() {
  return (
    <>
      {/* ---------- HERO ---------- */}
      <section className="hero ambient">
        <div className="container hero__grid">
          <div>
            <p className="eyebrow">Career assistance · Free pilot</p>
            <h1 className="display">
              A helping hand for your <em>next career move.</em>
            </h1>
            <p className="hero__copy">
              From improving your profile to finding opportunities and preparing for interviews, I’ll
              help you manage your job search personally — one candidate at a time.
            </p>
            <div className="hero__actions">
              <Link to="/apply" className="btn btn--gold">
                Apply for the free pilot <ArrowRight size={17} aria-hidden="true" />
              </Link>
              <Link to="/how-it-works" className="btn btn--ghost">
                See how it works
              </Link>
            </div>
            <p className="hero__note">
              <ShieldCheck size={16} aria-hidden="true" /> A 2-minute registration. No payment details,
              no passwords — ever.
            </p>
          </div>

          <aside className="glass journey" aria-label="Example candidate journey">
            <div className="journey__head">
              <b>Your first two weeks</b>
              <span>Illustrative example</span>
            </div>
            <ol className="journey__steps">
              {JOURNEY.map((s) => (
                <li key={s.label} className="journey__step">
                  <span className="journey__dot" data-done={s.done} aria-hidden="true">
                    {s.done ? <Check size={13} /> : null}
                  </span>
                  <span>
                    <b>{s.label}</b>
                    <small>{s.sub}</small>
                  </span>
                  <span className="journey__time">{s.time}</span>
                </li>
              ))}
            </ol>
            <div className="journey__foot">
              <span>Illustrative example of the service — not a real candidate outcome.</span>
            </div>
          </aside>
        </div>
      </section>

      {/* ---------- STAT STRIP (service facts, not invented results) ---------- */}
      <section className="container">
        <div className="statstrip" aria-label="How the pilot works in numbers">
          <div>
            <b className="num">10</b>
            <span>free pilot places for the first candidates</span>
          </div>
          <div>
            <b className="num">~2 min</b>
            <span>to register; the rest we do together</span>
          </div>
          <div>
            <b className="num">1</b>
            <span>person reviews every profile — me</span>
          </div>
          <div>
            <b className="num">4</b>
            <span>short steps to your first curated shortlist</span>
          </div>
        </div>
      </section>

      {/* ---------- PROBLEMS ---------- */}
      <section className="band">
        <div className="container split">
          <div className="section-head">
            <p className="eyebrow">Why it feels hard</p>
            <h2>Looking for work is a full-time job on top of your job.</h2>
            <p className="lede">
              It is not a lack of ability that slows people down. It is the volume of applications,
              the silence after them, and the admin in between.
            </p>
          </div>
          <ol className="numberlist">
            {PROBLEMS.map((p) => (
              <li key={p.title}>
                <div>
                  <h3>{p.title}</h3>
                  <p>{p.body}</p>
                </div>
              </li>
            ))}
          </ol>
        </div>
      </section>

      {/* ---------- HOW IT WORKS ---------- */}
      <section className="band band--warm" id="process">
        <div className="container split">
          <div className="section-head">
            <p className="eyebrow">How the service works</p>
            <h2>Four steps, and you always know where things stand.</h2>
            <p className="lede">
              You stay in control of every submission and every reply. Nothing is sent in your name
              without your approval.
            </p>
          </div>
          <ol className="timeline">
            <li className="timeline__item">
              <span className="timeline__when">Step 1 — Register</span>
              <h3>Tell me where you are and where you want to go</h3>
              <p>A short form: your details, experience, target roles and your résumé. Two minutes.</p>
            </li>
            <li className="timeline__item">
              <span className="timeline__when">Step 2 — Personal review</span>
              <h3>I read your profile and we agree a plan</h3>
              <p>
                A short call to check your résumé, clarify the roles and locations that make sense, and
                confirm how you want applications handled.
              </p>
            </li>
            <li className="timeline__item">
              <span className="timeline__when">Step 3 — Applications</span>
              <h3>Curated shortlist and managed applications</h3>
              <p>
                You see each role before it is submitted, and you get a confirmation for every
                application that goes out.
              </p>
            </li>
            <li className="timeline__item">
              <span className="timeline__when">Step 4 — Conversations</span>
              <h3>Recruiter replies and interview preparation</h3>
              <p>
                Reply drafts for your approval, follow-ups when a thread goes quiet, and preparation
                notes before each interview.
              </p>
            </li>
          </ol>
        </div>
      </section>

      {/* ---------- SUPPORT + JOB DISCOVERY ---------- */}
      <section className="band">
        <div className="container split split--flip">
          <div className="section-head">
            <p className="eyebrow">Personalised career support</p>
            <h2>Honest advice, from someone who has sat on both sides of the hiring table.</h2>
            <p className="lede">
              You get a named person who knows your profile — not a queue, a bot or a template.
              I build software by trade and have worked with teams in India and abroad; that is
              the perspective I bring to your application.
            </p>
            <ul className="featurelist" style={{ marginTop: 22 }}>
              <li>
                <span className="icon" aria-hidden="true"><UserRound size={17} /></span>
                <div>
                  <h3>Profile review</h3>
                  <p>Résumé and LinkedIn read against the roles you want, with specific edits.</p>
                </div>
              </li>
              <li>
                <span className="icon" aria-hidden="true"><Compass size={17} /></span>
                <div>
                  <h3>Role targeting</h3>
                  <p>Which titles, seniority and locations are realistic for you right now.</p>
                </div>
              </li>
              <li>
                <span className="icon" aria-hidden="true"><FileText size={17} /></span>
                <div>
                  <h3>Application quality</h3>
                  <p>Answers to screening questions prepared from your real experience.</p>
                </div>
              </li>
            </ul>
          </div>
          <div>
            <div className="glass" style={{ padding: '26px 26px 20px' }}>
              <p className="eyebrow" style={{ marginBottom: 8 }}>Job discovery &amp; applications</p>
              <h3 className="serif" style={{ fontSize: '1.6rem', fontWeight: 400 }}>
                The searching, filling and following up — handled.
              </h3>
              <ul className="featurelist" style={{ marginTop: 14 }}>
                <li>
                  <span className="icon" aria-hidden="true"><Search size={17} /></span>
                  <div>
                    <h3>Shortlists you can read in a minute</h3>
                    <p>Roles matched to your stated preferences, with the reasoning in one line.</p>
                  </div>
                </li>
                <li>
                  <span className="icon" aria-hidden="true"><Send size={17} /></span>
                  <div>
                    <h3>Applications that actually go out</h3>
                    <p>Long forms, repeated questions and uploads handled without losing detail.</p>
                  </div>
                </li>
                <li>
                  <span className="icon" aria-hidden="true"><MessagesSquare size={17} /></span>
                  <div>
                    <h3>Recruiter threads kept alive</h3>
                    <p>Drafts for your approval, reminders when a reply is due, and follow-ups.</p>
                  </div>
                </li>
                <li>
                  <span className="icon" aria-hidden="true"><CalendarCheck size={17} /></span>
                  <div>
                    <h3>Interview preparation</h3>
                    <p>Role-specific notes: what they will probe and what you should ask back.</p>
                  </div>
                </li>
              </ul>
            </div>
          </div>
        </div>
      </section>

      {/* ---------- EXAMPLE JOURNEY ---------- */}
      <section className="band band--warm">
        <div className="container">
          <div className="section-head">
            <p className="eyebrow">What week one looks like</p>
            <h2>An example of the service in motion.</h2>
            <p className="lede">Illustrative only — your plan depends on your experience and goals.</p>
          </div>
          <div className="split split--even" style={{ marginTop: 28 }}>
            <div className="panel">
              <p className="tiny muted" style={{ letterSpacing: '0.12em', textTransform: 'uppercase' }}>Before</p>
              <h3 style={{ marginTop: 6 }}>A scattered search</h3>
              <ul className="featurelist" style={{ marginTop: 10 }}>
                <li><span className="icon" aria-hidden="true"><Clock size={16} /></span><div><p>Applications sent late at night across five job boards, with no record of what was sent where.</p></div></li>
                <li><span className="icon" aria-hidden="true"><MessagesSquare size={16} /></span><div><p>Two recruiter emails unanswered for a week.</p></div></li>
                <li><span className="icon" aria-hidden="true"><FileText size={16} /></span><div><p>One résumé used for every role, including a senior one it did not support.</p></div></li>
              </ul>
            </div>
            <div className="panel">
              <p className="tiny muted" style={{ letterSpacing: '0.12em', textTransform: 'uppercase' }}>After two weeks</p>
              <h3 style={{ marginTop: 6 }}>A managed search</h3>
              <ul className="featurelist" style={{ marginTop: 10 }}>
                <li><span className="icon" aria-hidden="true"><Check size={16} /></span><div><p>One shortlist agreed with you; every application confirmed and logged.</p></div></li>
                <li><span className="icon" aria-hidden="true"><Check size={16} /></span><div><p>Recruiter replies drafted for your approval within a day.</p></div></li>
                <li><span className="icon" aria-hidden="true"><Check size={16} /></span><div><p>A résumé that matches the roles you are targeting, and a plan for the first interview.</p></div></li>
              </ul>
            </div>
          </div>
        </div>
      </section>

      {/* ---------- FOUNDER ---------- */}
      <section className="band">
        <div className="container split">
          <div className="section-head">
            <p className="eyebrow">Who you are working with</p>
            <h2>Hi, I’m Musharraf.</h2>
            <p className="lede">
              I’m an independent AI and software engineer. I’ve spent my career building software for
              enterprises and international clients, and I’m starting this service to help a small
              number of people run a better job search.
            </p>
            <p className="muted" style={{ marginTop: 12 }}>
              You deal with me directly — my name is on the service, and so is my accountability.
            </p>
            <p style={{ marginTop: 18 }}>
              <Link to="/about" className="btn btn--ghost btn--sm">
                Read more about my background <ArrowRight size={15} aria-hidden="true" />
              </Link>
            </p>
          </div>
          <div className="panel founder">
            <div className="seal" aria-hidden="true">
              MK
              <small>Est. 2026</small>
            </div>
            <div className="bio">
              <h3 className="serif" style={{ fontSize: '1.35rem', fontWeight: 400 }}>Musharraf Kazi</h3>
              <p className="small muted">AI Engineer · Full-stack Engineer · Founder, Careers by Musharraf</p>
              <ul className="featurelist">
                <li><span className="icon" aria-hidden="true"><Check size={15} /></span><div><p className="small">Software engineering experience including enterprise delivery at Wipro.</p></div></li>
                <li><span className="icon" aria-hidden="true"><Check size={15} /></span><div><p className="small">Independent consulting and freelance projects for international clients.</p></div></li>
                <li><span className="icon" aria-hidden="true"><Check size={15} /></span><div><p className="small">Hands-on with AI engineering, automation and modern web development.</p></div></li>
              </ul>
            </div>
          </div>
        </div>
      </section>

      {/* ---------- PILOT ---------- */}
      <section className="band band--warm">
        <div className="container">
          <div className="glass pilot">
            <div>
              <p className="eyebrow">The free pilot</p>
              <h2>Ten places. No charge. Real attention.</h2>
              <p className="lede" style={{ marginTop: 12 }}>
                I’m opening the first ten places free of charge so I can work closely with you, learn
                what helps most, and earn a recommendation. If the pilot is full, join the waiting list
                — I’ll tell you honestly when a place opens.
              </p>
              <div className="hero__actions" style={{ marginTop: 22 }}>
                <Link to="/apply" className="btn btn--gold">
                  Start your registration <ArrowRight size={17} aria-hidden="true" />
                </Link>
                <Link to="/contact" className="btn btn--ghost">Ask a question first</Link>
              </div>
            </div>
            <ul className="pilot__facts">
              <li style={{ display: 'flex', gap: 10 }}><Check size={17} aria-hidden="true" /><span>Registration is reviewed by a person, not scored automatically.</span></li>
              <li style={{ display: 'flex', gap: 10 }}><Check size={17} aria-hidden="true" /><span>Applications need your approval — registration alone does not authorise them.</span></li>
              <li style={{ display: 'flex', gap: 10 }}><Check size={17} aria-hidden="true" /><span>No passwords or bank details are ever requested.</span></li>
              <li style={{ display: 'flex', gap: 10 }}><Check size={17} aria-hidden="true" /><span>You can ask for your data to be corrected or deleted at any time.</span></li>
            </ul>
          </div>
        </div>
      </section>

      {/* ---------- FAQ ---------- */}
      <section className="band">
        <div className="container split">
          <div className="section-head">
            <p className="eyebrow">Questions</p>
            <h2>The things people ask before they register.</h2>
            <p style={{ marginTop: 14 }}>
              <Link to="/faq" className="btn btn--quiet">See all questions</Link>
            </p>
          </div>
          <div className="faq">
            <details open>
              <summary>Is this free?</summary>
              <p>Yes — the first ten places are a free pilot. There is no card on file and no charge at any point during the pilot.</p>
            </details>
            <details>
              <summary>Do you apply to jobs on my behalf?</summary>
              <p>Only after you explicitly approve it, separately from registration. You see every role before it goes out, and every submission is confirmed back to you.</p>
            </details>
            <details>
              <summary>What do you need from me?</summary>
              <p>Your details, a current résumé and a short conversation about the roles you want. Nothing else is required to register.</p>
            </details>
            <details>
              <summary>Do you guarantee a job?</summary>
              <p>No. Nobody can honestly promise that. What I can promise is careful work, clear communication and a well-run search.</p>
            </details>
          </div>
        </div>
      </section>
    </>
  )
}
