# Karp-Flatt scalability laboratory

Standard-library-only reference implementations for the four tasks in
`Parallel Computing Practice Tasks.pdf`. The scripts generate authentic
machine-bound telemetry when run; this folder intentionally does not contain
fabricated logs or `RESULTS.txt`.

## Platform and execution

Use CPython on Linux or macOS. The required standard-library `resource`
module is not available in standard Windows Python. Run the scripts from this
directory, in order, and commit each completed task log separately:

```text
python task1_gil.py
python task2_ipc.py
python task3_shm.py
python task4_granularity.py
python verify_lab.py
```

The scripts calibrate the specified single-worker workload unless an explicit
workload size is provided. Calibration runs are not recorded as measured
trials. Full runs are intentionally lengthy and load CPU and memory; run them
only on suitable hardware, and allow each phase to finish before proceeding.

The `--smoke` option executes small workloads for functional checks only.
Smoke records are written under `logs/smoke/` and are rejected by the full
verifier. Use matching arguments when comparing the IPC stencil against the
SharedMemory stencil.

`python smoke_benchmarks.py` runs short functional checks and writes
`logs/smoke_outputs.json`. These are not calibrated worker-scaling trials:
Task 3 uses threaded SharedMemory for its kernel parity check. The output is
explicitly marked as smoke-only and is not assignment submission evidence.

After all four complete logs are committed, capture the verification table:

```text
python3 verify_lab.py | tee RESULTS.txt
```

The verifier requires all expected runs, baseline hash matches, matching
Task 2/3 stencil outputs, and at least 7,000 seconds of recorded benchmark
wall time. It does not create missing telemetry.
