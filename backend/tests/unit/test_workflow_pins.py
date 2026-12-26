"""Workflows run exactly the code that was reviewed (SEC-SC-2, threat model B9-3).

A tag such as ``@v1`` can be moved to other code by whoever controls the action, and the release
workflow holds the key that signs updates. So actions are named by commit, and images that a
workflow runs, and the bases of the images built here, by digest.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
RECIPES = [
    ROOT / "backend" / "Dockerfile",
    ROOT / "apps" / "web" / "Dockerfile",
    *sorted((ROOT / "infrastructure").rglob("Dockerfile")),
]

_USES = re.compile(r"^\s*(?:-\s+)?uses:\s*(\S+)(.*)$", re.MULTILINE)
_BY_COMMIT = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
_IMAGE_VARIABLE = re.compile(r"^\s*(\w+_IMAGE):\s*(\S+)\s*$", re.MULTILINE)
_BY_DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


def test_there_are_workflows_to_check() -> None:
    assert {"ci.yml", "release-desktop.yml"} <= {path.name for path in WORKFLOWS}


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_actions_are_named_by_commit_with_their_version_beside_it(path: Path) -> None:
    uses = _USES.findall(path.read_text(encoding="utf-8"))
    assert uses
    for action, rest in uses:
        if action.startswith("./"):
            continue
        assert _BY_COMMIT.match(action), f"{action} is not pinned to a commit"
        # Dependabot reads the version from the comment, and so do people.
        assert rest.strip().startswith("# "), f"{action} does not say which version it is"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_images_a_workflow_runs_are_named_by_digest(path: Path) -> None:
    for name, image in _IMAGE_VARIABLE.findall(path.read_text(encoding="utf-8")):
        assert _BY_DIGEST.search(image), f"{name} is not pinned to a digest"


def test_every_container_recipe_is_found() -> None:
    assert {path.parent.name for path in RECIPES} >= {"backend", "web", "backup"}


@pytest.mark.parametrize("path", RECIPES, ids=lambda path: path.parent.name)
def test_images_are_built_from_bases_named_by_digest(path: Path) -> None:
    recipe = path.read_text(encoding="utf-8")
    named = re.findall(r"^FROM\s+\S+\s+AS\s+(\S+)", recipe, re.MULTILINE | re.IGNORECASE)
    stages = {"scratch", *named}  # "scratch" is the empty image
    bases = re.findall(r"^(?:FROM\s+|COPY\s+--from=)(\S+)", recipe, re.MULTILINE)
    assert bases
    for base in bases:
        assert base in stages or _BY_DIGEST.search(base), f"{base} is not pinned to a digest"
