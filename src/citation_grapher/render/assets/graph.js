'use strict';
(() => {
  const graph = JSON.parse(document.getElementById('data').textContent);
  const $ = (id) => document.getElementById(id);
  const papers = graph.papers, byId = new Map(papers.map((paper) => [paper.id, paper]));
  const cites = new Map(papers.map((paper) => [paper.id, []])), citedBy = new Map(papers.map((paper) => [paper.id, []]));
  for (const { source, target } of graph.citations) { cites.get(source).push(target); citedBy.get(target).push(source); }
  const years = papers.map((paper) => paper.year).filter(Boolean);
  const firstYear = Math.min(...years), lastYear = Math.max(...years);
  const seeds = papers.filter((paper) => paper.seed);
  const chosen = new Set();
  let selected = null, visible = [];

  // Paper text is only ever inserted as text, never as HTML.
  const el = (tag, props = {}, ...children) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children.filter((child) => child !== null));
    return node;
  };
  const safeUrl = (value) => {
    try { const url = new URL(value); return ['http:', 'https:'].includes(url.protocol) ? url.href : null; } catch { return null; }
  };
  const plural = (count, word) => `${count} ${word}${count === 1 ? '' : 's'}`;
  // Year and citation counts in bold, so a list can be scanned for them. An unknown count is not a zero.
  const numbers = (paper) => {
    const parts = [[paper.year || 'no year', ''], [paper.cited_in_graph, ' cited here'], [paper.cited_total === null ? 'unknown' : paper.cited_total.toLocaleString('en'), ' overall']];
    if (seeds.length > 1) parts.push([paper.seed_links, ` of ${seeds.length} seeds`]);
    return parts.flatMap(([value, label], index) => [index ? ' · ' : '', el('strong', { textContent: String(value) }), label]);
  };
  // The same orders as ranking.py.
  const unchecked = (paper) => (paper.status === 'unchecked' ? 1 : 0);
  const sorts = {
    'seed-links': (paper) => [unchecked(paper), -paper.seed_links, -paper.title_keywords.length, -paper.cited_in_graph, -(paper.cited_total || 0)],
    'keyword-match': (paper) => [unchecked(paper), paper.title_matches ? 0 : 1, -paper.title_keywords.length, -paper.keywords.length, -paper.seed_links, -paper.cited_in_graph],
    'cited-here': (paper) => [-paper.cited_in_graph, -(paper.cited_total || 0)],
    'cited-total': (paper) => [-(paper.cited_total || 0)],
    newest: (paper) => [-(paper.year || 0), -paper.seed_links, -paper.cited_in_graph],
  };
  const sortNote = { 'seed-links': seeds.length > 1 ? 'Linked to most seeds first.' : 'Linked to the seed first, then most keywords in the title.', 'keyword-match': 'Best keyword match in the title first.', 'cited-here': 'Most cited within this graph first.', 'cited-total': 'Most cited overall first.', newest: 'Newest first.' };
  const sorted = (list) => {
    const rank = sorts[$('sort').value];
    return list.map((paper) => [rank(paper), paper]).sort(([a, first], [b, second]) => {
      for (let index = 0; index < a.length; index += 1) if (a[index] !== b[index]) return a[index] - b[index];
      return first.title < second.title ? -1 : first.title > second.title ? 1 : 0;
    }).map(([, paper]) => paper);
  };
  const who = (paper) => [paper.authors.length > 1 ? `${paper.authors[0]} et al.` : paper.authors[0]].filter(Boolean).join(', ');

  // --- heading and filters
  const run = graph.run;
  $('heading').textContent = seeds.length === 1 ? seeds[0].title : `${seeds[0].title} and ${plural(seeds.length - 1, 'more seed')}`;
  $('summary').textContent = `${plural(papers.length, 'paper')}, ${plural(graph.citations.length, 'citation')}. Keywords: ${run.settings.keywords || 'none'}`;
  $('databases').textContent = `Data: ${graph.databases.join(', ')}.`;
  if (run.state === 'partial') {
    $('partial').hidden = false;
    const reasons = run.incomplete_because.map((item) => item.meaning);
    $('partial').textContent = `This graph is incomplete. ${reasons.join(' ') || 'The run was stopped early.'} See REPORT.md.`;
  }
  const counts = new Map();
  papers.forEach((paper) => paper.keywords.forEach((keyword) => counts.set(keyword, (counts.get(keyword) || 0) + 1)));
  [...counts].sort((a, b) => b[1] - a[1]).forEach(([keyword, count]) => {
    const chip = el('button', { type: 'button', textContent: `${keyword} ${count}`, title: 'Papers must have every keyword you pick' });
    chip.setAttribute('aria-pressed', 'false');
    chip.addEventListener('click', () => {
      chosen.has(keyword) ? chosen.delete(keyword) : chosen.add(keyword);
      chip.setAttribute('aria-pressed', String(chosen.has(keyword)));
      applyFilters();
    });
    $('chips').append(chip);
  });
  $('preprint-label').hidden = !papers.some((paper) => paper.publication === 'preprint');
  $('known-label').hidden = !papers.some((paper) => paper.known);
  if (!papers.some((paper) => paper.status === 'unchecked')) { $('unchecked-label').hidden = true; $('legend-unchecked').hidden = true; }

  // --- graph
  const color = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const size = (paper) => (paper.seed ? 26 : 12) + Math.min(16, Math.sqrt(paper.cited_in_graph) * 4);
  const headingText = ({ layer, papers: count }) => {
    if (layer === 0) return `Seeds (${count})`;
    const side = layer < 0 ? 'Cited work' : 'Citing work';
    return `${side}, level ${Math.abs(layer)} (${count})`;
  };
  const style = () => [
    { selector: 'node.paper', style: { width: 'data(size)', height: 'data(size)', 'background-color': color('--matched'), 'border-width': 1.5, 'border-color': color('--page') } },
    { selector: 'node.unchecked', style: { 'background-color': color('--page'), 'border-width': 2, 'border-color': color('--muted') } },
    { selector: 'node.seed', style: { shape: 'diamond', 'background-color': color('--seed') } },
    { selector: 'node.heading', style: { 'background-opacity': 0, 'border-width': 0, width: 1, height: 1, label: 'data(label)', color: color('--muted'), 'font-size': 20, 'text-wrap': 'wrap', 'text-max-width': 300, events: 'no' } },
    { selector: 'edge', style: { width: 1, 'curve-style': 'straight', 'line-color': color('--edge'), 'target-arrow-color': color('--edge'), 'target-arrow-shape': 'triangle', 'arrow-scale': .7, opacity: graph.citations.length > 600 ? .35 : .6 } },
    { selector: '.faded', style: { opacity: .12 } },
    { selector: 'edge.active', style: { width: 2, opacity: 1, 'line-color': color('--text'), 'target-arrow-color': color('--text'), 'z-index': 5 } },
    { selector: 'node.picked', style: { 'border-width': 4, 'border-color': color('--text') } },
    { selector: '.hidden', style: { display: 'none' } },
  ];
  const cy = cytoscape({
    container: $('graph'), minZoom: .03, maxZoom: 4, boxSelectionEnabled: false, autounselectify: true,
    elements: [
      ...papers.map((paper) => ({ group: 'nodes', data: { id: paper.id, size: size(paper) }, position: { x: paper.x, y: paper.y }, classes: `paper ${paper.seed ? 'seed' : paper.status}` })),
      ...graph.layers.map((layer) => ({ group: 'nodes', data: { id: `heading ${layer.layer}`, label: headingText(layer) }, position: { x: layer.x, y: layer.y }, classes: 'heading', selectable: false, grabbable: false })),
      ...graph.citations.map(({ source, target }, index) => ({ group: 'edges', data: { id: `citation ${index}`, source, target } })),
    ],
    style: style(), layout: { name: 'preset', fit: true, padding: 40 },
  });
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => cy.style(style()));
  const fit = () => cy.fit(cy.elements(':visible'), 40);

  function setLayout(name) {
    cy.nodes('.heading').toggleClass('hidden', name !== 'layers');
    if (name === 'layers') {
      cy.nodes('.paper').positions((node) => { const paper = byId.get(node.id()); return { x: paper.x, y: paper.y }; });
      fit();
    } else {
      $('busy').hidden = false;
      // Let the notice appear first: the layout blocks the page for a few seconds on large graphs.
      setTimeout(() => {
        cy.elements().not('.heading').not('.hidden').layout({ name: 'cose', animate: false, padding: 40, randomize: true, idealEdgeLength: () => 110, nodeRepulsion: () => 60000, nodeOverlap: 24, numIter: papers.length > 400 ? 250 : 800 }).run();
        $('busy').hidden = true;
      }, 50);
    }
  }

  // --- selection
  function pathToSeed(id) {
    const previous = new Map([[id, null]]), queue = [id];
    while (queue.length) {
      const current = queue.shift();
      if (byId.get(current).seed) {
        const steps = [];
        for (let step = current; step !== null; step = previous.get(step)) steps.unshift(step);
        return steps;
      }
      for (const next of [...cites.get(current), ...citedBy.get(current)]) if (!previous.has(next)) { previous.set(next, current); queue.push(next); }
    }
    return [];
  }
  // --- common papers: those with a direct link to at least two seeds, or, when there are
  // none, to a seed and to the paper that shares the most links with a seed
  let common = null;
  function findCommon() {
    const shown = new Set([...visible, ...seeds].map((paper) => paper.id));
    const linkedTo = (id) => new Set([...cites.get(id), ...citedBy.get(id)].filter((other) => shown.has(other)));
    const seedLinks = new Map(seeds.map((seed) => [seed.id, linkedTo(seed.id)]));
    const bySeeds = visible.filter((paper) => !paper.seed && seeds.filter((seed) => seedLinks.get(seed.id).has(paper.id)).length > 1);
    if (bySeeds.length) {
      const shared = new Set(bySeeds.map((paper) => paper.id));
      return { compared: seeds.map((seed) => seed.id).filter((id) => [...seedLinks.get(id)].some((other) => shared.has(other))), shared: [...shared], bySeeds: true };
    }
    let best = { compared: [], shared: [], bySeeds: false };
    for (const paper of visible) {
      if (paper.seed) continue;
      const links = linkedTo(paper.id);
      for (const seed of seeds) {
        const shared = [...links].filter((id) => !byId.get(id).seed && seedLinks.get(seed.id).has(id));
        if (shared.length > best.shared.length) best = { compared: [seed.id, paper.id], shared, bySeeds: false };
      }
    }
    return best;
  }
  function showCommon(on) {
    common = on ? findCommon() : null;
    $('common').setAttribute('aria-pressed', String(on));
    selected = null; highlight(); renderPanel(); $('panel').scrollTop = 0;
    if (on && common.shared.length) cy.fit(cy.nodes(':visible').not('.faded'), 40);
  }
  function highlight() {
    cy.elements().removeClass('faded active picked');
    if (!selected && common && common.shared.length) {
      const compared = new Set(common.compared), shared = new Set(common.shared);
      const between = cy.edges().filter((edge) => {
        const ends = [edge.source().id(), edge.target().id()];
        return ends.some((id) => compared.has(id)) && ends.some((id) => shared.has(id));
      });
      const nodes = cy.nodes('.paper').filter((node) => compared.has(node.id()) || shared.has(node.id()));
      cy.elements().not('.heading').not(between).not(nodes).addClass('faded');
      between.addClass('active');
      nodes.filter((node) => compared.has(node.id())).addClass('picked');
    }
    if (!selected) return;
    const node = cy.getElementById(selected), path = new Set(pathToSeed(selected));
    const active = node.connectedEdges().union(cy.edges().filter((edge) => path.has(edge.source().id()) && path.has(edge.target().id())));
    cy.elements().not('.heading').not(active).not(active.connectedNodes()).not(node).addClass('faded');
    active.addClass('active');
    node.addClass('picked');
  }
  function select(id) { selected = id; highlight(); renderPanel(); $('panel').scrollTop = 0; }

  // --- side panel: the list doubles as the table view of the graph
  const item = (paper, note) => {
    const button = el('button', { type: 'button' }, el('b', { textContent: paper.title }), el('small', { textContent: [who(paper), note].filter(Boolean).join(' · ') }), el('small', {}, ...numbers(paper)));
    button.addEventListener('click', () => select(paper.id));
    return el('li', {}, button);
  };
  const tag = (paper) => paper.seed ? 'seed' : [paper.known && 'you have this', paper.status === 'unchecked' && 'unchecked', paper.publication === 'preprint' && 'preprint'].filter(Boolean).join(' · ');
  const statusText = { seed: 'Seed paper', matched: 'Matches the keywords', unchecked: 'Not checked: no usable abstract', unfiltered: 'No keyword filter' };
  function linked(title, ids) {
    if (!ids.length) return [];
    const list = sorted(ids.map((id) => byId.get(id)));
    return [el('h3', { textContent: `${title} (${ids.length})` }), el('ol', {}, ...list.map((paper) => item(paper)))];
  }
  function renderPanel() {
    const panel = $('panel');
    if (!selected && common) {
      const names = (ids) => sorted(ids.map((id) => byId.get(id))).map((paper) => item(paper, tag(paper)));
      const why = common.bySeeds ? 'Each of these has a direct citation link to at least two of your seeds.'
        : `${seeds.length > 1 ? 'No paper here is linked to two seeds. ' : ''}These are linked to both papers below: a seed, and the paper that shares the most links with it.`;
      panel.replaceChildren(
        el('h2', { textContent: `${plural(common.shared.length, 'paper')} in common` }),
        el('p', { className: 'muted', textContent: common.shared.length ? why : 'No paper here shares a link with a seed. Try wider filters, or a graph with more levels.' }),
        el('ol', {}, ...names(common.shared)),
        ...(common.compared.length ? [el('h3', { textContent: `Compared (${common.compared.length})` }), el('ol', {}, ...names(common.compared))] : []));
      return;
    }
    if (!selected) {
      const shown = visible.slice(0, 300);
      panel.replaceChildren(
        el('h2', { textContent: plural(visible.length, 'paper') }),
        el('p', { className: 'muted', textContent: visible.length ? `${sortNote[$('sort').value]} Pick one for details.` : 'No paper fits these filters.' }),
        el('ol', {}, ...shown.map((paper) => item(paper, tag(paper)))),
        ...(visible.length > shown.length ? [el('p', { className: 'muted', textContent: `${visible.length - shown.length} more. Narrow the filters to see them.` })] : []));
      return;
    }
    const paper = byId.get(selected), url = safeUrl(paper.url), path = pathToSeed(selected);
    const back = el('button', { type: 'button', textContent: common ? 'Common papers' : 'All papers' });
    back.addEventListener('click', () => select(null));
    panel.replaceChildren(...[
      back, el('h2', { textContent: paper.title, style: 'margin-top:12px' }),
      el('p', { textContent: paper.authors.slice(0, 10).join(', ') + (paper.authors.length > 10 ? ` and ${paper.authors.length - 10} more` : '') }),
      el('p', { className: 'muted', textContent: paper.publication === 'preprint' ? 'Preprint' : paper.published_in || paper.venue || '' }),
      el('p', { className: 'muted numbers' }, ...numbers(paper)),
      el('p', { className: 'muted', textContent: `${statusText[paper.status] || paper.status}.${paper.known && !paper.seed ? ' You have this paper.' : ''}` }),
      paper.versions.length ? el('p', { className: 'muted', textContent: `Merged with another version: ${paper.versions.map((version) => version.canonical_id).join(', ')}` }) : null,
      paper.keywords.length ? el('div', { className: 'tags' }, ...paper.keywords.map((keyword) => el('span', { textContent: keyword }))) : null,
      url ? el('p', { style: 'margin-top:8px' }, el('a', { href: url, target: '_blank', rel: 'noopener noreferrer', textContent: 'Open the paper' })) : null,
      el('p', { className: 'abstract', textContent: paper.abstract || 'No abstract available.' }),
      ...(path.length > 1 ? [el('h3', { textContent: 'Path to the nearest seed' }), el('ol', {}, ...path.slice(1).map((id, index) => item(byId.get(id), cites.get(path[index]).includes(id) ? 'cited by the paper above' : 'cites the paper above')))] : []),
      ...linked('Cites', cites.get(selected)), ...linked('Cited by', citedBy.get(selected)),
    ].filter(Boolean));
  }

  // --- filtering; seeds stay on the graph as reference points
  function applyFilters() {
    const words = $('search').value.toLowerCase().split(/\s+/).filter(Boolean);
    const from = Number($('from').value) || firstYear, to = Number($('to').value) || lastYear;
    const fits = (paper) => {
      if (paper.year < from || paper.year > to || (paper.status === 'unchecked' && !$('unchecked').checked) || (paper.known && $('hide-known').checked)
        || (paper.publication === 'preprint' && $('hide-preprints').checked)) return false;
      if ([...chosen].some((keyword) => !paper.keywords.includes(keyword))) return false;
      const text = `${paper.title} ${paper.authors.join(' ')} ${paper.abstract || ''}`.toLowerCase();
      return words.every((word) => text.includes(word));
    };
    visible = sorted(papers.filter(fits));
    const ids = new Set(visible.map((paper) => paper.id));
    cy.batch(() => cy.nodes('.paper').forEach((node) => { node.toggleClass('hidden', !ids.has(node.id()) && !byId.get(node.id()).seed); }));
    if (selected && !ids.has(selected) && !byId.get(selected).seed) selected = null;
    if (common) common = findCommon();
    highlight(); renderPanel();
  }
  function reset() {
    $('search').value = ''; $('from').value = firstYear; $('to').value = lastYear; $('unchecked').checked = true; $('hide-known').checked = false; $('hide-preprints').checked = false;
    chosen.clear(); document.querySelectorAll('#chips button').forEach((chip) => chip.setAttribute('aria-pressed', 'false'));
    showCommon(false); applyFilters(); fit();
  }
  $('filters').addEventListener('submit', (event) => event.preventDefault());
  $('filters').addEventListener('input', (event) => { if (event.target !== $('layout') && event.target !== $('sort')) applyFilters(); });
  $('layout').addEventListener('change', (event) => setLayout(event.target.value));
  $('sort').addEventListener('change', () => { visible = sorted(visible); if (selected) select(null); else renderPanel(); $('panel').scrollTop = 0; });
  $('common').addEventListener('click', () => showCommon(!common));
  $('fit').addEventListener('click', fit);
  $('reset').addEventListener('click', reset);
  cy.on('tap', (event) => { if (event.target === cy) select(null); });
  cy.on('tap', 'node.paper', (event) => select(event.target.id()));
  cy.on('mouseover', 'node.paper', (event) => {
    const paper = byId.get(event.target.id()), at = event.renderedPosition, tip = $('tip');
    tip.textContent = `${paper.title} (${[who(paper), paper.year].filter(Boolean).join(', ')})`; tip.hidden = false;
    tip.style.left = `${Math.min(at.x + 12, $('graph').clientWidth - 310)}px`; tip.style.top = `${at.y + 14}px`;
  });
  cy.on('mouseout pan zoom', () => { $('tip').hidden = true; });
  let resizing; window.addEventListener('resize', () => { clearTimeout(resizing); resizing = setTimeout(() => { cy.resize(); fit(); }, 150); });
  reset();
  window.citationGraph = { cy, select };
})();
