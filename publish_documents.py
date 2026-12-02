"""Publish the documents of a config from the app: build the PDFs and pages (make_documents.build_files) and upload them to the
Blob container, behind a password. No Azure library is needed: each file is one HTTPS request ("Put Blob") with a SAS token.

Settings (environment variables, a .env file, or the Streamlit secrets):

    EXT_DATA_DOCS_URL         the container, e.g. https://<account>.blob.core.windows.net/documents   (also used for the links)
    EXT_DATA_DOCS_WRITE_SAS   a SAS token of that container that may create and write blobs ("sp=cw"). Not the read link token.
    EXT_DATA_ADMIN_PASSWORD   the password the sidebar asks for before anything is uploaded

If one of them is missing the app does not offer the button. The token and the password never appear in a message or a link.
"""
from __future__ import annotations

import hmac
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from store import load_dotenv

MAX_TRIES = 5
API_VERSION = "2023-11-03"


@dataclass
class Settings:
    url: str = ""
    sas: str = ""
    password: str = ""

    def missing(self) -> list[str]:
        return [name for name, value in (("EXT_DATA_DOCS_URL", self.url), ("EXT_DATA_DOCS_WRITE_SAS", self.sas),
                                         ("EXT_DATA_ADMIN_PASSWORD", self.password)) if not value]


def settings() -> Settings:
    load_dotenv()
    get = lambda name: os.environ.get(name, "").strip()
    return Settings(url=get("EXT_DATA_DOCS_URL").rstrip("/"), sas=get("EXT_DATA_DOCS_WRITE_SAS").lstrip("?"), password=os.environ.get("EXT_DATA_ADMIN_PASSWORD", ""))


# ---------------------------------------------------------------- the password
def check_password(state: dict, given: str, expected: str) -> str:
    """'ok', 'wrong', 'locked' (too many wrong tries in this session: reload the page) or 'unset' (no password configured, so nobody gets in).
    `state` is the session's dict; it counts the wrong tries."""
    if not expected:
        return "unset"
    if state.get("docs_wrong_tries", 0) >= MAX_TRIES:
        return "locked"
    if hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8")):          # constant time
        state["docs_wrong_tries"] = 0
        return "ok"
    state["docs_wrong_tries"] = state.get("docs_wrong_tries", 0) + 1
    return "locked" if state["docs_wrong_tries"] >= MAX_TRIES else "wrong"


# ---------------------------------------------------------------- the upload
def _reason(exc: Exception) -> str:
    """What went wrong, in words, without the address (it carries the token)."""
    if isinstance(exc, urllib.error.HTTPError):
        body = exc.read().decode("utf-8", "replace")
        code = re.search(r"<Code>(.*?)</Code>", body)
        message = re.search(r"<Message>(.*?)(?:\n|</Message>)", body)
        hint = " - the token is wrong, expired or may not write here" if exc.code in (401, 403) else ""
        return f"HTTP {exc.code} {code.group(1) if code else exc.reason}{(': ' + message.group(1)) if message else ''}{hint}"
    return f"{type(exc).__name__}: {getattr(exc, 'reason', exc)}"


def upload(files: dict[str, tuple[bytes, str]], cfg: Settings, timeout: float = 30) -> tuple[list[str], str]:
    """Put every file into the container, replacing a file of the same name. Returns (names uploaded, error text or ""); stops at the first error."""
    done: list[str] = []
    for name, (content, content_type) in files.items():
        request = urllib.request.Request(
            f"{cfg.url}/{name}?{cfg.sas}", data=content, method="PUT",
            headers={"x-ms-blob-type": "BlockBlob", "x-ms-version": API_VERSION, "Content-Type": content_type,
                     "x-ms-blob-content-type": content_type, "x-ms-blob-cache-control": "no-cache"})   # no-cache: a browser asks again, so it never shows an old copy
        try:
            with urllib.request.urlopen(request, timeout=timeout):
                pass
        except Exception as exc:                                                         # HTTP error, no network, timeout
            return done, f"{name}: {_reason(exc)}"
        done.append(name)
    return done, ""
