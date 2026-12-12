"""Test host telemetry parsing and demand-driven background collection."""
from contextlib import contextmanager
from itertools import count
from types import SimpleNamespace
from pathlib import Path
from threading import Event
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from compute_metrics import _container_percent, _remote_values
from compute_metrics import ComputeMetrics, _cpu_percent, _engine_percent, _nvidia_percent, _probe, _proc_cpu


class ComputeMetricsTests(unittest.TestCase):
    def test_linux_cpu_includes_irq_but_does_not_double_count_guest(self):
        first = _proc_cpu("cpu 10 20 30 40 5 1 2 3 6 7")
        second = _proc_cpu("cpu 20 30 40 70 15 1 2 3 9 11")
        self.assertEqual(first, (111, 45))
        self.assertEqual(second, (181, 85))
        self.assertEqual(_cpu_percent(first, second), 42.9)
        self.assertIsNone(_proc_cpu("cpu0 10 20 30 40"))
        self.assertIsNone(_cpu_percent(second, first))
        self.assertIsNone(_cpu_percent(first, first))
        self.assertIsNone(_cpu_percent((100, 0), (110, 12)))

    def test_instance_quota_uses_assigned_cores(self):
        self.assertEqual(_container_percent((1, 10, 12), (3, 16, 12)), 25)
        self.assertEqual(_container_percent((1, 10, 12), (2, 23, 12)), 100)
        self.assertIsNone(_container_percent((1, 10, 12), (3, 16, 8)))
        self.assertIsNone(_container_percent(None, (3, 16, 8)))

    def test_remote_frames_only_accept_bounded_numbers(self):
        empty = dict(cpuPercent=None, gpuPercent=None, cpuCores=None)
        with self.assertRaises(ValueError):
            _remote_values({})
        for value in (101, -1, True, "25", float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                _remote_values(dict(empty, gpuPercent=value))
        self.assertIsNone(_remote_values(empty)["gpuSampledAt"])
        self.assertEqual(_remote_values(dict(empty, cpuPercent=0))["cpuPercent"], 0)

    def test_remote_reader_is_reused_then_released_without_local_fallback(self):
        closed = Event()
        reads = []

        @contextmanager
        def reader(cancelled):
            def sample():
                reads.append(1)
                return dict(cpuPercent=8, cpuCores=12, gpuPercent=96, password="private")
            try:
                yield sample
            finally:
                closed.set()

        remote = SimpleNamespace(metrics_reader=reader, address=SimpleNamespace(host="instance", port=22))
        monitor = ComputeMetrics(remote=remote, run_id="first", cpu=lambda: self.fail("local probe"),
                                 interval=.01, idle_timeout=.1)
        self.addCleanup(monitor.close)
        self.assertEqual(monitor.snapshot()["scope"], "remote-host")
        deadline = time.monotonic() + 2
        while len(reads) < 2 and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(closed.is_set())
        sample = monitor.snapshot()
        self.assertEqual((sample["host"], sample["runId"]), ("instance:22", "first"))
        self.assertEqual((sample["cpuPercent"], sample["gpuPercent"], sample["cpuCores"]), (8, 96, 12))
        self.assertNotIn("private", str(sample))
        self.assertTrue(closed.wait(1))

    def test_disconnect_clears_values_and_keeps_remote_scope(self):
        @contextmanager
        def broken(cancelled):
            def read():
                raise OSError("private connection information")
            yield read
        monitor = ComputeMetrics(remote=SimpleNamespace(metrics_reader=broken))
        self.addCleanup(monitor.close)
        deadline = time.monotonic() + 2
        while not (state := monitor.snapshot())["failed"] and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(state["failed"])
        self.assertEqual(state["scope"], "remote-host")
        self.assertIsNone(state["gpuPercent"])
        self.assertIsNone(state["cpuPercent"])
        self.assertNotIn("private", str(state))

    def test_windows_engine_sums_processes_by_physical_engine(self):
        output = [
            ("pid_4_luid_0x0001_0x0210_phys_1_eng_3_engtype_3D", 13),
            ("pid_12_luid_0x0001_0x0210_phys_1_eng_3_engtype_3D", 22),
            ("pid_4_luid_0x0001_0x0210_phys_1_eng_6_engtype_Copy", 4),
            ("pid_12_luid_0x0001_0x0210_phys_2_eng_3_engtype_3D", 12),
            ("pid_12_luid_0x0001_0x0211_phys_1_eng_3_engtype_3D", 20),
            ("pid_12_luid_0x0001_0x0211_phys_1_eng_1_engtype_Compute", 913),
            ("invalid instance", 100),
        ]
        self.assertEqual(_engine_percent(output), 35)
        self.assertEqual(_engine_percent([("pid_3_luid_0x0_0x1_phys_0_eng_1_engtype_Copy", 0)]), 0)
        self.assertIsNone(_engine_percent([("junk", 73)]))
        self.assertIsNone(_engine_percent([]))

    def test_nvidia_reads_busiest_reported_device(self):
        self.assertEqual(_nvidia_percent("[Not Supported]\n0\n89\n1000\n"), 89)
        self.assertEqual(_nvidia_percent("0\n"), 0)
        self.assertIsNone(_nvidia_percent("N/A"))

    def test_probe_timeouts_do_not_surface_fake_zero(self):
        with patch("compute_metrics.subprocess.run", side_effect=subprocess.TimeoutExpired("tool", 2.5)) as run:
            self.assertEqual(_probe(["tool"]), "")
            self.assertEqual(run.call_args.kwargs["timeout"], 2.5)

    def test_lazy_sampling_stops_when_no_longer_requested_and_restarts(self):
        simulated = count()
        sampled = Event()

        def cpu():
            tick = next(simulated)
            return tick * 100, tick * 70

        def gpu():
            sampled.set()
            return 42, "windows-gpu-engine"

        metrics = ComputeMetrics(cpu=cpu, gpu=gpu, interval=.01, gpu_interval=.03, idle_timeout=.10)
        self.addCleanup(metrics.close)
        self.assertIsNone(metrics._worker)
        self.assertIsNone(metrics.snapshot()["cpuPercent"])
        self.assertTrue(sampled.wait(1))
        deadline = time.monotonic() + 1
        state = metrics.snapshot()
        while state["gpuPercent"] is None and time.monotonic() < deadline:
            time.sleep(.005)
            state = metrics.snapshot()
        self.assertEqual((state["cpuPercent"], state["gpuPercent"], state["gpuScope"]),
                         (30.0, 42, "busiest-engine"))
        self.assertEqual(state["scope"], "local-host")
        self.assertIsNotNone(state["sampledAt"])
        deadline = time.monotonic() + 1
        while metrics._worker is not None and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertIsNone(metrics._worker)
        self.assertIsNone(metrics.snapshot()["sampledAt"])
        metrics.close()
        self.assertIsNone(metrics._worker)
        self.assertIsNone(metrics.snapshot()["sampledAt"])


if __name__ == "__main__":
    unittest.main()
