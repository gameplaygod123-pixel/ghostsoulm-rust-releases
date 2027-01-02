"""MuMu 12 native transport. discover() keys are the numbers in ghost m-N.

Each device owns a lazy, isolated SDK process. Call close() in a finally block.
Guard the calling script's entry point with if __name__ == '__main__' on Windows.
"""
from __future__ import annotations

import ctypes as ct
import json
import multiprocessing as mp
from pathlib import Path
import re
import subprocess
import threading
import time

from PIL import Image


_SIZE = (960, 540)
_BYTES = _SIZE[0] * _SIZE[1] * 4
_TIMEOUT = 10.0
_NAME = re.compile(r"ghost(?: m-|m )([1-9]|10)", re.IGNORECASE | re.ASCII)
# Only installed application paths. Never search PATH, cwd or an SDK next to the script.
_ROOTS = (
    Path("D:/MuMuPlayerGlobal"),
    Path("C:/Program Files/Netease/MuMuPlayerGlobal"),
    Path("C:/Program Files/Netease/MuMuPlayer-12.0"),
    Path("C:/Program Files/Netease/MuMuPlayer"),
)
_MANAGER = "nx_main/MuMuManager.exe"
_DLL = "nx_main/sdk/external_renderer_ipc.dll"


def _installed(root: Path, relative: str) -> Path:
    path = (root / relative).resolve(strict=True)
    if root not in _ROOTS or not path.is_absolute() or path != root / relative or not path.is_file():
        raise RuntimeError(f"Unexpected MuMu application path: {path}")
    return path


def _targets(data) -> dict[int, tuple[str, int]]:
    if isinstance(data, dict):
        rows = [data] if "index" in data else data.values()
    elif isinstance(data, list):
        rows = data
    else:
        raise ValueError("Invalid MuMuManager response")

    def yes(value):
        return str(value).lower() in ("true", "1", "yes", "running", "started")

    result = {}
    indices = set()
    numbers = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name", "")).strip()
        match = _NAME.fullmatch(name)
        if not match:
            continue
        number = int(match[1])
        raw = str(row.get("index", ""))
        if not re.fullmatch(r"[0-9]{1,10}", raw) or int(raw) >= 2**31:
            raise ValueError(f"Invalid MuMu index for {name}")
        index = int(raw)
        if index in indices or number in numbers:
            raise ValueError(f"Ambiguous MuMu device: {name}, index {index}")
        indices.add(index)
        numbers.add(number)
        if yes(row.get("is_process_started")) and (
            yes(row.get("is_android_started")) or row.get("player_state") == "start_finished"
        ):
            result[number] = (name, index)
    return dict(sorted(result.items()))


