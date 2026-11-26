import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, type IngestPlan, type Job, type RepoSummary, type SourceRules, workspacePath } from '../api'
import fileCardDark from '../assets/file-card-dark.webp'
import fileCardLight from '../assets/file-card-light.webp'
import issuesDark from '../assets/issues-dark.webp'
import issuesLight from '../assets/issues-light.webp'
import mapDark from '../assets/map-dark.webp'
import mapLight from '../assets/map-light.webp'
import overviewDark from '../assets/overview-dark.webp'
import overviewLight from '../assets/overview-light.webp'
import { Logo } from '../components/bits'
import { HeroMap } from '../components/HeroMap'
import { NavBar } from '../components/NavBar'
import { Progress } from '../components/Progress'
import { ScopePicker } from '../components/ScopePicker'
import { jobOutcome } from '../jobOutcome'
import { DOCS_URL, REPO_URL, SAMPLE_REPOSITORY, scrollToSection } from '../site'
import { useMe } from '../me'
import { pickFolder } from '../sourceRules'
import { plural, useTheme } from '../util'

// React's input props don't include the (non-standard, widely supported) folder picker flag.
const FOLDER_PICKER = { webkitdirectory: '', directory: '' } as Record<string, string>

const STEPS = [
  {
    title: 'Paste a repository or drop a folder',
    text: 'A public GitHub address, a ZIP, or a folder from your computer. Only source files are '
      + 'read; datasets, models and installed dependencies are left where they are.',
  },
  {
    title: 'It reads every file and maps how they connect',
    text: 'Python and JavaScript files are parsed, every import is traced to the file it names, '
      + 'and the result is a map of what depends on what.',
  },
  {
    title: 'Explore what it found',
    text: 'The map, the issues with the exact lines that prove them, and plain-language '
      + 'explanations of each file and function.',
  },
]

// Screenshots of pallets/click, taken at 2x in each theme.
const TOUR = [
  { key: 'overview', title: 'Overview', dark: overviewDark, light: overviewLight,
    text: 'What the project is, where it starts, how it is organised and what to fix first, '
      + 'in plain sentences.' },
  { key: 'card', title: 'File card', dark: fileCardDark, light: fileCardLight,
    text: 'Five questions for every file: what it is for, what goes in, what happens, what comes '
      + 'out, and why.' },
  { key: 'map', title: 'Map', dark: mapDark, light: mapLight,
    text: 'Every file and how they connect. Hover a file to trace its links; bigger dots are '
      + 'depended on more.' },
  { key: 'issues', title: 'Issues', dark: issuesDark, light: issuesLight,
    text: 'Problems ranked by how far they spread, each with the exact lines as proof.' },
]

const PROMISES = [
  { title: 'Free and open source', text: 'The code is on GitHub. Run it, read it, change it.' },
  { title: 'Never run, never installed', text: "A repository's code is parsed, not executed, and "
    + 'its dependencies are never installed.' },
  { title: 'Nothing leaves your machine', text: 'Repositories and results stay in a folder on '
    + 'your computer, unless you turn on AI explanations.' },
  { title: 'AI is optional', text: 'Explanations from Gemini or Claude use your own API key. '
    + 'Without one, every answer comes from the code.' },
]

