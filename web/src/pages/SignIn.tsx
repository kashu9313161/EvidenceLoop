import { useEffect, useRef, useState } from 'react'
import { Link, Navigate, useSearchParams } from 'react-router-dom'
import { api } from '../api'
import { HeroMap } from '../components/HeroMap'
import { NavBar } from '../components/NavBar'
import { useMe } from '../me'

const RESEND_SECONDS = 30

/** What a failed sign-in comes back with (?error=...): what happened, and what to do. */
const URL_ERRORS: Record<string, string> = {
  expired: 'That sign-in link has expired or was already used. Links work once, for 15 minutes. '
    + 'Enter your email to get a new one.',
  github_denied: 'GitHub sign-in was cancelled, so nothing was shared. Try again, or use your '
    + 'email instead.',
  github_state: "That GitHub sign-in couldn't be checked: it may have been started in another tab "
    + 'or taken too long. Start again.',
  github_unavailable: "GitHub sign-in isn't set up on this server. Use your email instead.",
  server: 'Something went wrong on our side while signing you in. Try again in a moment, or use '
    + 'your email.',
}

const BENEFITS = [
  { title: 'Private repositories', text: 'Analyse your own private code, read with your GitHub '
    + 'access.' },
  { title: 'Your own GitHub limit', text: '5,000 requests an hour instead of 60, so big '
    + 'repositories don’t stall.' },
  { title: 'Settings that follow you', text: 'Your theme comes with you to any browser you sign '
    + 'in on.' },
]

const READ_ONLY = 'EvidenceLoop only reads repositories. It never pushes, comments or changes '
  + 'anything on GitHub.'

function GitHubMark() {
  return (
    <svg width="20" height="20" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38
        0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52
        -.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2
        -3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64
        -.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51
        .56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2
        0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
    </svg>
  )
}

/** /signin (and /signin?new=1 for "Create your account"). Only reachable with sign-in turned on;
 * EvidenceLoop works the same without an account. */
export function SignIn() {
  const me = useMe()
  const [params] = useSearchParams()
  const creating = params.get('new') === '1'
  const next = (() => {
    const raw = params.get('next') ?? '/'
    return raw.startsWith('/') && !raw.startsWith('//') ? raw : '/'
  })()
  const [email, setEmail] = useState('')
  const [privateRepos, setPrivateRepos] = useState(false)
  const [sending, setSending] = useState(false)
  const [opening, setOpening] = useState(false)
  const [sentTo, setSentTo] = useState<string | null>(null)
  const [cooldown, setCooldown] = useState(0)
  const [error, setError] = useState<string | null>(() => URL_ERRORS[params.get('error') ?? ''] ?? null)
  const emailInput = useRef<HTMLInputElement | null>(null)
  // Only an error about the address itself marks the field invalid (not a GitHub one).
  const [emailInvalid, setEmailInvalid] = useState(false)

  useEffect(() => {
    if (cooldown <= 0) return
    const timer = window.setTimeout(() => setCooldown((s) => s - 1), 1000)
    return () => window.clearTimeout(timer)
  }, [cooldown])

  useEffect(() => {
    document.title = `${creating ? 'Create your account' : 'Sign in'} · EvidenceLoop`
  }, [creating])

  if (me && !me.auth_enabled) return <Navigate to="/" replace />
  if (me?.user) return <Navigate to={next} replace />

  const sendLink = async (event?: React.FormEvent) => {
    event?.preventDefault()
    const address = email.trim()
    if (!address) {
      setError('Enter your email address to get a sign-in link.')
      setEmailInvalid(true)
      emailInput.current?.focus()
      return
    }
    setError(null)
    setEmailInvalid(false)
    setSending(true)
    try {
      const result = await api.magicLink(address, next)
      setSentTo(result.email)
      setCooldown(RESEND_SECONDS)
    } catch (e) {
      const message = (e as Error).message
      setError(message)
      setEmailInvalid(/email address/i.test(message))
    } finally {
      setSending(false)
    }
  }

  const githubHref = `/api/auth/github/start?${new URLSearchParams({
    private: privateRepos ? 'true' : 'false', next,
  })}`

  const benefits = (
    <ul className="signin-benefits">
      {BENEFITS.map((b) => (
        <li key={b.title}><b>{b.title}.</b> {b.text}</li>
      ))}
    </ul>
  )

  return (
    <div className="landing">
      <NavBar />
      <main className="home signin">
        <section className="hero">
          <div className="hero-text">
            <h1>{creating ? 'Create your account' : 'Sign in to EvidenceLoop'}</h1>
            <p>
              {creating
                ? 'An account adds private repositories and your own GitHub limit. Everything else works without one.'
                : 'Sign in to analyse private repositories and keep your settings. Everything else works without an account.'}
            </p>

            <div className="signin-messages" aria-live="assertive">
              {error && <p id="signin-error" className="form-error signin-error" role="alert">{error}</p>}
            </div>

            {sentTo ? (
              <div className="signin-sent" role="status">
                <h2>Check your inbox</h2>
                <p>
                  We sent a sign-in link to <b>{sentTo}</b>. It works once, for 15 minutes. You can
                  close this tab; the link signs you in where you open it.
                </p>
                <div className="signin-sent-actions">
                  <button type="button" className="btn" disabled={cooldown > 0 || sending}
                    onClick={() => sendLink()}>
                    {sending ? 'Sending…' : cooldown > 0 ? `Resend in ${cooldown}s` : 'Resend the link'}
                  </button>
                  <button type="button" className="link-btn" onClick={() => {
                    setSentTo(null)
                    setCooldown(0)
                  }}>Use a different email</button>
                </div>
              </div>
            ) : (
              <div className="signin-box">
                {me?.github_enabled && (
                  <>
                    <a className={`btn btn-primary signin-github ${opening ? 'loading' : ''}`}
                      href={githubHref} aria-busy={opening}
                      onClick={() => setOpening(true)}>
                      <GitHubMark /> {opening ? 'Opening GitHub…' : 'Continue with GitHub'}
                    </a>
                    <div className="signin-or" role="separator"><span>or</span></div>
                  </>
                )}
                <form onSubmit={sendLink} noValidate>
                  <label htmlFor="signin-email">Email</label>
                  <input id="signin-email" ref={emailInput} type="email" autoComplete="email"
                    inputMode="email" value={email} onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@example.com" aria-invalid={emailInvalid}
                    aria-describedby={emailInvalid ? 'signin-error' : undefined} />
                  <button type="submit" className="btn signin-email-btn" disabled={sending}
                    aria-busy={sending}>
                    {sending ? 'Sending…' : 'Email me a sign-in link'}
                  </button>
                </form>
                {me?.github_enabled && (
                  <label className="signin-check">
                    <input type="checkbox" checked={privateRepos}
                      onChange={(e) => setPrivateRepos(e.target.checked)} />
                    <span>
                      Include private repositories
                      <small>
                        With GitHub. GitHub&rsquo;s private-repository permission also allows
                        changes; EvidenceLoop only reads.
                      </small>
                    </span>
                  </label>
                )}
              </div>
            )}

            <Link to="/" className="signin-skip">Or keep using it without an account</Link>
            <div className="signin-benefits-mobile">{benefits}<p className="signin-readonly">{READ_ONLY}</p></div>
          </div>

          <aside className="signin-side" aria-label="What an account adds">
            <HeroMap decorative />
            {benefits}
            <p className="signin-readonly">{READ_ONLY}</p>
          </aside>
        </section>
      </main>
    </div>
  )
}
