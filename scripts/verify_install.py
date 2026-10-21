import json
import os
import re
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient

from app.main import app
from app.parsers.p0_samples import load_reviewed_samples

ASSET_REFERENCE = re.compile(r"asset_url\(\s*['\"]([^'\"]+)['\"]\s*\)")


def resource_status(root: Path) -> dict[str, bool]:
    resources = {
        "p0_samples": (root / "app/parsers/fixtures/p0_questions.json").is_file(),
        "schema": (root / "app/storage/schema.sql").is_file(),
        "base_template": (root / "app/templates/base.html").is_file(),
    }
    templates = [*(root / 'app/templates').rglob('*.html'),
                 *(root / 'app/plugins').glob('*/templates/**/*.html')]
    for template in templates:
        for name in ASSET_REFERENCE.findall(template.read_text(encoding="utf-8")):
            relative = Path(name)
            parts = relative.parts
            asset = (root / 'app/plugins' / parts[1] / 'static' / Path(*parts[2:])
                     if len(parts) >= 3 and parts[0] == 'plugins' else root / 'app/static' / relative)
            resources[f"static:{name}"] = (not relative.is_absolute() and ".." not in relative.parts
                                            and asset.is_file())
    return resources


def verify() -> dict[str, object]:
    drafts, candidates = load_reviewed_samples()
    resources = resource_status(PROJECT_ROOT)
    with (
        TemporaryDirectory(prefix="learning-check-") as temporary,
        patch.dict(os.environ, {"LEARNING_DATA_DIR": temporary}),
        TestClient(app) as client,
    ):
        routes = {
            path: client.get(path).status_code
            for path in (
                "/health",
                "/",
                "/sources",
                "/free-practice",
                "/review",
                "/interview",
                "/reflections",
                "/history",
                "/wiki",
                "/career",
                "/career/materials",
                "/career/interviews",
                "/career/knowledge-links",
                "/settings",
                "/docs",
            )
        }
    return {
        "python": sys.version.split()[0],
        "python_supported": sys.version_info[:2] == (3, 12),
        "uv_available": shutil.which("uv") is not None,
        "lark_cli_available": shutil.which("lark-cli") is not None,
        "reviewed_samples": len(drafts),
        "pending_samples": len(candidates),
        "routes": routes,
        "all_routes_ok": all(status == 200 for status in routes.values()),
        "resources": resources,
        "all_resources_present": all(resources.values()),
        "project_root": str(PROJECT_ROOT),
    }


def main() -> None:
    result = verify()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if (
        not result["python_supported"]
        or not result["all_routes_ok"]
        or not result["all_resources_present"]
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
