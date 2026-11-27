// FastFetch browser integration (Chrome / Edge, Manifest V3).
// Every hand-off is announced with a notification so the user always knows
// when a URL left the browser for FastFetch.

const HOST = "com.fastfetch.native";
const DEFAULTS = {
  intercept: false,
  extensions: ["zip", "rar", "7z", "iso", "exe", "msi", "mp4", "mkv", "mp3", "pdf"],
};
// URLs the browser must download itself (FastFetch unavailable): never re-intercept.
const bypass = new Set();

async function settings() {
  return Object.assign({}, DEFAULTS, await chrome.storage.sync.get(DEFAULTS));
}

function notify(title, message) {
  chrome.notifications.create({ type: "basic", iconUrl: "icons/icon128.png", title, message });
}

function isHttp(url) {
  try {
    const u = new URL(url);
    return u.protocol === "http:" || u.protocol === "https:";
  } catch (e) {
    return false;
  }
}

async function sendToFastFetch(url, referrer, filename) {
  if (!isHttp(url)) {
    notify("FastFetch", "Only http:// and https:// links can be sent to FastFetch.");
    return { ok: false };
  }
  try {
    const reply = await chrome.runtime.sendNativeMessage(HOST, {
      type: "download", url, referrer: referrer || "", page_url: referrer || "", filename: filename || "",
    });
    if (reply && reply.ok) {
      notify("Sent to FastFetch", url);
    } else {
      notify("FastFetch could not take this link", (reply && reply.error) || "Unknown error");
    }
    return reply || { ok: false };
  } catch (err) {
    notify("FastFetch is not reachable",
      "Install FastFetch and register the browser host (see the FastFetch README). " + err.message);
    return { ok: false, error: err.message };
  }
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({ id: "ff-link", title: "Download with FastFetch", contexts: ["link"] });
    chrome.contextMenus.create({ id: "ff-media", title: "Download media with FastFetch", contexts: ["video", "audio"] });
    chrome.contextMenus.create({ id: "ff-page", title: "Send page to FastFetch", contexts: ["page"] });
  });
});

chrome.contextMenus.onClicked.addListener((info, tab) => {
  const url = info.linkUrl || info.srcUrl || info.pageUrl;
  sendToFastFetch(url, tab && tab.url);
});

function extensionOf(item) {
  const name = item.filename || new URL(item.finalUrl || item.url).pathname;
  const m = /\.([a-z0-9]{1,8})$/i.exec(name.split(/[\\/]/).pop() || "");
  return m ? m[1].toLowerCase() : "";
}

chrome.downloads.onCreated.addListener(async (item) => {
  const url = item.finalUrl || item.url;
  if (!isHttp(url) || bypass.has(url)) return;
  const s = await settings();
  if (!s.intercept || !s.extensions.includes(extensionOf(item))) return;
  chrome.downloads.cancel(item.id, () => chrome.downloads.erase({ id: item.id }));
  const reply = await sendToFastFetch(url, item.referrer);
  if (!reply.ok) {
    bypass.add(url); // fall back to the browser so the download is not lost
    chrome.downloads.download({ url });
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "send-url") {
    sendToFastFetch(msg.url, msg.referrer).then(sendResponse);
    return true;
  }
  if (msg && msg.type === "ping") {
    chrome.runtime.sendNativeMessage(HOST, { type: "ping" })
      .then(sendResponse).catch((e) => sendResponse({ ok: false, error: e.message }));
    return true;
  }
  return false;
});
