const DEFAULTS = { intercept: false, extensions: ["zip", "rar", "7z", "iso", "exe", "msi", "mp4", "mkv", "mp3", "pdf"] };
const i = document.getElementById("intercept");
const e = document.getElementById("extensions");
chrome.storage.sync.get(DEFAULTS).then((s) => { i.checked = s.intercept; e.value = s.extensions.join(", "); });
document.getElementById("save").addEventListener("click", async () => {
  const extensions = e.value.split(",").map((x) => x.trim().toLowerCase().replace(/^\./, "")).filter(Boolean);
  await chrome.storage.sync.set({ intercept: i.checked, extensions });
  document.getElementById("saved").textContent = "Saved.";
});
