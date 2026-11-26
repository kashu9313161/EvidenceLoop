import { useEffect, useState } from 'react'
import { Link, Navigate, useLocation } from 'react-router-dom'
import { type AiStatus, api } from '../api'
import { NavBar } from '../components/NavBar'
import { useMe } from '../me'
import { scrollToSection } from '../site'
import { useTheme } from '../util'

/** The signed-in account: who it is, what it can do, the theme kept with it, and where AI keys
 * come from. Only with sign-in on; signed out it sends you to /signin. */
export function Settings() {
  const me = useMe()
  const location = useLocation()
  const [theme, toggle] = useTheme()
  const [ai, setAi] = useState<AiStatus | null>(null)

  useEffect(() => {
    document.title = 'Settings · EvidenceLoop'
    api.ai().then(setAi).catch(() => setAi(null))
  }, [])
  useEffect(() => {
    if (me?.user && location.hash) window.setTimeout(() => scrollToSection(location.hash), 50)
  }, [me, location.hash])

  if (me && !me.auth_enabled) return <Navigate to="/" replace />
  if (me && !me.user) return <Navigate to="/signin?next=%2Fsettings" replace />
  if (!me?.user) return null
  const user = me.user

  return (
    <div className="landing">
      <NavBar />
      <main className="home settings">
        <h1 className="section-title">Settings</h1>

        <section className="settings-group" aria-labelledby="account-title">
          <h2 id="account-title">Account</h2>
          <dl>
            {user.email && (<div><dt>Email</dt><dd>{user.email}</dd></div>)}
            <div>
              <dt>GitHub</dt>
              <dd>{user.github_login ? `Connected as ${user.github_login}` : 'Not connected'}</dd>
            </div>
            <div>
              <dt>Private repositories</dt>
              <dd>
                {user.private_repos
                  ? 'Yes: repositories you can read on GitHub can be analysed. Only you see them.'
                  : 'No. To add them, sign out and continue with GitHub with “Include private repositories” ticked.'}
              </dd>
            </div>
          </dl>
        </section>

        <section className="settings-group" aria-labelledby="look-title">
          <h2 id="look-title">Appearance</h2>
          <p>
            Theme: <b>{theme === 'dark' ? 'Dark' : 'Light'}</b>. It&rsquo;s kept with your account,
            so it follows you to any browser you sign in on.
          </p>
          <button type="button" className="btn" onClick={toggle}>
            Switch to {theme === 'dark' ? 'light' : 'dark'}
          </button>
        </section>

        <section id="keys" className="settings-group" tabIndex={-1} aria-labelledby="keys-title">
          <h2 id="keys-title">API keys</h2>
          <p>
            AI explanations and answers are optional. Keys are set where EvidenceLoop runs
            (<code>GEMINI_API_KEY</code> or <code>ANTHROPIC_API_KEY</code>), never typed into the
            browser, so they aren&rsquo;t stored with your account.
          </p>
          <p className="faint">
            {ai == null ? 'Checking…'
              : ai.available ? `In use: ${ai.provider}, ${ai.model}.`
              : `Not set: ${ai.reason}`}
          </p>
        </section>

        <p><Link to="/">Back to EvidenceLoop</Link></p>
      </main>
    </div>
  )
}
