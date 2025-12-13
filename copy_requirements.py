import shutil
from pathlib import Path

files = [
    "requirements.base.txt",
    "requirements.cpu.txt",
    "requirements.gpu.txt"
]
targets = ["api_service", "ai_service"]

for file in files:
    src = Path(file)
    if not src.exists():
        print(f"Source {file} not found in repo root; skipping.")
        continue
    for target in targets:
        target_dir = Path(target)
        target_dir.mkdir(parents=True, exist_ok=True)
        dest = target_dir / file
        shutil.copy2(src, dest)
        print(f"Copied {file} to {target}/")