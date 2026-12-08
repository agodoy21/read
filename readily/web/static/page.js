// What every page does: uploads, moving through long lists, filters and sorting, tips, dialogs, the page viewer.
// Each page loads this once, as a module, so its names are its own.


// A chosen or dropped file is sent straight away: no second click.
// The control that took it says so until the next page arrives, since reading a long PDF takes a few seconds.
document.querySelectorAll('input[type=file][data-send]').forEach((input) =>
  input.addEventListener('change', () => {
    if (!input.files.length) return;
    const control = input.closest('.button, .drop');
    const name = input.files.length === 1 ? input.files[0].name : `${input.files.length} files`;
    control.style.minHeight = `${control.offsetHeight}px`;  // the control keeps its size while its words change
    control.querySelectorAll('[data-file]').forEach((slot) => { slot.textContent = name; });
    control.dataset.sending = 'Uploading…';
    document.dispatchEvent(new CustomEvent('upload', { detail: name }));  // the tray lists it; see tray.js
    input.form.submit();
  }));
// A button that starts work says so while the request travels, in the words its form gives it.
document.querySelectorAll('form[data-working]').forEach((form) =>
  form.addEventListener('submit', () => { form.querySelector('button').dataset.sending = form.dataset.working; }));
// Help with moving through a page is offered only when the page and the window call for it.
// Both are asked again on every scroll, every resize and every change in the page's length, since a filter can shorten it.
const page = document.documentElement;
const runs = (screens) => page.scrollHeight > screens * innerHeight;  // is the page this many windows long?
const watch = (settle) => {
  addEventListener('scroll', settle, { passive: true });
  addEventListener('resize', settle);
  new ResizeObserver(settle).observe(document.body);
  settle();
};

// Two quiet buttons lead to a long page's top and its foot. Each shows only while there is somewhere to go.
const jump = document.querySelector('.jump'), [up, down] = jump.querySelectorAll('button');
const behavior = matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
up.addEventListener('click', () => scrollTo({ top: 0, behavior }));
down.addEventListener('click', () => scrollTo({ top: page.scrollHeight, behavior }));
watch(() => {
  jump.hidden = !runs(2.5);
  up.classList.toggle('off', scrollY < innerHeight / 2);
  down.classList.toggle('off', scrollY + innerHeight > page.scrollHeight - innerHeight / 2);
});

// A long list keeps its controls in reach: once the page scrolls past them they pin to the top, drawn smaller.
// They pin only where it helps: the list runs to two windows or more, and the window has room to spare for a bar.
// Once pinned they stay pinned until she scrolls back above them, even if a filter has made the list short.
// The room they give up is handed back as a margin, so the list under them does not jump.
document.querySelectorAll('[data-pinned]').forEach((bar) => {
  const start = document.createElement('div');
  bar.before(start);
  watch(() => {
    const room = innerWidth >= 720 && innerHeight >= 520;
    const stuck = bar.classList.contains('stuck');
    const pin = room && (stuck || runs(2)) && start.getBoundingClientRect().top < 0;
    if (pin === stuck) return;
    const before = bar.offsetHeight;
    bar.classList.toggle('stuck', pin);
    bar.style.setProperty('--given-up', pin ? `${before - bar.offsetHeight}px` : '0px');
    page.style.setProperty('--pinned', pin ? `${bar.offsetHeight}px` : '0px');  // whatever floats beside the list sits under the bar
  });
});

// When a list changes under her, its first row is brought up under whatever is pinned above it: she stays
// where she was working and sees the new list from its start. A list whose start is still in view is left alone.
const settle = () => {
  const list = document.querySelector('[data-list]'), bar = document.querySelector('.pinned.stuck');
  if (!list) return;
  const under = bar ? bar.getBoundingClientRect().bottom : 16, top = list.getBoundingClientRect().top;
  if (top >= under) return;
  // Never so far that a pinned bar comes unpinned: its mark above it must stay just out of view.
  const mark = bar ? bar.previousElementSibling.getBoundingClientRect().top + 1 : -Infinity;
  scrollBy({ top: Math.max(top - under, mark), behavior: 'instant' });
};

// A list already on the page is filtered as she types. Nothing is fetched.
const narrow = (box) => {
  const rows = [...document.querySelectorAll(box.dataset.filters)], wanted = box.value.trim().toLowerCase();
  const hits = rows.filter((row) => !(row.hidden = !row.dataset.text.includes(wanted))).length;
  document.getElementById('shown').textContent = hits;
  document.getElementById('none').hidden = hits > 0 || rows.length === 0;
};
document.querySelectorAll('input[data-filters]').forEach((box) => box.addEventListener('input', () => { narrow(box); settle(); }));

