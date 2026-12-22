/* Refresh read-only content without renewing the inactivity timeout. */
(() => {
  let dirty = false, pending = false;
  const isEditing = () => document.querySelector('input:focus, select:focus, textarea:focus');
  for (const event of ['input', 'change']) {
    document.addEventListener(event, e => {
      if (e.target.closest('form[method="get"]')) dirty = true;
    });
  }
  setInterval(async () => {
    if (document.hidden || dirty || pending || isEditing()) return;
    pending = true;
    try {
      const response = await fetch(window.location.href, {
        credentials: 'same-origin', cache: 'no-store',
        headers: {'X-UNow-Background-Refresh': '1'}
      });
      if (response.redirected) {
        window.location.assign(response.url);
        return;
      }
      if (!response.ok || dirty || document.hidden || isEditing()) return;
      const parsed = new DOMParser().parseFromString(await response.text(), 'text/html');
      const fresh = parsed.querySelector('.content-container');
      const current = document.querySelector('.content-container');
      if (fresh && current && !dirty && !document.hidden && !isEditing()) {
        const focused = current.contains(document.activeElement);
        // Do not destroy a focused link or button during keyboard navigation.
        if (!focused) current.replaceChildren(...fresh.childNodes);
      }
    } catch {
      // Keep the current figures when a refresh fails; retry on the next tick.
    } finally {
      pending = false;
    }
  }, 60000);
})();
