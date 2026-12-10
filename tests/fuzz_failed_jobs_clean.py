# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Fuzz the one-line, character-filtering and length-cap clean contract."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "failed-jobs.py"
SEEDS = (
    b"\x00\xf1\x01plain annotation",
    b"\x00\x00\x00first\nSUCCESS: forged",
    b"\x00\x00\x00\xed\xa0\x80high\xed\xb0\x80low",
    b"\x01\x00\x00ignored non-string input",
    b"\x00\xf1\x01" + b"x" * 600,
    b"\n\xff\xff\xff\xff\n",
)


class FailedJobs(Protocol):
    """The production clean function used by this harness."""

    def clean(self, text: object, limit: int) -> str:
        """Collapse text to one line, remove controls and cap its length."""
        ...


class Atheris(Protocol):
    """The small Atheris API surface used by the entry point."""

    def Setup(self, argv: list[str], callback: Callable[[bytes], None]) -> list[str]:
        """Configure libFuzzer."""
        ...

    def instrument_func(self, function: Callable[..., object]) -> Callable[..., object]:
        """Instrument one imported Python function."""
        ...

    def Fuzz(self) -> None:
        """Run libFuzzer."""
        ...


def load_script() -> FailedJobs:
    """Load the hyphenated production script as a module."""
    spec = importlib.util.spec_from_file_location("failed_jobs_clean_fuzz", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("FailedJobs", cast("object", module))


failed_jobs = load_script()
clean_function: Callable[[object, int], str] = failed_jobs.clean


def decode_case(data: bytes) -> tuple[object, int]:
    """Decode fuzz bytes to one of the clean() input types and a bounded limit."""
    mode = data[0] % 5 if data else 0
    raw_limit = int.from_bytes(data[1:3].ljust(2, b"\0"), "little")
    limit = 3 + raw_limit % 498
    try:
        text = data[3:].decode("utf-8", "surrogatepass")
    except UnicodeDecodeError:
        text = data[3:].decode("utf-8", "surrogateescape")
    if mode == 0:
        return text, limit
    if mode == 1:
        return None, limit
    if mode == 2:
        return 17, limit
    if mode == 3:
        return [], limit
    return {"text": text}, limit


def reference_clean(text: object, limit: int) -> str:
    """Derive the expected one-line output without calling production helpers."""
    if not isinstance(text, str):
        return ""
    filtered = "".join(
        " "
        if character.isspace()
        else character
        if unicodedata.category(character) not in {"Cc", "Cf", "Cs"}
        else ""
        for character in text
    )
    expected = " ".join(filtered.split())
    if len(expected) > limit:
        expected = expected[: limit - 3].rstrip() + "..."
    return expected


def check_result(text: object, limit: int, result: object) -> None:
    """Check the exact clean contract and its UTF-8 and line-safety invariants."""
    expected = reference_clean(text, limit)
    if not isinstance(result, str):
        raise AssertionError("clean() did not return text")
    if result != expected:
        raise AssertionError("clean() differs from the independent expected text")
    if any(character.isspace() and character != " " for character in result):
        raise AssertionError("clean() retained non-space whitespace")
    if any(
        unicodedata.category(character) in {"Cc", "Cf", "Cs"} for character in result
    ):
        raise AssertionError("clean() retained a control, format or surrogate")
    if result.startswith(" ") or result.endswith(" ") or "  " in result:
        raise AssertionError("clean() did not collapse whitespace")
    if len(result) > limit:
        raise AssertionError("clean() exceeded its length limit")
    _ = result.encode("utf-8", "strict")


def test_one_input(data: bytes) -> None:
    """Fuzz one byte string and raise when the documented contract is broken."""
    text, limit = decode_case(data)
    check_result(text, limit, clean_function(text, limit))


def arguments_for_fuzzing() -> tuple[
    list[str], tempfile.TemporaryDirectory[str] | None
]:
    """Add the built-in corpus unless libFuzzer was given an input file."""
    corpus = tempfile.TemporaryDirectory(prefix="failed-jobs-clean-")
    arguments = list(sys.argv)
    if any(Path(argument).is_file() for argument in arguments[1:]):
        return arguments, corpus
    for index, seed in enumerate(SEEDS):
        _ = Path(corpus.name, str(index)).write_bytes(seed)
    arguments.append(corpus.name)
    return arguments, corpus


def main() -> None:
    """Start libFuzzer, importing Atheris only for fuzz runs."""
    import atheris  # type: ignore[import-not-found]  # pyright: ignore[reportMissingModuleSource]

    fuzzer = cast("Atheris", atheris)  # pyright: ignore[reportInvalidCast]
    arguments, corpus = arguments_for_fuzzing()
    try:
        global clean_function
        clean_function = cast(
            "Callable[[object, int], str]",
            fuzzer.instrument_func(clean_function),
        )
        callback = cast(
            "Callable[[bytes], None]", fuzzer.instrument_func(test_one_input)
        )
        _ = fuzzer.Setup(arguments, callback)
        fuzzer.Fuzz()
    finally:
        if corpus is not None:
            corpus.cleanup()


if __name__ == "__main__":
    main()
