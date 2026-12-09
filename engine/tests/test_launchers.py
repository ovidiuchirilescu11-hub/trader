"""Static checks on the Windows launchers.

A mistake in a .bat only shows when the owner double-clicks it with nobody watching, so the things that went wrong
before (or could, silently) are pinned here. The launchers are also exercised for real on Windows by hand.
"""
import re

import pytest

from trader.config import ROOT

LAUNCHERS = ["start-local.bat", "stop-local.bat"]


def text(name):
    return (ROOT / name).read_text("ascii")           # raises if there is a non-ASCII character: cmd's code page would garble it


@pytest.mark.parametrize("name", LAUNCHERS)
def test_launcher_is_crlf_ascii_and_has_no_bom(name):
    data = (ROOT / name).read_bytes()
    assert data.startswith(b"@echo off")              # which also rules out a UTF-8 byte-order mark
    assert all(b < 128 for b in data)
    assert data.count(b"\n") > 10
    assert data.count(b"\n") == data.count(b"\r\n")   # cmd.exe can lose a label in an LF-only file
    assert data.count(b"\r") == data.count(b"\r\n")


@pytest.mark.parametrize("name", LAUNCHERS)
def test_every_goto_has_its_label_and_every_label_is_reached(name):
    t = text(name)
    labels = set(re.findall(r"^:([A-Za-z_]\w*)", t, re.MULTILINE))
    gotos = set(re.findall(r"\bgoto\s+:?([A-Za-z_]\w*)", t, re.IGNORECASE)) - {"eof"}
    assert gotos <= labels, f"goto without a label: {gotos - labels}"
    assert labels <= gotos, f"label that nothing jumps to: {labels - gotos}"


@pytest.mark.parametrize("name", LAUNCHERS)
def test_no_parenthesised_blocks(name):
    """A ')' inside an echo message ends such a block early and silently; the launchers use labels instead."""
    t = text(name)
    assert not re.search(r"^\s*(if|for)\b.*\($", t, re.IGNORECASE | re.MULTILINE)
    assert not re.search(r"^\s*\($", t, re.MULTILINE)


@pytest.mark.parametrize("name", LAUNCHERS)
def test_launcher_moves_with_pushd_and_returns_with_popd(name):
    t = text(name)
    assert 'pushd "%~dp0"' in t and "cd /d" not in t       # pushd also copes with a repo on a network share
    for line_no, line in enumerate(t.splitlines(), 1):
        if re.match(r"\s*exit\s+/b\b", line, re.IGNORECASE):
            before = t.splitlines()[:line_no - 1]
            assert any(re.match(r"\s*popd\b", other, re.IGNORECASE) for other in before[-6:]), f"exit without popd, line {line_no}"


def test_start_local_repairs_a_broken_environment_and_wants_python_311():
    t = text("start-local.bat")
    assert r'".venv\Scripts\python.exe" -m pip --version' in t           # (a) is the venv still alive?
    assert re.search(r'rmdir /s /q "\.venv"', t)                         #     if not, throw it away and recreate it
    assert 'if exist ".venv" goto :locked' in t                          #     and stop if a running pythonw.exe kept part of it
    assert t.count("sys.version_info >= (3, 11)") == 2                   # (b) the venv's Python and the one `py` would use
    assert "Python 3.11 sau mai nou" in t                                #     with a Romanian message


def test_start_local_reinstalls_when_pyproject_changed():
    t = text("start-local.bat")
    assert r'fc /b "engine\pyproject.toml" ".venv\pyproject.stamp"' in t                   # (c) compare with the stamp
    assert r'copy /y "engine\pyproject.toml" ".venv\pyproject.stamp"' in t                 #     written after a good install
    install = t.index("-m pip install")
    assert t.index('copy /y "engine') > install                                            # never stamped before the install
    assert 'goto :install_failed' in t and "lipseste internetul" in t                      # offline: start what is installed


def test_start_local_starts_the_server_without_a_console_and_with_the_window():
    t = text("start-local.bat")
    assert 'start "" ".venv\\Scripts\\pythonw.exe" -m trader.serve --open --radar' in t        # M3: the radar runs every 15 minutes


def test_stop_local_asks_the_server_to_stop():
    t = text("stop-local.bat")
    assert '".venv\\Scripts\\python.exe" -m trader.serve --stop' in t        # python.exe, not pythonw: the answer is printed
    assert "TRADER nu ruleaza" in t                                          # and there is something to say without a venv
