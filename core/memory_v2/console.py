"""The owner's console: the screen and keyboard devices of this PC's console
window, confirmation codes, and making stored (possibly LLM-written) text inert
before printing it.
"""

import os
import secrets
import threading
import unicodedata

# An orphaned process (e.g. its agent tool timed out and left it running) must
# not wait for a keyboard answer forever.
READ_TIMEOUT_SEC = 120
# Unambiguous characters for confirmation codes (no 0/O, 1/I/L).
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


class ConsoleUnavailableError(Exception):
    """No console window is attached (e.g. launched by an agent's tool), or
    nobody answered in time."""


def _devices():
    """(keyboard device, screen device) of this PC's console window."""
    return ("CONIN$", "CONOUT$") if os.name == "nt" else ("/dev/tty", "/dev/tty")


def write_console(text: str) -> None:
    """Write to the console window itself, not to stdout (which an agent's
    tool may capture)."""
    _, device_out = _devices()
    try:
        with open(device_out, "w", encoding="utf-8", errors="replace") as tty_out:
            tty_out.write(text)
            tty_out.flush()
    except OSError as exc:
        raise ConsoleUnavailableError(str(exc)) from exc


def read_console(prompt: str, timeout: float = READ_TIMEOUT_SEC) -> str:
    """Read one line typed at this PC's console keyboard, or give up after
    ``timeout`` seconds.

    Deliberately bypasses stdin: on Windows, stdin redirected from NUL reports
    isatty() == True, and a child of an agent tool inherits the parent's
    stdin, so stdin cannot prove a human is typing. The console input device
    can only be fed by someone at the keyboard.
    """
    write_console(prompt)
    device_in, _ = _devices()
    result = {}

    def _reader():
        try:
            with open(device_in, "r", encoding="utf-8", errors="replace") as tty_in:
                result["line"] = tty_in.readline()
        except OSError as exc:
            result["error"] = exc

    thread = threading.Thread(target=_reader, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise ConsoleUnavailableError(f"no answer within {timeout} seconds")
    if "error" in result:
        raise ConsoleUnavailableError(str(result["error"])) from result["error"]
    if not result.get("line"):
        raise ConsoleUnavailableError("console input closed")
    return result["line"]


class SystemConsole:
    """The real console window. Tests substitute an object with the same two
    methods."""

    def write(self, text: str) -> None:
        write_console(text)

    def read_line(self, prompt: str) -> str:
        return read_console(prompt)


def new_code(length: int = 4) -> str:
    """A short random confirmation code, shown only on the console window."""
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(length))


def _safe(text) -> str:
    """Make stored text inert before printing it to the owner's terminal.

    Memory text and reasons can come from an LLM. Control and format
    characters (ANSI/VT escapes, carriage returns, bidi overrides) could
    rewrite what the owner sees right before they approve a deletion, so they
    are shown as visible escapes such as \\x1b instead of being sent raw.
    """
    out = []
    for ch in str(text):
        if ch == "\n":
            out.append("\\n")  # visible, so stored text cannot fake screen lines
        elif not unicodedata.category(ch).startswith("C"):
            out.append(ch)
        elif ord(ch) <= 0xFF:
            out.append(f"\\x{ord(ch):02x}")
        else:
            out.append(f"\\u{ord(ch):04x}")
    return "".join(out)


def _short(text: str, width: int = 60) -> str:
    text = " ".join(_safe(text).split())
    return text if len(text) <= width else text[:width - 1] + "…"
