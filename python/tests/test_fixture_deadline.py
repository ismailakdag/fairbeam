"""Exercise the opt-in CLI boundaries without starting a field solve."""
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests import fixture_deadline as runner


class AcquisitionTests(unittest.TestCase):
    def test_sheet_acquisitions_are_supervised_in_both_argument_orders(self):
        from tests import (sheet_impedance_fixture, sheet_impedance_line_fixture,
                           stripline_corner_fixture)
        digest = ["--expected-sha256", "a" * 64]
        with tempfile.TemporaryDirectory() as directory:
            for module, action, options in (
                    (stripline_corner_fixture, "run", ["--profile", "enabled"]),
                    (sheet_impedance_fixture, "acquire", [*digest, "--source", directory]),
                    (sheet_impedance_line_fixture, "acquire", digest)):
                options = ["--out", directory, *options]
                for argv in ([action, *options], [*options, action]):
                    with self.subTest(module=module.__name__, argv=argv), \
                            patch.object(sys, "argv", ["fixture", *argv]), \
                            patch.object(runner, "launch") as launch, \
                            patch.object(module, "acquire") as acquire:
                        module.main(supervise=True)
                        launch.assert_called_once_with(module.__name__)
                        acquire.assert_not_called()

    def test_rejects_invalid_or_extended_deadlines_before_spawn(self):
        with patch.object(runner, "popen_group") as spawn:
            for seconds in (0, -1, 1800.01, 3600, 21600, float("inf"), float("nan")):
                with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                    runner.launch("tests.double_stub_absorber_fixture", case_seconds=seconds)
            spawn.assert_not_called()

    def test_all_native_commands_use_one_supervisor(self):
        from tests import (double_stub_local_fixture, lmatch_single_edge_fixture,
                           rectangular_bulk_copper_fixture, shunt_stub_twoport_fixture)
        for module in (double_stub_local_fixture, lmatch_single_edge_fixture,
                       rectangular_bulk_copper_fixture, shunt_stub_twoport_fixture):
            args = ["fixture", "run", "--out", "unused"]
            if module is rectangular_bulk_copper_fixture:
                args.extend(["--mode", "1", "--walls", "pec"])
            with self.subTest(module=module.__name__), patch.object(sys, "argv", args), \
                    patch.object(runner, "launch") as launch:
                module.main(supervise=True)
                kwargs = {"split_cuda": True} if module is lmatch_single_edge_fixture else {}
                launch.assert_called_once_with(module.__name__, **kwargs)

    def test_worker_environment_and_no_retry_on_failure(self):
        for platform, override, split, expected in (
                ("win32", None, True, "0"), ("win32", "1", True, "1"),
                ("win32", None, False, None), ("linux", None, True, None)):
            with self.subTest(platform=platform, override=override, split=split), \
                    patch.object(runner, "os") as worker_os, patch.object(sys, "platform", platform), \
                    patch.object(runner, "popen_group") as spawn, patch.object(runner, "release_group") as release:
                worker_os.environ = {runner.CUDA_STEP: override} if override else {}
                spawn.return_value.wait.return_value = 7
                with self.assertRaises(SystemExit) as error:
                    runner.launch("tests.lmatch_single_edge_fixture", split_cuda=split)
                self.assertEqual(error.exception.code, 7)
                spawn.assert_called_once()
                self.assertEqual(spawn.call_args.kwargs["env"].get(runner.CUDA_STEP), expected)
                self.assertEqual(worker_os.environ.get(runner.CUDA_STEP), override)
                release.assert_called_once_with(spawn.return_value)

    def test_suspend_terminates_only_owned_group(self):
        with patch.object(runner, "popen_group") as spawn, patch.object(runner, "time") as clock, \
                patch.object(runner, "terminate_group") as stop, patch.object(runner, "release_group") as release:
            proc = spawn.return_value
            proc.poll.return_value = None
            proc.wait.side_effect = [subprocess.TimeoutExpired("fixture", 1), 1]
            clock.monotonic.return_value = 0
            clock.time.side_effect = [0, 1, 1801]
            with self.assertRaises(TimeoutError):
                runner.launch("tests.shunt_stub_twoport_fixture")
            stop.assert_called_once_with(proc.pid, grace=0, job=proc.win_job)
            release.assert_called_once_with(proc)

    def test_explicit_acquisition_deadline(self):
        with patch.object(runner, "popen_group") as spawn, patch.object(runner, "time") as clock, \
                patch.object(runner, "terminate_group") as stop, patch.object(runner, "release_group") as release:
            proc = spawn.return_value
            proc.poll.return_value = None
            proc.wait.side_effect = [subprocess.TimeoutExpired("fixture", 1), 1]
            clock.monotonic.return_value = 0
            clock.time.side_effect = [0, 1, 11]
            with self.assertRaisesRegex(TimeoutError, "10-second"):
                runner.launch("tests.double_stub_absorber_fixture", case_seconds=10)
            stop.assert_called_once_with(proc.pid, grace=0, job=proc.win_job)
            release.assert_called_once_with(proc)
