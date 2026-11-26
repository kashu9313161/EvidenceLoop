import sample from './assets/sample-graph.json'

export const REPO_URL = 'https://github.com/kashu9313161/EvidenceLoop'
export const DOCS_URL = `${REPO_URL}/blob/main/docs/PROJECT_GUIDE.md`
/** The repository the landing page's map preview shows (web/src/assets/sample-graph.json). */
export const SAMPLE_REPOSITORY = sample.repository

export const reduceMotion = () =>
  window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false

/** Scroll to an in-page section without a jump (unless motion is reduced), and move focus
 * there so keyboard users continue from the section they asked for. */
export function scrollToSection(hash: string) {
  const target = document.getElementById(hash.replace(/^#/, ''))
  if (!target) return
  target.scrollIntoView({ behavior: reduceMotion() ? 'auto' : 'smooth', block: 'start' })
  target.focus({ preventScroll: true })
  history.replaceState(null, '', hash)
}
