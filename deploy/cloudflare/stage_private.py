"""Create a clean private Worker package; never deploy automatically."""

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def stage():
    target = ROOT / ".worker-stage"
    target.mkdir(exist_ok=True)
    src = target / "src"
    src.mkdir(exist_ok=True)
    package = src / "garmin_health_agent"
    package.mkdir(exist_ok=True)
    for name in ("__init__.py", "normalization.py", "private_report.py"):
        shutil.copyfile(ROOT / "garmin_health_agent" / name, package / name)
    for source, dest in (
        ("private_worker.py", "src/private_worker.py"),
        ("wrangler.private.toml", "wrangler.toml"),
    ):
        shutil.copyfile(ROOT / "deploy/cloudflare" / source, target / dest)
    for source, dest in (
        ("pyproject.private.toml", "pyproject.toml"),
        ("uv.private.lock", "uv.lock"),
    ):
        shutil.copyfile(ROOT / "deploy/cloudflare" / source, target / dest)
    print("Private stage prepared; no upload.")


if __name__ == "__main__":
    stage()
