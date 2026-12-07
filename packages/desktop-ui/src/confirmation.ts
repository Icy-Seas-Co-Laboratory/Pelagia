import './confirmation.css';

let promptOpen = false;

// WebView hosts do not consistently implement window.confirm. Keep this
// interaction in the page so browser and desktop follow the same decisions.
export function confirmAction(message: string): Promise<boolean> {
  if (promptOpen) return Promise.resolve(false);
  promptOpen = true;
  return new Promise((resolve) => {
    const previous = document.activeElement;
    const dialog = document.createElement('dialog');
    dialog.className = 'pelagia-confirmation';
    const heading = document.createElement('h2');
    heading.id = 'pelagia-confirmation-title';
    heading.textContent = 'Confirm action';
    const description = document.createElement('p');
    description.id = 'pelagia-confirmation-message';
    description.textContent = message;
    dialog.setAttribute('aria-labelledby', heading.id);
    dialog.setAttribute('aria-describedby', description.id);
    const actions = document.createElement('div');
    const cancel = document.createElement('button');
    cancel.type = 'button'; cancel.textContent = 'Cancel'; cancel.autofocus = true; cancel.className = 'quiet';
    cancel.onclick = () => dialog.close('cancel');
    const accept = document.createElement('button');
    accept.type = 'button'; accept.textContent = 'Continue';
    accept.onclick = () => dialog.close('confirm');
    actions.append(cancel, accept);
    dialog.append(heading, description, actions);
    dialog.addEventListener('close', () => {
      const accepted = dialog.returnValue === 'confirm';
      dialog.remove(); promptOpen = false;
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
      resolve(accepted);
    }, { once: true });
    document.body.append(dialog);
    try { dialog.showModal(); cancel.focus(); }
    catch { dialog.remove(); promptOpen = false; resolve(false); }
  });
}
