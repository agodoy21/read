// Work under way follows her around the app: one small tray, bottom left, on every page. It lists what the
// server is doing (a review, a Guide being read) and what this browser is sending (an upload). It asks again
// only while something is running, and an ended task stays until she dismisses it. Hovering opens the list;
// pressing the bar folds the tray down to a mark and a number.
//
// This is the one place that asks the server how background work is going. A page that shows a task of its own
// marks the element with data-task="<task id>", and that element is kept up to date from here:
//   data-task-done, data-task-says   inside it: the count, and the count in words
//   --done                           on it: how far, as a percentage, for a bar drawn in CSS
//   data-task-running                the page was drawn while the task ran, so it is loaded again when the task ends;
//                                    with the value "reload" it is loaded again on every answer, to show rows as they finish
const tray = document.getElementById('activity'), trayList = tray.querySelector('ol'), trayHead = tray.querySelector('.activity-head');
const kept = (key, otherwise) => { try { return JSON.parse(sessionStorage.getItem(key)) ?? otherwise; } catch { return otherwise; } };
const keep = (key, value) => { try { sessionStorage.setItem(key, JSON.stringify(value)); } catch { /* a private window may refuse; the tray still works for this page */ } };
const ended = (task) => task.state !== 'running';
const key = (task) => `${task.id}@${task.started}`;
const FIRST = ['running', 'failed', 'issues', 'done'];  // what the tray's own mark shows when tasks differ: work under way, then trouble

// An upload is this browser's own work, so it is remembered here. The page that arrives next says how it went:
// an address carrying "refused" means the file was not taken, and any other page is the file's own.
let uploads = kept('uploads', []).filter((upload) => Date.now() - upload.started < 10 * 60 * 1000);
const arrived = performance.getEntriesByType('navigation')[0]?.type === 'navigate', told = new URLSearchParams(location.search);
uploads = uploads.filter((upload) => ended(upload) || arrived);  // Back or Reload during an upload: nobody knows how it went
uploads.filter((upload) => !ended(upload)).forEach((upload) => {
  const refused = told.get('refused'), note = told.get('note') || '';
  Object.assign(upload, refused ? { state: 'issues', doing: 'Not added:', note: refused.replace(`${upload.name}: `, '') } : { state: /skipped/.test(note) ? 'issues' : 'done', doing: 'Added', note, href: location.pathname });
});
keep('uploads', uploads);
const sending = (name) => {
  uploads.unshift({ id: `upload:${Date.now()}`, doing: 'Uploading', name, href: location.pathname, state: 'running', started: Date.now(), done: 0, total: 0 });
  keep('uploads', uploads);
  draw(uploads);
};

const says = (task) => task.state === 'running' ? (task.total ? `${task.done} of ${task.total} ${task.unit}` : 'Working…') : task.note || 'Done';
const part = (tag, name, text) => { const made = document.createElement(tag); made.className = name; if (text !== undefined) made.textContent = text; return made; };
const draw = (tasks) => {
  const gone = kept('dismissed', []);
  tasks = tasks.filter((task) => !gone.includes(key(task)));
  tray.classList.toggle('fresh', tray.hidden && tasks.length > 0 && !kept('tray', false));  // it rises once, not on every page
  tray.hidden = tasks.length === 0;
  keep('tray', !tray.hidden);
  if (tray.hidden) return;
  trayList.replaceChildren(...tasks.map((task) => {
    const row = part('li', `job ${task.state}`), link = part('a', 'grow'), mark = part('i', 'mark');
    link.href = task.href;
    link.append(part('b', '', `${task.doing} ${task.name}`), part('span', 'meta', says(task)));
    row.append(mark, link);
    if (ended(task)) {
      const away = part('button', 'away', '×');
      away.type = 'button'; away.setAttribute('aria-label', `Dismiss ${task.name}`);
      away.addEventListener('click', () => {
        keep('dismissed', [...gone, key(task)].slice(-50));
        uploads = uploads.filter((upload) => upload.id !== task.id); keep('uploads', uploads);
        draw(tasks);
      });
      row.append(away);
    } else if (task.total) {
      row.append(part('span', 'bar')); row.style.setProperty('--done', `${100 * task.done / task.total}%`);
    }
    return row;
  }));
  const running = tasks.filter((task) => !ended(task)), trouble = tasks.filter((task) => ['failed', 'issues'].includes(task.state));
  const [mark, words, count] = trayHead.children, only = running.length === 1 && running[0];
  mark.className = `mark ${FIRST.find((state) => tasks.some((task) => task.state === state))}`;
  words.textContent = only ? `${only.doing} ${only.name}` : running.length ? `${running.length} tasks running`
    : trouble.length ? `${trouble.length} ${trouble.length === 1 ? 'needs' : 'need'} a look` : `${tasks.length} finished`;
  count.textContent = tray.classList.contains('min') ? tasks.length : only && only.total ? `${only.done} of ${only.total}` : '';
  trayHead.classList.toggle('travels', running.some((task) => !task.total));
  trayHead.style.setProperty('--done', only && only.total ? `${100 * only.done / only.total}%` : '0%');
};
let shown = [];
const look = async () => {
  let tasks = shown;
  try { tasks = (await (await fetch('/activity')).json()).tasks; } catch { /* the server is restarting, or away: keep what is shown and ask again */ }
  shown = tasks;
  draw([...uploads, ...tasks]);
  follow(tasks);
  if (tasks.some((task) => !ended(task))) setTimeout(look, 2000);
};

// The parts of this page that show one task of their own.
const followed = new Set([...document.querySelectorAll('[data-task][data-task-running]')].map((part) => part.dataset.task));
const follow = (tasks) => {
  const running = new Map(tasks.filter((task) => !ended(task)).map((task) => [task.id, task]));
  let again = false;
  document.querySelectorAll('[data-task]').forEach((part) => {
    const task = running.get(part.dataset.task);
    part.classList.toggle('working', Boolean(task));
    if (!task) { again ||= followed.has(part.dataset.task); return; }  // it has ended since this page was drawn
    followed.add(task.id);
    part.style.setProperty('--done', `${task.total ? 100 * task.done / task.total : 0}%`);
    part.querySelectorAll('[data-task-done]').forEach((slot) => { slot.textContent = task.done; });
    part.querySelectorAll('[data-task-says]').forEach((slot) => { slot.textContent = `${task.doing} now · ${task.done} of ${task.total} ${task.unit}`; });
    again ||= part.dataset.taskRunning === 'reload';
  });
  if (!again) return;
  if (document.activeElement?.matches('input, textarea')) setTimeout(() => follow(tasks), 2000);  // not while she is typing a note
  else location.reload();
};
const fold = (folded) => {
  tray.classList.toggle('min', folded);
  trayHead.setAttribute('aria-expanded', String(!folded));
  trayHead.setAttribute('aria-label', folded ? 'Show work under way' : 'Fold work under way');
};
fold(localStorage.getItem('activity') === 'min');
trayHead.addEventListener('click', () => {
  fold(!tray.classList.contains('min'));
  localStorage.setItem('activity', tray.classList.contains('min') ? 'min' : 'open');
  draw([...uploads, ...shown]);
});

// A control that starts an upload says so with an "upload" event; see page.js.
document.addEventListener('upload', (event) => sending(event.detail));
look();
