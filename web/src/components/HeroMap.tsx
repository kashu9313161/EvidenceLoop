import { forceX, forceY } from 'd3-force'
import { useEffect, useMemo, useRef, useState } from 'react'
import ForceGraph2D, { type ForceGraphMethods, type LinkObject, type NodeObject } from 'react-force-graph-2d'
import type { Area } from '../api'
import sample from '../assets/sample-graph.json'
import { seedPosition } from '../mapLayout'
import { reduceMotion } from '../site'
import { areaPalette, cssVar, plural, useTheme } from '../util'

interface HeroNode {
  id: string
  name: string
  area: string
  fanIn: number
  test: boolean
  x?: number
  y?: number
}

interface HeroLink {
  source: string | HeroNode
  target: string | HeroNode
  kind: string
}

const idOf = (end: string | HeroNode) => (typeof end === 'string' ? end : end.id)
/** A live preview of the map on the landing page, drawn from a bundled sample (pallets/
 * itsdangerous, regenerated with `python -m scripts.export_sample_graph`), so it needs no API
 * call. It settles once, shows a file's name on hover and never takes over scrolling: zoom, pan
 * and drag are off. A click anywhere calls `onPick`. `decorative` (the sign-in page): dimmed,
 * no caption and no clicks. */
export function HeroMap({ onPick, decorative = false }: { onPick?: () => void; decorative?: boolean }) {
  const [theme] = useTheme()
  const wrap = useRef<HTMLDivElement | null>(null)
  const graph = useRef<ForceGraphMethods<NodeObject<HeroNode>, LinkObject<HeroNode, HeroLink>> | undefined>(undefined)
  const [size, setSize] = useState<{ width: number; height: number } | null>(null)
  const [hover, setHover] = useState<HeroNode | null>(null)
  const still = useMemo(() => reduceMotion(), [])

  // Built once: the force layout writes positions into these objects.
  const data = useMemo(() => {
    const areas = sample.areas
    const nodes: HeroNode[] = sample.nodes.map((n) => ({
      id: n.id, name: n.name, area: n.area, fanIn: n.fan_in, test: n.is_test,
      ...seedPosition(n.id, n.area, areas, false),
    }))
    const links: HeroLink[] = sample.edges.map((e) => ({ source: e.source, target: e.target, kind: e.kind }))
    return { nodes, links }
  }, [])

  const neighbours = useMemo(() => {
    const out = new Map<string, Set<string>>()
    for (const link of sample.edges) {
      if (!out.has(link.source)) out.set(link.source, new Set())
      if (!out.has(link.target)) out.set(link.target, new Set())
      out.get(link.source)!.add(link.target)
      out.get(link.target)!.add(link.source)
    }
    return out
  }, [])

  const colours = useMemo(
    () => areaPalette(sample.areas.map((name) => ({ name }) as Area), theme), [theme])
  const ink = useMemo(() => ({
    ink: cssVar('--ink-2'), line: cssVar('--line'), paper: cssVar('--paper'),
    paper2: cssVar('--paper-2'), paper3: cssVar('--paper-3'),
  }), [theme]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const element = wrap.current
    if (!element) return
    const measure = () => setSize({ width: element.clientWidth, height: element.clientHeight })
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  // The same forces as the full Map for a small repository.
  useEffect(() => {
    const fg = graph.current
    if (!fg) return
    const charge = fg.d3Force('charge') as { strength?: (v: number) => void } | undefined
    charge?.strength?.(-200)
    const link = fg.d3Force('link') as { distance?: (v: number) => void } | undefined
    link?.distance?.(58)
    // Stronger pull than the full Map: unconnected files stay close, so the fit isn't tiny.
    fg.d3Force('x', forceX(0).strength(0.16))
    fg.d3Force('y', forceY(0).strength(0.16))
  }, [size])

  const fit = (ms: number) => graph.current?.zoomToFit(ms, 28)
  useEffect(() => {
    if (size) fit(still ? 0 : 400)
  }, [size]) // eslint-disable-line react-hooks/exhaustive-deps

  const radius = (n: HeroNode) => 5 + Math.sqrt(n.fanIn) * 3.6
  const lit = (id: string) => !hover || id === hover.id || (neighbours.get(hover.id)?.has(id) ?? false)

  const drawNode = (node: NodeObject<HeroNode>, ctx: CanvasRenderingContext2D, scale: number) => {
    const n = node as HeroNode
    const r = radius(n)
    ctx.globalAlpha = lit(n.id) ? 1 : 0.16
    ctx.beginPath()
    ctx.arc(n.x!, n.y!, r, 0, Math.PI * 2)
    ctx.fillStyle = colours[n.area] ?? ink.line
    ctx.fill()
    if (hover?.id === n.id) {
      ctx.beginPath()
      ctx.arc(n.x!, n.y!, r + 3, 0, Math.PI * 2)
      ctx.lineWidth = 1.6 / scale
      ctx.strokeStyle = ink.paper
      ctx.stroke()
    }
    const labelled = n.fanIn >= 3 || hover?.id === n.id || (hover && neighbours.get(hover.id)?.has(n.id))
    if (labelled && lit(n.id)) {
      const size = 11.5 / Math.max(Math.sqrt(scale), 0.8)
      ctx.font = `${hover?.id === n.id ? 600 : 500} ${size}px "IBM Plex Sans", sans-serif`
      ctx.textAlign = 'center'
      ctx.textBaseline = 'top'
      ctx.lineWidth = 3 / scale
      ctx.strokeStyle = ink.ink
      const label = n.name.split('/').pop() ?? n.name
      ctx.strokeText(label, n.x!, n.y! + r + 3)
      ctx.fillStyle = hover?.id === n.id ? ink.paper : ink.paper2
      ctx.fillText(label, n.x!, n.y! + r + 3)
    }
    ctx.globalAlpha = 1
  }

  const linkColour = (l: LinkObject<HeroNode, HeroLink>) => {
    const link = l as HeroLink
    const base = link.kind === 'tests' ? ink.paper3 : ink.line
    if (!hover) return `${base}66`
    const on = idOf(link.source) === hover.id || idOf(link.target) === hover.id
    return on ? base : `${base}14`
  }

  const files = sample.nodes.length
  const label = `Map of ${sample.repository}: ${plural(files, 'file')}, ${plural(sample.edges.length, 'connection')}`

  return (
    <figure className={`hero-map ${decorative ? 'decorative' : ''}`}>
      <div className="hero-map-canvas" ref={wrap} onClick={() => onPick?.()} aria-hidden="true"
        style={{ cursor: hover && !decorative ? 'pointer' : 'default' }}>
        {size && size.width > 0 && (
          <ForceGraph2D
            ref={graph}
            width={size.width}
            height={size.height}
            graphData={data}
            backgroundColor="rgba(0,0,0,0)"
            nodeId="id"
            nodeRelSize={1}
            nodeVal={(n) => radius(n as HeroNode) ** 2}
            nodeCanvasObject={drawNode}
            nodePointerAreaPaint={(node, colour, ctx) => {
              const n = node as HeroNode
              ctx.fillStyle = colour
              ctx.beginPath()
              ctx.arc(n.x!, n.y!, radius(n) + 4, 0, Math.PI * 2)
              ctx.fill()
            }}
            linkColor={linkColour}
            linkWidth={(l) => (hover && (idOf((l as HeroLink).source) === hover.id ||
              idOf((l as HeroLink).target) === hover.id) ? 1.6 : 1)}
            linkDirectionalArrowLength={3.5}
            linkDirectionalArrowRelPos={1}
            enableZoomInteraction={false}
            enablePanInteraction={false}
            enableNodeDrag={false}
            // Reduced motion: lay it out off screen and draw it already settled.
            warmupTicks={still ? 300 : 0}
            cooldownTicks={still ? 0 : 220}
            d3AlphaDecay={0.035}
            d3VelocityDecay={0.42}
            onEngineStop={() => fit(still ? 0 : 600)}
            onNodeHover={(node) => setHover((node as HeroNode | null) ?? null)}
            onNodeClick={() => onPick?.()}
            onBackgroundClick={() => onPick?.()}
          />
        )}
      </div>
      {!decorative && (
        <figcaption>
          <span className={hover ? 'hero-map-file' : undefined} aria-live="polite">
            {hover ? hover.id : label}
          </span>
          <button type="button" className="link-btn" onClick={() => onPick?.()}>
            Try it on {sample.repository}
          </button>
        </figcaption>
      )}
    </figure>
  )
}
