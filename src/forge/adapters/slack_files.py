"""Download and store UTF-8 Slack file attachments safely."""
from __future__ import annotations

import http.client
import json
import logging
import os
from pathlib import Path
import re
import secrets
import stat
import time
from typing import Any
import urllib.error
from urllib.parse import parse_qs, urljoin, urlsplit
import urllib.request
import uuid

from forge.state import slack_platform


def _error_code(error: Any) -> str | None:
    response = getattr(error, "response", None)
    code = response.get("error") if hasattr(response, "get") else None
    return code if isinstance(code, str) and code else None

MISSING_SCOPE_TIP = (
    "Tip: Slack app is missing scope (files:read); add files:read in Slack app "
    "settings and reinstall to download Slack file attachments."
)

MAX_FILE_BYTES = 1_048_576
MAX_FILES_PER_MESSAGE = 10
MAX_TOTAL_BYTES_PER_MESSAGE = 4 * 1_048_576
DOWNLOAD_TIMEOUT = 10
MAX_REDIRECTS = 5

RETENTION_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
RETENTION_MAX_FILES = 200
RETENTION_MAX_BYTES = 50 * 1_048_576

_CHUNK_SIZE = 16_384
_UNAVAILABLE_MODES = frozenset({"tombstone", "external", "hidden_by_limit"})
_WINDOWS_RESERVED = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})
_BINARY_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff",
    ".heic", ".heif", ".avif", ".psd", ".ai",
    ".pdf",
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".zst", ".lz4",
    ".cab", ".iso", ".dmg",
    ".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma",
    ".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".wmv", ".flv",
    ".ttf", ".otf", ".woff", ".woff2", ".eot",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".app", ".msi", ".deb", ".rpm",
    ".apk", ".ipa", ".wasm", ".pyc", ".pyo", ".class", ".jar", ".war",
    ".o", ".a", ".obj", ".lib", ".sqlite", ".db",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp",
    ".pages", ".numbers", ".key",
})
_ALLOWED_EXTENSIONS = frozenset({
    ".md", ".markdown", ".mdx", ".txt", ".rst", ".adoc", ".org",
    ".json", ".jsonl", ".ndjson", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".conf", ".env", ".xml", ".csv", ".tsv", ".properties", ".log",
    ".diff", ".patch",
    ".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs",
    ".java", ".kt", ".swift", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs",
    ".rb", ".php", ".sh", ".bash", ".zsh", ".ps1", ".sql", ".html", ".htm",
    ".css", ".scss", ".less", ".graphql", ".proto", ".tf", ".hcl",
    ".vue", ".svelte", ".dart", ".scala", ".ex", ".exs", ".lua", ".r",
    ".pl", ".hs", ".ml", ".clj", ".zig", ".nix", ".cmake", ".gradle", ".mk",
    ".dockerfile", ".makefile",
})
_EXTENSIONLESS_ALLOWED = frozenset({
    "makefile", "dockerfile", "readme", "changelog", "license",
})
_ALLOWED_FILETYPES = frozenset({
    "text", "markdown", "md", "json", "yaml", "yml", "toml", "xml", "csv",
    "tsv", "diff", "patch", "python", "javascript", "typescript", "go", "rust",
    "java", "kotlin", "swift", "c", "cpp", "csharp", "ruby", "php", "shell",
    "bash", "powershell", "sql", "html", "css", "scss", "graphql", "protobuf",
    "hcl", "dockerfile", "makefile", "ini", "properties", "log", "post",
    "snippet", "rst", "asciidoc", "org", "lua", "perl", "r", "scala",
    "elixir", "erlang", "haskell", "clojure", "dart", "zig", "nix", "groovy",
    "cmake",
})
_ALLOWED_MIMETYPES = frozenset({
    "application/json",
    "application/x-ndjson",
    "application/yaml",
    "application/x-yaml",
    "application/toml",
    "application/xml",
    "application/javascript",
    "application/typescript",
    "application/x-sh",
    "application/sql",
    "application/graphql",
})


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _is_slack_host(host: str) -> bool:
    lowered = host.lower().rstrip(".")
    return lowered == "slack.com" or lowered.endswith(".slack.com")


def _parse_https_origin(url: str, *, require_slack_host: bool = False) -> tuple[str, str, int] | None:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() != "https":
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    host = (parsed.hostname or "").lower()
    if not host:
        return None
    if require_slack_host and not _is_slack_host(host):
        return None
    return ("https", host, port or 443)


