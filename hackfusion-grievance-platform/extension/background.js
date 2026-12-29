// LokSuno Background Service Worker (Manifest V3)
// Opt-in only: opens Side Panel when the user clicks the extension icon.

chrome.sidePanel
  .setPanelBehavior({ openPanelOnActionClick: true })
  .catch(() => {
    // Older Chromium versions gracefully fall back to action listener below.
  });

chrome.action.onClicked.addListener(async (tab) => {
  if (tab && typeof tab.id === 'number') {
    await chrome.sidePanel.open({ tabId: tab.id });
  }
});

// Clear session-scoped vault data when browser restarts if TTL === 'session'.
chrome.runtime.onStartup.addListener(async () => {
  const { loksuno_vault_ttl: ttl } = await chrome.storage.local.get('loksuno_vault_ttl');
  if (ttl === 'session') {
    await chrome.storage.local.remove([
      'loksuno_vault_cipher',
      'loksuno_vault_iv',
      'loksuno_vault_updated_at',
    ]);
  }
});
