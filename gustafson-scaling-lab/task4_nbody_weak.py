import argparse
import array
import hashlib
import math
import multiprocessing
import os
import random
import time
from multiprocessing import shared_memory

from lab_common import (
    WORKERS,
    _resource,
    _usage,
    RSS_UNIT,
    append_jsonl,
    build_record,
    derive_metrics,
    machine_seed,
)


STEPS = 25
DT = 0.001


def initial_state(seed, particles):
    rng = random.Random(seed)
    state = array.array("d")
    for _ in range(particles):
        state.extend(
            (
                rng.uniform(-1.0, 1.0),
                rng.uniform(-1.0, 1.0),
                rng.uniform(-1.0, 1.0),
                0.0,
                0.0,
                0.0,
            )
        )
    return state


def _advance_chunk(start, end, state):
    particles = len(state) // 6
    result = array.array("d")
    for i in range(start, end):
        offset = 6 * i
        x, y, z, vx, vy, vz = state[offset : offset + 6]
        ax = ay = az = 0.0
        for j in range(particles):
            other = 6 * j
            dx = state[other] - x
            dy = state[other + 1] - y
            dz = state[other + 2] - z
            distance2 = dx * dx + dy * dy + dz * dz + 1e-12
            scale = 1.0 / (distance2 * math.sqrt(distance2))
            ax += dx * scale
            ay += dy * scale
            az += dz * scale
        vx += ax * DT
        vy += ay * DT
        vz += az * DT
        result.extend((x + vx * DT, y + vy * DT, z + vz * DT, vx, vy, vz))
    return result


