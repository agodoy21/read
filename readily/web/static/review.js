// The review page: its keys, the rail of rows, and the dialog that asks what she found.

// Pressing anything but Accept asks what she found, in one dialog whose words fit the decision she is making.
{
  const dialog = document.getElementById('evidence'), form = dialog.querySelector('form'), field = (name) => form.querySelector(`[name="${name}"]`);
  const [find, found, proof] = ['[data-find]', '[data-found]', '[data-proof]'].map((part) => form.querySelector(part));
  const ASKS = {
    met: ['Evidence found', 'Which sentence proves it? Search the policies or paste it.', 'The sentence that proves it', 'Note (optional)'],
    partial: ['Partly found', 'Which sentence proves part of it, and what is missing?', 'The sentence that proves part of it', 'What is missing'],
    conflict: ['Conflict', 'Which sentence contradicts the requirement?', 'The sentence that conflicts', 'How it conflicts'],
    not_found: ['Not found', 'Why is what the tool found not enough?', '', 'Why (optional)'],
  };
  document.querySelectorAll('.decide button[name="verdict"]:not(#accept)').forEach((button) =>
    button.addEventListener('click', (event) => {
      event.preventDefault();
      const [title, says, sentence, note] = ASKS[button.value], decide = button.form;
      form.action = decide.action;
      dialog.querySelector('h2').textContent = title;
      form.querySelector('[data-says]').textContent = says;
      form.querySelector('[data-sentence]').textContent = sentence;
      field('verdict').value = button.value;
      field('note').value = decide.querySelector('[name="note"]').value;  // a note already typed comes along
      field('note').placeholder = note;
      proof.hidden = !sentence;
      dialog.showModal();
      (sentence ? find : field('note')).focus();
    }));

  // A few words bring up the sentences that hold them. Picking one fills in the policy and the sentence.
  let waiting;
  const search = async () => {
    const words = find.value.trim();
    if (words.length < 3) return found.replaceChildren();
    let hits = [];
    try { hits = (await (await fetch(`/commitments/find?q=${encodeURIComponent(words)}`)).json()).found; } catch { return; }
    if (words !== find.value.trim()) return;  // she has typed on; a later answer is coming
    found.replaceChildren(...hits.map((hit) => {
      const row = document.createElement('li'), pick = document.createElement('button'), where = document.createElement('b'), text = document.createElement('span');
      pick.type = 'button'; where.textContent = `${hit.number}, page ${hit.page}`; text.textContent = hit.text;
      pick.append(where, text);
      pick.addEventListener('click', () => {
        field('policy').value = `${hit.number} · ${hit.title}`;
        field('quote').value = hit.text;
        found.replaceChildren(); find.value = '';
        field('note').focus();
      });
      row.append(pick);
      return row;
    }));
    if (!hits.length) found.replaceChildren(Object.assign(document.createElement('li'), { className: 'meta', textContent: 'No sentence in the policies has those words.' }));
  };
  find.addEventListener('input', () => { clearTimeout(waiting); waiting = setTimeout(search, 220); });
  find.addEventListener('keydown', (event) => { if (event.key === 'Enter') event.preventDefault(); });  // Enter in the search must not save
  dialog.addEventListener('close', () => { found.replaceChildren(); find.value = ''; });
}

// A box that names a policy: every policy when it is opened, fewer as she types. A policy already chosen does not
// narrow the list to itself, so opening the box again shows them all, with the chosen one marked, and she can change it.
// Any input marked data-policy-box is one; its list is the element its aria-controls names. Choosing fires "change".
{
  let asked;  // the names are fetched once, the first time a box is opened
  const names = () => (asked ??= fetch('/policy-names').then((reply) => reply.json()).then((body) => body.names).catch(() => { asked = undefined; return []; }));
  document.querySelectorAll('input[data-policy-box]').forEach((box) => {
    const options = document.getElementById(box.getAttribute('aria-controls'));
    const shut = () => { options.replaceChildren(); box.setAttribute('aria-expanded', 'false'); };
    const choose = (name) => { box.value = name; shut(); box.dispatchEvent(new Event('change', { bubbles: true })); };
    const list = async () => {
      const all = await names(), typed = box.value.trim().toLowerCase();
      if (document.activeElement !== box) return;  // she has moved on while the names were on their way
      const words = all.includes(box.value) ? [] : typed.split(/\s+/).filter(Boolean);
      const shown = all.filter((name) => words.every((word) => name.toLowerCase().includes(word)));
      options.replaceChildren(...shown.map((name) => {
        const row = document.createElement('li'), pick = document.createElement('button');
        pick.type = 'button'; pick.textContent = name;
        if (name === box.value) pick.setAttribute('aria-current', 'true');
        pick.addEventListener('mousedown', (event) => event.preventDefault());  // the box keeps the focus, so the list is still there for the click
        pick.addEventListener('click', () => choose(name));
        row.append(pick);
        return row;
      }));
      if (!shown.length && typed) options.replaceChildren(Object.assign(document.createElement('li'), { className: 'meta', textContent: 'No policy has that number or title. It is kept as you typed it.' }));
      box.setAttribute('aria-expanded', String(options.childElementCount > 0));
      options.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest' });
    };
    ['focus', 'click', 'input'].forEach((kind) => box.addEventListener(kind, list));
    box.addEventListener('blur', shut);
    box.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter') return;
      event.preventDefault();  // Enter here chooses; it must not save
      const only = options.querySelectorAll('button');
      if (only.length === 1) only[0].click();
    });
  });
}

// The rail opens with the open row in view, so moving on with J and K never loses the place in a long list.
{
  const rail = document.querySelector('.review .rows'), here = rail?.querySelector('.here');
  if (here) rail.scrollTop = here.offsetTop - rail.clientHeight / 2;
}
document.addEventListener('keydown', (event) => {
  if (event.target.matches?.('input, textarea, select') || event.metaKey || event.ctrlKey || event.altKey) return;
  const target = { j: 'next', k: 'prev', a: 'accept', f: 'find' }[event.key.toLowerCase()];
  const element = target && document.getElementById(target);
  if (element) { event.preventDefault(); element.click(); }
});
