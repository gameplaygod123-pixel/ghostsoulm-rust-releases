"""Build local release files. No account, emulator or publishing access needed."""

import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import desktop

BUNDLE = BASE / "bundle"
DIST = BASE / "dist"
PYTHON = BASE / "python/python.exe"
LIMIT = 128 * 1024 * 1024
FIXED = (
    "baseline.bin", "desktop.py", "sales_path.rs", "sales_path.s", "worker.rs",
    "package.py", "README.md", "build-runtime.ps1", "build-runtime.smoke.py",
    "bundle/VERSION", "bundle/Cargo.lock", "bundle/Cargo.toml", "bundle/build.rs",
    "once/balance-data/digits.npz",
)
PATTERNS = (
    "bundle/src/*.rs", "once/*.py", "once/guide/*.md", "once/guide/*.py",
    "once/*-data/*.png",
)


def checked_file(path):
    if not path.is_file() or path.resolve() != path or not path.is_relative_to(BASE):
        raise ValueError(f"Expected a local regular file at {path}")
    return path


def sources():
    paths = {BASE / name for name in FIXED}
    for pattern in PATTERNS:
        matches = list(BASE.glob(pattern))
        if not matches:
            raise ValueError(f"Missing release input {pattern}")
        paths.update(matches)
    for name in ("once/desktop_worker.py", "once/flow.py", "once/devices.py", "once/timed.py",
                 "once/guide/test_portable.py", "once/guide/test_timed_flow.py", "bundle/src/main.rs"):
        if BASE / name not in paths:
            raise ValueError(f"Missing {name}")
    return {p.relative_to(BASE).as_posix(): checked_file(p) for p in sorted(paths)}


def runtime_files():
    for p in sorted((BASE / "python").rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts or p.suffix.lower() in (".pyc", ".pyo"):
            continue
        yield p.relative_to(BASE).as_posix(), checked_file(p)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def write_zip(target, entries):
    # Stable names and timestamps, no directory scans outside the allowlist.
    with zipfile.ZipFile(target, "w", allowZip64=False) as archive:
        for name, path in entries.items():
            info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            info.create_system = 0
            info.external_attr = 0x20
            archive.writestr(info, path.read_bytes(), zipfile.ZIP_DEFLATED, compresslevel=6)
    with zipfile.ZipFile(target) as archive:
        if archive.namelist() != list(entries) or archive.testzip() is not None:
            raise ValueError(f"Invalid ZIP {target}")


def build_bundle(source, work, offline):
    # Test the same scanner logic assembled into the desktop against moving
    # and stationary rows. These tests never connect to an emulator.
    check = work / "creator-tests.exe"
    subprocess.run(["rustc", "--edition=2021", "--test", "sales_path.rs", "-o", check],
                   cwd=BASE, check=True, timeout=120)
    subprocess.run([check], cwd=BASE, check=True, timeout=30)
    for script in ("build-runtime.smoke.py", *sorted((BASE/"once/guide").glob("test_*.py"))):
        subprocess.run([checked_file(PYTHON), "-I", "-B", "-X", "utf8", "-u", BASE / script],
                       cwd=BASE, check=True, timeout=180)
    release = desktop.build(False)
    entries = {
        "Desktop.exe": checked_file(release / desktop.DESKTOP),
        "Worker.exe": checked_file(release / desktop.HELPER),
    }
    prefix = f"SaleOnce-{desktop.VERSION}/"
    entries.update((prefix + name, path) for name, path in source.items())
    entries.update((prefix + name, path) for name, path in runtime_files())
    payload = BUNDLE / "payload.zip"
    write_zip(work / "payload.zip", entries)
    (work / "payload.zip").replace(payload)
    command = ["cargo", "build", "--locked", "--release", "--target-dir", str(BUNDLE / "target")]
    if offline:
        command.append("--offline")
    subprocess.run(command, cwd=BUNDLE, check=True)
    output = work / desktop.DESKTOP
    shutil.copyfile(BUNDLE / "target/release/ghost-bundle.exe", output)
    # Probe the installer only. Neither command extracts files or starts a UI.
    for args, expected in [
        (["--worker", "update-probe"], f"GhostSoulM-Rust {desktop.VERSION}"),
        (["--verify-bundle"], f"Verified {desktop.VERSION}, {len(entries)} entries, "
         f"{sum(p.stat().st_size for p in entries.values())} bytes, SHA-256 {digest(payload)}"),
    ]:
        result = subprocess.run([output, *args], cwd=work, check=True, timeout=60,
                                stdout=subprocess.PIPE, encoding="utf-8")
        if result.stdout.strip() != expected:
            raise RuntimeError(f"Unexpected response to {args}: {result.stdout!r}")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-only", action="store_true",
                        help="Create only the source ZIP, skipping runtime, compiler and tests")
    parser.add_argument("--offline", action="store_true",
                        help="Use Cargo's local crate cache only")
    args = parser.parse_args()
    source = sources()
    if digest(source["baseline.bin"]) != desktop.ORIGINAL:
        raise ValueError("Unexpected baseline.bin SHA-256")
    DIST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DIST, prefix="build-") as tmp:
        work = Path(tmp)
        output = work / f"{Path(desktop.DESKTOP).stem}-source.zip"
        write_zip(output, {"SaleOnce/" + name: path for name, path in source.items()})
        files = [output]
        if not args.source_only:
            files.append(build_bundle(source, work, args.offline))
        for file in files:
            size = file.stat().st_size
            if not 0 < size <= LIMIT:
                raise ValueError(f"{file.name} is {size:,} bytes, limit {LIMIT:,}")
        for file in files:
            target = DIST / file.name
            file.replace(target)
            print(f"{target.name}  {target.stat().st_size:,} bytes  SHA-256 {digest(target)}")


if __name__ == "__main__":
    main()

