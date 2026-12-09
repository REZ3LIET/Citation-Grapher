import { describe, expect, it } from 'vitest'
import { findCommonPapers } from './commonPapers'

// A and B both cite X and Y; only A cites Z. P cites both A and B; Q cites only A.
const links = [
  { source: 'A', target: 'X' }, { source: 'B', target: 'X' },
  { source: 'A', target: 'Y' }, { source: 'B', target: 'Y' },
  { source: 'A', target: 'Z' },
  { source: 'P', target: 'A' }, { source: 'P', target: 'B' },
  { source: 'Q', target: 'A' },
]

describe('findCommonPapers', () => {
  it('finds papers that all selected papers cite, and papers that cite all of them', () => {
    expect(findCommonPapers(['A', 'B'], links)).toEqual({ citedByAll: ['X', 'Y'], citingAll: ['P'] })
  })

  it('needs at least two selected papers', () => {
    expect(findCommonPapers(['A'], links)).toEqual({ citedByAll: [], citingAll: [] })
  })

  it('returns nothing when the papers share no links', () => {
    expect(findCommonPapers(['X', 'Q'], links)).toEqual({ citedByAll: [], citingAll: [] })
  })
})