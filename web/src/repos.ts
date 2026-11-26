import { useEffect, useState } from 'react'
import { api, type RepoSummary } from './api'

/** The analysed repositories, shared by the nav menu, Home and /repos: fetched once per page
 * load, refreshed after a removal. null while loading. */
let current: RepoSummary[] | null = null
let loading: Promise<RepoSummary[]> | null = null
const listeners = new Set<(repos: RepoSummary[]) => void>()

function publish(repos: RepoSummary[]) {
  current = repos
  listeners.forEach((listener) => listener(repos))
}

export function refreshRepos(): Promise<RepoSummary[]> {
  loading = api.repos().catch(() => [] as RepoSummary[]).then((repos) => {
    publish(repos)
    return repos
  })
  return loading
}

export function useRepos(): RepoSummary[] | null {
  const [repos, setRepos] = useState<RepoSummary[] | null>(current)
  useEffect(() => {
    listeners.add(setRepos)
    if (!current && !loading) refreshRepos()
    return () => {
      listeners.delete(setRepos)
    }
  }, [])
  return repos
}

export async function removeRepo(snapshotId: string) {
  await api.removeRepo(snapshotId)
  publish((current ?? []).filter((r) => r.snapshot_id !== snapshotId))
}

export const OPEN_REPO_MENU = 'el-open-repos'

/** Open the repositories menu from elsewhere (the phone menu's item). */
export function openRepoMenu() {
  window.dispatchEvent(new Event(OPEN_REPO_MENU))
}
