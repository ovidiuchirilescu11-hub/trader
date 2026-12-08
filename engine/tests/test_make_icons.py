"""tools/make_icons.py without a browser: headless Edge and the process list are faked, so these run anywhere.

The icon files themselves (sizes, pixels, the inlined copies of the art) are checked by web/tests/sw.test.mjs.
"""
from __future__ import annotations

import base64
import functools
import importlib.util
import os
import shutil
import struct
import subprocess
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]


def load_tool():
    spec = importlib.util.spec_from_file_location("make_icons", REPO / "tools" / "make_icons.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mi = load_tool()
# The small frames' pixel models are pure and slow (16x16 samples per pixel): this private copy of the
# tool keeps their results.
for _name in ("tile_alpha", "rim_map", "small_model"):
    setattr(mi, _name, functools.lru_cache(maxsize=None)(getattr(mi, _name)))

# ---- a fake browser and a scratch repo ---------------------------------------------------------------


@functools.lru_cache(maxsize=None)
def fake_pixels(size: int, broken: int | None = None) -> bytes:
    """What headless Edge would render, faked: a hand-tuned frame exactly as its grid (check_frame passes),
    anything bigger a dark tile with a transparent corner. `broken`: that frame gets a red pixel."""
    if size in mi.GRIDS:
        px = bytearray(b"".join(bytes(p) for p in mi.small_model(size)))
        if size == broken:
            i = (size // 2 * size + size // 2) * 4
            px[i:i + 4] = b"\xff\x00\x00\xff"
        return bytes(px)
    px = bytearray(b"\x0b\x0f\x14\xff" * (size * size))
    px[3] = 0  # the rounded tile's corner
    return bytes(px)


def pixels(source: str, size: int) -> bytes:
    """The pixels make_icons stores for a source at a size (full-bleed sources are flattened)."""
    px = fake_pixels(size)
    return mi.flatten(px, mi.BG) if source in mi.OPAQUE else px


def repack(rgba: bytes, size: int, alpha: bool = True, *, sub: bool = False) -> bytes:
    """A PNG of these pixels as another encoder packs them: other row filters and another zlib level."""
    if alpha:
        data, bpp = rgba, 4
    else:
        rgb = bytearray(size * size * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = rgba[0::4], rgba[1::4], rgba[2::4]
        data, bpp = bytes(rgb), 3
    stride = size * bpp
    rows = []
    for y in range(size):
        row = data[y * stride:(y + 1) * stride]
        if sub:
            row = bytes((row[i] - (row[i - bpp] if i >= bpp else 0)) & 255 for i in range(stride))
        rows.append(bytes([1 if sub else 0]) + row)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6 if alpha else 2, 0, 0, 0)
    return (mi.SIG + mi._chunk(b"IHDR", ihdr) + mi._chunk(b"IDAT", zlib.compress(b"".join(rows), 1))
            + mi._chunk(b"IEND", b""))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """main() runs against a scratch repo, with a fake browser and its own temp folder."""
    root = tmp_path / "repo"
    icons, ico, temp = root / "web" / "icons", root / "launcher" / "trader.ico", tmp_path / "temp"
    for folder in (icons, ico.parent, temp):
        folder.mkdir(parents=True)
    monkeypatch.setattr(mi, "ROOT", root)
    monkeypatch.setattr(mi, "ICONS", icons)
    monkeypatch.setattr(mi, "ICO", ico)
    monkeypatch.setattr(mi, "find_browser", lambda explicit: "msedge")
    monkeypatch.setattr(mi, "render", lambda browser, svg, size, tmp: fake_pixels(size))
    monkeypatch.setattr(mi, "kill_browsers_using", lambda marker, wait=30: None)
    monkeypatch.setattr(mi.tempfile, "tempdir", str(temp))
    outputs = [icons / "icon.svg", icons / "favicon.svg", *(icons / name for name, _, _ in mi.PNGS), ico]
    return SimpleNamespace(root=root, icons=icons, ico=ico, temp=temp, outputs=outputs)


def snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


# ---- writing ---------------------------------------------------------------------------------------


def test_a_failing_check_changes_no_file(repo, monkeypatch):
    """The 16 px frame is checked after the web icons are rendered. When it fails, the icon set stays as it
    was: never new SVGs and PNGs next to the old trader.ico."""
    for path in repo.outputs:
        path.write_bytes(b"old " + path.name.encode())
    before = snapshot(repo.root)
    monkeypatch.setattr(mi, "render", lambda browser, svg, size, tmp: fake_pixels(size, broken=16))
    # When files are written is under test here, not how they are encoded: a fast stand-in encoder.
    monkeypatch.setattr(mi, "encode_png", lambda w, h, rgba, alpha=True: repack(rgba, w, alpha))
    with pytest.raises(AssertionError, match="16 px frame"):
        mi.main([])
    assert snapshot(repo.root) == before
    assert list(repo.temp.iterdir()) == [], "the run's temp folder is deleted"


def test_a_file_whose_pixels_do_not_change_keeps_its_bytes(repo):
    """zlib builds pack the same pixels differently (Python 3.14 on Windows has zlib-ng, the CI's 3.12 the
    classic zlib), so a rerun elsewhere must not rewrite the icons when nothing in them changes."""
    rgba = {name: pixels(source, size) for name, source, size in mi.PNGS}
    for name, source, size in mi.PNGS:
        (repo.icons / name).write_bytes(repack(rgba[name], size, alpha=source not in mi.OPAQUE))
    changed = bytearray(rgba["icon-192.png"])
    changed[(5 * 192 + 5) * 4:(5 * 192 + 6) * 4] = b"\xc8\x00\x00\xff"
    (repo.icons / "icon-192.png").write_bytes(repack(bytes(changed), 192))
    # The .ico's 32 px frame: the same pixels as favicon-32.png, packed differently again.
    repo.ico.write_bytes(mi.encode_ico([(size, repack(pixels(source, size), size, sub=size == 32))
                                        for size, source in mi.ICO_FRAMES]))
    (repo.icons / "icon.svg").write_text(mi.master_svg("rounded"), "utf-8", newline="\n")
    (repo.icons / "favicon.svg").write_bytes(b"<svg/>")
    before = snapshot(repo.root)
    frames_before = dict(mi.read_ico(before["launcher/trader.ico"]))
    favicon = before["web/icons/favicon-32.png"]
    assert favicon != mi.encode_png(32, 32, rgba["favicon-32.png"]) and favicon != frames_before[32]

    assert mi.main([]) == 0
    after = snapshot(repo.root)
    for name, _, _ in mi.PNGS:
        if name != "icon-192.png":
            assert after[f"web/icons/{name}"] == before[f"web/icons/{name}"], f"{name}: same pixels, same bytes"
    assert after["web/icons/icon-192.png"] == mi.encode_png(192, 192, rgba["icon-192.png"]), "new pixels are written"
    assert after["web/icons/icon.svg"] == before["web/icons/icon.svg"]
    assert after["web/icons/favicon.svg"] == mi.favicon_svg().encode()
    frames = dict(mi.read_ico(after["launcher/trader.ico"]))
    assert [s for s, _ in mi.read_ico(after["launcher/trader.ico"])] == [16, 24, 32, 48, 64, 128, 256]
    assert all(frames[s] == frames_before[s] for s in frames if s != 32)
    assert frames[32] == after["web/icons/favicon-32.png"], "favicon-32.png is the .ico's 32 px frame, byte for byte"
    assert frames[32] in (favicon, frames_before[32]), "and it keeps one of the two encodings it had"


# ---- headless Edge -------------------------------------------------------------------------------------


def test_edge_keeps_its_temporary_files_in_the_runs_folder(tmp_path, monkeypatch):
    """Edge sometimes leaves empty Importer_* folders in %TEMP%. Its temp folder is the run's own folder,
    which is deleted at the end of the run."""
    launched = []

    class FakeEdge:
        pid = 4242

        def __init__(self, args, **kwargs):
            launched.append(kwargs)
            shot = Path(next(a for a in args if a.startswith("--screenshot=")).split("=", 1)[1])
            shot.write_bytes(mi.encode_png(2, 2, bytes(16)))

        def poll(self):
            return 0

    monkeypatch.setattr(mi, "subprocess", SimpleNamespace(Popen=FakeEdge, DEVNULL=subprocess.DEVNULL))
    monkeypatch.setattr(mi, "kill_browsers_using", lambda marker, wait=30: None)
    page = tmp_path / "page.html"
    page.write_text("<p>", "utf-8")
    assert mi.png_size(mi.screenshot("msedge", page, tmp_path / "shot.png", 2, 2, tmp_path)) == (2, 2)
    (kwargs,) = launched
    env = kwargs.get("env")
    assert env is not None, "Edge gets its own environment"
    assert env["TEMP"] == env["TMP"] == env["TMPDIR"] == str(tmp_path)
    temp_vars = ("TEMP", "TMP", "TMPDIR")
    assert ({k: v for k, v in env.items() if k not in temp_vars}
            == {k: v for k, v in os.environ.items() if k not in temp_vars}), "everything else is inherited"


POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")


def ps_process(pid: int, parent: int, minutes: float, command: str | None) -> str:
    """A Win32_Process as Get-CimInstance returns it (the fields the cleanup reads), created `minutes`
    after $t0. Sandboxed processes hide their command line (None)."""
    line = "$null" if command is None else "'" + command.replace("'", "''") + "'"
    return (f"[pscustomobject]@{{ Name = 'msedge.exe'; ProcessId = [uint32]{pid}; ParentProcessId = [uint32]{parent}; "
            f"CreationDate = $t0.AddMinutes({minutes}); CommandLine = {line} }}")


@pytest.mark.skipif(POWERSHELL is None, reason="needs Windows PowerShell or pwsh")
def test_cleanup_spares_a_browser_whose_dead_parents_id_a_helper_now_has(monkeypatch):
    """Windows never clears the parent id of a process whose parent has exited, and it reuses ids. The owner's
    Edge (started at 10:31 by a parent long gone, id 38000) survives when one of the run's headless helpers
    is given id 38000; the run's own processes, and the sandboxed ones they started, are killed."""
    scripts = []
    monkeypatch.setattr(mi, "os", SimpleNamespace(name="nt"))  # the Windows cleanup, on any host
    monkeypatch.setattr(mi, "subprocess", SimpleNamespace(run=lambda cmd, **kwargs: scripts.append(cmd[-1]),
                                                          TimeoutExpired=subprocess.TimeoutExpired))
    marker = "trader-icons-profile-k3j9x"
    mi.kill_browsers_using(marker, wait=5)
    (script,) = scripts
    profile = rf"C:\Temp\trader-icons-a1b2c3\{marker}"
    edge = r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"'
    processes = [
        ps_process(39128, 38000, 0, f"{edge} --no-startup-window --win-session-start"),  # the owner's Edge
        ps_process(39200, 39128, 1, None),                                                # its sandboxed tab
        ps_process(41000, 52000, 120, f'{edge} --headless=new "--user-data-dir={profile}" --screenshot=a.png'),
        ps_process(41010, 41000, 120.01, None),                                           # the run's renderer
        ps_process(38000, 41000, 121, f'{edge} --type=crashpad-handler "--user-data-dir={profile}"'),
    ]
    harness = "\n".join([
        "$t0 = [datetime]::new(2026, 12, 8, 10, 31, 0)",
        "$global:procs = @(" + ",\n".join(processes) + ")",
        "$global:killed = @()",
        "function Get-CimInstance { [CmdletBinding()] param([Parameter(Position = 0)] $ClassName, $Filter) $global:procs }",
        "function Stop-Process { [CmdletBinding()] param($Id, [switch] $Force)",
        "  $global:killed += [int]$Id",
        "  $global:procs = @($global:procs | Where-Object { [int]$_.ProcessId -ne [int]$Id }) }",
        "function Start-Sleep { [CmdletBinding()] param($Milliseconds) }",
        script,
        "($global:killed | Sort-Object) -join ','",
    ])
    out = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-EncodedCommand",
                          base64.b64encode(harness.encode("utf-16-le")).decode()],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "38000,41000,41010"
