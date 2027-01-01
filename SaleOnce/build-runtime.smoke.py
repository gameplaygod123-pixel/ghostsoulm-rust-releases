"""Read-only offline import check. Does not discover devices or start a session."""
from pathlib import Path
import multiprocessing as mp
import sys


def check():
    home = Path(__file__).resolve().parent
    runtime = home / "python"
    packaged = home / "once"
    assert Path(sys.executable).resolve() == runtime / "python.exe"
    assert sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode
    assert packaged in map(Path, sys.path), sys.path
    assert all(Path(p).is_relative_to(runtime) or Path(p) == packaged for p in sys.path), sys.path
    # Before final assembly only, import the original once/ folder read-only.
    source = packaged if (packaged / "flow.py").is_file() else home.parent / "once"
    if source != packaged:
        sys.path.insert(0, str(source))
    try:
        import numpy
        from PIL import Image, __version__ as pillow
        import devices
        import flow

        assert numpy.__version__ == "2.3.5" and pillow == "13.0.0"
        for mod in (numpy, Image):
            assert Path(mod.__file__).resolve().is_relative_to(runtime)
        for mod in (devices, flow):
            assert Path(mod.__file__).resolve().parent == source.resolve()
        print(mp.current_process().name, sys.version.split()[0], numpy.__version__, pillow, source)
    finally:
        if source != packaged:
            sys.path.pop(0)


if __name__ == "__main__":
    check()
    child = mp.get_context("spawn").Process(target=check)
    child.start()
    child.join(25)
    if child.is_alive():
        child.terminate()
        child.join(5)
        raise TimeoutError("Spawn import check timed out")
    if child.exitcode != 0:
        raise RuntimeError(f"Spawn import check returned {child.exitcode}")
    child.close()
