import os
import sys

import pytest

# backend/ ships as a flat module rather than an installed package, so its
# directory has to be added to the import path before the tests can import it.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))  # noqa: AIT027

# Tests run against the demo configuration: no cloud account, no API keys.
os.environ["DEMO_MODE"] = "true"  # noqa: AIT032
os.environ.pop("WARDEN_LLM", None)

import main  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_state(tmp_path, monkeypatch):
    """Reset the in-memory gate and write audit files to a temp directory."""
    monkeypatch.delenv("WARDEN_LLM", raising=False)
    audit_file = tmp_path / "audit" / "last_sync.audit"
    monkeypatch.setattr(main, "get_vault_path", lambda: str(audit_file))
    main._rearm_demo_gate()
    main._diff_state["last_score"] = 0.0012
    yield audit_file
    main._rearm_demo_gate()
