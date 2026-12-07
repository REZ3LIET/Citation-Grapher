import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { DiscoveredPapers } from './DiscoveredPapers'
import type { Paper } from '../../types'

const paper: Paper = {
  id: 'p1', title: 'Recent graph research', authors: ['Ada Author'], year: 2025,
  venue: 'Journal', abstract: 'Abstract', doi: null, url: null, is_seed: false,
  depth: 1, provider_citation_count: 2, internal_in_count: 1, internal_out_count: 1,
  topics: ['citation graphs', 'causal'], relevance_scores: { 'citation graphs': 1, causal: 1, unrelated: 0 },
  classification_status: 'matched', provenance: {},
}

describe('DiscoveredPapers', () => {
  it('shows the year and matched keyword tags and links selection', () => {
    const onSelect = vi.fn()
    render(<DiscoveredPapers papers={[paper]} selected={null} onSelect={onSelect} />)
    expect(screen.getByText('2025')).toBeInTheDocument()
    expect(screen.getByText('citation graphs')).toBeInTheDocument()
    expect(screen.getByText('causal')).toBeInTheDocument()
    expect(screen.queryByText('unrelated')).not.toBeInTheDocument()
    expect(screen.queryByText(/%/)).not.toBeInTheDocument()
    expect(screen.queryByText('unchecked')).not.toBeInTheDocument()
    fireEvent.click(screen.getByText('Recent graph research'))
    expect(onSelect).toHaveBeenCalledWith('p1')
  })

  it('marks papers that could not be checked against the keyword filter', () => {
    const unchecked = { ...paper, id: 'p2', abstract: null, relevance_scores: { 'citation graphs': 0, causal: 0 }, classification_status: 'unchecked' }
    render(<DiscoveredPapers papers={[unchecked]} selected={null} onSelect={vi.fn()} />)
    expect(screen.getByText('unchecked')).toBeInTheDocument()
    expect(screen.queryByText('No matched keywords')).not.toBeInTheDocument()
  })
})
