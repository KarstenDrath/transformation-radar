"""Make the program's own output UTF-8, whatever the operating system prefers.

Why this file exists: every status line this program prints is German prose
with umlauts. On macOS and Linux that is harmless -- the default encoding is
UTF-8. On Windows it is not: the default is the ANSI code page, cp1252 on a
German system. Python only bypasses it while writing straight to a console
window; the moment output is piped or redirected -- which is what the Windows
Task Scheduler does for a log file, and what any wrapper script does -- it
falls back to that code page.

Two consequences, both observed on windows-latest on 23.08.2026:

1. A redirected log is written in cp1252 and cannot be read back as UTF-8.
   `UnicodeDecodeError: 'utf-8' codec can't decode byte 0xfc` -- 0xfc is "ü".
2. A character the code page does not contain aborts the write outright with
   `UnicodeEncodeError`, taking the run with it. The em dash and the typographic
   quotes in several messages are exactly such characters.

The alternative would be to require the operator to set `PYTHONUTF8=1`. That is
a setting on their machine, invisible in this repository, and forgotten once.
Deciding it here means the program behaves the same everywhere.
"""

from __future__ import annotations

import sys
from typing import Any


def erzwinge_utf8_ausgabe() -> None:
    """Switch stdout and stderr to UTF-8. Safe to call more than once.

    Streams that cannot be reconfigured are left alone rather than replaced:
    under pytest's capture, in a notebook, or behind a wrapper, the object may
    not be a real text stream, and forcing one in would break the caller's
    capture for no gain.
    """
    for strom in (sys.stdout, sys.stderr):
        umstellen: Any = getattr(strom, "reconfigure", None)
        if umstellen is None:
            continue
        try:
            umstellen(encoding="utf-8")
        except (ValueError, OSError):
            # Already detached, or not backed by a real stream. Nothing to fix.
            continue


class _Mitschrift:
    """A text stream that writes to the console and to a UTF-8 log file."""

    def __init__(self, strom: Any, datei: Any) -> None:
        self._strom = strom
        self._datei = datei

    def write(self, text: str) -> int:
        self._datei.write(text)
        self._datei.flush()
        return self._strom.write(text)

    def flush(self) -> None:
        self._datei.flush()
        self._strom.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._strom, name)


def protokoll_mitschreiben(pfad: str | None) -> None:
    """Copy everything printed to a UTF-8 log file, if a path is given.

    The program writes the log itself instead of a wrapper piping its output
    into a file: Windows PowerShell 5.1 decodes piped output with the console
    code page and writes Tee-Object files in UTF-16, which turned every umlaut
    in the log of 05.12.2026 into a replacement character. Left unpiped, the
    console still shows the output live and correctly.
    """
    if not pfad:
        return
    datei = open(pfad, "a", encoding="utf-8")  # noqa: SIM115 -- open for the process lifetime
    sys.stdout = _Mitschrift(sys.stdout, datei)
    sys.stderr = _Mitschrift(sys.stderr, datei)
