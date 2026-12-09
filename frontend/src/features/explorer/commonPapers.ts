// Finds the papers that a group of selected papers have in common.
// "citedByAll": papers that every selected paper cites (shared references).
// "citingAll": papers that cite every selected paper (shared citing papers).
export type Link = { source: string; target: string } // source cites target
export type CommonPapers = { citedByAll: string[]; citingAll: string[] }

function addLink(map: Map<string, Set<string>>, from: string, to: string) {
  if (!map.has(from)) map.set(from, new Set())
  map.get(from)!.add(to)
}

export function findCommonPapers(selectedIds: string[], links: Link[]): CommonPapers {
  if (selectedIds.length < 2) return { citedByAll: [], citingAll: [] }
  const cites = new Map<string, Set<string>>()
  const citedBy = new Map<string, Set<string>>()
  for (const { source, target } of links) {
    addLink(cites, source, target)
    addLink(citedBy, target, source)
  }
  // Keep only the papers that appear in every selected paper's set.
  const inEverySet = (sets: Set<string>[]) =>
    [...sets[0]].filter((id) => !selectedIds.includes(id) && sets.every((set) => set.has(id)))
  return {
    citedByAll: inEverySet(selectedIds.map((id) => cites.get(id) ?? new Set<string>())),
    citingAll: inEverySet(selectedIds.map((id) => citedBy.get(id) ?? new Set<string>())),
  }
}