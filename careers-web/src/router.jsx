import React, { createContext, useContext, useEffect, useState, useCallback } from 'react'

const RouterCtx = createContext({ path: '/', navigate: () => {} })

export function RouterProvider({ children }) {
  const [path, setPath] = useState(() => window.location.pathname || '/')

  useEffect(() => {
    const onPop = () => setPath(window.location.pathname || '/')
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  const navigate = useCallback((to, { replace = false, keepScroll = false } = {}) => {
    const url = new URL(to, window.location.origin)
    if (url.pathname === window.location.pathname && url.search === window.location.search) return
    if (replace) window.history.replaceState({}, '', url.pathname + url.search)
    else window.history.pushState({}, '', url.pathname + url.search)
    setPath(url.pathname)
    if (!keepScroll) window.scrollTo({ top: 0, behavior: 'auto' })
  }, [])

  return <RouterCtx.Provider value={{ path, navigate }}>{children}</RouterCtx.Provider>
}

export function useRouter() {
  return useContext(RouterCtx)
}

export function Link({ to, children, className, ...rest }) {
  const { navigate } = useRouter()
  const onClick = (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return
    e.preventDefault()
    navigate(to)
  }
  return (
    <a href={to} className={className} onClick={onClick} {...rest}>
      {children}
    </a>
  )
}
