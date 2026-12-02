"""The "Update documents" button: the password, the upload, and the sidebar section. A fake blob server on this computer stands in
for Azure, so nothing here touches a real account.

    python test_publish_documents.py
"""
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

folder = Path(tempfile.mkdtemp())
os.environ["EXT_DATA_LOCAL_FILE"] = str(folder / "x.json")
for key in ("EXT_DATA_ACCOUNT_URL", "EXT_DATA_SAS_TOKEN", "EXT_DATA_TABLE", "GITHUB_TOKEN", "GITHUB_REPO", "EXT_DATA_DOCS_SAS",
            "EXT_DATA_DOCS_URL", "EXT_DATA_DOCS_WRITE_SAS", "EXT_DATA_ADMIN_PASSWORD"):
    os.environ[key] = ""                                  # local files only; an empty value keeps .env from filling it in

import datasets
import make_documents as md
import publish_documents as pub
import store
from streamlit.testing.v1 import AppTest

WRITE_SAS = "sv=2023-11-03&sp=cw&sig=SECRETSIG%3D"
PASSWORD = "open-sesame"


class FakeBlobServer(HTTPServer):
    def __init__(self, fail_after=None, status=403):
        super().__init__(("127.0.0.1", 0), Handler)
        self.puts, self.fail_after, self.status = [], fail_after, status
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}/documents"


class Handler(BaseHTTPRequestHandler):
    def do_PUT(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.server.fail_after is not None and len(self.server.puts) >= self.server.fail_after:
            payload = b"<?xml version='1.0'?><Error><Code>AuthenticationFailed</Code><Message>Server failed to authenticate the request.\nRequestId:1</Message></Error>"
            self.send_response(self.server.status)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        self.server.puts.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))      # urllib capitalises names; compare in lower case
        self.send_response(201)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def banking_data():
    return datasets.resolve_placeholders(datasets.get_dataset("banking").data)


def env(**values):
    for name, value in values.items():
        os.environ[name] = value


# ---------------------------------------------------------------- the files
def test_build_files_makes_every_pdf_and_page_with_clean_links():
    env(EXT_DATA_DOCS_URL="https://acct.blob.core.windows.net/documents", EXT_DATA_DOCS_SAS="")
    data = banking_data()
    # a link stored in the table long ago, with an old token, must not end up on the pages
    for tx in data["transactions"].values():
        tx["doc_url"] = f"https://old.example/documents/{tx['doc_id']}.pdf?st=2026&sig=OLD"
    files = md.build_files(data)
    receipts = [t for t in data["transactions"].values() if t.get("doc_id")]
    assert {f"{t['doc_id']}.pdf" for t in receipts} | {f"documents-{c}.html" for c in data["customers"]} == set(files)
    assert files["DOC8001.pdf"][1] == "application/pdf" and files["DOC8001.pdf"][0].startswith(b"%PDF")
    page = files["documents-C004.html"]
    assert page[1].startswith("text/html")
    text = page[0].decode("utf-8")
    assert "https://acct.blob.core.windows.net/documents/DOC8001.pdf" in text and "OLD" not in text and "st=2026" not in text
    assert md.build_files({"customers": {"C1": {"name": "X"}}}) == {}                                    # nothing without receipts


# ---------------------------------------------------------------- the password
def test_password_check_counts_wrong_tries_and_locks():
    state = {}
    assert pub.check_password(state, "x", "") == "unset"                                                   # no password configured: nobody gets in
    assert pub.check_password(state, "", "") == "unset"
    for _ in range(pub.MAX_TRIES - 1):
        assert pub.check_password(state, "nope", PASSWORD) == "wrong"
    assert pub.check_password(state, "nope", PASSWORD) == "locked"                                         # the fifth wrong try locks
    assert pub.check_password(state, PASSWORD, PASSWORD) == "locked"                                       # even the right one, until a reload
    fresh = {}
    assert pub.check_password(fresh, PASSWORD, PASSWORD) == "ok" and fresh["docs_wrong_tries"] == 0
    assert pub.check_password({"docs_wrong_tries": 3}, PASSWORD, PASSWORD) == "ok"                         # a right one resets the count
    assert pub.check_password({}, "pässword", "pässword") == "ok"                                          # not only ASCII


