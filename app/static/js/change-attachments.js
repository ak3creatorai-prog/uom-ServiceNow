(() => {
  const form = document.getElementById('change-upload');
  if (!form) return;
  const status = document.getElementById('upload-status');
  const button = form.querySelector('button[type=submit]');
  const fileInput = form.querySelector('input[type=file]');
  const csrf = form.querySelector('[name=csrf_token]').value;
  const expectedVersion = Number(form.querySelector('[name=expectedVersion]').value);
  let pending = null;
  fileInput.addEventListener('change', () => { pending = null; });
  async function post(url, data) {
    const response = await fetch(url, {method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify({...data, expectedVersion})});
    const result = await response.json();
    if (!response.ok || !result.status) throw new Error(result.message || 'Attachment request failed.');
    return result.data;
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const file = fileInput.files[0];
    if (!file || !file.size || file.size > 10*1024*1024) {status.textContent='Choose a file no larger than 10 MB.'; return;}
    button.disabled = fileInput.disabled = true;
    try {
      if (!pending) {
        status.textContent='Authorising private upload…';
        const upload = await post(form.dataset.begin, {filename:file.name, sizeBytes:file.size});
        status.textContent='Uploading to private storage…';
        const sent = await fetch(upload.uploadUrl, {method:'PUT',headers:{'Content-Type':upload.contentType},body:file});
        if (!sent.ok) throw new Error('Private storage upload failed.');
        pending = upload.receipt;
      }
      status.textContent='Verifying attachment…';
      await post(form.dataset.finalize, {receipt:pending});
      location.reload();
    } catch (error) {status.textContent=error.message || 'Upload failed. Refresh or retry.';}
    finally {button.disabled = fileInput.disabled = false;}
  });
})();