def _is_slack_signin_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if not host or not _is_slack_host(host):
        return False
    path = (parsed.path or "").lower()
    if path.startswith("/signin") or path.startswith("/ssb/signin_redirect"):
        return True
    if path in ("", "/") and "redir" in parse_qs(parsed.query, keep_blank_values=True):
        return True
    return False


def _headers_missing_files_read(headers: Any) -> bool:
    if headers is None:
        return False
    raw = headers.get("X-OAuth-Scopes")
    if not isinstance(raw, str) or not raw.strip():
        return False
    scopes = {part.strip() for part in raw.split(",") if part.strip()}
    return bool(scopes) and "files:read" not in scopes


def _base_mime(value: str | None) -> str:
    if not isinstance(value, str):
        return ""
    return value.split(";", 1)[0].strip().lower()


def _extract_basename(raw_name: str) -> str:
    parts = [part for part in re.split(r"[/\\]+", raw_name) if part and part not in (".", "..")]
    return parts[-1] if parts else ""


def _split_ext(name: str) -> tuple[str, str]:
    base = _extract_basename(name)
    if not base:
        return "", ""
    dot = base.rfind(".")
    if dot <= 0 or dot == len(base) - 1:
        return base, ""
    return base[:dot], base[dot:].lower()


def _is_supported_file(entry: dict[str, Any]) -> bool:
    name = entry.get("name") if isinstance(entry.get("name"), str) else ""
    stem, ext = _split_ext(name)
    if ext in _BINARY_EXTENSIONS:
        return False
    if ext in _ALLOWED_EXTENSIONS:
        return True
    if not ext and stem.lower() in _EXTENSIONLESS_ALLOWED:
        return True
    filetype = entry.get("filetype")
    if isinstance(filetype, str) and filetype.strip().lower() in _ALLOWED_FILETYPES:
        return True
    mime = _base_mime(entry.get("mimetype"))
    if mime.startswith("text/") or mime in _ALLOWED_MIMETYPES:
        return True
    return False


def _is_html_attachment(entry: dict[str, Any]) -> bool:
    name = entry.get("name") if isinstance(entry.get("name"), str) else ""
    _, ext = _split_ext(name)
    if ext in (".html", ".htm"):
        return True
    filetype = entry.get("filetype")
    if isinstance(filetype, str) and filetype.strip().lower() == "html":
        return True
    return _base_mime(entry.get("mimetype")) == "text/html"


def _is_json_attachment(entry: dict[str, Any]) -> bool:
    name = entry.get("name") if isinstance(entry.get("name"), str) else ""
    _, ext = _split_ext(name)
    if ext in (".json", ".jsonl", ".ndjson"):
        return True
    filetype = entry.get("filetype")
    if isinstance(filetype, str) and filetype.strip().lower() == "json":
        return True
    return _base_mime(entry.get("mimetype")) in ("application/json", "application/x-ndjson")


def _safe_filename(file_id: str, raw_name: str) -> str:
    clean_id = re.sub(r"[^A-Za-z0-9_-]+", "_", file_id or "").strip("_-")[:32] or "file"
    base = _extract_basename(raw_name)
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._ ")
    if not cleaned:
        stem, ext = "attachment", ".txt"
    else:
        dot = cleaned.rfind(".")
        if 0 < dot < len(cleaned) - 1:
            stem = cleaned[:dot].strip("._ ")[:64] or "attachment"
            raw_ext = cleaned[dot:]
            ext = raw_ext[:16] if re.fullmatch(r"\.[A-Za-z0-9_-]+", raw_ext) else ""
        else:
            stem = cleaned[:64] or "attachment"
            ext = ""
    if stem.split(".", 1)[0].upper() in _WINDOWS_RESERVED:
        stem = f"_{stem}"
    safe_name = f"{stem}{ext}"
    return f"{clean_id}-{secrets.token_hex(4)}-{safe_name}"


def attachments_dir(directory: Path) -> Path:
    slack_platform.ensure_private_dir(directory / "slack")
    return slack_platform.ensure_private_dir(directory / "slack" / "attachments")


