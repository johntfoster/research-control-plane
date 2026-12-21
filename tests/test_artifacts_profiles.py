import hashlib
from pathlib import Path

import pytest

from research_control_plane.errors import RcpError
from research_control_plane.store import MIGRATIONS, Store

from conftest import git


def start(svc, key="a1", role="publication"):
    return svc.start_project_task("alpha", "build the preprint companion site", role, key)


def test_pdf_and_site_linked_with_hashes(svc, stub):
    t = start(svc)
    wt = Path(t["worktree"])
    (wt / "build").mkdir()
    (wt / "build/main.pdf").write_bytes(b"%PDF-1.5 fake")
    (wt / "site/out").mkdir(parents=True)
    (wt / "site/out/index.html").write_text("<html>x</html>")
    (wt / "site/out/fig.svg").write_text("<svg/>")
    pdf = svc.register_artifact(t["task_id"], {"kind": "pdf", "relative_path": "build/main.pdf",
                                               "build_profile": "latex-pdf"})
    assert pdf["sha256"] == hashlib.sha256(b"%PDF-1.5 fake").hexdigest()
    assert pdf["source_commit"] == git(wt, "rev-parse", "HEAD") and pdf["source_dirty"] == 1
    site = svc.register_artifact(t["task_id"], {"kind": "preprint_site", "relative_path": "site/out",
                                                "links": {"pdf": pdf["artifact_id"]}})
    assert site["is_directory"] == 1 and [f["path"] for f in site["files"]] == ["fig.svg", "index.html"]
    assert site["links"] == {"pdf": pdf["artifact_id"]}
    assert svc.get_artifact(pdf["artifact_id"])["links"] == {"html_preview": site["artifact_id"]}
    url = "https://research.example.ts.net:8443/paper.pdf"
    again = svc.register_artifact(t["task_id"], {"kind": "pdf", "relative_path": "build/main.pdf",
                                                 "delivery_url": url})
    assert again["delivery_url"] == svc.get_artifact(pdf["artifact_id"])["delivery_url"] == url
    assert svc.list_artifacts(task_id=t["task_id"])["artifacts"][1]["delivery_url"] == url
    assert again["artifact_id"] == pdf["artifact_id"]
    assert len(svc.list_artifacts(task_id=t["task_id"])["artifacts"]) == 2


@pytest.mark.parametrize("rel", ["../../alpha/AGENTS.md", "/etc/passwd", "link/secret"])
def test_artifact_path_escape(svc, stub, tmp_path, rel):
    t = start(svc, key="esc-" + rel.replace("/", "_"))
    secret = tmp_path / "secret"
    secret.mkdir(exist_ok=True)
    (secret / "secret").write_text("x")
    (Path(t["worktree"]) / "link").symlink_to(secret)
    with pytest.raises(RcpError) as err:
        svc.register_artifact(t["task_id"], {"kind": "markdown_note", "relative_path": rel})
    assert err.value.code == "PATH_ESCAPE"


def test_artifact_validation(svc, stub):
    t = start(svc, key="v")
    with pytest.raises(RcpError):
        svc.register_artifact(t["task_id"], {"kind": "pdf", "relative_path": "paper/main.tex"})
    with pytest.raises(RcpError):
        svc.register_artifact(t["task_id"], {"kind": "binary", "relative_path": "paper/main.tex"})


def test_build_profiles_resolve_without_running(svc, research_root):
    plan = svc.resolve_build_profile("alpha", "latex-pdf")
    assert plan["valid"] and plan["executable"] is False
    assert plan["argv"][0] == "latexmk" and plan["argv"][-1] == "paper/main.tex"
    assert plan["build_directory"] == "paper/build"  # from the real rkpm agent-profile.json
    assert plan["outputs"] == ["paper/build/main.pdf"]
    site = svc.resolve_build_profile("alpha", "preprint-site")
    assert not site["valid"] and "site/site.json missing" in site["problems"]
    with pytest.raises(RcpError) as err:
        svc.resolve_build_profile("alpha", "preprint-preview")
    assert err.value.code == "BUILD_PROFILE_INVALID"
    with pytest.raises(RcpError):
        svc.resolve_build_profile("alpha", "rm-rf")


def test_latex_pdf_respects_freeze(svc, research_root):
    git(research_root / "alpha", "config", "research.manuscriptFreeze", "true")
    plan = svc.resolve_build_profile("alpha", "latex-pdf")
    assert plan["frozen"] and not plan["valid"]


def test_store_migrations_and_wal(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    assert s.schema_version == len(MIGRATIONS)
    assert s.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    s.close()
    s2 = Store(tmp_path / "db.sqlite")  # re-open is a no-op migration
    assert s2.schema_version == len(MIGRATIONS)


@pytest.mark.parametrize("url", [
    "http://research.example.ts.net/", "https://example.org/",
    "https://token@research.example.ts.net/", "https://research.example.ts.net/?token=secret",
    "https://research.example.ts.net:99999/", "https://research.example.ts.net.evil.org/",
])
def test_reject_invalid_delivery_url(svc, stub, url):
    task = start(svc)
    with pytest.raises(RcpError, match="delivery URL"):
        svc.register_artifact(task["task_id"], {
            "kind": "markdown_note", "relative_path": "AGENTS.md", "delivery_url": url,
        })
