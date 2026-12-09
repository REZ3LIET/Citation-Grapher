import cytoscape, { Core } from 'cytoscape'
import { Expand, Maximize2, Shrink } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { Citation, Paper } from '../../types'
import { buildLayeredPositions } from './graphLayout'
import { findCommonPapers } from './commonPapers'

type Props = {
  papers: Paper[]; citations: Citation[]; selected: string | null; onSelect: (id: string) => void
  /** When set, these papers are emphasized and every other paper is dimmed (not removed). */
  topicMatches?: Set<string> | null
}

export function GraphCanvas({ papers, citations, selected, onSelect, topicMatches = null }: Props) {
  const container = useRef<HTMLDivElement>(null)
  const instance = useRef<Core | null>(null)
  const [layoutMode, setLayoutMode] = useState<'layers' | 'force' | 'grid'>('layers')
  const [isFullscreen, setIsFullscreen] = useState(false)
  // Papers picked with Shift+click to compare.
  const [compareIds, setCompareIds] = useState<string[]>([])
  const [commonCount, setCommonCount] = useState({ citedByAll: 0, citingAll: 0 })
  const onSelectRef = useRef(onSelect)
  useEffect(() => { onSelectRef.current = onSelect }, [onSelect])
  useEffect(() => {
    if (!container.current) return
    const ids = new Set(papers.map((paper) => paper.id))
    const visibleCitations = citations.filter((edge) => ids.has(edge.source) && ids.has(edge.target))
    const positioned = buildLayeredPositions(papers, visibleCitations)
    instance.current?.destroy()
    const cy = cytoscape({
      container: container.current,
      elements: [
        ...positioned.map(({ paper, layer, position }) => ({
          data: {
            id: paper.id, label: paper.title, seed: paper.is_seed ? 'yes' : 'no',
            year: paper.year, depth: paper.depth, layer,
          },
          position,
        })),
        ...visibleCitations.map((edge, index) => ({ data: { id: `e${index}`, source: edge.source, target: edge.target } })),
      ],
      style: [
        { selector: 'node', style: { 'background-color': '#70a98d', width: 15, height: 15, label: '', 'border-width': 2, 'border-color': '#f6f2e8' } },
        { selector: 'node[seed = "yes"]', style: { 'background-color': '#e79b67', width: 22, height: 22 } },
        { selector: 'node.topic-match', style: { 'border-width': 4, 'border-color': '#8fd3f4' } },
        { selector: 'node.topic-dim', style: { opacity: 0.18 } },
        { selector: 'node.hovered, node:selected', style: {
          opacity: 1,
          label: 'data(label)', color: '#f8f5ed', 'font-size': 11, 'font-weight': 600,
          'text-wrap': 'ellipsis', 'text-max-width': '220px', 'text-background-color': '#1b2b24',
          'text-background-opacity': 0.92, 'text-background-padding': '4px',
          'text-valign': 'bottom', 'text-margin-y': 9, 'z-index': 10,
        } },
        { selector: 'node:selected', style: { 'border-width': 5, 'border-color': '#f0c35e', width: 26, height: 26 } },
        { selector: 'node.related', style: { 'border-width': 4, 'border-color': '#b8d5c5', opacity: 1 } },
        { selector: 'edge', style: { width: 1, 'line-color': '#688078', 'target-arrow-color': '#688078', 'target-arrow-shape': 'triangle', 'curve-style': 'bezier', opacity: 0.55 } },
        { selector: 'edge.topic-dim', style: { opacity: 0.06 } },
        { selector: 'edge.muted', style: { opacity: 0.12 } },
        { selector: 'edge.muted.topic-dim', style: { opacity: 0.04 } },
        { selector: 'edge.highlighted', style: { width: 3, opacity: 1, 'line-color': '#f0c35e', 'target-arrow-color': '#f0c35e', 'z-index': 8 } },
        // Comparison styles come last so they win over the styles above.
        { selector: '.compare-dim', style: { opacity: 0.1 } },
        { selector: 'node.compared', style: { opacity: 1, 'border-width': 5, 'border-color': '#e79b67', width: 24, height: 24, label: 'data(label)', color: '#f8f5ed', 'font-size': 10, 'text-wrap': 'ellipsis', 'text-max-width': '180px', 'text-valign': 'bottom', 'text-margin-y': 8, 'text-background-color': '#1b2b24', 'text-background-opacity': 0.9, 'text-background-padding': '3px', 'z-index': 11 } },
        { selector: 'node.common', style: { opacity: 1, 'background-color': '#f0c35e', 'border-width': 3, 'border-color': '#fff6db', width: 20, height: 20, 'z-index': 10 } },
        { selector: 'edge.common-link', style: { opacity: 1, width: 2.5, 'line-color': '#f0c35e', 'target-arrow-color': '#f0c35e', 'z-index': 9 } },
      ],
      layout: layoutMode === 'layers'
        ? { name: 'preset', animate: false, padding: 70, fit: true }
        : layoutMode === 'force'
          ? { name: 'cose', animate: false, padding: 42, nodeRepulsion: () => 9000, idealEdgeLength: () => 70 }
          : { name: 'grid', animate: false, padding: 36, avoidOverlap: true },
      minZoom: 0.05,
      maxZoom: 4,
      wheelSensitivity: 0.22,
    })
    cy.on('tap', 'node', (event) => {
      const id = event.target.id()
      // Shift+click adds or removes a paper from the comparison; a normal click selects it.
      if ((event.originalEvent as MouseEvent | undefined)?.shiftKey) {
        setCompareIds((current) => current.includes(id) ? current.filter((other) => other !== id) : [...current, id])
      } else {
        onSelectRef.current(id)
      }
    })
    cy.on('mouseover', 'node', (event) => event.target.addClass('hovered'))
    cy.on('mouseout', 'node', (event) => event.target.removeClass('hovered'))
    instance.current = cy
    return () => cy.destroy()
  }, [papers, citations, layoutMode])
  useEffect(() => {
    const cy = instance.current
    if (!cy) return
    cy.nodes().unselect()
    cy.nodes().removeClass('related')
    cy.edges().removeClass('highlighted muted')
    if (!selected) return
    const node = cy.getElementById(selected)
    if (node.length) {
      node.select()
      cy.edges().addClass('muted')
      let bestDistance = Number.POSITIVE_INFINITY
      let bestPath = cy.collection()
      cy.nodes('[seed = "yes"]').forEach((seed) => {
        const result = cy.elements().aStar({ root: node, goal: seed, directed: false })
        if (result.found && result.distance < bestDistance) {
          bestDistance = result.distance
          bestPath = result.path
        }
      })
      const traceEdges = bestPath.edges().length ? bestPath.edges() : node.connectedEdges()
      traceEdges.removeClass('muted').addClass('highlighted')
      bestPath.nodes().not(node).addClass('related')
      if (!bestPath.edges().length) node.neighborhood('node').addClass('related')
    }
  }, [selected, papers, layoutMode])
  useEffect(() => {
    const cy = instance.current
    if (!cy) return
    cy.elements().removeClass('topic-match topic-dim')
    if (!topicMatches) return
    cy.nodes().forEach((node) => { node.addClass(topicMatches.has(node.id()) ? 'topic-match' : 'topic-dim') })
    // An edge stays prominent only when it connects two matching papers.
    cy.edges().forEach((edge) => {
      if (!topicMatches.has(edge.source().id()) || !topicMatches.has(edge.target().id())) edge.addClass('topic-dim')
    })
  }, [topicMatches, papers, layoutMode])
  // Forget compared papers that are no longer shown (for example, after filtering).
  useEffect(() => {
    const shown = new Set(papers.map((paper) => paper.id))
    setCompareIds((current) => current.filter((id) => shown.has(id)))
  }, [papers])
  useEffect(() => {
    const cy = instance.current
    if (!cy) return
    cy.elements().removeClass('compared common common-link compare-dim')
    if (compareIds.length === 0) { setCommonCount({ citedByAll: 0, citingAll: 0 }); return }
    const links = cy.edges().map((edge) => ({ source: edge.source().id(), target: edge.target().id() }))
    const { citedByAll, citingAll } = findCommonPapers(compareIds, links)
    setCommonCount({ citedByAll: citedByAll.length, citingAll: citingAll.length })
    const compared = new Set(compareIds)
    const common = new Set([...citedByAll, ...citingAll])
    cy.elements().addClass('compare-dim')
    cy.nodes().forEach((node) => {
      if (compared.has(node.id())) node.removeClass('compare-dim').addClass('compared')
      else if (common.has(node.id())) node.removeClass('compare-dim').addClass('common')
    })
    // Show the links between the compared papers and what they share.
    cy.edges().forEach((edge) => {
      const ends = [edge.source().id(), edge.target().id()]
      if (ends.some((id) => compared.has(id)) && ends.some((id) => common.has(id))) edge.removeClass('compare-dim').addClass('common-link')
    })
  }, [compareIds, papers, citations, layoutMode])
  // Full screen uses the browser's built-in Fullscreen API on the whole graph panel.
  useEffect(() => {
    function onFullscreenChange() {
      setIsFullscreen(document.fullscreenElement !== null)
      // The graph's box changed size: let Cytoscape measure it again, then fit everything.
      requestAnimationFrame(() => { instance.current?.resize(); instance.current?.fit(undefined, 36) })
    }
    document.addEventListener('fullscreenchange', onFullscreenChange)
    return () => document.removeEventListener('fullscreenchange', onFullscreenChange)
  }, [])
  function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen()
    else container.current?.parentElement?.requestFullscreen()
  }
  const commonTotal = commonCount.citedByAll + commonCount.citingAll
  return <><div className="graph-tools" aria-label="Graph layout controls">
    <span>Layout</span>
    <button className={layoutMode === 'layers' ? 'active' : ''} onClick={() => setLayoutMode('layers')}>Citation layers</button>
    <button className={layoutMode === 'force' ? 'active' : ''} onClick={() => setLayoutMode('force')}>Connections</button>
    <button className={layoutMode === 'grid' ? 'active' : ''} onClick={() => setLayoutMode('grid')}>Grid</button>
    <button title="Fit graph to view" aria-label="Fit graph to view" onClick={() => instance.current?.fit(undefined, 36)}><Maximize2 size={14} /></button>
    <button title={isFullscreen ? 'Exit full screen' : 'Full screen'} aria-label={isFullscreen ? 'Exit full screen' : 'Full screen'} onClick={toggleFullscreen}>{isFullscreen ? <Shrink size={14} /> : <Expand size={14} />}</button>
  </div>
  <div className="compare-bar" role="status">
    {compareIds.length === 0 && <span>Shift+click papers to compare what they have in common</span>}
    {compareIds.length === 1 && <span>1 paper picked · Shift+click another paper to compare</span>}
    {compareIds.length >= 2 && <span><b>{commonTotal} {commonTotal === 1 ? 'paper' : 'papers'} in common</b> across {compareIds.length} picked · {commonCount.citedByAll} cited by all · {commonCount.citingAll} citing all</span>}
    {compareIds.length > 0 && <button onClick={() => setCompareIds([])}>Clear</button>}
  </div><div className="layer-guide" aria-hidden="true"><span>← Backward references</span><b>Seeds</b><span>Forward citations →</span></div><div className="graph-canvas" ref={container} aria-label="Interactive citation graph" /></>
}