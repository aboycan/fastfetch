"""Automatic download categorisation."""

from __future__ import annotations

from pathlib import PurePosixPath
from urllib.parse import urlsplit

VIDEO = {"mp4", "mkv", "webm", "mov", "avi", "mpeg", "mpg", "ts", "m4v", "3gp", "flv", "wmv", "m2ts"}
AUDIO = {"mp3", "aac", "m4a", "wav", "flac", "opus", "ogg", "wma", "aiff", "alac"}
DOCUMENTS = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "csv", "rtf", "odt", "ods", "odp",
             "epub", "md", "json", "xml"}
ARCHIVES = {"zip", "rar", "7z", "tar", "gz", "tgz", "bz2", "xz", "zst", "cab"}
SOFTWARE = {"exe", "msi", "msix", "appx", "iso", "img", "dmg", "deb", "rpm", "apk", "pkg", "bat", "jar"}
IMAGES = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "tif", "tiff", "svg", "ico", "heic", "avif"}

SOCIAL_HOSTS = ("facebook.com", "fb.watch", "instagram.com", "tiktok.com", "twitter.com", "x.com",
                "reddit.com", "redd.it", "pinterest.com", "pin.it", "whatnot.com", "threads.net", "snapchat.com")
SHORT_FORM_MARKERS = ("/shorts/", "/reel/", "/reels/", "/share/r/")


def _host_matches(host: str, domains) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def extension_of(name: str | None) -> str:
    if not name:
        return ""
    suffixes = [s.lower().lstrip(".") for s in PurePosixPath(name).suffixes]
    if len(suffixes) >= 2 and suffixes[-2] == "tar":
        return "tar"
    return suffixes[-1] if suffixes else ""


def is_short_form(url: str | None) -> bool:
    if not url:
        return False
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    path = parts.path.lower() + "/"
    if any(m in path for m in SHORT_FORM_MARKERS):
        return True
    return _host_matches(host, ("tiktok.com",)) and "/video/" in path


def categorize(filename: str | None = None, content_type: str | None = None, url: str | None = None,
               engine: str = "fastcore", audio_only: bool = False) -> str:
    host = (urlsplit(url).hostname or "").lower() if url else ""
    if engine == "mediacore":
        if audio_only:
            return "Audio"
        if is_short_form(url):
            return "Reels and Shorts"
        if _host_matches(host, SOCIAL_HOSTS):
            return "Social Media"
        return "Videos"
    ext = extension_of(filename) or extension_of(urlsplit(url).path if url else None)
    for exts, cat in ((VIDEO, "Videos"), (AUDIO, "Audio"), (DOCUMENTS, "Documents"), (ARCHIVES, "Archives"),
                      (SOFTWARE, "Software"), (IMAGES, "Images")):
        if ext in exts:
            return cat
    ctype = (content_type or "").lower()
    if ctype.startswith("video/"):
        return "Videos"
    if ctype.startswith("audio/"):
        return "Audio"
    if ctype.startswith("image/"):
        return "Images"
    if ctype in ("application/pdf", "text/plain", "text/csv"):
        return "Documents"
    if ctype in ("application/zip", "application/x-7z-compressed", "application/x-rar-compressed", "application/gzip"):
        return "Archives"
    if ctype in ("application/x-msdownload", "application/x-msi", "application/x-iso9660-image"):
        return "Software"
    return "Other Files"
