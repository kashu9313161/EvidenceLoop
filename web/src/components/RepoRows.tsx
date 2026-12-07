import { Link } from 'react-router-dom'
import { type RepoSummary, workspacePath } from '../api'
import { languageSummary, lastActivity, timeAgo } from '../repoList'
import { plural } from '../util'

function ScopeNote({ repo, short = false }: { repo: RepoSummary; short?: boolean }) {
  if (!repo.scope) return null
  const text = repo.scope === '*' ? (short ? 'top files' : 'most important files') : `${repo.scope}/`
  return <span className="owner"> · {text}</span>
}

function Name({ repo, short }: { repo: RepoSummary; short?: boolean }) {
  return (
    <span className="name">
      {repo.owner && <span className="owner">{repo.owner} / </span>}
      {repo.name}
      <ScopeNote repo={repo} short={short} />
    </span>
  )
}

/** One line (about 48px): name, the file-type summary (truncated), issues, when. */
export function RecentRow({ repo }: { repo: RepoSummary }) {
  return (
    <Link to={workspacePath(repo.snapshot_id)} className="recent-row">
      <Name repo={repo} short />
      <span className="langs">{languageSummary(repo)}</span>
      <span className="meta">
        {repo.totals ? plural(repo.totals.insights, 'issue') : 'not analysed'}
      </span>
      <span className="meta when">{timeAgo(lastActivity(repo))}</span>
    </Link>
  )
}

/** The full row: summary sentence, issues, source files, commit, and Remove. */
/** `onRemove` is left out in the public demo, where Remove is off. */
export function FullRow({ repo, onRemove }: { repo: RepoSummary; onRemove?: (repo: RepoSummary) => void }) {
  return (
    <div className="repo-item">
      <Link to={workspacePath(repo.snapshot_id)} className="repo-row">
        <Name repo={repo} />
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
          <span>{timeAgo(lastActivity(repo))}</span>
        </span>
      </Link>
      {onRemove && (
        <button type="button" className="link-btn repo-remove" onClick={() => onRemove(repo)}
          aria-label={`Remove ${repo.owner ? `${repo.owner}/` : ''}${repo.name} from EvidenceLoop`}>
          Remove
        </button>
      )}
    </div>
  )
}
