import React from 'react'
import { createRoot } from 'react-dom/client'
import PublicReport from './components/PublicReport.jsx'
import './index.css'

// Public hosts have no access to the private workspace APIs.
const localConsole = import.meta.env.BASE_URL === '/' &&
  ['127.0.0.1', 'localhost', '[::1]'].includes(window.location.hostname)
const App = localConsole ? React.lazy(() => import('./App.jsx')) : PublicReport

createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <React.Suspense fallback={<PublicReport />}><App /></React.Suspense>
  </React.StrictMode>
)
