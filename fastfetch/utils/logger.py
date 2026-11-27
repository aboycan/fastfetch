"""Rotating application logs with credential redaction and log export."""

from __future__ import annotations

import json
import logging
import logging.handlers
import re
import zipfile
from pathlib import Path

_SENSITIVE_HEADER = re.compile(
    r"(?i)\b(authorization|proxy-authorization|cookie|set-cookie|x-api-key|x-auth-token)"
    r"(['\"]?\s*[:=]\s*['\"]?)([^\r\n\"',}]+)")
_SENSITIVE_QUERY = re.compile(
    r"(?i)([?&](?:token|access_token|auth|key|api_key|apikey|sig|signature|password|passwd|"
    r"session|sessionid|secret|credential|x-amz-signature|x-amz-credential|x-amz-security-token)=)"
    r"([^&#\s\"']+)")
_USERINFO = re.compile(r"(?i)(https?://)([^/\s:@]+):([^/\s@]+)@")
REDACTED = "[REDACTED]"


def redact(text: str) -> str:
    if not text:
        return text
    text = _SENSITIVE_HEADER.sub(lambda m: m.group(1) + m.group(2) + REDACTED, text)
    text = _SENSITIVE_QUERY.sub(lambda m: m.group(1) + REDACTED, text)
    text = _USERINFO.sub(lambda m: m.group(1) + m.group(2) + ":" + REDACTED + "@", text)
    return text


class RedactingFilter(logging.Filter):
    """Redacts the fully formatted message, so arguments are covered too."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        record.msg = redact(message)
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


_FORMAT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"
_configured_dir: Path | None = None


def setup_logging(log_dir: Path, level: int = logging.INFO, console: bool = False) -> Path:
    global _configured_dir
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("fastfetch")
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)
        h.close()
    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / "fastfetch.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(logging.Formatter(_FORMAT))
    file_handler.addFilter(RedactingFilter())
    root.addHandler(file_handler)
    if console:
        stream = logging.StreamHandler()
        stream.setFormatter(logging.Formatter(_FORMAT))
        stream.addFilter(RedactingFilter())
        root.addHandler(stream)
    root.propagate = False
    _configured_dir = log_dir
    return log_dir / "fastfetch.log"


def get_logger(name: str) -> logging.Logger:
    if not name.startswith("fastfetch"):
        name = f"fastfetch.{name}"
    return logging.getLogger(name)


def export_logs(destination: Path, log_dir: Path | None = None, diagnostics: dict | None = None) -> Path:
    """Zip the (already redacted) logs plus a diagnostics report."""
    log_dir = Path(log_dir or _configured_dir or ".")
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(log_dir.glob("fastfetch.log*")):
            zf.writestr(path.name, redact(path.read_text(encoding="utf-8", errors="replace")))
        if diagnostics is not None:
            zf.writestr("diagnostics.json", redact(json.dumps(diagnostics, indent=2, default=str)))
    return destination
