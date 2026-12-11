# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Fuzz failed-job listings through main() and its strict UTF-8 output."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import sys
import tempfile
import unicodedata
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NamedTuple, Protocol, TextIO, cast

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "failed-jobs.py"
ENV = {
    "GITHUB_API_URL": "https://api.github.com",
    "GITHUB_REPOSITORY": "o/r",
    "GITHUB_RUN_ID": "1",
    "GITHUB_RUN_ATTEMPT": "1",
    "GH_API_TOKEN": "unused",
}
MAX_PAGES = 10
MAX_ITEMS = 10
NUMBER = re.compile(r"^[1-9][0-9]*\Z")
JOB_URL = re.compile(r"^https://\S+$")
WARNING = "::warning title=Errors block omitted::"


def _job(job_id: object, name: object = "Build") -> dict[str, object]:
    return {
        "id": job_id,
        "name": name,
        "conclusion": "failure",
        "html_url": "https://github.com/o/r/actions/runs/1/job/7",
    }


def _payload(job_id: object, message: object) -> bytes:
    value = {
        "jobs": [
            {
                "total_count": 1,
                "jobs": [_job(job_id)],
            }
        ],
        "annotations": [
            [{"annotation_level": "failure", "message": message}],
        ],
    }
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode()


_page_cap = [
    [{"annotation_level": "warning", "message": "noise"}] * 100
    for _ in range(MAX_PAGES)
]
_page_cap_payload = {
    "jobs": [{"total_count": 1, "jobs": [_job(7)]}],
    "annotations": _page_cap,
}
SEEDS = (
    _payload(7, "Tests failed"),
    _payload(7, "boom \ud800"),
    _payload("7\n", "newline id"),
    json.dumps(
        {
            "jobs": [{"total_count": 1, "jobs": [{**_job(7), "conclusion": []}]}],
            "annotations": [[]],
        },
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode(),
    json.dumps(
        {
            "jobs": [{"total_count": 1, "jobs": [_job(7)]}],
            "annotations": [
                [
                    {"annotation_level": "failure", "message": "Tests failed"},
                    {
                        "annotation_level": "failure",
                        "message": "Process completed with exit code ١.",
                    },
                ]
            ],
        },
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode(),
    json.dumps(
        {
            "jobs": [{"total_count": 1, "jobs": [_job(7, "... and 1 more")]}],
            "annotations": [[{"annotation_level": "failure", "message": "failed"}]],
        }
    ).encode(),
    json.dumps(
        {
            "jobs": [{"total_count": 11, "jobs": [_job(7)] * 11}],
            "annotations": [[] for _ in range(11)],
        }
    ).encode(),
    json.dumps(_page_cap_payload, separators=(",", ":")).encode(),
)


class FailedJobs(Protocol):
    """The production main function exercised by this harness."""

    def main(
        self,
        env: Mapping[str, str],
        fetch: Callable[[str], object] | None,
        out: TextIO,
        err: TextIO,
    ) -> int:
        """Print failed-job items or emit a warning, always returning zero."""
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
    spec = importlib.util.spec_from_file_location("failed_jobs_main_fuzz", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("FailedJobs", cast("object", module))


failed_jobs = load_script()
_INVALID = object()


class Observation(NamedTuple):
    """Capture main()'s externally visible output and every request path."""

    status: int
    stdout: bytes
    stderr: str
    paths: list[str]


def _parse_integer(value: str) -> object:
    """Avoid interpreter digit-limit exceptions while preserving large IDs."""
    if len(value.lstrip("-")) > 19:
        return value
    return int(value)


def decode_payload(data: bytes) -> object:
    """Decode one JSON input, returning a sentinel for malformed JSON."""
    try:
        value = cast(
            "object", json.loads(data.decode("utf-8"), parse_int=_parse_integer)
        )
        return value
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return _INVALID


def _responses(payload: object, key: str) -> list[object]:
    """Get the decoded response sequence for one kind of API request."""
    if isinstance(payload, dict) and key in payload:
        values = cast("Mapping[str, object]", payload)[key]
        return cast("list[object]", values) if isinstance(values, list) else [values]
    if key == "jobs":
        return [payload]
    return []


def observe(payload: object) -> Observation:
    """Call main() with JSON-derived responses and strict UTF-8 output."""
    jobs = iter(_responses(payload, "jobs"))
    annotations = iter(_responses(payload, "annotations"))
    paths: list[str] = []

    def fetch(path: str) -> object:
        paths.append(path)
        responses = jobs if "/actions/runs/" in path else annotations
        try:
            return next(responses)
        except StopIteration as error:
            raise OSError("no response in fuzz input") from error

    output = io.BytesIO()
    stream = io.TextIOWrapper(
        output, encoding="utf-8", errors="strict", write_through=True
    )
    error_output = io.StringIO()
    status = failed_jobs.main(ENV, fetch, stream, error_output)
    stream.flush()
    return Observation(status, output.getvalue(), error_output.getvalue(), paths)


def _reference_clean(text: object, limit: int) -> str:
    """Independently derive one clean value for the modeled simple case."""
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
    value = " ".join(filtered.split())
    return value[: limit - 3].rstrip() + "..." if len(value) > limit else value


def _modeled_output(payload: object) -> tuple[bytes, list[str]] | None:
    """Model output and requests for a single valid job and annotation."""
    if not isinstance(payload, dict):
        return None
    response = cast("Mapping[str, object]", payload)
    jobs = response.get("jobs")
    annotations = response.get("annotations")
    if not isinstance(jobs, list) or not isinstance(annotations, list):
        return None
    job_responses = cast("list[object]", jobs)
    annotation_responses = cast("list[object]", annotations)
    if len(job_responses) != 1:
        return None
    listing = job_responses[0]
    if not isinstance(listing, dict):
        return None
    listing_data = cast("Mapping[str, object]", listing)
    listed_jobs = listing_data.get("jobs")
    if not isinstance(listed_jobs, list):
        return None
    job_entries = cast("list[object]", listed_jobs)
    if len(job_entries) != 1:
        return None
    job = job_entries[0]
    if not isinstance(job, dict):
        return None
    job_data = cast("Mapping[str, object]", job)
    if job_data.get("conclusion") != "failure":
        return None
    job_id = job_data.get("id")
    if isinstance(job_id, bool) or not NUMBER.fullmatch(str(job_id)):
        return None
    annotation_pages = annotation_responses
    if len(annotation_pages) != 1 or not isinstance(annotation_pages[0], list):
        return None
    entries = cast("list[object]", annotation_pages[0])
    if len(entries) != 1 or not isinstance(entries[0], dict):
        return None
    annotation = cast("Mapping[str, object]", entries[0])
    if annotation.get("annotation_level") != "failure" or not isinstance(
        annotation.get("message"), str
    ):
        return None
    name = _reference_clean(job_data.get("name"), 100) or "unnamed job"
    url = _reference_clean(job_data.get("html_url"), 500)
    suffix = f" ( {url} )" if JOB_URL.match(url) else ""
    message = _reference_clean(annotation.get("message"), 200) or "failed"
    output = f"- {name}: {message}{suffix}\n".encode("utf-8", "strict")
    paths = [
        "/repos/o/r/actions/runs/1/attempts/1/jobs?per_page=100&page=1",
        f"/repos/o/r/check-runs/{job_id}/annotations?per_page=100&page=1",
    ]
    return output, paths


def _modeled_item_count(payload: object) -> int | None:
    """Independently count items for valid, single-page job listings."""
    if not isinstance(payload, dict):
        return None
    response = cast("Mapping[str, object]", payload)
    jobs = response.get("jobs")
    annotations = response.get("annotations")
    if not isinstance(jobs, list) or not isinstance(annotations, list):
        return None
    job_responses = cast("list[object]", jobs)
    annotation_responses = cast("list[object]", annotations)
    if len(job_responses) != 1 or not isinstance(job_responses[0], dict):
        return None
    listing = cast("Mapping[str, object]", job_responses[0])
    listed_jobs = listing.get("jobs")
    if not isinstance(listed_jobs, list):
        return None
    job_entries = cast("list[object]", listed_jobs)
    if len(job_entries) >= 100:
        return None

    failed_jobs = 0
    total = 0
    for job in job_entries:
        if not isinstance(job, dict):
            continue
        job_data = cast("Mapping[str, object]", job)
        conclusion = job_data.get("conclusion")
        if isinstance(conclusion, (list, dict)):
            return None
        if conclusion not in ("failure", "timed_out", "cancelled"):
            continue
        job_id = job_data.get("id")
        if isinstance(job_id, bool) or not isinstance(job_id, (int, str)):
            return None
        if not NUMBER.fullmatch(str(job_id)):
            return None
        if failed_jobs >= len(annotation_responses):
            return None
        annotation_page = annotation_responses[failed_jobs]
        if not isinstance(annotation_page, list):
            return None
        annotation_entries = cast("list[object]", annotation_page)
        if len(annotation_entries) >= 100:
            return None
        failed_jobs += 1
        messages = [
            _reference_clean(annotation.get("message"), 200)
            for entry in annotation_entries
            if isinstance(entry, dict)
            and (annotation := cast("Mapping[str, object]", entry)).get(
                "annotation_level"
            )
            == "failure"
        ]
        messages = [message for message in messages if message]
        specific = [
            message
            for message in messages
            if not re.fullmatch(r"Process completed with exit code \d+\.", message)
        ]
        total += len(specific or messages or ["failed"])
    if failed_jobs != len(annotation_responses):
        return None
    return total


def check_result(payload: object, result: Observation) -> None:
    """Check the fail-safe, request, output-shape and modeled-content contract."""
    if result.status != 0:
        raise AssertionError("main() did not return success")
    counts: dict[str, int] = {}
    for path in result.paths:
        if any(
            character.isspace() or unicodedata.category(character) in {"Cc", "Cf"}
            for character in path
        ):
            raise AssertionError("an API request path contains whitespace or controls")
        endpoint = path.split("?", 1)[0]
        if path.endswith("&page=1"):
            counts[endpoint] = 0
        counts[endpoint] = counts.get(endpoint, 0) + 1
        if counts[endpoint] > MAX_PAGES:
            raise AssertionError("main() requested more than the page limit")
    expected = _modeled_output(payload)
    expected_count = _modeled_item_count(payload)
    if result.stderr:
        if expected is not None or expected_count is not None:
            raise AssertionError("main() warned for a modeled valid input")
        if result.stdout:
            raise AssertionError("main() emitted partial output with a warning")
        if not result.stderr.endswith("\n") or result.stderr.count("\n") != 1:
            raise AssertionError("main() warning was not one line")
        warning = result.stderr[:-1]
        if not warning.startswith(WARNING):
            raise AssertionError("main() emitted an unexpected warning")
        if any(
            unicodedata.category(character) in {"Cc", "Cf"} for character in warning
        ):
            raise AssertionError("warning output contains control characters")
        return
    text = result.stdout.decode("utf-8", "strict")
    lines: list[str] = []
    if text:
        if not text.endswith("\n"):
            raise AssertionError("output is not line terminated")
        lines = text[:-1].split("\n")
        if len(lines) > MAX_ITEMS + 1 or any(
            not line.startswith("- ") for line in lines
        ):
            raise AssertionError("output item count or prefix is invalid")
        if any(
            unicodedata.category(character) in {"Cc", "Cf"}
            for line in lines
            for character in line
        ):
            raise AssertionError("output contains control or format characters")
        summaries = [
            i
            for i, line in enumerate(lines)
            if re.fullmatch(r"- \.\.\. and [1-9][0-9]* more", line)
        ]
        if summaries and summaries != [len(lines) - 1]:
            raise AssertionError("truncation summary is malformed or misplaced")
        if not summaries and len(lines) > MAX_ITEMS:
            raise AssertionError("output exceeded the item cap")
    if expected_count is not None:
        expected_summary = (
            [f"- ... and {expected_count - MAX_ITEMS} more"]
            if expected_count > MAX_ITEMS
            else []
        )
        actual_summary = [
            line
            for line in lines
            if re.fullmatch(r"- \.\.\. and [1-9][0-9]* more", line)
        ]
        expected_lines = min(expected_count, MAX_ITEMS) + len(expected_summary)
        if len(lines) != expected_lines or actual_summary != expected_summary:
            raise AssertionError(
                "output item count or omitted-item summary is incorrect"
            )
    if expected is not None:
        expected_output, expected_paths = expected
        if result.stderr or result.stdout != expected_output:
            raise AssertionError(
                "main() output differs from the independent modeled result"
            )
        if result.paths != expected_paths:
            raise AssertionError("main() made a different request sequence")


def test_one_input(data: bytes) -> None:
    """Fuzz one JSON response set through main() and its real output path."""
    payload = decode_payload(data)
    if payload is _INVALID:
        return
    check_result(payload, observe(payload))


def arguments_for_fuzzing() -> tuple[
    list[str], tempfile.TemporaryDirectory[str] | None
]:
    """Add the built-in corpus unless libFuzzer was given an input file."""
    corpus = tempfile.TemporaryDirectory(prefix="failed-jobs-main-")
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
        for name in (
            "clean",
            "pages",
            "job_items",
            "collect_items",
            "format_items",
            "main",
        ):
            function = cast("Callable[..., object]", getattr(failed_jobs, name))
            setattr(failed_jobs, name, fuzzer.instrument_func(function))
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
