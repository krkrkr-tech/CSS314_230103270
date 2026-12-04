import json
import os
import sys


EXPECTED_COUNTS = {"task1": 12, "task2": 8, "task3": 8, "task4": 8}
REQUIRED_SECONDS = 5700


def load_records(task):
    path = os.path.join("logs", task + ".jsonl")
    if not os.path.isfile(path):
        raise RuntimeError(f"Missing telemetry log: {path}")
    records = []
    with open(path, encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise RuntimeError(
                    f"Invalid JSON in {path}:{line_number}: {exc}"
                ) from exc
            records.append(record)
    return records


def validate_record(record, task):
    if record.get("task") != task:
        raise RuntimeError(f"Unexpected task field in {task} telemetry.")
    if record.get("smoke"):
        raise RuntimeError(f"Smoke-test data cannot verify {task}.")
    if not record.get("pid") or not record.get("worker_pids"):
        raise RuntimeError(f"Missing process IDs in {task} telemetry.")
    phases = record.get("phase_timings", {})
    required = ("Tsetup_ns", "Tparallel_ns", "Treduce_ns", "Tp_ns")
    if any(not isinstance(phases.get(key), (int, float)) for key in required):
        raise RuntimeError(f"Missing phase timings in {task} telemetry.")
    if phases["Tp_ns"] != sum(
        phases[key] for key in ("Tsetup_ns", "Tparallel_ns", "Treduce_ns")
    ):
        raise RuntimeError(f"Inconsistent total phase timing in {task} telemetry.")
    if phases["Tp_ns"] <= 0:
        raise RuntimeError(f"Non-positive runtime in {task} telemetry.")
    for process_metrics in (
        [record.get("parent_metrics", {})] + record.get("worker_metrics", [])
    ):
        required_metrics = (
            "user_seconds",
            "system_seconds",
            "max_rss",
            "max_rss_unit",
            "voluntary_context_switches",
            "involuntary_context_switches",
        )
        if any(key not in process_metrics for key in required_metrics):
            raise RuntimeError(f"Incomplete resource metrics in {task} telemetry.")
    for metric in ("alpha_p", "Eweak", "Sscaled"):
        if not isinstance(record.get(metric), (int, float)):
            raise RuntimeError(f"Missing {metric} in {task} telemetry.")
    if not record.get("output_sha256"):
        raise RuntimeError(f"Missing output hash in {task} telemetry.")
    digest = record["output_sha256"]
    if (
        len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest)
    ):
        raise RuntimeError(f"Invalid SHA-256 digest in {task} telemetry.")


def main():
    records = {}
    for task, expected in EXPECTED_COUNTS.items():
        task_records = load_records(task)
        if len(task_records) != expected:
            raise RuntimeError(
                f"{task} has {len(task_records)} records; expected {expected}."
            )
        for record in task_records:
            validate_record(record, task)
        if {record["p"] for record in task_records} != {1, 2, 4, 8}:
            raise RuntimeError(f"{task} does not cover p = 1, 2, 4, 8.")
        timestamps = [record["timestamp_ns"] for record in task_records]
        if timestamps != sorted(timestamps):
            raise RuntimeError(f"{task} records are not chronological.")
        records[task] = task_records

    task4 = {}
    for record in records["task4"]:
        if record.get("mode") not in ("ipc", "shared_memory"):
            raise RuntimeError("Unknown Task 4 communication mode.")
        task4.setdefault(record["p"], {})[record.get("mode")] = record[
            "output_sha256"
        ]
    for p, modes in task4.items():
        if set(modes) != {"ipc", "shared_memory"}:
            raise RuntimeError(f"Missing a Task 4 communication mode at p={p}.")
        if modes.get("ipc") != modes.get("shared_memory"):
            raise RuntimeError(f"Task 4 hashes differ at p={p}.")

    total_seconds = sum(
        record["phase_timings"]["Tp_ns"] / 1_000_000_000
        for task_records in records.values()
        for record in task_records
    )
    if total_seconds < REQUIRED_SECONDS:
        raise RuntimeError(
            f"Recorded runtime is {total_seconds:.1f}s; "
            f"{REQUIRED_SECONDS}s is required."
        )

    print("Gustafson weak-scaling results")
    print(
        f"{'Task':<8}{'Mode':<16}{'p':>4}{'W/W1':>10}"
        f"{'Tp (s)':>12}{'alpha':>10}{'Eweak':>10}{'Sscaled':>11}"
    )
    for task in ("task1", "task2", "task3", "task4"):
        for record in records[task]:
            mode = record.get("mode", "-")
            print(
                f"{task:<8}{mode:<16}{record['p']:>4}"
                f"{record['W_over_W1']:>10.2f}"
                f"{record['Tp_seconds']:>12.3f}"
                f"{record['alpha_p']:>10.4f}"
                f"{record['Eweak']:>10.4f}"
                f"{record['Sscaled']:>11.4f}"
            )
    print(f"\nRecorded runtime: {total_seconds:.1f}s")
    print("Verification: PASS")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, KeyError, TypeError, ValueError) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        sys.exit(1)
