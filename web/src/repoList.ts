import type { RepoSummary } from './api'

/** Pure helpers for the repository lists (menu, Home's "Recent", /repos). */

export type RepoSort = 'recent' | 'name' | 'issues'

/** SQLite's "2026-11-26 11:47:42" (UTC) or ISO "2026-11-26T11:47:42Z" -> epoch ms. */
export function parseTime(value: string | null | undefined): number {
  if (!value) return 0
  const iso = value.includes('T') ? value : `${value.replace(' ', 'T')}Z`
  const ms = Date.parse(iso)
  return Number.isNaN(ms) ? 0 : ms
}

/** When the repository was last analysed, or added if it hasn't been. */
export function lastActivity(repo: RepoSummary): number {
  return Math.max(parseTime(repo.analyzed_at), parseTime(repo.created_at))
}

/** "just now", "5m ago", "2h ago", "3d ago", "4w ago", then a date. */
export function timeAgo(ms: number, now: number = Date.now()): string {
  if (!ms) return ''
  const seconds = Math.max(0, Math.round((now - ms) / 1000))
  if (seconds < 60) return 'just now'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.round(hours / 24)
  if (days < 7) return `${days}d ago`
  if (days < 35) return `${Math.round(days / 7)}w ago`
  return new Date(ms).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })
}

export function repoLabel(repo: RepoSummary): string {
  return repo.owner ? `${repo.owner}/${repo.name}` : repo.name
}

/** "Python 53 · TypeScript 35" (files per language), or the file count before analysis. */
export function languageSummary(repo: RepoSummary): string {
  if (repo.languages?.length) {
    return repo.languages.slice(0, 3).map((l) => `${l.name} ${l.files}`).join(' · ')
  }
  return `${repo.files} files`
}

/** Case-insensitive match on owner, name or "owner/name"; every word must match. */
export function matches(repo: RepoSummary, query: string): boolean {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  if (words.length === 0) return true
  const haystack = `${repo.owner ?? ''}/${repo.name} ${repo.owner ?? ''} ${repo.name}`.toLowerCase()
  return words.every((word) => haystack.includes(word))
}

export function sortRepos(repos: RepoSummary[], sort: RepoSort): RepoSummary[] {
  const list = [...repos]
  if (sort === 'name') {
    list.sort((a, b) => repoLabel(a).localeCompare(repoLabel(b), undefined, { sensitivity: 'base' }))
  } else if (sort === 'issues') {
    list.sort((a, b) => (b.totals?.insights ?? -1) - (a.totals?.insights ?? -1)
      || lastActivity(b) - lastActivity(a))
  } else {
    list.sort((a, b) => lastActivity(b) - lastActivity(a) || repoLabel(a).localeCompare(repoLabel(b)))
  }
  return list
}

export const PAGE_SIZE = 50

export function pageOf<T>(items: T[], page: number, size: number = PAGE_SIZE) {
  const pages = Math.max(1, Math.ceil(items.length / size))
  const current = Math.min(Math.max(1, page), pages)
  return { items: items.slice((current - 1) * size, current * size), page: current, pages }
}
