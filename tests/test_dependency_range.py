"""The declared pydantic-ai range covers one major and admits the installed release."""

from __future__ import annotations

from importlib.metadata import requires, version

from packaging.requirements import Requirement
from packaging.version import Version


def _pydantic_ai_requirement() -> Requirement:
    declared = [Requirement(line) for line in requires("asqav-pydantic") or []]
    matches = [req for req in declared if req.name == "pydantic-ai" and req.marker is None]
    assert len(matches) == 1, declared
    return matches[0]


def _admits(req: Requirement, release: Version) -> bool:
    return req.specifier.contains(release, prereleases=True)


def test_declared_range_admits_installed_pydantic_ai():
    req = _pydantic_ai_requirement()
    installed = Version(version("pydantic-ai"))
    assert _admits(req, installed), (
        f"asqav-pydantic declares {req}, which excludes the installed pydantic-ai {installed}"
    )


def test_range_for_the_previous_major_excludes_installed_pydantic_ai():
    installed = Version(version("pydantic-ai"))
    previous = Requirement(f"pydantic-ai>={installed.major - 1}.0.0,<{installed.major}.0.0")
    assert not _admits(previous, installed), f"{previous} must not admit {installed}"


def test_declared_range_covers_only_the_major_of_its_floor():
    req = _pydantic_ai_requirement()
    floors = [Version(spec.version) for spec in req.specifier if spec.operator == ">="]
    assert len(floors) == 1, f"{req} must declare one floor"
    major = floors[0].major
    assert _admits(req, floors[0]), f"{req} must admit its floor"
    for outside in (Version(f"{major - 1}.99.99"), Version(f"{major + 1}.0.0")):
        assert not _admits(req, outside), f"{req} must not admit {outside}"
