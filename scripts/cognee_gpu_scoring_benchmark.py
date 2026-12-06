#!/usr/bin/env python3
"""Compare Cognee's NumPy local scoring formula with PyTorch CUDA.

The LanceDB source table is opened read-only. Larger test sizes are generated
by tiling real vectors and are explicitly marked synthetic. No Alice/Cognee
configuration or stored data is modified.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import time
from pathlib import Path

import lancedb
import numpy as np
import torch


DEFAULT_DB_PATH = (
    "/srv/alice/cognee/system/databases/"
    "2ae4c601-c2c8-44aa-b4f0-95affdc97024/"
    "02f47c63-1425-5982-bead-2a0042a02b76.lance.db"
)
DEFAULT_TABLE_NAME = "SessionQAVector_text"
DEFAULT_OUTPUT_DIR = Path.home() / "alice-gpu-benchmark" / "results"


def score_rows_cpu(vectors: np.ndarray, queries: np.ndarray) -> np.ndarray:
    """Reproduce Cognee local_scoring.py's float32 cosine-distance formula."""
    # Copies are essential: normalization must not mutate the source arrays.
    query_values = np.array(queries, dtype=np.float32, copy=True)
    vector_values = np.array(vectors, dtype=np.float32, copy=True)

    query_values /= np.linalg.norm(query_values, axis=1, keepdims=True)
    vector_values /= np.linalg.norm(vector_values, axis=1, keepdims=True)

    return 1.0 - query_values @ vector_values.T


def percentile95(values: list[float]) -> float:
    return float(np.percentile(values, 95))


def measure_cpu(
    vectors: np.ndarray, queries: np.ndarray, repetitions: int
) -> tuple[np.ndarray, list[float]]:
    timings: list[float] = []

    # Warm-up is not included in the measured repetitions.
    score_rows_cpu(vectors, queries)

    result = np.empty((len(queries), len(vectors)), dtype=np.float32)
    for _ in range(repetitions):
        start = time.perf_counter()
        result = score_rows_cpu(vectors, queries)
        timings.append((time.perf_counter() - start) * 1000)

    return result, timings


def measure_gpu(
    vectors: np.ndarray, queries: np.ndarray, repetitions: int
) -> tuple[np.ndarray, list[float], list[float], float, float, float, float]:
    """Return scores, CUDA-event times, wall times, transfer and VRAM metrics."""
    torch.cuda.synchronize()
    transfer_start = time.perf_counter()

    gpu_vectors = torch.as_tensor(
        vectors, dtype=torch.float32, device="cuda"
    )
    gpu_queries = torch.as_tensor(
        queries, dtype=torch.float32, device="cuda"
    )

    torch.cuda.synchronize()
    transfer_ms = (time.perf_counter() - transfer_start) * 1000

    def score_on_gpu() -> torch.Tensor:
        normalized_queries = gpu_queries / torch.linalg.vector_norm(
            gpu_queries, dim=1, keepdim=True
        )
        normalized_vectors = gpu_vectors / torch.linalg.vector_norm(
            gpu_vectors, dim=1, keepdim=True
        )
        return 1.0 - normalized_queries @ normalized_vectors.T

    # Warm-up CUDA kernels and library initialization.
    for _ in range(3):
        result = score_on_gpu()
    torch.cuda.synchronize()

    kernel_timings: list[float] = []
    wall_timings: list[float] = []

    for _ in range(repetitions):
        wall_start = time.perf_counter()
        start_event = torch.cuda.Event(enable_timing=True)
        end_event = torch.cuda.Event(enable_timing=True)

        start_event.record()
        result = score_on_gpu()
        end_event.record()
        end_event.synchronize()

        kernel_timings.append(start_event.elapsed_time(end_event))
        wall_timings.append((time.perf_counter() - wall_start) * 1000)

    result_cpu = result.cpu().numpy().copy()

    allocated_mb = torch.cuda.memory_allocated() / (1024 ** 2)
    reserved_mb = torch.cuda.memory_reserved() / (1024 ** 2)
    peak_mb = torch.cuda.max_memory_allocated() / (1024 ** 2)

    del gpu_vectors, gpu_queries, result
    torch.cuda.empty_cache()

    return (
        result_cpu,
        kernel_timings,
        wall_timings,
        transfer_ms,
        allocated_mb,
        reserved_mb,
        peak_mb,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Benchmark Cognee NumPy scoring against PyTorch CUDA."
    )
    parser.add_argument("--db-path", default=DEFAULT_DB_PATH)
    parser.add_argument("--table", default=DEFAULT_TABLE_NAME)
    parser.add_argument("--sizes", default="46,1000,10000,50000")
    parser.add_argument("--queries", type=int, default=8)
    parser.add_argument("--repetitions", type=int, default=20)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()

    try:
        args.sizes = [int(value.strip()) for value in args.sizes.split(",")]
    except ValueError as exc:
        parser.error(f"Invalid --sizes value: {exc}")

    if not args.sizes or any(size <= 0 for size in args.sizes):
        parser.error("--sizes must contain positive integers.")
    if args.queries <= 0:
        parser.error("--queries must be positive.")
    if args.repetitions <= 0:
        parser.error("--repetitions must be positive.")

    return args


