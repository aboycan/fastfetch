const statusEl = document.getElementById("status");
const intercept = document.getElementById("intercept");

chrome.storage.sync.get({ intercept: false }).then((s) => { intercept.checked = s.intercept; });
intercept.addEventListener("change", () => chrome.storage.sync.set({ intercept: intercept.checked }));

chrome.runtime.sendMessage({ type: "ping" }, (r) => {
  statusEl.textContent = r && r.ok
    ? (r.app_running ? "Connected to FastFetch." : "Host installed; FastFetch will start when needed.")
    : "FastFetch host not found. See the README to register it.";
});

document.getElementById("send").addEventListener("click", async () => {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  chrome.runtime.sendMessage({ type: "send-url", url: tab.url, referrer: tab.url }, (r) => {
    statusEl.textContent = r && r.ok ? "Sent to FastFetch." : "Could not send: " + ((r && r.error) || "unknown error");
  });
});
