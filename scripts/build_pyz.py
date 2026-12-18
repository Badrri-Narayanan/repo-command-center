#!/usr/bin/env python3
"""Builds rcc.pyz: the whole app in one file. Run it with `python3 rcc.pyz [FOLDER]` (Python 3.9+ and git).

    python3 scripts/build_pyz.py [--output dist/rcc.pyz]
"""
import argparse
import shutil
import sys
import tempfile
import zipapp
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE_FILES = ("*.py", "ui/index.html", "ui/static/**/*.js", "ui/static/**/*.css")
# zipapp's own generated entry point drops main()'s return value, and with it the exit code.
ENTRY_POINT = "from rcc.cli import main\n\nraise SystemExit(main())\n"


def build(output: Path, root: Path = ROOT) -> Path:
    package = root / "rcc"
    with tempfile.TemporaryDirectory() as staging:
        stage = Path(staging)
        for pattern in PACKAGE_FILES:
            for source in sorted(package.glob(pattern)):
                target = stage / "rcc" / source.relative_to(package)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
        (stage / "__main__.py").write_text(ENTRY_POINT)
        output.parent.mkdir(parents=True, exist_ok=True)
        zipapp.create_archive(stage, output, interpreter="/usr/bin/env python3", compressed=True)
    return output


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build the single-file rcc.pyz")
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "rcc.pyz")
    args = parser.parse_args(argv)
    built = build(args.output)
    print(f"built {built} ({built.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