export function Home() {
  const navigate = useNavigate()
  const [url, setUrl] = useState('')
  const [job, setJob] = useState<Job | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const [repos, setRepos] = useState<RepoSummary[] | null>(null)
  const [theme] = useTheme()
  const me = useMe()
  const urlInput = useRef<HTMLInputElement | null>(null)
  // A repository with more source than one analysis takes: pick a folder or "most important".
  const [choice, setChoice] = useState<{ plan: IngestPlan; source: string } | null>(null)
  const fileInput = useRef<HTMLInputElement | null>(null)
  const folderInput = useRef<HTMLInputElement | null>(null)
  const rules = useRef<SourceRules | null>(null)

  useEffect(() => {
    api.repos().then(setRepos).catch(() => setRepos([]))
  }, [])

  // Arriving from another page's "How it works" or "Example" link (/#how): go to that section.
  useEffect(() => {
    if (window.location.hash) window.setTimeout(() => scrollToSection(window.location.hash), 80)
  }, [])

  // Acts on every job the page receives: the first response may already be finished.
  const receive = useCallback((next: Job) => {
    const outcome = jobOutcome(next)
    if (outcome.kind === 'open') {
      navigate(workspacePath(outcome.snapshotId))
    } else if (outcome.kind === 'scope') {
      setChoice({ plan: outcome.plan, source: outcome.source })
      setJob(null)
    } else if (outcome.kind === 'failed') {
      setError(outcome.message)
      setJob(null)
    } else {
      setJob(next)
    }
  }, [navigate])

  useEffect(() => {
    if (!job || jobOutcome(job).kind !== 'running') return
    const timer = window.setTimeout(async () => {
      try {
        receive(await api.job(job.id))
      } catch (e) {
        setError((e as Error).message)
        setJob(null)
      }
    }, 450)
    return () => window.clearTimeout(timer)
  }, [job, receive])

  const start = async (run: () => Promise<Job>) => {
    setError(null)
    setChoice(null)
    try {
      receive(await run())
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    const value = url.trim()
    if (!value) {
      setError('Paste a GitHub repository address, for example github.com/pallets/flask.')
      return
    }
    start(() => api.analyzeUrl(value))
  }

  const remove = async (repo: RepoSummary) => {
    const label = repo.owner ? `${repo.owner}/${repo.name}` : repo.name
    const sure = window.confirm(
      `Remove ${label} from EvidenceLoop?

Its analysis, explanations and questions are deleted ` +
      'from this computer. Nothing on GitHub changes, and you can analyse it again any time.')
    if (!sure) return
    try {
      await api.removeRepo(repo.snapshot_id)
      setRepos((list) => (list ?? []).filter((r) => r.snapshot_id !== repo.snapshot_id))
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const takeFile = (file: File | undefined) => {
    if (!file) return
    if (!file.name.toLowerCase().endsWith('.zip')) {
      setError(`${file.name} isn't a ZIP file. Zip the repository folder and drop that.`)
      return
    }
    start(() => api.upload(file))
  }

  const takeFolder = async (list: FileList | null) => {
    if (!list || list.length === 0) return
    try {
      rules.current ??= (await api.config()).rules
    } catch (e) {
      setError((e as Error).message)
      return
    }
    const picked = pickFolder([...list], rules.current)
    if (folderInput.current) folderInput.current.value = ''  // the same folder can be picked again
    if (picked.keep.length === 0) {
      setError(`${picked.name || 'That folder'} has no source code EvidenceLoop can read ` +
        `(${plural(picked.skipped, 'file')} skipped: ${picked.reasons.map((r) => r.reason.toLowerCase()).join(', ')}).`)
      return
    }
    start(() => api.uploadFolder(picked.keep, picked.name))
  }

  // The map preview: open the sample's workspace if it's analysed, else put it in the box.
  const pickSample = () => {
    const done = repos?.find((r) => r.analyzed && !r.scope &&
      r.snapshot_id.startsWith(`github:${SAMPLE_REPOSITORY}@`))
    if (done) {
      navigate(workspacePath(done.snapshot_id))
      return
    }
    setUrl(`github.com/${SAMPLE_REPOSITORY}`)
    urlInput.current?.focus()
  }

  return (
    // Its own box: #root is one viewport tall, which would stop the sticky bar after a screen.
    <div className="landing">
    <NavBar />
    <main className="home">
      <section className="hero">
        <div className="hero-text">
        <h1>Understand a codebase before you change it.</h1>
        <p>
          Give it a GitHub repository. EvidenceLoop reads every file, maps how they connect, and
          points out what needs fixing, with the exact lines as proof.
        </p>

        {job ? (
          <Progress job={job} />
        ) : choice ? (
          <ScopePicker plan={choice.plan} source={choice.source}
            onPick={(scope) => start(() => api.analyzeUrl(choice.source, scope))}
            onCancel={() => setChoice(null)} />
        ) : (
          <form
            className={`analyze ${dragging ? 'dragging' : ''}`}
            onSubmit={submit}
            onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => { e.preventDefault(); setDragging(false); takeFile(e.dataTransfer.files[0]) }}
          >
            <div className="analyze-row">
              <input
                ref={urlInput}
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="github.com/owner/repository"
                aria-label="GitHub repository address"
                autoFocus
                spellCheck={false}
              />
              <button className="btn btn-primary" type="submit">Analyse</button>
            </div>
            <div className="analyze-foot">
              <span>
                {dragging ? 'Drop the ZIP to analyse it' : 'Or drop a ZIP of any project here, or '}
                {!dragging && (
                  <>
                    <button type="button" className="link-btn" onClick={() => fileInput.current?.click()}>
                      choose a file
                    </button>
                    {', or '}
                    <button type="button" className="link-btn" onClick={() => folderInput.current?.click()}>
                      upload a folder
                    </button>
                  </>
                )}
              </span>
              <span className="examples">
                Try
                {['pallets/itsdangerous', 'pallets/click'].map((example) => (
                  <button type="button" key={example} title={`Analyse ${example} now`}
                    onClick={() => {
                      const value = `github.com/${example}`
                      setUrl(value)
                      start(() => api.analyzeUrl(value))  // an example should just run
                    }}>
                    {example}
                  </button>
                ))}
              </span>
            </div>
            <input ref={fileInput} type="file" accept=".zip" hidden
              onChange={(e) => takeFile(e.target.files?.[0])} />
            {/* Only source files are sent: datasets, models, venv and node_modules stay here. */}
            <input ref={folderInput} type="file" hidden multiple {...FOLDER_PICKER}
              aria-label="Upload a folder" onChange={(e) => takeFolder(e.target.files)} />
          </form>
        )}
        {error && <p className="form-error" role="alert">{error}</p>}
        {me?.auth_enabled && !me.user && (
          <p className="hero-note">
            No account needed. <Link to="/signin">Sign in</Link> only to analyse private repositories.
          </p>
        )}
        </div>
        <HeroMap onPick={pickSample} />
      </section>

      {repos && repos.length > 0 && (
        <section className="repos" aria-label="Analysed repositories">
          <h2>Your repositories</h2>
          {repos.map((repo) => (
            <div key={repo.snapshot_id} className="repo-item">
            <Link to={workspacePath(repo.snapshot_id)} className="repo-row">
              <span className="name">
                {repo.owner && <span className="owner">{repo.owner} / </span>}
                {repo.name}
                {repo.scope && (
                  <span className="owner"> · {repo.scope === '*' ? 'most important files' : `${repo.scope}/`}</span>
                )}
              </span>
              <span className="headline">
                {repo.headline ?? 'Not analysed yet. Open it to run the analysis.'}
              </span>
              <span className="side">
                {repo.totals ? (
                  <>
                    <span>{plural(repo.totals.insights, 'issue')}</span>
                    <span>{plural(repo.totals.source_files, 'source file')}</span>
                  </>
                ) : (
                  <span>{plural(repo.files, 'file')}</span>
                )}
                {repo.commit && <span>commit {repo.commit.slice(0, 7)}</span>}
              </span>
            </Link>
            <button type="button" className="link-btn repo-remove" onClick={() => remove(repo)}
              aria-label={`Remove ${repo.name} from EvidenceLoop`}>Remove</button>
            </div>
          ))}
        </section>
      )}

      <section id="how" className="how" tabIndex={-1} aria-labelledby="how-title">
        <h2 id="how-title" className="section-title">How it works</h2>
        <ol className="steps">
          {STEPS.map((step, index) => (
            <li key={step.title}>
              <span className="step-n" aria-hidden="true">{index + 1}</span>
              <h3>{step.title}</h3>
              <p>{step.text}</p>
            </li>
          ))}
        </ol>
      </section>

      <section id="example" className="tour" tabIndex={-1} aria-labelledby="tour-title">
        <div className="tour-head">
          <h2 id="tour-title" className="section-title">What you get</h2>
          <p>Screenshots of pallets/click as EvidenceLoop shows it.</p>
        </div>
        <div className="tour-grid">
          {TOUR.map((tile) => (
            <figure key={tile.key} className={`tour-tile tour-${tile.key}`}>
              <div className="tour-shot">
                <img src={theme === 'dark' ? tile.dark : tile.light} loading="lazy" decoding="async"
                  alt={`EvidenceLoop's ${tile.title} for pallets/click`} />
              </div>
              <figcaption><b>{tile.title}.</b> {tile.text}</figcaption>
            </figure>
          ))}
        </div>
      </section>

      <section className="open-local" aria-labelledby="open-title">
        <h2 id="open-title" className="section-title">Open and local</h2>
        <dl>
          {PROMISES.map((item) => (
            <div key={item.title}>
              <dt>{item.title}</dt>
              <dd>{item.text}</dd>
            </div>
          ))}
        </dl>
      </section>
    </main>
    <footer className="site-foot">
      <div className="site-foot-inner">
        <div>
          <Link to="/" className="wordmark"><Logo /> EvidenceLoop</Link>
          <p>Reads a codebase and shows how it fits together, with evidence for every claim.</p>
        </div>
        <ul>
          <li><a href={REPO_URL} target="_blank" rel="noreferrer">GitHub</a></li>
          <li><a href={DOCS_URL} target="_blank" rel="noreferrer">Docs</a></li>
          <li className="faint">Built by Keshav · DIMENSIONERS</li>
        </ul>
      </div>
    </footer>
    </div>
  )
}
