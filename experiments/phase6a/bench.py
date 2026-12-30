"""Closed-loop nurse reads, same JVM, counterbalanced lock order and identical work."""
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from statistics import median
from threading import Barrier

from client import fhir, token
from metrics import directory, idle, metrics, mode, report, samples

nurse = token("nancy")
levels = (1, 2, 4, 8)


def group(shared, workers, size):
    if shared is not None:
        mode(shared)
    ready = Barrier(workers + 1, timeout=5)

    def send():
        ready.wait()
        results = []
        for _ in range(size // workers):
            start = time.perf_counter()
            try:
                status, data, _ = fhir(nurse, "/Patient/a")
                if status == 200:
                    row = json.loads(data)
                    if row["resourceType"] != "Patient" or row["id"] != "a":
                        status = "wrong_resource"
                elif status == 503 and (json.loads(data)["resourceType"] != "OperationOutcome" or b"Synthetic" in data):
                    status = "unsafe_response"
            except Exception as error:
                status = type(error).__name__
            results.append((status, (time.perf_counter() - start) * 1000))
        return results

    with ThreadPoolExecutor(workers) as pool:
        futures = [pool.submit(send) for _ in range(workers)]
        offset = metrics.stat().st_size
        before = idle()
        begin = time.time_ns() // 1000000
        start = time.perf_counter()
        ready.wait()
        results = [pair for future in futures for pair in future.result()]
        elapsed = time.perf_counter() - start
        after = idle()
        stats = report([before, *[r for r in samples(offset) if r["ms"] >= begin], after])
    return results, elapsed, stats, begin


def summary(results, seconds):
    values = sorted(ms for status, ms in results)
    failures = dict(Counter(status for status, _ in results if status != 200))
    return dict(n=len(values), seconds=round(seconds, 3), rps=round(len(values) / seconds, 2),
                median=round(median(values), 1), p95=round(values[ceil(.95 * len(values)) - 1], 1),
                errors=failures)


runtime = (directory / "runtime").read_text()
print(runtime)
final = "slots=4 exclusive=8" in runtime
orders = [(None,), (None,)] if final else [(False, True), (True, False)]
for level in levels:
    for shared in orders[0]:
        results, *_ = group(shared, level, 8)
        assert all(status == 200 or final and level == 8 and status == 503 for status, _ in results), results
    print("warm", level)

runs = {}
for order in orders:
    for level in levels:
        for shared in order:
            key = ("final" if final else "shared" if shared else "serial") + str(level)
            results, elapsed, stats, begin = group(shared, level, 24)
            print("window", key, begin, json.dumps({**summary(results, elapsed), **stats}))
            runs.setdefault(key, []).append((results, elapsed, stats))

if final:
    results, elapsed, stats, begin = group(None, 4, 480)
    runs["sustained4"] = [(results, elapsed, stats)]
    print("window sustained4", begin, json.dumps({**summary(results, elapsed), **stats}))

for key, windows in runs.items():
    pairs = [pair for results, _, _ in windows for pair in results]
    duration = sum(t for _, t, _ in windows)
    combined = summary(pairs, duration)
    if combined["errors"]:
        for code in (200, 503):
            subset = [pair for pair in pairs if pair[0] == code]
            if subset:
                print("status", key, code, json.dumps(summary(subset, duration)))
    for column in windows[0][-1]:
        combine = sum if column in ("cpuMs", "calls", "lookups") else max
        combined[column] = combine(row[column] for _, _, row in windows)
    print("combined", key, json.dumps(combined))
    if final:
        assert all(status == 200 or key == "final8" and status == 503 for status, _ in pairs)
        assert combined["readers"] <= 4
        assert combined["lookups"] == 3 * sum(status == 200 for status, _ in pairs)
