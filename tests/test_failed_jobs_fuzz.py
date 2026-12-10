# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Replay the failed-job fuzz corpora without requiring Atheris."""

from __future__ import annotations

import unittest
from collections.abc import Callable
from typing import cast
from unittest.mock import patch

from tests import fuzz_failed_jobs_clean, fuzz_failed_jobs_main


class FailedJobsFuzzTest(unittest.TestCase):
    """Exercise all harness seeds and prove their oracles reject bad output."""

    def test_clean_seeds_and_negative_control(self) -> None:
        for seed in fuzz_failed_jobs_clean.SEEDS:
            with self.subTest(seed=seed):
                text, limit = fuzz_failed_jobs_clean.decode_case(seed)
                clean = cast(
                    "Callable[[object, int], str]",
                    fuzz_failed_jobs_clean.failed_jobs.clean,
                )
                result = clean(text, limit)
                fuzz_failed_jobs_clean.check_result(text, limit, result)
                expected = fuzz_failed_jobs_clean.reference_clean(text, limit)
                wrong = expected + "!"
                with self.assertRaises(AssertionError):
                    fuzz_failed_jobs_clean.check_result(text, limit, wrong)

    def test_main_seeds_and_negative_control(self) -> None:
        for seed in fuzz_failed_jobs_main.SEEDS:
            with self.subTest(seed_length=len(seed)):
                fuzz_failed_jobs_main.test_one_input(seed)
        payload = fuzz_failed_jobs_main.decode_payload(fuzz_failed_jobs_main.SEEDS[0])
        wrong = fuzz_failed_jobs_main.Observation(
            0,
            b"- Build: forged ( https://github.com/o/r/actions/runs/1/job/7 )\n",
            "",
            [
                "/repos/o/r/actions/runs/1/attempts/1/jobs?per_page=100&page=1",
                "/repos/o/r/check-runs/7/annotations?per_page=100&page=1",
            ],
        )
        with self.assertRaises(AssertionError):
            fuzz_failed_jobs_main.check_result(payload, wrong)
        warning = fuzz_failed_jobs_main.Observation(
            0, b"", fuzz_failed_jobs_main.WARNING + "error\n", []
        )
        with self.assertRaises(AssertionError):
            fuzz_failed_jobs_main.check_result(payload, warning)

    def test_truncation_count_and_empty_listing_negative_controls(self) -> None:
        repeated_item = b"- Build: failed\n"
        eleven_jobs = fuzz_failed_jobs_main.decode_payload(
            b'{"jobs":[{"total_count":11,"jobs":['
            + b'{"id":7,"conclusion":"failure"},' * 10
            + b'{"id":7,"conclusion":"failure"}]}],"annotations":['
            + b"[]," * 10
            + b"[]]}"
        )
        correct_count = fuzz_failed_jobs_main.Observation(
            0, repeated_item * 10 + b"- ... and 1 more\n", "", []
        )
        fuzz_failed_jobs_main.check_result(eleven_jobs, correct_count)
        wrong_count = fuzz_failed_jobs_main.Observation(
            0,
            repeated_item * 10 + b"- ... and 999 more\n",
            "",
            [],
        )
        with self.assertRaises(AssertionError):
            fuzz_failed_jobs_main.check_result(eleven_jobs, wrong_count)

        empty_listing = fuzz_failed_jobs_main.decode_payload(
            b'{"jobs":[{"total_count":0,"jobs":[]}],"annotations":[]}'
        )
        fabricated_summary = fuzz_failed_jobs_main.Observation(
            0, b"- ... and 1 more\n", "", []
        )
        with self.assertRaises(AssertionError):
            fuzz_failed_jobs_main.check_result(empty_listing, fabricated_summary)

    def test_pagination_limit_is_checked_before_a_new_traversal(self) -> None:
        endpoint = "/repos/o/r/check-runs/7/annotations?per_page=100&page="
        paths = [f"{endpoint}{page}" for page in range(1, 12)]
        paths.append(f"{endpoint}1")
        observation = fuzz_failed_jobs_main.Observation(
            0, b"", fuzz_failed_jobs_main.WARNING + "error\n", paths
        )
        with self.assertRaises(AssertionError):
            fuzz_failed_jobs_main.check_result({}, observation)

    def test_artifact_prefix_is_preserved(self) -> None:
        for name, make_arguments in (
            ("clean", fuzz_failed_jobs_clean.arguments_for_fuzzing),
            ("main", fuzz_failed_jobs_main.arguments_for_fuzzing),
        ):
            for args in (["harness"], ["harness", "-artifact_prefix=artifacts/"]):
                with self.subTest(harness=name, args=args):
                    with patch("sys.argv", args):
                        arguments, corpus = make_arguments()
                    try:
                        self.assertEqual(arguments[: len(args)], args)
                        self.assertEqual(
                            [
                                arg
                                for arg in arguments
                                if arg.startswith("-artifact_prefix=")
                            ],
                            args[1:],
                        )
                    finally:
                        if corpus is not None:
                            corpus.cleanup()


if __name__ == "__main__":
    _ = unittest.main()
