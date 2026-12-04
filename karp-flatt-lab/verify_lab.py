import math
import os
import sys

from lab_common import read_lines


EXPECTED_COUNTS = {"task1": 21, "task2": 12, "task3": 12, "task4": 14}
REQUIRED_SECONDS = 7000
TASK_PATHS = {task: os.path.join("logs", task + ".jsonl") for task in EXPECTED_COUNTS}


def fail(message):
    raise RuntimeError(message)


def load_and_validate(task):
    path = TASK_PATHS[task]
    if not os.path.isfile(path):
        fail(f"Missing telemetry log: {path}")
    records = read_lines(path)
    if len(records) != EXPECTED_COUNTS[task]:
        fail(
            f"{path} has {len(records)} trials; "
            f"expected {EXPECTED_COUNTS[task]}."
        )
    for record in records:
        if record.get("task") != task:
            fail(f"Wrong task label in {path}.")
        if record.get("smoke"):
            fail(f"Smoke-test telemetry is not submission evidence: {path}.")
        if not isinstance(record.get("p"), int) or record["p"] < 1:
            fail(f"Invalid worker count in {path}.")
        if not record.get("pid") or not record.get("worker_pids"):
            fail(f"Missing process IDs in {path}.")
        if not isinstance(record.get("wall_ns"), int) or record["wall_ns"] <= 0:
            fail(f"Invalid perf_counter_ns timing in {path}.")
        if not isinstance(record.get("process_time_ns"), int):
            fail(f"Missing process_time_ns timing in {path}.")
        if record.get("wall_seconds") != record["wall_ns"] / 1e9:
            fail(f"Inconsistent wall-clock timing in {path}.")
        metrics = record.get("process_metrics", {})
        worker_metrics = record.get("worker_metrics", [])
        if not worker_metrics:
            fail(f"Missing worker resource telemetry in {path}.")
        metric_pids = {item.get("pid") for item in worker_metrics}
        if None in metric_pids or metric_pids != set(record["worker_pids"]):
            fail(f"Worker PID and resource telemetry disagree in {path}.")
        for item in [metrics] + worker_metrics:
            for key in (
                "user_seconds",
                "system_seconds",
                "max_rss",
                "max_rss_unit",
                "voluntary_context_switches",
                "involuntary_context_switches",
            ):
                if key not in item:
                    fail(f"Missing {key} resource telemetry in {path}.")
        digest = record.get("output_sha256", "")
        if (
            len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
        ):
            fail(f"Invalid SHA-256 output digest in {path}.")
        for key in ("T1_seconds", "Tp_seconds", "speedup", "efficiency", "karp_flatt"):
            if not isinstance(record.get(key), (int, float)):
                fail(f"Missing {key} metric in {path}.")
        if not math.isclose(record["Tp_seconds"], record["wall_seconds"], rel_tol=1e-12):
            fail(f"Inconsistent Tp value in {path}.")
        expected_speedup = record["T1_seconds"] / record["Tp_seconds"]
        if not math.isclose(record["speedup"], expected_speedup, rel_tol=1e-9):
            fail(f"Incorrect speedup value in {path}.")
        expected_efficiency = expected_speedup / record["p"]
        if not math.isclose(record["efficiency"], expected_efficiency, rel_tol=1e-9):
            fail(f"Incorrect efficiency value in {path}.")
        expected_serial = (
            0.0 if record["p"] == 1 else
            (1 / expected_speedup - 1 / record["p"]) / (1 - 1 / record["p"])
        )
        if not math.isclose(record["karp_flatt"], expected_serial, rel_tol=1e-9, abs_tol=1e-12):
            fail(f"Incorrect Karp-Flatt value in {path}.")

    timestamps = [record["timestamp_ns"] for record in records]
    if timestamps != sorted(timestamps):
        fail(f"Records are not chronological in {path}.")
    return records


