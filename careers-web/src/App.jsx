import React, { useEffect, useState } from 'react'
import { useRouter } from './router.jsx'
import { Header, Footer } from './components/Layout.jsx'
import Home from './pages/Home.jsx'
import { HowItWorks, Services, About, Faq, Privacy, Terms, Contact } from './pages/Pages.jsx'
import Apply from './pages/Apply.jsx'
import { RegistrationStatus, NotFound } from './pages/Dashboards.jsx'
import Ops from './pages/Ops.jsx'

const ROUTES = {
  '/': { title: 'Careers by Musharraf — personal help for your next career move', el: Home },
  '/how-it-works': { title: 'How it works — Careers by Musharraf', el: HowItWorks },
  '/services': { title: 'Services — Careers by Musharraf', el: Services },
  '/about': { title: 'About Musharraf Kazi — Careers by Musharraf', el: About },
  '/apply': { title: 'Apply for the free pilot — Careers by Musharraf', el: Apply },
  '/faq': { title: 'Questions and answers — Careers by Musharraf', el: Faq },
  '/privacy': { title: 'Privacy notice — Careers by Musharraf', el: Privacy },
  '/terms': { title: 'Terms of service — Careers by Musharraf', el: Terms },
  '/contact': { title: 'Contact — Careers by Musharraf', el: Contact },
  '/registration-success': { title: 'Registration receipt — Careers by Musharraf', el: RegistrationStatus },
  '/dashboard': { title: 'Registration status — Careers by Musharraf', el: RegistrationStatus },
  '/candidate-preview': { title: 'Registration status — Careers by Musharraf', el: RegistrationStatus },
  '/admin-preview': { title: 'Private operator inbox — Careers by Musharraf', el: Ops },
  '/ops': { title: 'Candidate intake — Careers by Musharraf', el: Ops },
}

export default function App() {
  const { path } = useRouter()
  const [accepted, setAccepted] = useState(null)
  const route = ROUTES[path.replace(/\/+$/, '') || '/'] || { title: 'Page not found — Careers by Musharraf', el: NotFound }
  const Page = route.el

  useEffect(() => {
    if (path !== '/registration-success') setAccepted(null)
    document.title = route.title
  }, [path, route.title])

  return (
    <>
      <a className="skip-link" href="#main">Skip to content</a>
      <Header />
      <main id="main">
        <Page key={path} accepted={accepted} onAccepted={setAccepted} />
      </main>
      <Footer />
    </>
  )
}