def _ipc_chunk(job):
    start, end, state = job
    resource = _resource()
    before = _usage(resource)
    started = time.perf_counter_ns()
    values = _advance_chunk(start, end, state)
    elapsed = time.perf_counter_ns() - started
    after = _usage(resource)
    metrics = {
        "pid": os.getpid(),
        "wall_ns": elapsed,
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
    return start, values, metrics


def _aggregate_metrics(metrics):
    by_pid = {}
    for item in metrics:
        target = by_pid.setdefault(
            item["pid"],
            {
                "pid": item["pid"],
                "wall_ns": 0,
                "user_seconds": 0.0,
                "system_seconds": 0.0,
                "max_rss": 0,
                "max_rss_unit": RSS_UNIT,
                "voluntary_context_switches": 0,
                "involuntary_context_switches": 0,
            },
        )
        for key in (
            "wall_ns",
            "user_seconds",
            "system_seconds",
            "voluntary_context_switches",
            "involuntary_context_switches",
        ):
            target[key] += item[key]
        target["max_rss"] = max(target["max_rss"], item["max_rss"])
    return list(by_pid.values())


def run_ipc(seed, particles, p, steps):
    resource = _resource()
    parent_before = _usage(resource)
    setup_started = time.perf_counter_ns()
    state = initial_state(seed, particles)
    context = multiprocessing.get_context("spawn")
    pool = context.Pool(processes=p)
    setup_ns = time.perf_counter_ns() - setup_started

    metrics = []
    parallel_started = time.perf_counter_ns()
    try:
        for _ in range(steps):
            jobs = [
                (
                    particles * worker_id // p,
                    particles * (worker_id + 1) // p,
                    state,
                )
                for worker_id in range(p)
            ]
            chunks = pool.map(_ipc_chunk, jobs, chunksize=1)
            next_state = array.array("d", [0.0]) * len(state)
            for start, values, worker_metrics in chunks:
                first = 6 * start
                next_state[first : first + len(values)] = values
                metrics.append(worker_metrics)
            state = next_state
    except BaseException:
        pool.terminate()
        pool.join()
        raise
    else:
        pool.close()
        pool.join()
    parallel_ns = time.perf_counter_ns() - parallel_started

    reduce_started = time.perf_counter_ns()
    output_hash = hashlib.sha256(state.tobytes()).hexdigest()
    worker_metrics = _aggregate_metrics(metrics)
    reduce_ns = time.perf_counter_ns() - reduce_started
    parent_after = _usage(resource)
    return {
        "output_sha256": output_hash,
        "worker_metrics": worker_metrics,
        "worker_pids": [item["pid"] for item in worker_metrics],
        "phase_timings": {
            "Tsetup_ns": setup_ns,
            "Tparallel_ns": parallel_ns,
            "Treduce_ns": reduce_ns,
            "Tp_ns": setup_ns + parallel_ns + reduce_ns,
        },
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
    }


def _shared_worker(
    worker_id, p, particles, steps, first_name, second_name, barrier, result_queue
):
    resource = _resource()
    first = shared_memory.SharedMemory(name=first_name)
    second = shared_memory.SharedMemory(name=second_name)
    source = memoryview(first.buf).cast("d")
    destination = memoryview(second.buf).cast("d")
    start = particles * worker_id // p
    end = particles * (worker_id + 1) // p
    before = _usage(resource)
    started = time.perf_counter_ns()

    for step in range(steps):
        if step % 2:
            src, dst = destination, source
        else:
            src, dst = source, destination
        for i in range(start, end):
            offset = 6 * i
            x, y, z, vx, vy, vz = src[offset : offset + 6]
            ax = ay = az = 0.0
            for j in range(particles):
                other = 6 * j
                dx = src[other] - x
                dy = src[other + 1] - y
                dz = src[other + 2] - z
                distance2 = dx * dx + dy * dy + dz * dz + 1e-12
                scale = 1.0 / (distance2 * math.sqrt(distance2))
                ax += dx * scale
                ay += dy * scale
                az += dz * scale
            vx += ax * DT
            vy += ay * DT
            vz += az * DT
            dst[offset] = x + vx * DT
            dst[offset + 1] = y + vy * DT
            dst[offset + 2] = z + vz * DT
            dst[offset + 3] = vx
            dst[offset + 4] = vy
            dst[offset + 5] = vz
        barrier.wait(timeout=600)

    elapsed = time.perf_counter_ns() - started
    after = _usage(resource)
    result_queue.put(
        {
            "pid": os.getpid(),
            "wall_ns": elapsed,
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
    )
    del source, destination
    del src, dst
    first.close()
    second.close()


def run_shared(seed, particles, p, steps):
    resource = _resource()
    parent_before = _usage(resource)
    setup_started = time.perf_counter_ns()
    initial = initial_state(seed, particles)
    size = len(initial) * initial.itemsize
    first = shared_memory.SharedMemory(create=True, size=size)
    second = shared_memory.SharedMemory(create=True, size=size)
    first.buf[:size] = initial.tobytes()
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(p)
    result_queue = context.Queue()
    processes = [
        context.Process(
            target=_shared_worker,
            args=(
                worker_id,
                p,
                particles,
                steps,
                first.name,
                second.name,
                barrier,
                result_queue,
            ),
        )
        for worker_id in range(p)
    ]
    setup_ns = time.perf_counter_ns() - setup_started

    parallel_started = time.perf_counter_ns()
    try:
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=600)
        if any(process.is_alive() for process in processes):
            raise RuntimeError("SharedMemory worker exceeded the 600s limit.")
        failures = [
            process.exitcode for process in processes if process.exitcode != 0
        ]
        if failures:
            raise RuntimeError(
                f"SharedMemory worker process failures: {failures}"
            )
        parallel_ns = time.perf_counter_ns() - parallel_started

        reduce_started = time.perf_counter_ns()
        final_memory = second if steps % 2 else first
        output_hash = hashlib.sha256(final_memory.buf[:size]).hexdigest()
        worker_metrics = [result_queue.get() for _ in processes]
        reduce_ns = time.perf_counter_ns() - reduce_started
        parent_after = _usage(resource)
        return {
            "output_sha256": output_hash,
            "worker_metrics": worker_metrics,
            "worker_pids": [item["pid"] for item in worker_metrics],
            "phase_timings": {
                "Tsetup_ns": setup_ns,
                "Tparallel_ns": parallel_ns,
                "Treduce_ns": reduce_ns,
                "Tp_ns": setup_ns + parallel_ns + reduce_ns,
            },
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
        }
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
        for process in processes:
            if process.pid is not None:
                process.join()
        result_queue.close()
        result_queue.join_thread()
        first.close()
        second.close()
        first.unlink()
        second.unlink()


def calibrate_particles(seed, target_seconds):
    particles = 8
    for _ in range(8):
        trial = run_ipc(seed, particles, 1, STEPS)
        elapsed = trial["phase_timings"]["Tparallel_ns"] / 1e9
        if target_seconds * 0.9 <= elapsed <= target_seconds * 1.1:
            return particles
        ratio = min(3.0, max(0.3, math.sqrt(target_seconds / max(elapsed, 0.001))))
        particles = max(2, int(particles * ratio))
    raise RuntimeError("Could not calibrate the N-body particle count.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--particles", type=int)
    args = parser.parse_args()

    workers = (1, 2) if args.smoke else WORKERS
    steps = 2 if args.smoke else STEPS
    seed = machine_seed(0, "task4-nbody")
    base_particles = args.particles
    if base_particles is None:
        base_particles = 8 if args.smoke else calibrate_particles(seed, 175)
    if base_particles <= 0:
        parser.error("--particles must be a positive integer")

    ipc_baseline = None
    for p in workers:
        particles = int(round(math.sqrt(p) * base_particles))
        ipc = run_ipc(seed, particles, p, steps)
        shared = run_shared(seed, particles, p, steps)
        if ipc["output_sha256"] != shared["output_sha256"]:
            raise RuntimeError(
                f"Task 4 output mismatch at p={p}: IPC and SharedMemory differ."
            )
        if p == 1 and ipc_baseline is None:
            ipc_baseline = ipc["phase_timings"]["Tp_ns"] / 1e9

        for mode, result in (("ipc", ipc), ("shared_memory", shared)):
            record = {
                "task": "task4",
                "trial": 1,
                "timestamp_ns": time.time_ns(),
                "pid": os.getpid(),
                "mode": mode,
                "particles": particles,
                "steps": steps,
                "worker_pids": result["worker_pids"],
                "parent_metrics": result["parent_metrics"],
                "worker_metrics": result["worker_metrics"],
                "phase_timings": result["phase_timings"],
                "output_sha256": result["output_sha256"],
                **derive_metrics(
                    result, p, p, ipc_baseline, args.smoke
                ),
            }
            append_jsonl("logs/task4.jsonl", record)
            print(
                f"task4 p={p} mode={mode} "
                f"Tp={record['Tp_seconds']:.3f}s "
                f"sha256={record['output_sha256']}"
            )


if __name__ == "__main__":
    main()
