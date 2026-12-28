import React, { useEffect } from 'react'
import { useRouter } from './router.jsx'
import { Header, Footer } from './components/Layout.jsx'
import Home from './pages/Home.jsx'
import { HowItWorks, Services, About, Faq, Privacy, Terms, Contact } from './pages/Pages.jsx'
import Apply from './pages/Apply.jsx'
import { RegistrationSuccess, CandidatePreview, AdminPreview, NotFound } from './pages/Dashboards.jsx'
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
  '/registration-success': { title: 'Thank you for registering — Careers by Musharraf', el: RegistrationSuccess },
  '/candidate-preview': { title: 'Candidate dashboard (preview) — Careers by Musharraf', el: CandidatePreview },
  '/admin-preview': { title: 'Operator console (preview) — Careers by Musharraf', el: AdminPreview },
  '/ops': { title: 'Candidate intake — Careers by Musharraf', el: Ops },
}

export default function App() {
  const { path } = useRouter()
  const route = ROUTES[path] || { title: 'Page not found — Careers by Musharraf', el: NotFound }
  const Page = route.el

  useEffect(() => {
    document.title = route.title
  }, [route.title])

  return (
    <>
      <a className="skip-link" href="#main">Skip to content</a>
      <Header />
      <main id="main">
        <Page />
      </main>
      <Footer />
    </>
  )
}
