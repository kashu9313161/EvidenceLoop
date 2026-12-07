import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { RepoSummary } from '../src/api.ts'
import {
  languageSummary, lastActivity, matches, pageOf, parseTime, sortRepos, timeAgo,
} from '../src/repoList.ts'

function repo(owner: string | null, name: string, extra: Partial<RepoSummary> = {}): RepoSummary {
  return {
    snapshot_id: `github:${owner}/${name}@1`, name, owner, source: 'github', url: null,
    commit: null, created_at: '2026-11-20 10:00:00', files: 12, analyzed: true, ...extra,
  }
}

test('times from SQLite and ISO both read as UTC', () => {
  assert.equal(parseTime('2026-11-26 11:47:42'), Date.UTC(2026, 10, 26, 11, 47, 42))
  assert.equal(parseTime('2026-11-26T11:47:42Z'), Date.UTC(2026, 10, 26, 11, 47, 42))
  assert.equal(parseTime(null), 0)
})

test('relative times read naturally', () => {
  const now = Date.UTC(2026, 10, 26, 12, 0, 0)
  assert.equal(timeAgo(now - 20_000, now), 'just now')
  assert.equal(timeAgo(now - 5 * 60_000, now), '5m ago')
  assert.equal(timeAgo(now - 2 * 3_600_000, now), '2h ago')
  assert.equal(timeAgo(now - 3 * 86_400_000, now), '3d ago')
  assert.equal(timeAgo(now - 14 * 86_400_000, now), '2w ago')
  assert.equal(timeAgo(0, now), '')
})

test('the last analysis counts as activity, else when it was added', () => {
  const r = repo('a', 'b', { analyzed_at: '2026-11-25T08:00:00Z' })
  assert.equal(lastActivity(r), Date.UTC(2026, 10, 25, 8))
  assert.equal(lastActivity(repo('a', 'b')), Date.UTC(2026, 10, 20, 10))
})

test('search matches owner, name or owner/name, every word', () => {
  const r = repo('pallets', 'itsdangerous')
  assert.ok(matches(r, 'PALLETS'))
  assert.ok(matches(r, 'pallets/its'))
  assert.ok(matches(r, 'pall dang'))
  assert.ok(!matches(r, 'flask'))
  assert.ok(matches(r, '   '))
})

test('sorting by recent, name and issues', () => {
  const old = repo('z', 'old', { analyzed_at: '2026-11-01T00:00:00Z', totals: { insights: 50 } as never })
  const fresh = repo('a', 'fresh', { analyzed_at: '2026-11-25T00:00:00Z', totals: { insights: 2 } as never })
  const none = repo(null, 'Middle', { analyzed: false })
  assert.deepEqual(sortRepos([old, none, fresh], 'recent').map((r) => r.name), ['fresh', 'Middle', 'old'])
  assert.deepEqual(sortRepos([old, none, fresh], 'name').map((r) => r.name), ['fresh', 'Middle', 'old'])
  assert.deepEqual(sortRepos([fresh, none, old], 'issues').map((r) => r.name), ['old', 'fresh', 'Middle'])
})

test('pages of 50, clamped to the range', () => {
  const items = Array.from({ length: 120 }, (_, i) => i)
  assert.deepEqual(pageOf(items, 1).items.length, 50)
  assert.deepEqual(pageOf(items, 3), { items: items.slice(100), page: 3, pages: 3 })
  assert.equal(pageOf(items, 9).page, 3)
  assert.equal(pageOf([], 1).pages, 1)
})

test('the file-type summary', () => {
  assert.equal(languageSummary(repo('a', 'b', {
    languages: [{ name: 'Python', files: 53, loc: 1 }, { name: 'TypeScript', files: 35, loc: 1 }],
  })), 'Python 53 · TypeScript 35')
  assert.equal(languageSummary(repo('a', 'b')), '12 files')
})