def _write_private_bytes(path: Path, data: bytes) -> None:
    temp_path = path.parent / f".att-{uuid.uuid4().hex}.tmp"
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
    )
    fd = os.open(temp_path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            if os.name == "nt":
                slack_platform.restrict_private_path(temp_path, is_dir=False)
            slack_platform.private(temp_path, os.fstat(handle.fileno()), stat.S_IFREG, 0o600)
            handle.write(data)
        slack_platform.replace_file(temp_path, path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def _prune_attachments(folder: Path) -> None:
    try:
        now = time.time()
        cutoff = now - RETENTION_MAX_AGE_SECONDS
        entries: list[tuple[float, int, Path]] = []
        with os.scandir(folder) as listing:
            for item in listing:
                if item.name.startswith("."):
                    continue
                try:
                    if not item.is_file(follow_symlinks=False):
                        continue
                    st = item.stat(follow_symlinks=False)
                except OSError:
                    continue
                item_path = Path(item.path)
                if st.st_mtime < cutoff:
                    try:
                        item_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    continue
                entries.append((st.st_mtime, st.st_size, item_path))
        entries.sort(key=lambda row: row[0])
        total_bytes = sum(row[1] for row in entries)
        count = len(entries)
        for _mtime, size, item_path in entries:
            if count <= RETENTION_MAX_FILES and total_bytes <= RETENTION_MAX_BYTES:
                break
            try:
                item_path.unlink(missing_ok=True)
                count -= 1
                total_bytes -= size
            except OSError:
                pass
    except OSError:
        pass


def _json_missing_scope(raw: bytes, *, require_ok_false: bool) -> bool:
    stripped = raw.lstrip()
    if not stripped.startswith(b"{"):
        return False
    try:
        parsed = json.loads(stripped.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return False
    if not isinstance(parsed, dict) or parsed.get("error") != "missing_scope":
        return False
    if require_ok_false and parsed.get("ok") is not False:
        return False
    return True


def _base_metadata(entry: dict[str, Any]) -> dict[str, Any]:
    raw_size = entry.get("size")
    size = raw_size if isinstance(raw_size, int) and not isinstance(raw_size, bool) and raw_size >= 0 else 0
    meta: dict[str, Any] = {
        "id": entry["id"] if isinstance(entry.get("id"), str) else "",
        "name": entry["name"] if isinstance(entry.get("name"), str) else "",
        "mimetype": entry["mimetype"] if isinstance(entry.get("mimetype"), str) else "",
        "filetype": entry["filetype"] if isinstance(entry.get("filetype"), str) else "",
        "size": size,
    }
    title = entry.get("title")
    if isinstance(title, str) and title:
        meta["title"] = title
    return meta


def _hydrate_file(entry: dict[str, Any], web_client: Any) -> tuple[dict[str, Any], str | None]:
    file_id = entry.get("id")
    mode = entry.get("mode")
    has_url = (
        (isinstance(entry.get("url_private_download"), str) and bool(entry["url_private_download"]))
        or (isinstance(entry.get("url_private"), str) and bool(entry["url_private"]))
    )
    needs = (
        isinstance(file_id, str)
        and bool(file_id)
        and (
            entry.get("file_access") == "check_file_info"
            or (not has_url and mode not in _UNAVAILABLE_MODES)
        )
    )
    if not needs:
        return entry, None
    files_info = getattr(web_client, "files_info", None)
    if not callable(files_info):
        return entry, None
    try:
        resp = files_info(file=file_id)
    except Exception as err:
        code = _error_code(err)
        resp_obj = getattr(err, "response", None)
        status_code = getattr(resp_obj, "status_code", None)
        if code == "missing_scope" or status_code in (401, 403):
            return entry, "missing_scope"
        return entry, "files_info_failed"
    if hasattr(resp, "get"):
        if not resp.get("ok", True):
            if resp.get("error") == "missing_scope":
                return entry, "missing_scope"
            return entry, "files_info_failed"
        hydrated = resp.get("file")
        if isinstance(hydrated, dict):
            return {**entry, **hydrated}, None
    return entry, None


_SLACK_LOGIN_HTML_RE = re.compile(
    r"(?:"
    r"sign\s*in\s+to\s+slack"
    r"|sign\s*in\s*\|\s*slack"
    r"|sign\s*in\s+to\s+your\s+workspace"
    r"|slack\.com/(?:signin|ssb/signin_redirect)"
    r"|/ssb/signin_redirect"
    r"|id=[\"']signin_form[\"']"
    r"|name=[\"']signin_form[\"']"
    r"|data-qa=[\"']signin"
    r"|<form[^>]+action=[\"'][^\"']*/signin"
    r"|<title>[^<]*(?:sign\s*in|log\s*in)[^<]*slack[^<]*</title>"
    r"|<title>[^<]*slack[^<]*(?:sign\s*in|log\s*in)[^<]*</title>"
    r")",
    re.IGNORECASE,
)


def _looks_like_slack_login_html(data: bytes) -> bool:
    sample = data[:32_768].decode("utf-8", errors="ignore")
    return bool(_SLACK_LOGIN_HTML_RE.search(sample))


def _download_bytes(
    url: str,
    *,
    bot_token: str,
    max_bytes: int,
    remaining_bytes: int,
    is_html: bool,
    is_json: bool,
) -> tuple[bytes | None, str | None, str | None, int]:
    """Download URL with manual redirects and strict cross-host token isolation.

    Returns (data, status, reason, bytes_read) where status is None on success.
    """
    initial_origin = _parse_https_origin(url, require_slack_host=True)
    if initial_origin is None:
        return None, "skipped", "unsafe_url", 0

    current_url = url
    crossed_host = False
    saw_signin_redirect = _is_slack_signin_url(url)

    for hop in range(MAX_REDIRECTS + 1):
        current_origin = _parse_https_origin(current_url, require_slack_host=False)
        if current_origin is None:
            return None, "skipped", "unsafe_url", 0
        req = urllib.request.Request(current_url, method="GET")
        req.add_header("Accept-Encoding", "identity")
        if not crossed_host and current_origin == initial_origin:
            req.add_header("Authorization", f"Bearer {bot_token}")

        try:
            resp = _OPENER.open(req, timeout=DOWNLOAD_TIMEOUT)
        except urllib.error.HTTPError as exc:
            try:
                if _headers_missing_files_read(exc.headers):
                    return None, "missing_scope", "missing_scope", 0
                if exc.code in (301, 302, 303, 307, 308):
                    if hop >= MAX_REDIRECTS:
                        return None, "error", "redirect_limit", 0
                    location = exc.headers.get("Location") if exc.headers else None
                    if not isinstance(location, str) or not location.strip():
                        return None, "error", "invalid_redirect", 0
                    next_url = urljoin(current_url, location.strip())
                    next_origin = _parse_https_origin(next_url, require_slack_host=False)
                    if next_origin is None:
                        return None, "skipped", "unsafe_url", 0
                    if _is_slack_signin_url(next_url):
                        saw_signin_redirect = True
                    if next_origin != initial_origin:
                        crossed_host = True
                    current_url = next_url
                    continue
                snippet = b""
                try:
                    snippet = exc.read(4096)
                except OSError:
                    pass
                if _json_missing_scope(snippet, require_ok_false=False):
                    return None, "missing_scope", "missing_scope", len(snippet)
                if exc.code in (401, 403) and not crossed_host:
                    return None, "missing_scope", "missing_scope", len(snippet)
                return None, "error", f"http_{exc.code}", len(snippet)
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
            return None, "error", "download_failed", 0

        buf = bytearray()
        ct = ""
        content_disposition = ""
        try:
            if _headers_missing_files_read(resp.headers):
                return None, "missing_scope", "missing_scope", 0
            ct = _base_mime(resp.headers.get("Content-Type") if resp.headers else None)
            raw_disp = resp.headers.get("Content-Disposition") if resp.headers else None
            content_disposition = raw_disp.strip().lower() if isinstance(raw_disp, str) else ""
            if ct == "text/html" and (not is_html or saw_signin_redirect or _is_slack_signin_url(current_url)):
                return None, "missing_scope", "missing_scope", 0
            raw_len = resp.headers.get("Content-Length") if resp.headers else None
            declared_len: int | None = None
            if isinstance(raw_len, str) and raw_len.strip().isdigit():
                declared_len = int(raw_len.strip())
                if declared_len > max_bytes:
                    return None, "skipped", "too_large", 0
                if declared_len > remaining_bytes:
                    return None, "skipped", "message_size_limit", 0
            cap = min(max_bytes, remaining_bytes)
            while True:
                chunk = resp.read(min(_CHUNK_SIZE, cap + 1 - len(buf)))
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    return None, "skipped", "too_large", len(buf)
                if len(buf) > remaining_bytes:
                    return None, "skipped", "message_size_limit", len(buf)
            if declared_len is not None and len(buf) != declared_len:
                return None, "error", "download_failed", len(buf)
            data = bytes(buf)
        except (TimeoutError, OSError, http.client.HTTPException):
            return None, "error", "download_failed", len(buf)
        finally:
            try:
                resp.close()
            except Exception:
                pass

        read_count = len(data)
        if ct == "text/html" and not content_disposition.startswith("attachment") and _looks_like_slack_login_html(data):
            return None, "missing_scope", "missing_scope", read_count
        if _json_missing_scope(data, require_ok_false=is_json):
            return None, "missing_scope", "missing_scope", read_count
        if b"\x00" in data:
            return None, "skipped", "not_utf8", read_count
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None, "skipped", "not_utf8", read_count
        return data, None, None, read_count

    return None, "error", "redirect_limit", 0


def process_message_files(
    message: dict[str, Any],
    *,
    directory: Path,
    bot_token: str,
    web_client: Any = None,
    logger: logging.Logger | None = None,
) -> tuple[list[dict[str, Any]] | None, str | None, bool]:
    """Process Slack message file entries and return (attachments, attachment_tip, saw_missing_scope)."""
    raw_files = message.get("files")
    file_entries = [item for item in raw_files if isinstance(item, dict)] if isinstance(raw_files, list) else []
    if not file_entries:
        if message.get("subtype") == "file_share":
            return None, MISSING_SCOPE_TIP, True
        return None, None, False

    results: list[dict[str, Any]] = []
    remaining_bytes = MAX_TOTAL_BYTES_PER_MESSAGE
    saw_missing_scope = False
    saved_any = False
    folder: Path | None = None

    for idx, raw_entry in enumerate(file_entries):
        if idx >= MAX_FILES_PER_MESSAGE:
            meta = _base_metadata(raw_entry)
            meta["status"] = "skipped"
            meta["reason"] = "too_many_files"
            results.append(meta)
            continue

        entry, hydrate_err = _hydrate_file(raw_entry, web_client)
        meta = _base_metadata(entry)
        if hydrate_err == "missing_scope":
            saw_missing_scope = True
            meta["status"] = "missing_scope"
            meta["reason"] = "missing_scope"
            meta["tip"] = MISSING_SCOPE_TIP
            results.append(meta)
            continue
        if hydrate_err is not None:
            meta["status"] = "error"
            meta["reason"] = hydrate_err
            results.append(meta)
            continue

        mode = entry.get("mode")
        url = entry.get("url_private_download") or entry.get("url_private")
        has_url = isinstance(url, str) and bool(url)
        if mode in _UNAVAILABLE_MODES and not has_url:
            meta["status"] = "skipped"
            meta["reason"] = "unsupported_type"
            results.append(meta)
            continue
        if not _is_supported_file(entry):
            meta["status"] = "skipped"
            meta["reason"] = "unsupported_type"
            results.append(meta)
            continue
        if not has_url:
            meta["status"] = "skipped"
            meta["reason"] = "no_download_url"
            results.append(meta)
            continue

        declared_size = meta["size"]
        if declared_size > MAX_FILE_BYTES:
            meta["status"] = "skipped"
            meta["reason"] = "too_large"
            results.append(meta)
            continue
        if remaining_bytes <= 0 or declared_size > remaining_bytes:
            meta["status"] = "skipped"
            meta["reason"] = "message_size_limit"
            results.append(meta)
            continue

        data, status, reason, bytes_read = _download_bytes(
            url,
            bot_token=bot_token,
            max_bytes=MAX_FILE_BYTES,
            remaining_bytes=remaining_bytes,
            is_html=_is_html_attachment(entry),
            is_json=_is_json_attachment(entry),
        )
        remaining_bytes = max(0, remaining_bytes - bytes_read)
        if status == "missing_scope":
            saw_missing_scope = True
            meta["status"] = "missing_scope"
            meta["reason"] = "missing_scope"
            meta["tip"] = MISSING_SCOPE_TIP
            results.append(meta)
            continue
        if status is not None or data is None:
            meta["status"] = status or "error"
            meta["reason"] = reason or "download_failed"
            results.append(meta)
            continue

        try:
            if folder is None:
                folder = attachments_dir(directory)
            dest = folder / _safe_filename(meta["id"], meta["name"])
            _write_private_bytes(dest, data)
        except (OSError, ValueError):
            if logger is not None:
                logger.warning("Could not save Slack attachment %s to local storage.", meta["id"] or "file")
            meta["status"] = "error"
            meta["reason"] = "storage_failed"
            results.append(meta)
            continue

        saved_any = True
        meta["size"] = len(data)
        meta["status"] = "downloaded"
        meta["path"] = str(dest)
        results.append(meta)

    if saved_any and folder is not None:
        _prune_attachments(folder)

    return results, None, saw_missing_scope