# ---------------------------------------------------------------- the upload
def test_upload_puts_every_file_with_its_type_and_no_cache_header():
    server = FakeBlobServer()
    cfg = pub.Settings(url=server.url, sas=WRITE_SAS, password=PASSWORD)
    files = {"DOC1.pdf": (b"%PDF-1.4 one", "application/pdf"), "documents-C1.html": ("<p>é</p>".encode(), "text/html; charset=utf-8")}
    done, error = pub.upload(files, cfg)
    server.shutdown()
    assert (done, error) == (["DOC1.pdf", "documents-C1.html"], "")
    (path1, headers1, body1), (path2, headers2, body2) = server.puts
    assert path1 == f"/documents/DOC1.pdf?{WRITE_SAS}" and body1 == b"%PDF-1.4 one"
    assert headers1["x-ms-blob-type"] == "BlockBlob" and headers1["x-ms-blob-content-type"] == "application/pdf"
    assert headers1["x-ms-blob-cache-control"] == "no-cache"
    assert headers2["x-ms-blob-content-type"] == "text/html; charset=utf-8" and body2 == "<p>é</p>".encode()


def test_upload_stops_at_the_first_error_and_never_shows_the_token():
    server = FakeBlobServer(fail_after=1)
    cfg = pub.Settings(url=server.url, sas=WRITE_SAS, password=PASSWORD)
    files = {f"DOC{i}.pdf": (b"x", "application/pdf") for i in range(4)}
    done, error = pub.upload(files, cfg)
    server.shutdown()
    assert done == ["DOC0.pdf"] and len(server.puts) == 1                                                  # it did not carry on
    assert error.startswith("DOC1.pdf: HTTP 403 AuthenticationFailed") and "wrong, expired" in error
    assert "SECRETSIG" not in error and "127.0.0.1" not in error
    done, error = pub.upload({"A.pdf": (b"x", "application/pdf")}, pub.Settings(url="http://127.0.0.1:9/documents", sas=WRITE_SAS, password=PASSWORD), timeout=3)
    assert done == [] and error.startswith("A.pdf: ") and "SECRETSIG" not in error                          # no server at all


def test_settings_say_what_is_missing():
    env(EXT_DATA_DOCS_URL="", EXT_DATA_DOCS_WRITE_SAS="", EXT_DATA_ADMIN_PASSWORD="")
    assert pub.settings().missing() == ["EXT_DATA_DOCS_URL", "EXT_DATA_DOCS_WRITE_SAS", "EXT_DATA_ADMIN_PASSWORD"]
    env(EXT_DATA_DOCS_URL="https://a.blob.core.windows.net/documents/", EXT_DATA_DOCS_WRITE_SAS="?" + WRITE_SAS, EXT_DATA_ADMIN_PASSWORD=PASSWORD)
    cfg = pub.settings()
    assert cfg.missing() == [] and cfg.url == "https://a.blob.core.windows.net/documents" and cfg.sas == WRITE_SAS


# ---------------------------------------------------------------- the sidebar
datasets.load_into(store.LocalStore(folder / "demobanking.json"), datasets.get_dataset("banking"))


def open_app():
    at = AppTest.from_file("app.py", default_timeout=90)
    at.query_params["config"] = "banking"
    at.run()
    assert not at.exception, at.exception
    return at


def sidebar_text(at):
    return " ".join(str(getattr(e, "value", "")) for e in list(at.sidebar.caption) + list(at.sidebar.error) + list(at.sidebar.success) + list(at.sidebar.warning))


