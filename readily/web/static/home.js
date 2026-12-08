// The home page: the Feedback dialog.

// Feedback: opens on the button and keeps a draft until it is sent. Closing is the same for every dialog; see the base page.
const dialog = document.getElementById('feedback'), ask = dialog.querySelector('.ask'), thanks = dialog.querySelector('.thanks');
const field = ask.querySelector('textarea'), send = ask.querySelector('.primary');
ask.querySelector('[data-keys]').textContent = `${/Mac|iPhone|iPad/.test(navigator.platform) ? '⌘' : 'Ctrl'} Enter to send`;
document.getElementById('open-feedback').addEventListener('click', () => { dialog.showModal(); field.focus(); });
field.addEventListener('input', () => { send.disabled = !field.value.trim(); });
field.addEventListener('keydown', (event) => { if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) ask.requestSubmit(); });
ask.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!field.value.trim()) return;
  send.dataset.sending = 'Sending…';
  await new Promise((sent) => setTimeout(sent, 700));  // TODO: send field.value to wherever feedback goes; nothing leaves the page yet
  ask.hidden = true; thanks.hidden = false;
  setTimeout(() => dialog.close(), 2200);
});
dialog.addEventListener('close', () => {  // after a thank-you the form starts clean; after a Cancel the draft is kept
  if (thanks.hidden) return;
  ask.reset(); send.disabled = true; send.removeAttribute('data-sending');
  ask.hidden = false; thanks.hidden = true;
});
