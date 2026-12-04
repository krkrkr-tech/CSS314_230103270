import hashlib
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor


WORKERS = (1, 2, 4, 8)
RSS_UNIT = "bytes" if sys.platform == "darwin" else "KiB"


def resource_module():
    try:
        import resource
    except ImportError as exc:
        raise RuntimeError(
            "Telemetry requires Python's standard-library resource module; "
            "run this lab on Linux or macOS."
        ) from exc
    return resource


def resource_snapshot(resource):
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return {
        "user_seconds": usage.ru_utime,
        "system_seconds": usage.ru_stime,
        "max_rss": usage.ru_maxrss,
        "max_rss_unit": RSS_UNIT,
        "voluntary_context_switches": usage.ru_nvcsw,
        "involuntary_context_switches": usage.ru_nivcsw,
    }


def machine_seed():
    uname = getattr(os, "uname", None)
    hostname = uname().nodename if uname else os.environ.get("COMPUTERNAME", "unknown")
    try:
        username = os.getlogin()
    except OSError:
        username = os.environ.get("USER") or os.environ.get("USERNAME") or "unknown"
    return int(
        hashlib.sha256(f"{hostname}:{username}".encode("utf-8")).hexdigest(), 16
    )


def sha256_value(value):
    if isinstance(value, bytes):
        data = value
    else:
        data = json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
    return hashlib.sha256(data).hexdigest()


def append_record(path, record):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as output:
        output.write(json.dumps(record, sort_keys=True) + "\n")


def measure_call(call):
    function, args = call
    resource = resource_module()
    before = resource_snapshot(resource)
    wall_started = time.perf_counter_ns()
    cpu_started = time.process_time_ns()
    output = function(*args)
    cpu_ns = time.process_time_ns() - cpu_started
    wall_ns = time.perf_counter_ns() - wall_started
    after = resource_snapshot(resource)
    metrics = {
        "pid": os.getpid(),
        "wall_ns": wall_ns,
        "process_time_ns": cpu_ns,
        "user_seconds": after["user_seconds"] - before["user_seconds"],
        "system_seconds": after["system_seconds"] - before["system_seconds"],
        "max_rss": after["max_rss"],
        "max_rss_unit": after["max_rss_unit"],
        "voluntary_context_switches": (
            after["voluntary_context_switches"]
            - before["voluntary_context_switches"]
        ),
        "involuntary_context_switches": (
            after["involuntary_context_switches"]
            - before["involuntary_context_switches"]
        ),
    }
    return output, metrics


def executor_for(mode, p):
    if mode == "thread":
        return ThreadPoolExecutor(max_workers=p)
    if mode == "process":
        return ProcessPoolExecutor(max_workers=p)
    raise ValueError(f"Unknown executor mode: {mode}")


def aggregate_worker_metrics(metrics):
    by_pid = {}
    for metric in metrics:
        target = by_pid.setdefault(
            metric["pid"],
            {
                "pid": metric["pid"],
                "wall_ns": 0,
                "process_time_ns": 0,
                "user_seconds": 0.0,
                "system_seconds": 0.0,
                "max_rss": metric["max_rss"],
                "max_rss_unit": metric["max_rss_unit"],
                "voluntary_context_switches": 0,
                "involuntary_context_switches": 0,
            },
        )
        for key in (
            "wall_ns",
            "process_time_ns",
            "user_seconds",
            "system_seconds",
            "voluntary_context_switches",
            "involuntary_context_switches",
        ):
            target[key] += metric[key]
        target["max_rss"] = max(target["max_rss"], metric["max_rss"])
    return list(by_pid.values())


def run_executor(mode, p, calls):
    resource = resource_module()
    parent_before = resource_snapshot(resource)
    process_cpu_before = time.process_time_ns()
    started = time.perf_counter_ns()
    executor = executor_for(mode, p)
    try:
        measured = list(executor.map(measure_call, calls))
    finally:
        executor.shutdown(wait=True)
    elapsed_ns = time.perf_counter_ns() - started
    process_cpu_ns = time.process_time_ns() - process_cpu_before
    outputs = [item[0] for item in measured]
    metrics = aggregate_worker_metrics([item[1] for item in measured])
    return {
        "outputs": outputs,
        "worker_metrics": metrics,
        "worker_pids": sorted({item["pid"] for item in metrics}),
        "elapsed_ns": elapsed_ns,
        "process_time_ns": process_cpu_ns,
        "parent_before": parent_before,
        "resource": resource,
    }


def timing_record(task, mode, p, trial, baseline_seconds, elapsed_ns, output_hash,
                  worker_pids, worker_metrics, parent_before, resource,
                  process_time_ns,
                  smoke=False, **extra):
    parent_after = resource_snapshot(resource)
    total = elapsed_ns / 1_000_000_000
    if p == 1:
        speedup = 1.0
        efficiency = 1.0
        karp_flatt = 0.0
    else:
        speedup = baseline_seconds / total
        efficiency = speedup / p
        karp_flatt = (1.0 / speedup - 1.0 / p) / (1.0 - 1.0 / p)
    return {
        "task": task,
        "mode": mode,
        "p": p,
        "trial": trial,
        "timestamp_ns": time.time_ns(),
        "pid": os.getpid(),
        "worker_pids": worker_pids,
        "wall_ns": elapsed_ns,
        "wall_seconds": total,
        "process_time_ns": process_time_ns,
        "process_metrics": {
            key: parent_after[key] - parent_before[key]
            for key in (
                "user_seconds",
                "system_seconds",
                "voluntary_context_switches",
                "involuntary_context_switches",
            )
        } | {
            "max_rss": parent_after["max_rss"],
            "max_rss_unit": parent_after["max_rss_unit"],
        },
        "worker_metrics": worker_metrics,
        "output_sha256": output_hash,
        "T1_seconds": baseline_seconds,
        "Tp_seconds": total,
        "speedup": speedup,
        "efficiency": efficiency,
        "karp_flatt": karp_flatt,
        "smoke": smoke,
        **extra,
    }


def read_lines(path):
    records = []
    with open(path, encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise RuntimeError(
                    f"Malformed JSON at {path}:{line_number}: {exc}"
                ) from exc
    return records
