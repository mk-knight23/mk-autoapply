import { version } from '../../package.json'
import React, { useEffect, useState } from 'react'
import { Menu, X, ArrowRight } from 'lucide-react'
import { Link, useRouter } from '../router.jsx'

const NAV = [
  { to: '/services', label: 'Services' },
  { to: '/how-it-works', label: 'How it works' },
  { to: '/about', label: 'About' },
  { to: '/faq', label: 'FAQ' },
]

export function Brand({ to = '/' }) {
  return (
    <Link to={to} className="brand" aria-label="Careers by Musharraf — home">
      <span className="brand__mark" aria-hidden="true">MK</span>
      <span className="brand__name">
        <b>Careers by Musharraf</b>
        <span>Career assistance</span>
      </span>
    </Link>
  )
}

export function Header() {
  const { path } = useRouter()
  const [open, setOpen] = useState(false)

  useEffect(() => {
    setOpen(false)
  }, [path])

  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && setOpen(false)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const isCurrent = (to) => (path === to ? 'page' : undefined)

  return (
    <header className="site-header">
      <div className="site-header__inner">
        <Brand />
        <nav id="primary-nav" className={`nav ${open ? 'nav--open' : ''}`} aria-label="Primary">
          {NAV.map((item) => (
            <Link key={item.to} to={item.to} aria-current={isCurrent(item.to)}>
              {item.label}
            </Link>
          ))}
          <span className="nav__cta">
            <Link to="/apply" className="btn btn--gold btn--sm" aria-current={isCurrent('/apply')}>
              Apply for the free pilot
            </Link>
          </span>
        </nav>
        <button
          type="button"
          className="nav-toggle"
          aria-expanded={open}
          aria-controls="primary-nav"
          aria-label={open ? 'Close menu' : 'Open menu'}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? <X size={20} aria-hidden="true" /> : <Menu size={20} aria-hidden="true" />}
        </button>
      </div>
    </header>
  )
}

export function Footer() {
  const year = new Date().getFullYear()
  return (
    <footer className="site-footer">
      <div className="container">
        <div className="footer-grid">
          <div>
            <Brand />
            <p className="small muted" style={{ marginTop: 12, maxWidth: '34ch' }}>
              Personal career assistance — profile review, job discovery, application management,
              recruiter communication support and interview preparation.
            </p>
            <p className="tiny muted" style={{ marginTop: 12 }}>
              Currently accepting candidates for a free pilot. Registration does not guarantee employment.
            </p>
          </div>
          <div>
            <h4>Service</h4>
            <Link to="/how-it-works">How it works</Link>
            <Link to="/services">Services</Link>
            <Link to="/about">About Musharraf</Link>
            <Link to="/faq">FAQ</Link>
          </div>
          <div>
            <h4>Get started</h4>
            <Link to="/apply">Apply for the free pilot</Link>
            <Link to="/contact">Contact</Link>
            <Link to="/dashboard">Check registration status</Link>
          </div>
          <div>
            <h4>Products</h4>
            <a href="https://mk-knight23.github.io/mk-autoapply/">MK AutoApply</a>
            <a href="https://mk-knight23.github.io/mk-gmail-handler/">MK Gmail Handler</a>
            <h4 style={{ marginTop: 20 }}>Legal</h4>
            <Link to="/privacy">Privacy notice</Link>
            <Link to="/terms">Terms of service</Link>
          </div>
        </div>
        <div className="footer-bottom">
          <span>© {year} Careers by Musharraf · v{version}. Operated by Musharraf Kazi, independent consultant.</span>
          <span className="nav">
            <Link to="/apply" className="btn btn--ghost btn--sm">
              Start your registration <ArrowRight size={15} aria-hidden="true" />
            </Link>
          </span>
        </div>
      </div>
    </footer>
  )
}
