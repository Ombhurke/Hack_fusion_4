const statusEl = document.getElementById('status');

async function requestMic() {
  statusEl.style.color = '#1d4ed8';
  statusEl.textContent = 'Requesting microphone permission…';
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    stream.getTracks().forEach((t) => t.stop());
    statusEl.style.color = '#047857';
    statusEl.textContent = 'Microphone enabled! You can close this tab and click the mic icon in LokSuno.';
  } catch (err) {
    statusEl.style.color = '#be123c';
    statusEl.textContent = `Permission blocked: ${err.message}. Click the camera/mic icon in Chrome's address bar to allow it.`;
  }
}

document.getElementById('btn-allow').addEventListener('click', requestMic);
requestMic();
