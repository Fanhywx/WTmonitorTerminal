"""Persist small, structured diagnostic records without personal data."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile


DIRECTORY = ".wt-diagnostics"
CODES = {
    "startup": {"START_IMPORTS", "START_CONFIG", "START_QT", "START_RESOURCES", "START_WINDOW",
                "START_READY", "START_FAILED", "START_EXIT_NONZERO"},
    "startup-failure": {"START_FAILED", "START_EXIT_NONZERO"},
    "heatmap": {"HEATMAP_READY", "HEATMAP_NO_MAP", "HEATMAP_PACK_MISSING", "HEATMAP_PACK_UNREADABLE",
                "HEATMAP_IMAGE_READ_FAILED"},
    "update-prepare": {"UPDATE_PREPARING", "UPDATE_PREPARED", "UPDATE_PREPARE_FAILED", "UPDATE_CANCELLED"},
    "update-fallback": {"UPDATE_LIGHT_DOWNLOAD_FAILED", "UPDATE_LIGHT_REBUILD_FAILED"},
    "update-helper": {"UPDATE_HELPER_START_FAILED", "UPDATE_HELPER_NO_RESPONSE"},
    "update-install": {"UPDATE_INSTALL_OK", "UPDATE_NEW_VERSION_READY", "UPDATE_INSTALL_FAILED", "UPDATE_ROLLBACK_OK",
                       "UPDATE_ROLLBACK_FAILED", "UPDATE_ROLLBACK_RESTART_FAILED"},
}
DETAILS = {
    "phase": {"imports", "config", "qt", "resources", "window", "event-loop", "preflight", "workspace",
              "light-download", "light-rebuild", "full-download", "full-extract", "finalize", "lock",
              "parent", "backup", "replace", "launch", "ready", "helper"},
    "source": {"none", "custom", "bundled"},
    "reason": {"custom-pack-unreadable", "custom-image-unreadable", "os-error", "invalid-package",
               "update-error", "other-error", "local-file-missing", "local-file-invalid", "local-file-size",
               "local-file-checksum"},
    "mode": {"light", "full"},
}
MAX_RECORD_BYTES = 4096


def app_version(resources):
    try:
        with (resources / "update-version.txt").open("r", encoding="utf-8") as stream:
            version = stream.read(64).strip()
    except (OSError, UnicodeError):
        return "unknown"
    return version if re.fullmatch(r"v[0-9]{1,5}(?:\.[0-9]{1,5}){2}", version) else "unknown"


def _safe_fields(entry, topic):
    code = entry.get("code") if isinstance(entry, dict) else None
    if not isinstance(code, str) or code not in CODES[topic]:
        return {}
    safe = {"code": code}
    for key, choices in DETAILS.items():
        value = entry.get(key)
        if isinstance(value, str) and value in choices:
            safe[key] = value
    for key in ("errno", "winerror", "exit_code"):
        value = entry.get(key)
        if type(value) is int and -0x80000000 <= value <= 0xFFFFFFFF:
            safe[key] = value
    for key, pattern in (("version", r"(?:v[0-9]{1,5}(?:\.[0-9]{1,5}){2}|source|unknown)"),
                         ("time_utc", r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")):
        value = entry.get(key)
        if isinstance(value, str) and re.fullmatch(pattern, value):
            safe[key] = value
    return safe


def record(root, topic, code, *, error=None, **fields):
    fields.update(code=code, time_utc=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    if isinstance(error, OSError):
        fields.update(errno=error.errno, winerror=getattr(error, "winerror", None))
    entry = _safe_fields(fields, topic)
    if not entry:
        return
    directory = root / DIRECTORY
    temporary = None
    try:
        directory.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                         prefix=f"{topic}-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(entry, stream, ensure_ascii=True)
        temporary.replace(directory / f"{topic}.json")
    except OSError:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def report(root, version):
    fields = _safe_fields({"code": "START_READY", "version": version}, "startup")
    lines = ["WTMonitorTerminal diagnostics", f"version={fields.get('version', 'unknown')}"]
    for topic in CODES:
        entry = {}
        try:
            with (root / DIRECTORY / f"{topic}.json").open("rb") as stream:
                raw = stream.read(MAX_RECORD_BYTES + 1)
            if len(raw) <= MAX_RECORD_BYTES:
                entry = _safe_fields(json.loads(raw), topic)
        except (OSError, ValueError, RecursionError):
            pass
        detail = " ".join(f"{key}={value}" for key, value in entry.items()) or "no-record"
        if "exit_code" in entry:
            detail += f" exit_hex=0x{entry['exit_code'] & 0xFFFFFFFF:08X}"
        lines.append(f"[{topic}] {detail}")
    for name in (".wt-update-error.txt", ".wt-update-error.previous.txt"):
        try:
            if (root / name).is_file():
                lines.append("previous_update_error_available=true")
                break
        except OSError:
            pass
    return "\n".join(lines) + "\n"