def test_without_the_secrets_the_section_says_what_to_add_and_has_no_button():
    env(EXT_DATA_DOCS_URL="", EXT_DATA_DOCS_WRITE_SAS="", EXT_DATA_ADMIN_PASSWORD="")
    at = open_app()
    assert "EXT_DATA_ADMIN_PASSWORD" in sidebar_text(at) and "EXT_DATA_DOCS_WRITE_SAS" in sidebar_text(at)
    assert not [b for b in at.sidebar.button if b.key == "docs_upload"] and not [w for w in at.sidebar.text_input if w.key == "docs_password"]
    env(EXT_DATA_DOCS_URL="https://a.blob.core.windows.net/documents", EXT_DATA_DOCS_WRITE_SAS=WRITE_SAS, EXT_DATA_ADMIN_PASSWORD="")     # no password: still closed
    assert not [b for b in open_app().sidebar.button if b.key == "docs_upload"]


def test_a_wrong_password_uploads_nothing_and_five_wrong_ones_lock():
    server = FakeBlobServer()
    env(EXT_DATA_DOCS_URL=server.url, EXT_DATA_DOCS_WRITE_SAS=WRITE_SAS, EXT_DATA_ADMIN_PASSWORD=PASSWORD)
    at = open_app()
    for attempt in range(pub.MAX_TRIES):
        at.sidebar.text_input(key="docs_password").set_value("guess").run()
        [b for b in at.sidebar.button if b.key == "docs_upload"][0].click().run()
        assert not at.exception, at.exception
        assert ("Wrong password" in sidebar_text(at)) == (attempt < pub.MAX_TRIES - 1)
    assert "Too many wrong passwords" in sidebar_text(at)
    at.run()
    assert "Too many wrong passwords" in sidebar_text(at) and not [w for w in at.sidebar.text_input if w.key == "docs_password"]     # no field to try again
    server.shutdown()
    assert server.puts == []                                                                                 # nothing was uploaded


def test_the_right_password_builds_and_uploads_everything():
    server = FakeBlobServer()
    env(EXT_DATA_DOCS_URL=server.url, EXT_DATA_DOCS_WRITE_SAS=WRITE_SAS, EXT_DATA_ADMIN_PASSWORD=PASSWORD)
    at = open_app()
    at.sidebar.text_input(key="docs_password").set_value(PASSWORD).run()
    [b for b in at.sidebar.button if b.key == "docs_upload"][0].click().run()
    assert not at.exception, at.exception
    server.shutdown()
    names = {path.split("?")[0].rsplit("/", 1)[1] for path, _, _ in server.puts}
    data = banking_data()
    assert {f"{t['doc_id']}.pdf" for t in data["transactions"].values()} | {f"documents-{c}.html" for c in data["customers"]} == names
    assert all(path.endswith(WRITE_SAS) for path, _, _ in server.puts)
    assert f"Updated {len(data['transactions'])} PDFs and {len(data['customers'])} pages" in sidebar_text(at) and "SECRETSIG" not in sidebar_text(at) and PASSWORD not in sidebar_text(at)
    pages = {p.split("?")[0].rsplit("/", 1)[1]: body for p, _, body in server.puts if p.startswith("/documents/documents-")}
    assert f"{server.url}/DOC8001.pdf".encode() in pages["documents-C004.html"] and b"SECRETSIG" not in pages["documents-C004.html"]    # the write token never reaches a page


def test_an_upload_error_is_shown_without_the_token():
    server = FakeBlobServer(fail_after=2)
    env(EXT_DATA_DOCS_URL=server.url, EXT_DATA_DOCS_WRITE_SAS=WRITE_SAS, EXT_DATA_ADMIN_PASSWORD=PASSWORD)
    at = open_app()
    at.sidebar.text_input(key="docs_password").set_value(PASSWORD).run()
    [b for b in at.sidebar.button if b.key == "docs_upload"][0].click().run()
    server.shutdown()
    assert not at.exception, at.exception
    text = sidebar_text(at)
    data = banking_data()
    total = len(data["transactions"]) + len(data["customers"])
    assert f"Uploaded 2 files of {total}, then stopped" in text and "AuthenticationFailed" in text and "SECRETSIG" not in text


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