def discover() -> dict[int, Device]:
    """Enumerate running, ready named devices without opening a renderer."""
    for root in _ROOTS:
        if (root / _MANAGER).is_file():
            manager = _installed(root, _MANAGER)
            _installed(root, _DLL)
            output = subprocess.run(
                [str(manager), "info", "-v", "all"], cwd=manager.parent,
                stdin=subprocess.DEVNULL, capture_output=True, check=True,
                timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            data = json.loads(output.stdout.decode("utf-8-sig"))
            if isinstance(data, dict) and data.get("errcode", 0) not in (0, "0"):
                raise RuntimeError("MuMuManager info failed")
            return {n: Device(root, name, index) for n, (name, index) in _targets(data).items()}
    raise FileNotFoundError("MuMu 12 installation not found")


def _load(root: Path):
    # Restrict transitive DLL loads to the installed SDK directory and System32.
    lib = ct.CDLL(str(_installed(root, _DLL)), winmode=0x100 | 0x800)
    i = ct.c_int32
    signatures = {
        "nemu_connect": [ct.c_wchar_p, i],
        "nemu_disconnect": [i],
        "nemu_capture_display": [i, ct.c_uint32, i, ct.POINTER(i), ct.POINTER(i), ct.POINTER(ct.c_ubyte)],
        "nemu_input_event_touch_down": [i, i, i, i],
        "nemu_input_event_touch_up": [i, i],
        "nemu_input_text": [i, i, ct.c_char_p],
    }
    for name, args in signatures.items():
        fn = getattr(lib, name)
        fn.argtypes = args
        fn.restype = i
    return lib


def _ok(status: int, action: str) -> None:
    if status != 0:
        raise RuntimeError(f"MuMu {action} failed ({status})")


def _invoke(lib, handle, op, args, buffer):
    w, h = ct.c_int32(), ct.c_int32()

    def read(size, dest):
        rc = lib.nemu_capture_display(handle, 0, size, ct.byref(w), ct.byref(h), dest)
        _ok(rc, "display")
        if (w.value, h.value) != _SIZE:
            raise RuntimeError(f"MuMu native display is {w.value}x{h.value}, expected 960x540")

    # Reject changes of resolution or orientation before *any* input.
    read(0, None)
    if op == "capture":
        read(_BYTES, buffer)
        return bytes(buffer)
    if op == "tap":
        x, y = args
        if type(x) is not int or type(y) is not int or not (0 <= x < 960 and 0 <= y < 540):
            raise ValueError("Tap must be a native 960x540 coordinate")
        _ok(lib.nemu_input_event_touch_down(handle, 0, x, y), "touch down")
        try:
            # Cover a full frame even on a throttled 15 fps emulator.
            time.sleep(0.075)
        finally:
            _ok(lib.nemu_input_event_touch_up(handle, 0), "touch up")
    elif op == "text":
        value, = args
        if not isinstance(value, str) or not value or "\0" in value:
            raise ValueError("Invalid MuMu text")
        payload = value.encode("utf-8")
        _ok(lib.nemu_input_text(handle, len(payload), payload), "text")
    else:
        raise ValueError("Unknown MuMu operation")


def _serve(pipe, root, index):
    try:
        # Renderer workers report failures over the pipe. Keep the SDK's
        # raw tap coordinates and instance identifiers out of the UI log.
        import os
        with open(os.devnull, 'wb') as sink:
            os.dup2(sink.fileno(), 1)
            os.dup2(sink.fileno(), 2)
        lib = _load(root)
        handle = lib.nemu_connect(str(root), index)
        if handle in (0, -1):
            raise RuntimeError("MuMu connection failed")
        try:
            buffer = (ct.c_ubyte * _BYTES)()
            pipe.send((True, None))
            while True:
                op, args = pipe.recv()
                result = _invoke(lib, handle, op, args, buffer)
                pipe.send((True, result))
        finally:
            lib.nemu_disconnect(handle)
    except (EOFError, BrokenPipeError):
        pass
    except Exception as exc:
        pipe.send((False, str(exc)))
    finally:
        pipe.close()


class Device:
    def __init__(self, root: Path, name: str, index: int):
        self.name, self.index = name, index
        self._root = root
        self._lock = threading.Lock()
        self._process = self._pipe = None
        self._closed = False

    def _receive(self, op: str):
        if not self._pipe.poll(_TIMEOUT):
            raise TimeoutError(f"{self.name}: MuMu {op} timed out")
        success, result = self._pipe.recv()
        if not success:
            raise RuntimeError(f"{self.name}: {result}")
        return result

    def _open(self):
        ctx = mp.get_context("spawn")
        self._pipe, child = ctx.Pipe()
        proc = ctx.Process(target=_serve, args=(child, self._root, self.index), daemon=True)
        try:
            proc.start()
            self._process = proc
        finally:
            child.close()
        self._receive("connect")

    def _shutdown(self):
        self._closed = True
        if self._pipe is not None:
            self._pipe.close()
            self._pipe = None
        if self._process is not None:
            # EOF allows a normal disconnect, including on the error path.
            proc, self._process = self._process, None
            proc.join(1.5)
            if proc.is_alive():
                proc.terminate()
                proc.join(1.5)
            if not proc.is_alive():
                proc.close()

    def _call(self, op: str, *args):
        with self._lock:
            if self._closed:
                raise RuntimeError(f"{self.name}: device closed")
            try:
                if self._process is None:
                    if op != "capture":
                        raise RuntimeError("Capture and verify the screen before any input")
                    self._open()
                self._pipe.send((op, args))
                return self._receive(op)
            except (EOFError, BrokenPipeError, ConnectionResetError) as exc:
                self._shutdown()
                raise RuntimeError(f"{self.name}: MuMu SDK disconnected during {op}") from exc
            except BaseException:
                # A lost reply may mean input already took effect. Never replay it.
                self._shutdown()
                raise

    def capture(self) -> Image.Image:
        data = self._call("capture")
        # MuMu gives bottom-up rows of RGBA. Preserve the native pixel grid.
        return Image.frombytes("RGBA", _SIZE, data, "raw", "RGBA", 0, -1).convert("RGB")

    def tap(self, x: int, y: int) -> None:
        self._call("tap", x, y)

    def text(self, value: str) -> None:
        self._call("text", value)

    def close(self) -> None:
        with self._lock:
            self._shutdown()
