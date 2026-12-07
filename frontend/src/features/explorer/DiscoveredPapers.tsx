import { ChevronRight, Search } from 'lucide-react'
import type { Paper } from '../../types'

type Props = { papers: Paper[]; selected: string | null; onSelect: (id: string) => void }

export function DiscoveredPapers({ papers, selected, onSelect }: Props) {
  return <section className="paper-list" aria-label="Discovered papers">
    <div className="list-heading"><div><p className="step-label">Discovered papers</p><h2>{papers.length} publications</h2></div><Search size={18} /></div>
    <div className="paper-rows">
      {papers.map((paper) => {
        // Keyword tags: terms of the run's keyword filter that this paper mentions.
        const matched = Object.entries(paper.relevance_scores).filter(([, score]) => score > 0).map(([term]) => term)
        const unchecked = paper.classification_status === 'unchecked'
        return <button id={`paper-${encodeURIComponent(paper.id)}`} key={paper.id}
          className={`paper-row ${selected === paper.id ? 'selected' : ''}`} onClick={() => onSelect(paper.id)}>
          <div className="paper-year">{paper.year}<span>{paper.is_seed ? 'seed' : `d${paper.depth}`}</span></div>
          <div className="paper-copy"><h3>{paper.title}</h3><p>{paper.authors.slice(0, 3).join(', ') || 'Authors unavailable'}</p>
            <div className="topic-line">{unchecked && <span className="unchecked-badge" title="No abstract to check against the keyword filter">unchecked</span>}{matched.map((term) => <span key={term}>{term}</span>)}{!matched.length && !unchecked && <em>No matched keywords</em>}</div>
          </div><ChevronRight size={17} />
        </button>
      })}
      {!papers.length && <div className="empty-state">No papers match the current filters.</div>}
    </div>
  </section>
}

