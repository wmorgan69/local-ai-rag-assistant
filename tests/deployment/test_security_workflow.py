from pathlib import Path

import yaml


def test_python_audit_exception_is_limited_to_the_development_requirements():
    root = Path(__file__).resolve().parents[2]
    workflow = yaml.safe_load((root / ".github/workflows/security.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["python-audit"]["steps"]
    audits = [
        step["with"]
        for step in steps
        if step.get("uses", "").startswith("pypa/gh-action-pip-audit@")
    ]
    assert len(audits) == 3
    by_input = {audit["inputs"]: audit for audit in audits}
    assert by_input["requirements-dev.txt"]["ignore-vulns"].split() == ["CVE-2026-137940"]
    for requirement in ("requirements-api.txt", "deploy/docker/mermaidx-renderer/requirements.txt"):
        assert not by_input[requirement].get("ignore-vulns")
    assert all(not audit.get("internal-be-careful-allow-failure") for audit in audits)
