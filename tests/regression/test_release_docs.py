"""Exercise release docs publication across fresh checkouts using a real Mike repository."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ACTION = ROOT / ".github/actions/publish-docs-with-mike"


def test_release_job_runs_after_pypi_and_serializes_pages_writers():
    def workflow(name):
        return yaml.safe_load((ROOT / ".github/workflows" / name).read_text())["jobs"]

    job = workflow("publish.yml")["publish-docs"]
    assert job["needs"] == "publish-pypi"
    assert job["concurrency"] == workflow("python-package.yml")["update-dev-docs"]["concurrency"]
    assert job["concurrency"]["queue"] == "max"
    assert job["permissions"] == {"contents": "write", "pages": "write"}
    assert job["steps"][-2]["uses"] == "./.github/actions/publish-docs-with-mike"
    assert job["steps"][-2]["with"]["new_version"] == "true"
    assert "pages/builds" in job["steps"][-1]["run"]


@pytest.mark.skipif(
    not all(shutil.which(x) for x in ("git", "mike", "jq", "bash")), reason="requires Git, Mike, jq and Bash"
)
def test_tag_push_retry_and_out_of_order_release(tmp_path):
    remote = tmp_path / "pages.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(remote)], check=True)
    env = dict(
        os.environ,
        GITHUB_ACTION_PATH=str(ACTION),
        USER_NAME="Docs Test",
        USER_EMAIL="docs@example.test",
        NEW_VERSION="true",
        VERSION_NAME="",
        RELEASE_TAG="",
        GITHUB_EVENT_NAME="push",
        GITHUB_REF_TYPE="tag",
    )

    def publish(name, tag):
        work = tmp_path / name
        subprocess.run(["git", "clone", "--quiet", str(remote), str(work)], check=True)
        (work / "mkdocs.yml").write_text("site_name: Test\nsite_url: https://example.test/\n")
        (work / "docs").mkdir()
        (work / "docs/index.md").write_text("# Test\n")
        subprocess.run(["git", "add", "docs", "mkdocs.yml"], cwd=work, check=True)
        subprocess.run(
            ["git", "-c", "user.name=Docs Test", "-c", "user.email=docs@example.test", "commit", "-qm", "Test docs"],
            cwd=work,
            check=True,
        )
        subprocess.run(["bash", str(ACTION / "action.sh")], cwd=work, env=dict(env, GITHUB_REF_NAME=tag), check=True)
        return subprocess.check_output(["git", "rev-parse", "gh-pages"], cwd=remote, text=True).strip()

    publish("first", "3.2.9")
    current = publish("next", "3.2.10")
    assert publish("retry", "3.2.10") == current
    publish("backfill", "v3.2.8")
    versions = json.loads(subprocess.check_output(["git", "show", "gh-pages:versions.json"], cwd=remote))
    assert [(v["version"], v["title"], v["aliases"]) for v in versions] == [
        ("3.2.10", "3.2.10 (latest)", ["latest"]),
        ("3.2.9", "3.2.9", []),
        ("3.2.8", "3.2.8", []),
    ]
