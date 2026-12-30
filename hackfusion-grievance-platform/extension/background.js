// LokSuno service worker. It opens the panel and receives the sign-in from the LokSuno website.
import { acceptConnection } from './session.js';

// Version 1.0.0 let Chrome open the panel by itself. A handled click is what gives the
// extension temporary access to the current tab only (activeTab).
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: false }).catch(() => {});

chrome.action.onClicked.addListener((tab) => {
  if (typeof tab?.id === 'number') void chrome.sidePanel.open({ tabId: tab.id });
});

chrome.runtime.onMessageExternal.addListener((message, sender, sendResponse) => {
  acceptConnection(message, sender).then(sendResponse, () => sendResponse({ ok: false, error: 'failed' }));
  return true;
});

// Remove saved details when the browser restarts, if the person chose "this session only".
chrome.runtime.onStartup.addListener(async () => {
  const { loksuno_vault_ttl: ttl } = await chrome.storage.local.get('loksuno_vault_ttl');
  if (ttl === 'session') {
    await chrome.storage.local.remove(['loksuno_vault_cipher', 'loksuno_vault_iv', 'loksuno_vault_updated_at']);
  }
});
