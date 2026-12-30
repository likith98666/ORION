"""Bad model output must not corrupt or abort an evaluation run."""

import json
from pathlib import Path

from orion.core.swe.cognitive.patch_validator import PatchValidator
from orion.core.workspace.models import Workspace


def test_invented_hash_from_model_is_ignored(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text("x = 1\n", encoding="utf-8")
    raw = json.dumps(
        {
            "affected_files": ["m.py"],
            "operations": [
                {
                    "operation_type": "modify_file",
                    "path": "m.py",
                    "new_content": "x = 2\n",
                    "expected_hash": "sha256:3e8b9c2d",
                }
            ],
            "rationale": "change value",
            "validation_steps": ["pytest"],
            "confidence": 0.9,
        }
    )
    patch = PatchValidator().validate_model_patch(raw, Workspace(repository_root=tmp_path))
    assert patch.operations[0].expected_hash != "sha256:3e8b9c2d"
