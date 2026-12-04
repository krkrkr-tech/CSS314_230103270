import argparse
import array
import hashlib
import math

from lab_common import (
    WORKERS,
    append_jsonl,
    build_record,
    calibrate,
    machine_seed,
    run_trial,
)


PASSES = 40
MASK = (1 << 64) - 1


def stream_transform(seed, elements):
    state = seed & MASK

    def values():
        nonlocal state
        for _ in range(elements):
            state = (6364136223846793005 * state + 1442695040888963407) & MASK
            yield state

    buffer = array.array("Q", values())
    for sweep in range(PASSES):
        stride = (state % max(elements, 1)) or 1
        while math.gcd(stride, elements) != 1:
            stride = (stride + 1) % elements or 1
        position = sweep % elements
        for index in range(elements):
            buffer[position] = (
                buffer[position] * 2862933555777941757 + sweep + index
            ) & MASK
            position += stride
            if position >= elements:
                position -= elements
    return hashlib.sha256(buffer.tobytes()).hexdigest()


def reduce_hash(outputs):
    return hashlib.sha256("".join(outputs).encode("ascii")).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--elements", type=int)
    args = parser.parse_args()

    workers = (1, 2) if args.smoke else WORKERS
    trials = 1 if args.smoke else 2
    elements = args.elements
    if elements is None:
        elements = 4_096 if args.smoke else calibrate(
            stream_transform, 16_384, 165, "task2-membw"
        )
    if elements <= 0:
        parser.error("--elements must be a positive integer")
    if array.array("Q").itemsize != 8:
        raise RuntimeError("array('Q') is not 64 bits on this Python platform.")

    baseline = None
    for p in workers:
        for trial_number in range(1, trials + 1):
            worker_args = [
                (machine_seed(worker_id, "task2-membw"), elements)
                for worker_id in range(p)
            ]
            result = run_trial(stream_transform, worker_args, reduce_hash)
            if p == 1 and baseline is None:
                baseline = result["phase_timings"]["Tp_ns"] / 1e9
            record = build_record(
                "task2",
                trial_number,
                p,
                p,
                result,
                baseline,
                args.smoke,
            )
            record.update(
                {
                    "elements_per_worker": elements,
                    "bytes_per_worker": elements * array.array("Q").itemsize,
                    "passes": PASSES,
                }
            )
            append_jsonl("logs/task2.jsonl", record)
            print(
                f"task2 p={p} trial={trial_number} "
                f"Tp={record['Tp_seconds']:.3f}s "
                f"sha256={record['output_sha256']}"
            )


if __name__ == "__main__":
    main()
