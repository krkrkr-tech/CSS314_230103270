# Gustafson weak-scaling laboratory

This folder contains reference implementations for the four workloads in
`Gustafson Scaling Practice Tasks.pdf`. It deliberately does not include
full submission telemetry logs or `RESULTS.txt`: those must be produced by
running the benchmarks on the submitting machine. A separate, clearly marked
kernel smoke output is provided for functional checks only. The assignment
requires machine-bound measurements, a minimum 5,700 seconds of recorded
execution, and chronological commits; synthetic or shortened results are not
valid evidence.

## Requirements

- CPython on Linux or macOS with the standard-library `resource` module.
- Run the full suite on a machine whose CPU and memory are safe to load for
  extended periods. Windows' standard library does not provide `resource`, so
  use Linux/macOS (or a suitable Linux environment) for the required telemetry.
- Do not use the `--smoke` mode for submission evidence; it exists only for
  short functional checks.

## Files and commands

- `task1_mc.py`: calibrated deterministic Monte Carlo path-integral workload;
  3 trials for each worker count.
- `task2_membw.py`: private `array('Q')` pseudo-random-stride streaming
  workload; 2 trials for each worker count.
- `task3_serial_dom.py`: parallel SHA-256 candidate generation and local
  filtering followed by a centralized deduplicate/sort phase; 2 trials for
  each worker count.
- `task4_nbody_weak.py`: N-body weak scaling with both Pool/IPC and
  SharedMemory/Barrier exchange; compares final-state hashes.
- `verify_gustafson.py`: checks logs, durations, Task 4 hash agreement, and
  prints the requested summary.

Run each task in order from this folder. Each script appends genuine run
records to `logs/taskN.jsonl`; commit the task's log immediately after its
final trial. Do not combine the four log commits into one.

```text
python task1_mc.py
python task2_membw.py
python task3_serial_dom.py
python task4_nbody_weak.py
python verify_gustafson.py
```

Capture the verifier output as `RESULTS.txt` after the full run:

```text
python3 verify_gustafson.py | tee RESULTS.txt
```

For code-path checks only, `python taskN.py --smoke` uses small workloads,
fewer worker counts, and one trial. Smoke records are marked and cannot pass
the full-duration verification.

The base workload is calibrated automatically by each task against its
specified single-worker target. Calibration is intentionally not counted as
one of the recorded experimental trials.

`python smoke_benchmarks.py` runs short kernel checks and writes
`logs/smoke_outputs.json`. These are not calibrated worker-scaling trials;
Task 4 checks the kernel with threaded SharedMemory, not process-level IPC.
The output is explicitly labeled smoke data, omits kernel resource telemetry,
and is not accepted as assignment evidence or as a substitute for the
full-duration run.
