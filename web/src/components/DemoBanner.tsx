import { useMe } from '../me'

/** The public demo (EL_DEMO=1) says so on every page. */
export function DemoBanner() {
  const me = useMe()
  if (!me?.demo) return null
  return (
    <p className="demo-banner" role="note">
      Public demo: AI answers share a small daily budget. Run it locally for full use.
    </p>
  )
}
