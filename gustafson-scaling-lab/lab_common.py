import hashlib
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor


WORKERS = (1, 2, 4, 8)
RSS_UNIT = "bytes" if sys.platform == "darwin" else "KiB"


def _resource():
    try:
        import resource
    except ImportError as exc:
        raise RuntimeError(
            "This benchmark requires the standard-library resource module; "
            "run it on Linux or macOS."
        ) from exc
    return resource


def machine_seed(worker_id, task_name):
    uname = getattr(os, "uname", None)
    if uname is not None:
        node = uname().nodename
    else:
        node = os.environ.get("COMPUTERNAME", "unknown")
    try:
        login = os.getlogin()
    except OSError:
        login = os.environ.get("USER") or os.environ.get("USERNAME") or "unknown"
    value = f"{node}:{login}:{task_name}:{worker_id}"
    return int(hashlib.sha256(value.encode("utf-8")).hexdigest(), 16)


def _usage(resource):
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return {
        "user_seconds": usage.ru_utime,
        "system_seconds": usage.ru_stime,
        "max_rss": usage.ru_maxrss,
        "max_rss_unit": RSS_UNIT,
        "voluntary_context_switches": usage.ru_nvcsw,
        "involuntary_context_switches": usage.ru_nivcsw,
    }


def _measured_worker(call):
    function, args = call
    resource = _resource()
    before = _usage(resource)
    started = time.perf_counter_ns()
    result = function(*args)
    elapsed_ns = time.perf_counter_ns() - started
    after = _usage(resource)
    return result, {
        "pid": os.getpid(),
        "wall_ns": elapsed_ns,
        "user_seconds": after["user_seconds"] - before["user_seconds"],
        "system_seconds": after["system_seconds"] - before["system_seconds"],
        "max_rss": after["max_rss"],
        "max_rss_unit": RSS_UNIT,
        "voluntary_context_switches": (
            after["voluntary_context_switches"]
            - before["voluntary_context_switches"]
        ),
        "involuntary_context_switches": (
            after["involuntary_context_switches"]
            - before["involuntary_context_switches"]
        ),
    }


def run_trial(function, worker_args, reduce_function):
    resource = _resource()
    parent_before = _usage(resource)
    setup_started = time.perf_counter_ns()
    executor = ProcessPoolExecutor(max_workers=len(worker_args))
    setup_ns = time.perf_counter_ns() - setup_started

    parallel_started = time.perf_counter_ns()
    try:
        measured = list(
            executor.map(
                _measured_worker,
                [(function, args) for args in worker_args],
            )
        )
    finally:
        executor.shutdown(wait=True)
    parallel_ns = time.perf_counter_ns() - parallel_started

    reduce_started = time.perf_counter_ns()
    outputs = [item[0] for item in measured]
    output_hash = reduce_function(outputs)
    reduce_ns = time.perf_counter_ns() - reduce_started
    parent_after = _usage(resource)

    phases = {
        "Tsetup_ns": setup_ns,
        "Tparallel_ns": parallel_ns,
        "Treduce_ns": reduce_ns,
    }
    phases["Tp_ns"] = sum(phases.values())
    return {
        "output_sha256": output_hash,
        "worker_metrics": [item[1] for item in measured],
        "worker_pids": [item[1]["pid"] for item in measured],
        "phase_timings": phases,
        "parent_metrics": {
            "user_seconds": parent_after["user_seconds"]
            - parent_before["user_seconds"],
            "system_seconds": parent_after["system_seconds"]
            - parent_before["system_seconds"],
            "max_rss": parent_after["max_rss"],
            "max_rss_unit": RSS_UNIT,
            "voluntary_context_switches": (
                parent_after["voluntary_context_switches"]
                - parent_before["voluntary_context_switches"]
            ),
            "involuntary_context_switches": (
                parent_after["involuntary_context_switches"]
                - parent_before["involuntary_context_switches"]
            ),
        },
        "outputs": outputs,
    }


def digest_json(value):
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def derive_metrics(result, p, work_ratio, baseline_seconds, smoke):
    phases = result["phase_timings"]
    total = phases["Tp_ns"]
    alpha = (phases["Tsetup_ns"] + phases["Treduce_ns"]) / total
    elapsed = total / 1_000_000_000
    return {
        "p": p,
        "W_over_W1": work_ratio,
        "Tp_seconds": elapsed,
        "alpha_p": alpha,
        "Eweak": baseline_seconds / elapsed,
        "Sscaled": p - alpha * (p - 1),
        "smoke": smoke,
    }


def append_jsonl(path, record):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as output:
        output.write(json.dumps(record, sort_keys=True) + "\n")


def calibrate(function, initial_work, target_seconds, task_name):
    work = max(1, int(initial_work))
    for _ in range(8):
        seed = machine_seed(0, task_name)
        trial = run_trial(
            function,
            [(seed, work)],
            lambda outputs: "calibration",
        )
        elapsed = trial["worker_metrics"][0]["wall_ns"] / 1_000_000_000
        if target_seconds * 0.9 <= elapsed <= target_seconds * 1.1:
            return work
        ratio = target_seconds / max(elapsed, 0.001)
        ratio = min(5.0, max(0.2, ratio))
        work = max(1, int(work * ratio))
    raise RuntimeError(
        f"Could not calibrate {task_name} within 10% of "
        f"{target_seconds:.0f} seconds; last workload was {work}."
    )


def build_record(task, trial_number, p, work_ratio, result, baseline, smoke):
    return {
        "task": task,
        "trial": trial_number,
        "timestamp_ns": time.time_ns(),
        "pid": os.getpid(),
        "worker_pids": result["worker_pids"],
        "parent_metrics": result["parent_metrics"],
        "worker_metrics": result["worker_metrics"],
        "phase_timings": result["phase_timings"],
        "output_sha256": result["output_sha256"],
        **derive_metrics(result, p, work_ratio, baseline, smoke),
    }