def verify_task1(records):
    baselines = [
        record for record in records
        if record["mode"] == "baseline" and record["p"] == 1
    ]
    if len(baselines) != 3:
        fail("Task 1 must contain three single-worker baseline trials.")
    baseline_hashes = {record["output_sha256"] for record in baselines}
    if len(baseline_hashes) != 1:
        fail("Task 1 baseline output hashes differ.")
    runs = [record for record in records if record["mode"] in ("thread", "process")]
    expected = {
        (mode, p, trial)
        for mode in ("thread", "process")
        for p in (2, 4, 8)
        for trial in (1, 2, 3)
    }
    actual = {(record["mode"], record["p"], record["trial"]) for record in runs}
    if actual != expected:
        fail("Task 1 is missing executor, worker-count, or repeat combinations.")
    for record in runs:
        if record["output_sha256"] not in baseline_hashes:
            fail(f"Task 1 output hash differs from baseline at p={record['p']}.")


def verify_sweep(task, records, workers=(1, 2, 4, 8), trials=3):
    expected = {(p, trial) for p in workers for trial in range(1, trials + 1)}
    actual = {(record["p"], record["trial"]) for record in records}
    if actual != expected:
        fail(f"{task} does not contain all required worker/trial combinations.")
    baselines = [record for record in records if record["p"] == 1]
    baseline_hashes = {record["output_sha256"] for record in baselines}
    if len(baseline_hashes) != 1:
        fail(f"{task} p=1 baseline output hashes differ.")
    for record in records:
        if record["output_sha256"] not in baseline_hashes:
            fail(f"{task} output hash differs from p=1 baseline.")


def verify_task4(records):
    baselines = [
        record for record in records
        if record["p"] == 1 and record["mode"] == "static"
    ]
    if len(baselines) != 2 or len({record["output_sha256"] for record in baselines}) != 1:
        fail("Task 4 must have two matching p=1 static baselines.")
    expected = {
        (p, mode, trial)
        for p in (4, 8)
        for mode in ("static", "medium", "fine")
        for trial in (1, 2)
    }
    runs = [record for record in records if record["p"] != 1]
    actual = {(record["p"], record["mode"], record["trial"]) for record in runs}
    if actual != expected:
        fail("Task 4 is missing a scheduling-mode, worker-count, or repeat.")
    baseline_hash = baselines[0]["output_sha256"]
    if any(record["output_sha256"] != baseline_hash for record in records):
        fail("Task 4 output hash differs from the single-worker baseline.")


def main():
    records = {
        task: load_and_validate(task)
        for task in EXPECTED_COUNTS
    }
    verify_task1(records["task1"])
    verify_sweep("task2", records["task2"])
    verify_sweep("task3", records["task3"])
    verify_task4(records["task4"])

    task2_sizes = {record["domain_size"] for record in records["task2"]}
    task3_sizes = {record["domain_size"] for record in records["task3"]}
    task2_steps = {record["steps"] for record in records["task2"]}
    task3_steps = {record["steps"] for record in records["task3"]}
    if task2_sizes != task3_sizes or task2_steps != task3_steps:
        fail("Task 2 and Task 3 used different stencil dimensions or steps.")
    task2_hashes = {record["output_sha256"] for record in records["task2"]}
    task3_hashes = {record["output_sha256"] for record in records["task3"]}
    if task2_hashes != task3_hashes:
        fail("Task 2 IPC and Task 3 SharedMemory stencil hashes differ.")

    total_seconds = sum(record["wall_seconds"] for group in records.values() for record in group)
    if total_seconds < REQUIRED_SECONDS:
        fail(
            f"Recorded runtime is {total_seconds:.1f}s; "
            f"{REQUIRED_SECONDS}s is required."
        )

    print("Karp-Flatt scalability results")
    print(
        f"{'Task':<8}{'Mode':<23}{'p':>4}{'T1 (s)':>12}"
        f"{'Tp (s)':>12}{'S(p)':>10}{'E(p)':>10}{'e(p)':>10}"
    )
    for task in ("task1", "task2", "task3", "task4"):
        for record in records[task]:
            print(
                f"{task:<8}{record['mode']:<23}{record['p']:>4}"
                f"{record['T1_seconds']:>12.2f}"
                f"{record['Tp_seconds']:>12.2f}"
                f"{record['speedup']:>10.4f}"
                f"{record['efficiency']:>10.4f}"
                f"{record['karp_flatt']:>10.4f}"
            )
    print(f"\nRecorded wall time: {total_seconds:.1f}s")
    print("Verification: PASS")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, KeyError, TypeError, ValueError) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        sys.exit(1)