def main() -> None:
    args = parse_args()

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available to this PyTorch environment.")

    print("GPU:", torch.cuda.get_device_name(0))
    print("PyTorch:", torch.__version__)
    print("CUDA:", torch.version.cuda)

    # Read-only access: this script never inserts, updates, or deletes rows.
    read_start = time.perf_counter()
    database = lancedb.connect(args.db_path)
    table = database.open_table(args.table)
    arrow_table = table.to_arrow()
    vectors = np.asarray(
        arrow_table.column("vector").to_pylist(), dtype=np.float32
    )
    read_ms = (time.perf_counter() - read_start) * 1000

    if vectors.ndim != 2 or vectors.shape[1] != 768:
        raise ValueError(f"Expected vectors with shape (N, 768), got {vectors.shape}.")
    if len(vectors) == 0:
        raise ValueError("The LanceDB table contains no vectors.")
    if not np.isfinite(vectors).all():
        raise ValueError("The table contains non-finite vector values.")
    if np.any(np.linalg.norm(vectors, axis=1) == 0):
        raise ValueError("The table contains zero-norm vectors.")

    query_count = min(args.queries, len(vectors))
    queries = vectors[:query_count].copy()

    print("\n=== DATA ===")
    print("Database:", args.db_path)
    print("Table:", args.table)
    print("Real rows:", len(vectors))
    print("Dimension:", vectors.shape[1])
    print("Queries:", query_count)
    print(f"LanceDB read: {read_ms:.3f} ms")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.output_dir / "scoring_results.csv"
    json_path = args.output_dir / "scoring_summary.json"
    results: list[dict[str, object]] = []

    for size in args.sizes:
        if size <= len(vectors):
            current_vectors = vectors[:size].copy()
            synthetic = False
        else:
            repeats = (size + len(vectors) - 1) // len(vectors)
            current_vectors = np.tile(vectors, (repeats, 1))[:size].copy()
            synthetic = True

        torch.cuda.synchronize()
        torch.cuda.reset_peak_memory_stats()

        cpu_result, cpu_times = measure_cpu(
            current_vectors, queries, args.repetitions
        )
        (
            gpu_result,
            gpu_kernel_times,
            gpu_wall_times,
            transfer_ms,
            allocated_mb,
            reserved_mb,
            peak_mb,
        ) = measure_gpu(current_vectors, queries, args.repetitions)

        max_error = float(np.max(np.abs(cpu_result - gpu_result)))
        equivalent = bool(
            np.allclose(cpu_result, gpu_result, rtol=1e-4, atol=1e-5)
        )

        # Tiled synthetic rows contain exact duplicates, so top-k tie ordering
        # is not a meaningful CPU/GPU ranking comparison for those sizes.
        if synthetic:
            ranking_agreement = None
        else:
            top_k = min(10, size)
            cpu_top = np.argsort(cpu_result, axis=1)[:, :top_k]
            gpu_top = np.argsort(gpu_result, axis=1)[:, :top_k]
            ranking_agreement = float(
                np.mean(
                    [
                        len(set(cpu_ids.tolist()) & set(gpu_ids.tolist()))
                        / top_k
                        for cpu_ids, gpu_ids in zip(cpu_top, gpu_top)
                    ]
                )
            )

        cpu_median = statistics.median(cpu_times)
        gpu_kernel_median = statistics.median(gpu_kernel_times)
        gpu_wall_median = statistics.median(gpu_wall_times)

        row: dict[str, object] = {
            "vectors": size,
            "queries": query_count,
            "synthetic": synthetic,
            "cpu_median_ms": cpu_median,
            "cpu_p95_ms": percentile95(cpu_times),
            "gpu_kernel_median_ms": gpu_kernel_median,
            "gpu_kernel_p95_ms": percentile95(gpu_kernel_times),
            "gpu_wall_median_ms": gpu_wall_median,
            "gpu_wall_p95_ms": percentile95(gpu_wall_times),
            "gpu_transfer_ms": transfer_ms,
            "gpu_first_use_ms": transfer_ms + gpu_wall_median,
            "gpu_allocated_mb": allocated_mb,
            "gpu_reserved_mb": reserved_mb,
            "gpu_peak_mb": peak_mb,
            "speedup_compute": (
                cpu_median / gpu_wall_median if gpu_wall_median else None
            ),
            "max_absolute_error": max_error,
            "numerically_equivalent": equivalent,
            "top10_ranking_agreement": ranking_agreement,
        }
        results.append(row)

        print(f"\n=== {size:,} VECTORS ===")
        print("Type:", "Synthetic (tiled real vectors)" if synthetic else "Real")
        print(f"CPU median: {cpu_median:.4f} ms")
        print(f"GPU wall median: {gpu_wall_median:.4f} ms")
        print(f"GPU kernel median: {gpu_kernel_median:.4f} ms")
        print(f"GPU transfer: {transfer_ms:.4f} ms")
        print(f"GPU first use (transfer + compute): {transfer_ms + gpu_wall_median:.4f} ms")
        print(f"Compute speedup (CPU / GPU wall): {row['speedup_compute']:.3f}x")
        print(f"Maximum absolute error: {max_error:.8g}")
        print(f"Numerically equivalent: {equivalent}")
        if ranking_agreement is not None:
            print(f"Top-10 ranking agreement: {ranking_agreement:.1%}")
        else:
            print("Top-10 ranking agreement: not measured (synthetic duplicate ties)")
        print(f"Peak VRAM: {peak_mb:.2f} MB")

        if not equivalent:
            raise RuntimeError(
                f"CPU and GPU scores are not numerically equivalent at size {size}."
            )

    with csv_path.open("w", newline="", encoding="utf-8") as output_file:
        writer = csv.DictWriter(output_file, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)

    summary = {
        "database": args.db_path,
        "table": args.table,
        "real_rows": len(vectors),
        "dimension": int(vectors.shape[1]),
        "queries": query_count,
        "repetitions": args.repetitions,
        "lancedb_read_ms": read_ms,
        "gpu": torch.cuda.get_device_name(0),
        "pytorch": torch.__version__,
        "cuda": torch.version.cuda,
        "results": results,
        "notes": [
            "LanceDB is accessed read-only; no stored data is modified.",
            "GPU transfer is measured separately from scoring.",
            "GPU wall time includes Python dispatch and CUDA synchronization.",
            "Synthetic sizes tile real vectors and contain duplicate rows.",
            "Top-10 ranking agreement is omitted for synthetic sizes because duplicate ties make ordering ambiguous.",
        ],
    }
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("\n=== OUTPUT FILES ===")
    print(csv_path)
    print(json_path)
    print("\nBenchmark complete.")


if __name__ == "__main__":
    main()
