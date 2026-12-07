import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { workspacePath } from '../api'
import { languageSummary, lastActivity, matches, sortRepos, timeAgo } from '../repoList'
import { OPEN_REPO_MENU, useRepos } from '../repos'
import { plural } from '../util'
import { CloseIcon } from './bits'

const MAX_SHOWN = 8
const SHEET_QUERY = '(max-width: 819px)'

/** "Repositories" with a count, and a panel to find and open one: type to filter, arrows to move,
 * Enter to open, Escape to close. Ctrl/⌘ + Shift + R opens it from anywhere. Below 820px it is a
 * full-screen sheet. One per page (the nav, or the workspace's top bar). */
export function RepoMenu({ className = '' }: { className?: string }) {
  const repos = useRepos()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [sheet, setSheet] = useState(false)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const button = useRef<HTMLButtonElement | null>(null)
  const panel = useRef<HTMLDivElement | null>(null)
  const input = useRef<HTMLInputElement | null>(null)
  const list = useRef<HTMLUListElement | null>(null)

  const total = repos?.length ?? 0
  const shown = useMemo(() => sortRepos((repos ?? []).filter((r) => matches(r, query)), 'recent')
    .slice(0, MAX_SHOWN), [repos, query])

  const show = () => {
    setSheet(window.matchMedia?.(SHEET_QUERY).matches ?? false)
    setQuery('')
    setActive(0)
    setOpen(true)
  }
  const close = (refocus = true) => {
    setOpen(false)
    if (refocus && button.current && button.current.offsetParent !== null) button.current.focus()
  }

  // Ctrl/⌘ + Shift + R from anywhere (instead of the browser's hard reload), and the phone menu.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === 'r') {
        event.preventDefault()
        if (open) close()
        else show()
      }
    }
    window.addEventListener('keydown', onKey)
    window.addEventListener(OPEN_REPO_MENU, show)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener(OPEN_REPO_MENU, show)
    }
  }, [open]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!open) return
    input.current?.focus()
    const onDown = (event: MouseEvent) => {
      if (sheet) return
      const target = event.target as Node
      if (!panel.current?.contains(target) && !button.current?.contains(target)) close(false)
    }
    window.addEventListener('mousedown', onDown)
    document.body.classList.toggle('sheet-open', sheet)
    return () => {
      window.removeEventListener('mousedown', onDown)
      document.body.classList.remove('sheet-open')
    }
  }, [open, sheet]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [active])

  const go = (snapshotId: string) => {
    close(false)
    navigate(workspacePath(snapshotId))
  }

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'Escape') {
      event.preventDefault()
      close()
    } else if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActive((i) => (shown.length ? (i + 1) % shown.length : 0))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActive((i) => (shown.length ? (i - 1 + shown.length) % shown.length : 0))
    } else if (event.key === 'Enter' && shown[active]) {
      event.preventDefault()
      go(shown[active].snapshot_id)
    }
  }

  return (
    <div className={`repo-menu ${className}`}>
      <button ref={button} type="button" className="repo-menu-btn" aria-haspopup="dialog"
        aria-expanded={open} aria-controls="repo-menu-panel" onClick={() => (open ? close() : show())}
        title="Repositories (Ctrl+Shift+R)">
        Repositories
        {total > 0 && <span className="count-badge" aria-label={`${total} analysed`}>{total}</span>}
      </button>
      {open && (
        <div ref={panel} id="repo-menu-panel" className={`repo-panel ${sheet ? 'sheet' : ''}`}
          role="dialog" aria-modal={sheet} aria-label="Repositories" onKeyDown={onKeyDown}>
          <div className="repo-panel-head">
            <input ref={input} type="search" value={query} placeholder="Find a repository"
              role="combobox" aria-expanded="true" aria-controls="repo-menu-list"
              aria-autocomplete="list" aria-label="Find a repository"
              aria-activedescendant={shown[active] ? `repo-opt-${active}` : undefined}
              onChange={(e) => { setQuery(e.target.value); setActive(0) }} />
            {sheet && (
              <button type="button" className="icon-btn" aria-label="Close" onClick={() => close()}>
                <CloseIcon />
              </button>
            )}
          </div>
          {repos === null ? (
            <p className="repo-panel-empty">Loading…</p>
          ) : total === 0 ? (
            <p className="repo-panel-empty">Nothing analysed yet. Paste a repository above.</p>
          ) : shown.length === 0 ? (
            <p className="repo-panel-empty">No repository matches “{query.trim()}”.</p>
          ) : (
            <ul ref={list} id="repo-menu-list" role="listbox" aria-label="Recent repositories">
              {shown.map((repo, index) => (
                <li key={repo.snapshot_id} id={`repo-opt-${index}`} role="option"
                  aria-selected={index === active} className={index === active ? 'active' : ''}
                  onMouseEnter={() => setActive(index)} onMouseDown={(e) => e.preventDefault()}
                  onClick={() => go(repo.snapshot_id)}>
                  <span className="name">
                    {repo.owner && <span className="owner">{repo.owner} / </span>}{repo.name}
                    {repo.scope && <span className="owner"> · {repo.scope === '*' ? 'top files' : `${repo.scope}/`}</span>}
                  </span>
                  <span className="meta">
                    {repo.totals ? plural(repo.totals.insights, 'issue') : 'not analysed'}
                    {' · '}{timeAgo(lastActivity(repo))}
                  </span>
                  <span className="langs" title={languageSummary(repo)}>{languageSummary(repo)}</span>
                </li>
              ))}
            </ul>
          )}
          <div className="repo-panel-foot">
            <Link to="/repos" onClick={() => close(false)}>
              {total > 0 ? `See all ${plural(total, 'repository', 'repositories')}` : 'See all repositories'}
            </Link>
            <span className="faint kbd-hint">↑↓ to move · Enter to open · Esc to close</span>
          </div>
        </div>
      )}
    </div>
  )
}

