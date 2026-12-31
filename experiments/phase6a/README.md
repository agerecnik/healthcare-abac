# Phase 6 concurrency measurements

These CSV files preserve the original measurements on the development laptop.

- [Phase 6A](measurements.csv) compared a fair mutex and a shared read lock with the same 12 admission slots.
- [Phase 6B](phase6b.csv) used four read slots and eight exclusive slots. The rows cover the initial run, two runs after the interruption fix and two diagnostic repeats. Completion rates and latency include all responses, including 403 and 503.

Each row describes one measurement window. `start_ms` is Unix time in milliseconds. Heap, connection and worker peaks are sampled values. CPU time includes background work in the HAPI process.

See [PROGRESS.md](../../PROGRESS.md#h4-phase-6a) for the methods, results and limitations. The [isolated diagnostic tools](../refusals/README.md) can replay the Phase 6B workload and trace authorization decisions. The original sampler and experimental lock variants have been retired.
