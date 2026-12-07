import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import type { RepoSummary } from '../api'
import { NavBar } from '../components/NavBar'
import { FullRow } from '../components/RepoRows'
import { matches, PAGE_SIZE, pageOf, type RepoSort, repoLabel, sortRepos } from '../repoList'
import { useMe } from '../me'
import { removeRepo, useRepos } from '../repos'
import { plural } from '../util'

const SORTS: { id: RepoSort; label: string }[] = [
  { id: 'recent', label: 'Recent' },
  { id: 'name', label: 'Name' },
  { id: 'issues', label: 'Issues' },
]

/** Remove, after asking: a small modal that keeps focus inside and says what is deleted. */
function ConfirmRemove({ repo, onCancel, onConfirm }: {
  repo: RepoSummary
  onCancel: () => void
  onConfirm: () => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const cancel = useRef<HTMLButtonElement | null>(null)
  const box = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    cancel.current?.focus()
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onCancel()
      if (event.key === 'Tab' && box.current) {  // keep Tab inside the dialog
        const items = [...box.current.querySelectorAll<HTMLElement>('button:not([disabled])')]
        const first = items[0]
        const last = items[items.length - 1]
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onCancel])

  return (
    <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onCancel() }}>
      <div ref={box} className="modal" role="alertdialog" aria-modal="true"
        aria-labelledby="remove-title" aria-describedby="remove-text">
        <h2 id="remove-title">Remove {repoLabel(repo)}?</h2>
        <p id="remove-text">
          Its snapshot and report are deleted from this computer, with its explanations and
          questions. Nothing on GitHub changes, and you can analyse it again any time.
        </p>
        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="modal-actions">
          <button ref={cancel} type="button" className="btn" onClick={onCancel}>Cancel</button>
          <button type="button" className="btn btn-danger" disabled={busy} onClick={async () => {
            setBusy(true)
            setError(null)
            try {
              await onConfirm()
            } catch (e) {
              setError((e as Error).message)
              setBusy(false)
            }
          }}>{busy ? 'Removing…' : 'Remove'}</button>
        </div>
      </div>
    </div>
  )
}

/** /repos: every analysed repository, searchable and sortable, 50 to a page. */
export function Repos() {
  const repos = useRepos()
  const [query, setQuery] = useState('')
  const [sort, setSort] = useState<RepoSort>('recent')
  const [page, setPage] = useState(1)
  const [removing, setRemoving] = useState<RepoSummary | null>(null)
  const me = useMe()
  const [notice, setNotice] = useState<string | null>(null)
  const listTop = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    document.title = 'Repositories · EvidenceLoop'
  }, [])

  const filtered = useMemo(() => sortRepos((repos ?? []).filter((r) => matches(r, query)), sort),
    [repos, query, sort])
  const view = pageOf(filtered, page)
  const first = filtered.length ? (view.page - 1) * PAGE_SIZE + 1 : 0
  const last = Math.min(view.page * PAGE_SIZE, filtered.length)

  const turn = (to: number) => {
    setPage(to)
    listTop.current?.scrollIntoView({ block: 'start' })
  }

  return (
    <div className="landing">
      <NavBar />
      <main className="home repos-page">
        <div className="repos-head">
          <h1 className="section-title">Repositories</h1>
          {repos && <span className="faint">{plural(repos.length, 'repository', 'repositories')}</span>}
        </div>

        {repos && repos.length > 0 && (
          <div className="repos-tools" ref={listTop}>
            <input type="search" value={query} placeholder="Search by owner or name"
              aria-label="Search repositories" onChange={(e) => { setQuery(e.target.value); setPage(1) }} />
            <div className="segmented" role="group" aria-label="Sort by">
              {SORTS.map((s) => (
                <button key={s.id} type="button" aria-pressed={sort === s.id}
                  className={sort === s.id ? 'on' : ''} onClick={() => { setSort(s.id); setPage(1) }}>
                  {s.label}
                </button>
              ))}
            </div>
          </div>
        )}

        <p className="visually-hidden" aria-live="polite">{notice}</p>

        {repos === null ? (
          <p className="faint">Loading…</p>
        ) : repos.length === 0 ? (
          <p className="repos-empty">Nothing analysed yet. <Link to="/">Paste a repository</Link> on the home page.</p>
        ) : filtered.length === 0 ? (
          <p className="repos-empty">No repository matches “{query.trim()}”.</p>
        ) : (
          <section className="repos" aria-label="Analysed repositories">
            {view.items.map((repo) => (
              <FullRow key={repo.snapshot_id} repo={repo} onRemove={me?.demo ? undefined : setRemoving} />
            ))}
          </section>
        )}

        {view.pages > 1 && (
          <nav className="pager" aria-label="Pages">
            <button type="button" className="btn" disabled={view.page <= 1}
              onClick={() => turn(view.page - 1)}>Previous</button>
            <span>{first}–{last} of {filtered.length}</span>
            <button type="button" className="btn" disabled={view.page >= view.pages}
              onClick={() => turn(view.page + 1)}>Next</button>
          </nav>
        )}
      </main>

      {removing && (
        <ConfirmRemove repo={removing} onCancel={() => setRemoving(null)} onConfirm={async () => {
          await removeRepo(removing.snapshot_id)
          setNotice(`Removed ${repoLabel(removing)}.`)
          setRemoving(null)
        }} />
      )}
    </div>
  )
}
