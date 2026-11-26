import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import type { MeUser } from '../api'
import { signOut, useMe } from '../me'
import { DOCS_URL, REPO_URL, scrollToSection } from '../site'
import { openRepoMenu, useRepos } from '../repos'
import { Logo, ThemeToggle } from './bits'
import { RepoMenu } from './RepoMenu'

const LINKS: { label: string; href: string; external?: boolean }[] = [
  { label: 'How it works', href: '#how' },
  { label: 'Example', href: '#example' },
  { label: 'Docs', href: DOCS_URL, external: true },
  { label: 'GitHub', href: REPO_URL, external: true },
]

export function StarIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3.2l2.7 5.5 6 .9-4.35 4.2 1 6-5.35-2.8-5.35 2.8 1-6L3.3 9.6l6-.9z" />
    </svg>
  )
}

function initials(user: MeUser): string {
  const source = user.name || user.github_login || user.email || '?'
  return source.replace(/@.*/, '').split(/[\s._-]+/).filter(Boolean).slice(0, 2)
    .map((part) => part[0]!.toUpperCase()).join('') || '?'
}

/** Signed in: the avatar and a small menu (Settings, API keys, Sign out). Escape or a click
 * outside closes it; focus returns to the button. */
function AccountMenu({ user }: { user: MeUser }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const button = useRef<HTMLButtonElement | null>(null)
  const box = useRef<HTMLDivElement | null>(null)
  const navigate = useNavigate()

  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false)
        button.current?.focus()
      }
    }
    const onClick = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    window.addEventListener('mousedown', onClick)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('mousedown', onClick)
    }
  }, [open])

  const label = user.name || user.github_login || user.email || 'Your account'
  return (
    <div className="account" ref={box}>
      <button ref={button} type="button" className="account-btn" aria-haspopup="true"
        aria-expanded={open} aria-controls="account-menu" onClick={() => setOpen((v) => !v)}
        aria-label={`Account menu for ${label}`}>
        {user.avatar_url
          ? <img src={user.avatar_url} alt="" width={30} height={30} referrerPolicy="no-referrer" />
          : <span className="account-initials" aria-hidden="true">{initials(user)}</span>}
      </button>
      {open && (
        <div id="account-menu" className="account-menu">
          <p className="account-who">
            <b>{label}</b>
            {user.email && user.email !== label && <span>{user.email}</span>}
          </p>
          <Link to="/settings" onClick={() => setOpen(false)}>Settings</Link>
          <Link to="/settings#keys" onClick={() => setOpen(false)}>API keys</Link>
          <button type="button" disabled={busy} onClick={async () => {
            setBusy(true)
            try {
              await signOut(() => {
                setOpen(false)
                navigate('/')
              })
            } finally {
              setBusy(false)
            }
          }}>{busy ? 'Signing out\u2026' : 'Sign out'}</button>
        </div>
      )}
    </div>
  )
}

/** The landing page's top bar: sticky, with a hairline once the page has scrolled, and a menu
 * button below 820px. With sign-in turned on: "Sign in", or the account menu. */
export function NavBar() {
  const [scrolled, setScrolled] = useState(false)
  const [open, setOpen] = useState(false)
  const menuButton = useRef<HTMLButtonElement | null>(null)
  const me = useMe()
  const repos = useRepos()
  const location = useLocation()
  const navigate = useNavigate()
  const onHome = location.pathname === '/'
  const here = `${location.pathname}${location.search}`
  const signInHref = `/signin${here === '/' || location.pathname === '/signin' ? ''
    : `?${new URLSearchParams({ next: here })}`}`

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 8)
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])

  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false)
        menuButton.current?.focus()
      }
    }
    const close = () => { if (window.innerWidth >= 820) setOpen(false) }
    window.addEventListener('keydown', onKey)
    window.addEventListener('resize', close)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('resize', close)
    }
  }, [open])

  const links = LINKS.map((link) => (
    <li key={link.label}>
      {link.external ? (
        <a href={link.href} target="_blank" rel="noreferrer" onClick={() => setOpen(false)}>
          {link.label}
        </a>
      ) : (
        <a href={`/${link.href}`} onClick={(event) => {
          event.preventDefault()
          setOpen(false)
          // From another page, go home first; Home scrolls to the section on arrival.
          if (onHome) scrollToSection(link.href)
          else navigate(`/${link.href}`)
        }}>
          {link.label}
        </a>
      )}
    </li>
  ))

  return (
    <header className={`nav ${scrolled ? 'scrolled' : ''} ${open ? 'open' : ''}`}>
      <nav className="nav-inner" aria-label="Main">
        <Link to="/" className="wordmark"><Logo /> EvidenceLoop</Link>
        <RepoMenu className="in-nav" />
        <ul className="nav-links">{links}</ul>
        <div className="nav-end">
          <ThemeToggle />
          {me?.auth_enabled && !me.user && location.pathname !== '/signin' && (
            <Link to={signInHref} className="nav-signin">Sign in</Link>
          )}
          <a className="btn nav-star" href={REPO_URL} target="_blank" rel="noreferrer">
            <StarIcon /> <span>Star on GitHub</span>
          </a>
          {me?.user && <AccountMenu user={me.user} />}
          <button ref={menuButton} type="button" className="icon-btn nav-menu-btn"
            aria-expanded={open} aria-controls="nav-menu" aria-label={open ? 'Close menu' : 'Open menu'}
            onClick={() => setOpen((v) => !v)}>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
              strokeWidth="1.9" strokeLinecap="round" aria-hidden="true">
              {open ? <path d="M6 6l12 12M18 6L6 18" /> : <path d="M4 7h16M4 12h16M4 17h16" />}
            </svg>
          </button>
        </div>
      </nav>
      {open && (
        <ul id="nav-menu" className="nav-menu">
          <li>
            <button type="button" className="nav-menu-repos" onClick={() => {
              setOpen(false)
              openRepoMenu()
            }}>
              Repositories{repos && repos.length > 0 && <span className="count-badge">{repos.length}</span>}
            </button>
          </li>
          {links}
          {me?.auth_enabled && !me.user && location.pathname !== '/signin' && (
            <li><Link to={signInHref} onClick={() => setOpen(false)}>Sign in</Link></li>
          )}
        </ul>
      )}
    </header>
  )
}
