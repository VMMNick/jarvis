"""Збирає dist/JarvisSetup.exe. Потрібна лише Windows: компілятор C# є в кожній.

python installer/build.py          зібрати
python installer/build.py --test   перевірити висновки про ПК
"""

import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

INSTALLER = Path(__file__).resolve().parent
ROOT = INSTALLER.parent
DIST = ROOT / "dist"
# Лише те, що потрібне для роботи. Особисті data/ і .venv сюди потрапити не можуть.
PAYLOAD = [
    "config.toml",
    "pyproject.toml",
    "README.md",
    "settings.cmd",
    "installer/constraints.txt",
    *(
        path.relative_to(ROOT).as_posix()
        for path in sorted((ROOT / "jarvis").rglob("*"))
        if path.suffix in {".py", ".toml", ".xz", ".ico"}
    ),
]
REFERENCES = [
    "System.Core",
    "System.Drawing",
    "System.IO.Compression",
    "System.IO.Compression.FileSystem",
    "System.Management",
    "System.Web.Extensions",
    "System.Windows.Forms",
]


def version() -> str:
    source = (ROOT / "jarvis" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'^__version__ = "(\d+\.\d+\.\d+)"$', source, re.MULTILINE)[1]


def compile_exe(target: Path, sources: list[Path], *options: str) -> None:
    folder = Path(os.environ["WINDIR"], "Microsoft.NET", "Framework64", "v4.0.30319")
    compiler = [str(folder / "csc.exe"), "/nologo", "/utf8output", "/codepage:65001"]
    references = [f"/r:{name}.dll" for name in REFERENCES]
    files = [str(path) for path in sources]
    subprocess.run([*compiler, f"/out:{target}", *references, *options, *files], check=True)


def main() -> int:
    DIST.mkdir(exist_ok=True)
    sources = [path for path in INSTALLER.glob("*.cs") if path.name != "PlanTests.cs"]
    if "--test" in sys.argv:
        tests = [path for path in INSTALLER.glob("*.cs") if path.name != "Program.cs"]
        target = DIST / "PlanTests.exe"
        compile_exe(target, tests)
        return subprocess.run([str(target)], check=False).returncode

    payload = DIST / "payload.zip"
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in PAYLOAD:
            archive.write(ROOT / name, name)
    numbers = DIST / "Version.cs"
    numbers.write_text(
        f'[assembly: System.Reflection.AssemblyVersion("{version()}.0")]\n', encoding="utf-8"
    )
    target = DIST / "JarvisSetup.exe"
    compile_exe(
        target,
        [*sources, numbers],
        "/target:winexe",
        "/platform:x64",
        "/optimize",
        f"/win32icon:{ROOT / 'jarvis' / 'jarvis.ico'}",
        f"/win32manifest:{INSTALLER / 'app.manifest'}",
        f"/resource:{payload},payload.zip",
    )
    print(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
