// The finder: the policies searched by hand for one row of a review, over the whole page.
// It opens with the searches worth trying first already made out by the server (core/leads.py), takes her own words,
// narrows by program, by kind of sentence and by policy, and saves her decision with the sentence she picked.

const finder = document.getElementById('finder');
if (finder) {
  const part = (name) => finder.querySelector(`[data-${name}]`);
  const search = part('search'), box = search.elements.q, hits = part('hits'), count = part('count'), chosen = part('chosen');
  const decide = finder.querySelector('.finder-decide'), within = finder.querySelector('[name="within"]');
  const BINDS = { must: 'Must', may: 'May', states: 'States' };
  const state = { programs: 'medi-cal', kind: 'all' };
  const make = (tag, name, text) => { const made = document.createElement(tag); if (name) made.className = name; if (text !== undefined) made.textContent = text; return made; };

  // Her words are marked where a sentence has them, or a longer or shorter form of them.
  const marked = (text, words) => text.split(/([A-Za-z0-9]+)/).map((piece) => {
    const low = piece.toLowerCase();
    const hit = words.some((word) => low === word || (word.length > 4 && low.length > 4 && low.slice(0, 5) === word.slice(0, 5)));
    return hit ? make('mark', '', piece) : piece;
  });

  const pick = (hit, row) => {
    decide.elements.policy.value = hit ? `${hit.number} · ${hit.title}` : '';
    decide.elements.quote.value = hit ? hit.text : '';
    hits.querySelectorAll('.hit.chosen').forEach((other) => other.classList.remove('chosen'));
    row?.classList.add('chosen');
    if (!hit) return chosen.replaceChildren(make('span', 'meta', 'No sentence chosen. Use one from the list to keep it with your decision, or decide without one.'));
    const clear = make('button', 'link', 'Clear');
    clear.type = 'button';
    clear.addEventListener('click', () => pick(null));
    chosen.replaceChildren(make('b', '', `${hit.number}, page ${hit.page}`), ` “${hit.text}” `, clear);
  };

  const draw = ({ found, total }, words) => {
    const terms = words.toLowerCase().split(/[^a-z0-9]+/).filter((word) => word.length > 2);
    hits.replaceChildren(...found.map((hit) => {
      const row = make('li', 'hit'), where = make('p', 'where'), says = make('p', 'says'), acts = make('p', 'acts');
      where.append(make('b', '', hit.number), `${hit.title} · page ${hit.page}`, make('span', `state ${hit.binds === 'must' ? 'met' : ''}`, BINDS[hit.binds]));
      if (hit.measured) where.append(make('span', 'state partial', 'Number or deadline'));
      says.append(...marked(hit.text, terms));
      const use = make('button', '', 'Use this sentence'), open = make('a', '', `Open page ${hit.page}`);
      use.type = 'button';
      use.addEventListener('click', () => pick(hit, row));
      open.href = `/documents/${hit.document_id}/pages/${hit.page}?quote=${encodeURIComponent(hit.text)}`;
      open.target = 'page';  // opens over the finder, with the sentence marked; see page.js
      acts.append(use, open);
      row.append(where, says, acts);
      if (hit.text === decide.elements.quote.value) row.classList.add('chosen');
      return row;
    }));
    count.textContent = total === 0 ? 'No sentence has those words. Try fewer words, All programs, or another search on the left.'
      : total > found.length ? `${total} sentences. The best ${found.length} are shown: add a word, or narrow it on the left.`
      : `${total} ${total === 1 ? 'sentence' : 'sentences'}, best first.`;
  };

  const run = async () => {
    const words = box.value.trim();
    if (!words) { hits.replaceChildren(); count.textContent = 'Type a few words, or pick a search on the left.'; return; }
    const asked = new URLSearchParams({ q: words, kind: state.kind, programs: state.programs, policy: within.value.trim(), limit: 40 });
    count.textContent = 'Searching…';
    try {
      const answer = await (await fetch(`/commitments/find?${asked}`)).json();
      if (words === box.value.trim()) draw(answer, words);  // otherwise she has typed on, and a later answer is coming
    } catch {
      count.textContent = 'The search could not be reached. Try again.';
    }
  };

  const set = (group, value) => {
    state[group] = value;
    finder.querySelectorAll(`[data-filter="${group}"] .chip`).forEach((chip) => chip.classList.toggle('on', chip.value === value));
  };
  const leads = [...finder.querySelectorAll('[data-lead]')];
  const follow = (lead) => {
    leads.forEach((other) => other.classList.toggle('on', other === lead));
    box.value = lead.dataset.query;
    within.value = lead.dataset.policy;
    set('kind', lead.dataset.kind);
    run();
  };

  leads.forEach((lead) => lead.addEventListener('click', () => follow(lead)));
  finder.querySelectorAll('[data-filter] .chip').forEach((chip) =>
    chip.addEventListener('click', () => { set(chip.closest('[data-filter]').dataset.filter, chip.value); run(); }));
  let waiting;
  within.addEventListener('change', run);
  within.addEventListener('input', () => { clearTimeout(waiting); waiting = setTimeout(run, 300); });
  search.addEventListener('submit', (event) => { event.preventDefault(); leads.forEach((lead) => lead.classList.remove('on')); run(); });
  decide.elements.note.addEventListener('keydown', (event) => { if (event.key === 'Enter') event.preventDefault(); });  // Enter must not pick a verdict for her

  document.querySelectorAll('#find').forEach((button) => button.addEventListener('click', () => {
    finder.showModal();
    if (!box.value && leads.length) follow(leads[0]);  // the first search is already made when it opens
    box.focus();
  }));
  pick(null);
}
