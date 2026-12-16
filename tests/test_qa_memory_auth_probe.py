"""AUTH_MODE=required for the Memory Dashboard (QA probe 20a8e8b, memanto-qa-20261204).

The original probe expected a logged-in bootstrap admin to reach /memory, and found 404 for
everyone. Resolution (secure by default): memory is cross-org, so org/repo visibility is not
enough. Only logged-in users explicitly listed in PROJECTFLOW_MEMORY_DASHBOARD_USERS may open
it. Admin review in this mode needs the admin token, CSRF and a same-origin header."""
import re

from tests.test_b01_authn import auth_client, captured_logs, _bootstrap  # noqa: F401
from tests.test_memory_dashboard import stub  # noqa: F401
from app.services import memory_dashboard as md


def _csrf(page_text):
    return re.search(r'CSRF_TOKEN = "([^"]+)"', page_text).group(1)


def test_required_mode_secure_default_unlisted_admin_gets_404(git_repo, tmp_path, stub, captured_logs, monkeypatch):
    monkeypatch.delenv(md.USERS_ENV, raising=False)
    root, _ = git_repo
    anon = auth_client(root, tmp_path)
    assert anon.get("/api/memory/overview").status_code == 401
    assert anon.get("/memory", follow_redirects=False).status_code in (302, 303)
    _bootstrap(anon, captured_logs)                       # now logged in as bootstrap admin
    assert anon.get("/account").status_code == 200
    assert anon.get("/memory?project=pA").status_code == 404
    assert anon.get("/api/memory/overview").status_code == 404


def test_qa_required_mode_listed_user_sees_dashboard_and_can_review(git_repo, tmp_path, stub, captured_logs, monkeypatch):
    (tmp_path / "admin.token").write_text("ADMIN")
    monkeypatch.setenv(md.ADMIN_TOKEN_ENV, str(tmp_path / "admin.token"))
    monkeypatch.setenv(md.USERS_ENV, "someone@else.test, Admin@Example.com")
    monkeypatch.delenv(md.ADMIN_NOAUTH_DEV_ENV, raising=False)   # not needed in required mode
    root, _ = git_repo
    c = auth_client(root, tmp_path)
    _bootstrap(c, captured_logs)
    page = c.get("/memory?project=pA")
    assert page.status_code == 200 and "/memory/conflicts/c_0123456789ab/resolve" in page.text
    assert c.get("/api/memory/overview?project=pA").json()["admin"] is True
    form = {"winner": "candidate", "confirm": "c_0123456789ab", "project": "pA", "csrf_token": _csrf(page.text)}
    url = "/memory/conflicts/c_0123456789ab/resolve"
    assert c.post(url, data={k: v for k, v in form.items() if k != "csrf_token"},
                  headers={"origin": "http://testserver"}, follow_redirects=False).status_code == 403   # CSRF
    assert c.post(url, data=form, headers={"origin": "https://evil.example"}, follow_redirects=False).status_code == 404
    ok = c.post(url, data=form, headers={"origin": "http://testserver"}, follow_redirects=False)
    assert ok.status_code == 303 and "notice=resolved" in ok.headers["location"]
    assert stub.calls[-1][:3] == ("POST", "/v1/conflicts/c_0123456789ab/resolve", "Bearer ADMIN")


def test_required_mode_no_admin_token_means_read_only(git_repo, tmp_path, stub, captured_logs, monkeypatch):
    monkeypatch.setenv(md.USERS_ENV, "admin@example.com")
    root, _ = git_repo
    c = auth_client(root, tmp_path)
    _bootstrap(c, captured_logs)
    page = c.get("/memory?project=pA")
    assert page.status_code == 200 and "/memory/conflicts/c_0123456789ab/resolve" not in page.text