// A list already on the page is put in order by pressing a column head: first the way that kind of column is
// usually wanted (A to Z, newest first, largest first), then the reverse. A row with no value there goes last.
const arrange = (pressed, order) => {
  const head = pressed.closest('[data-sorts]'), rows = [...document.querySelectorAll(head.dataset.sorts)];
  const column = [...head.children].indexOf(pressed), kind = pressed.dataset.sort || 'text', turn = order === 'asc' ? 1 : -1;
  const blank = (value) => value === '' || Number.isNaN(value);
  const value = (row) => {
    const cell = row.children[column], said = (cell.dataset.value ?? cell.textContent).trim();
    return kind === 'text' ? said : kind === 'date' ? Date.parse(said.replace(/^added /, '')) : parseFloat(said);
  };
  rows.sort((one, other) => {
    const [a, b] = [value(one), value(other)];
    if (blank(a) || blank(b)) return blank(a) - blank(b);
    return turn * (kind === 'text' ? a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' }) : a - b);
  });
  rows[0]?.parentElement.prepend(...rows);
  [...head.children].forEach((other) => other.removeAttribute('data-order'));
  pressed.dataset.order = order;
};
document.querySelectorAll('[data-sorts]').forEach((head) =>
  head.addEventListener('click', (event) => {
    const pressed = event.target.closest('.sort');
    if (!pressed) return;
    const usual = (pressed.dataset.sort || 'text') === 'text' ? 'asc' : 'desc';
    arrange(pressed, pressed.dataset.order === usual ? (usual === 'asc' ? 'desc' : 'asc') : usual);
  }));

// A tip is read out as well as shown.
const describe = () => document.querySelectorAll('[data-tip]').forEach((element) => element.setAttribute('aria-description', element.dataset.tip));
describe();

// A filter, a search or a section changes the list in place instead of loading a new page. The parts of the
// page marked as regions are replaced from the page the link leads to; everything else, and her place, stays.
const change = async (address, pressed) => {
  pressed?.setAttribute('data-sending', '');
  const typing = document.activeElement?.name;
  try {
    const fresh = new DOMParser().parseFromString(await (await fetch(address)).text(), 'text/html');
    document.querySelectorAll('[data-region]').forEach((region) => {
      const next = fresh.querySelector(`[data-region="${region.dataset.region}"]`);
      if (next) region.replaceWith(next);
    });
  } catch {
    return location.assign(address);  // the plain way still works
  }
  history.pushState(null, '', address);
  describe();
  document.querySelectorAll('input[data-filters]').forEach(narrow);
  document.querySelectorAll('.sort[data-order]').forEach((sorted) => arrange(sorted, sorted.dataset.order));
  settle();
  const field = typing && document.querySelector(`[data-region] [name="${typing}"]`);
  if (field) { field.focus(); field.setSelectionRange?.(field.value.length, field.value.length); }
};
document.addEventListener('click', (event) => {
  const link = event.target.closest('a[data-swap]');
  if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
  event.preventDefault();
  change(link.href, link);
});
document.addEventListener('submit', (event) => {
  const form = event.target.closest('form[data-swap]');
  if (!form) return;
  event.preventDefault();
  const address = new URL(form.action);  // a form with no action of its own points at the page, query and all
  address.search = new URLSearchParams(new FormData(form));
  change(address.href, form.querySelector('button'));
});
addEventListener('popstate', () => location.reload());  // Back and Forward show the page that address means

// Any dialog closes on its Close or Cancel button and on a click outside it. Esc is the browser's own.
document.querySelectorAll('dialog').forEach((dialog) =>
  dialog.addEventListener('click', (event) => { if (event.target === dialog || event.target.closest('[data-close]')) dialog.close(); }));

// A cited page opens over the page she is on, so she keeps her place. A modified click still opens a new tab.
const viewer = document.getElementById('viewer'), sheet = viewer.querySelector('.viewer-body');
document.addEventListener('click', async (event) => {
  const link = event.target.closest('a[target="page"]');
  if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
  event.preventDefault();
  const [title, sub, pdf, tab] = ['h2', '[data-sub]', '[data-pdf]', '[data-tab]'].map((part) => viewer.querySelector(part));
  title.textContent = 'Opening the page…'; sub.textContent = ''; pdf.hidden = true; tab.href = link.href;
  sheet.replaceChildren();
  viewer.showModal();
  try {
    const cited = new DOMParser().parseFromString(await (await fetch(link.href)).text(), 'text/html');
    title.textContent = cited.querySelector('h1').textContent;
    sub.textContent = cited.querySelector('.hero-text p').textContent;
    const file = cited.querySelector('.hero-actions a');
    if (file) { pdf.href = file.href; pdf.hidden = false; }
    sheet.append(...cited.querySelectorAll('main > section'));
    sheet.scrollTop = 0;
    sheet.querySelector('mark')?.scrollIntoView({ block: 'center' });
  } catch {
    location.assign(link.href);  // the plain way still works
  }
});

// A card that leads somewhere can be clicked anywhere outside its own buttons and links.
document.querySelectorAll('[data-href]').forEach((card) =>
  card.addEventListener('click', (event) => {
    if (!event.target.closest('a, button, label, input') && !getSelection().toString()) location.href = card.dataset.href;
  }));
// Coming back with the Back button must show the page as it is now, not as the browser kept it:
// counts may have changed, and no control should still say "uploading".
window.addEventListener('pageshow', (event) => { if (event.persisted) location.reload(); });

// A page that shows counts keeps them true while it is open. Its parts marked data-live are loaded again
// whenever anything is written, by her in another tab or by a run in the background. Nothing else on the page moves.
if (document.querySelector('[data-live]')) {
  let seen = null;
  const current = async () => {
    if (document.hidden) return;
    try {
      const { version } = await (await fetch('/changes')).json();
      if (seen !== null && version !== seen) {
        const now = new DOMParser().parseFromString(await (await fetch(location.href)).text(), 'text/html');
        document.querySelectorAll('[data-live]').forEach((part) => {
          const next = now.querySelector(`[data-live="${part.dataset.live}"]`);
          if (next) part.replaceWith(next);
        });
        describe();
      }
      seen = version;
    } catch { /* the server is restarting, or away: ask again next time */ }
  };
  current();
  setInterval(current, 4000);
  document.addEventListener('visibilitychange', current);
}

// A page opened at a quote shows it.
document.getElementById('quote')?.scrollIntoView({ block: 'center' });
