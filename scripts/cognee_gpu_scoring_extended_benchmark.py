#!/usr/bin/env python3
"""Extended CPU/CUDA scoring benchmark for Alice.

Tests independent normalized vectors, query batches, and a resident GPU vector
cache with incremental updates. No Alice/Cognee configuration or LanceDB data
is modified. The optional LanceDB read is metadata-only and is not required.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import time
from pathlib import Path

import numpy as np
import torch


DEFAULT_OUTPUT_DIR = Path.home() / "alice-gpu-benchmark" / "results"
DIMENSION = 768
SEED = 20261206


def normalized_random(rng: np.random.Generator, count: int) -> np.ndarray:
    values = rng.standard_normal((count, DIMENSION), dtype=np.float32)
    norms = np.linalg.norm(values, axis=1, keepdims=True)
    return values / norms


def cpu_score(vectors: np.ndarray, queries: np.ndarray) -> np.ndarray:
    # Inputs are normalized before timing; this is the cosine-distance matmul.
    return 1.0 - queries @ vectors.T


def median(values: list[float]) -> float:
    return float(statistics.median(values))


def p95(values: list[float]) -> float:
    return float(np.percentile(values, 95))


def timed_cpu(vectors: np.ndarray, queries: np.ndarray, repetitions: int):
    cpu_score(vectors, queries)  # warm-up
    samples = []
    result = None
    for _ in range(repetitions):
        start = time.perf_counter()
        result = cpu_score(vectors, queries)
        samples.append((time.perf_counter() - start) * 1000)
    return result, samples


def timed_gpu_cached(gpu_vectors: torch.Tensor, queries: np.ndarray, repetitions: int):
    # The resident vector matrix is deliberately not transferred in this loop.
    samples = []
    kernel_samples = []
    result = None
    for _ in range(repetitions):
        start = time.perf_counter()
        gpu_queries = torch.as_tensor(queries, dtype=torch.float32, device="cuda")
        start_event = torch.cuda.Event(enable_timing=True)
        end_event = torch.cuda.Event(enable_timing=True)
        start_event.record()
        result = 1.0 - gpu_queries @ gpu_vectors.T
        end_event.record()
        end_event.synchronize()
        samples.append((time.perf_counter() - start) * 1000)
        kernel_samples.append(start_event.elapsed_time(end_event))
    return result.cpu().numpy(), samples, kernel_samples


def topk_agreement(cpu_result: np.ndarray, gpu_result: np.ndarray, k: int = 10) -> float:
    k = min(k, cpu_result.shape[1])
    cpu_ids = np.argpartition(cpu_result, kth=k - 1, axis=1)[:, :k]
    gpu_ids = np.argpartition(gpu_result, kth=k - 1, axis=1)[:, :k]
    agreements = [
        len(set(a.tolist()) & set(b.tolist())) / k
        for a, b in zip(cpu_ids, gpu_ids)
    ]
    return float(np.mean(agreements))


def parse_args():
    parser = argparse.ArgumentParser(
        description="Independent-vector, batch-size, and resident GPU-cache benchmark."
    )
    parser.add_argument("--sizes", default="46,1000,10000,50000")
    parser.add_argument("--query-batches", default="1,8,32")
    parser.add_argument("--repetitions", type=int, default=10)
    parser.add_argument("--update-fraction", type=float, default=0.01)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()
    try:
        args.sizes = [int(x.strip()) for x in args.sizes.split(",")]
        args.query_batches = [int(x.strip()) for x in args.query_batches.split(",")]
    except ValueError as exc:
        parser.error(f"Invalid sizes or query batches: {exc}")
    if not args.sizes or any(x <= 0 for x in args.sizes):
        parser.error("--sizes must contain positive integers")
    if not args.query_batches or any(x <= 0 for x in args.query_batches):
        parser.error("--query-batches must contain positive integers")
    if args.repetitions <= 0:
        parser.error("--repetitions must be positive")
    if not 0 < args.update_fraction <= 1:
        parser.error("--update-fraction must be in (0, 1]")
    return args


def main():
    args = parse_args()
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available.")
    print("GPU:", torch.cuda.get_device_name(0))
    print("PyTorch:", torch.__version__)
    print("CUDA:", torch.version.cuda)
    print("Vector dimension:", DIMENSION)
    print("Seed:", SEED)
    print("Independent random vectors: yes; no tiling or duplicate padding")

    rng = np.random.default_rng(SEED)
    rows = []
    cache_rows = []

    for size in args.sizes:
        vectors = normalized_random(rng, size)
        torch.cuda.synchronize()
        torch.cuda.reset_peak_memory_stats()

        # Cache cold-load: H2D transfer plus synchronization.
        load_start = time.perf_counter()
        gpu_vectors = torch.as_tensor(vectors, dtype=torch.float32, device="cuda")
        torch.cuda.synchronize()
        cache_load_ms = (time.perf_counter() - load_start) * 1000

        print(f"\n=== {size:,} INDEPENDENT VECTORS ===")
        print(f"GPU cache load: {cache_load_ms:.4f} ms")

        for batch_size in args.query_batches:
            queries = normalized_random(rng, batch_size)
            cpu_result, cpu_times = timed_cpu(vectors, queries, args.repetitions)
            gpu_result, gpu_times, kernel_times = timed_gpu_cached(
                gpu_vectors, queries, args.repetitions
            )
            max_error = float(np.max(np.abs(cpu_result - gpu_result)))
            equivalent = bool(np.allclose(cpu_result, gpu_result, rtol=1e-4, atol=1e-5))
            agreement = topk_agreement(cpu_result, gpu_result)
            if not equivalent:
                raise RuntimeError(
                    f"CPU/GPU numerical mismatch at {size} vectors, batch {batch_size}"
                )

            row = {
                "vectors": size,
                "dimension": DIMENSION,
                "query_batch": batch_size,
                "repetitions": args.repetitions,
                "cpu_median_ms": median(cpu_times),
                "cpu_p95_ms": p95(cpu_times),
                "gpu_cached_wall_median_ms": median(gpu_times),
                "gpu_cached_wall_p95_ms": p95(gpu_times),
                "gpu_kernel_median_ms": median(kernel_times),
                "gpu_query_included_in_wall": True,
                "cache_load_ms": cache_load_ms,
                "speedup_cpu_vs_gpu_cached_wall": (
                    median(cpu_times) / median(gpu_times) if median(gpu_times) else None
                ),
                "max_absolute_error": max_error,
                "numerically_equivalent": equivalent,
                "top10_ranking_agreement": agreement,
            }
            rows.append(row)
            print(
                f"batch={batch_size:>2} | CPU={row['cpu_median_ms']:.4f} ms | "
                f"GPU cached wall={row['gpu_cached_wall_median_ms']:.4f} ms | "
                f"kernel={row['gpu_kernel_median_ms']:.4f} ms | "
                f"speedup={row['speedup_cpu_vs_gpu_cached_wall']:.2f}x | "
                f"Top-10={agreement:.1%} | error={max_error:.3g}"
            )

        # Cache update test: replace a deterministic subset with new independent
        # vectors, upload only those rows, and update the resident GPU tensor.
        update_count = max(1, min(size, int(round(size * args.update_fraction))))
        update_indices_np = rng.choice(size, size=update_count, replace=False).astype(np.int64)
        replacements = normalized_random(rng, update_count)
        updated_vectors = vectors.copy()
        updated_vectors[update_indices_np] = replacements
        update_indices = torch.as_tensor(update_indices_np, dtype=torch.long, device="cuda")

        torch.cuda.synchronize()
        update_start = time.perf_counter()
        replacement_gpu = torch.as_tensor(replacements, dtype=torch.float32, device="cuda")
        gpu_vectors.index_copy_(0, update_indices, replacement_gpu)
        torch.cuda.synchronize()
        update_ms = (time.perf_counter() - update_start) * 1000

        verification_queries = normalized_random(rng, min(8, max(1, size)))
        cpu_updated = cpu_score(updated_vectors, verification_queries)
        gpu_updated = (1.0 - torch.as_tensor(
            verification_queries, dtype=torch.float32, device="cuda"
        ) @ gpu_vectors.T).cpu().numpy()
        update_error = float(np.max(np.abs(cpu_updated - gpu_updated)))
        update_equivalent = bool(
            np.allclose(cpu_updated, gpu_updated, rtol=1e-4, atol=1e-5)
        )
        if not update_equivalent:
            raise RuntimeError(f"GPU cache update verification failed at {size} vectors")

        allocated_mb = torch.cuda.memory_allocated() / (1024 ** 2)
        reserved_mb = torch.cuda.memory_reserved() / (1024 ** 2)
        peak_mb = torch.cuda.max_memory_allocated() / (1024 ** 2)
        cache_rows.append({
            "vectors": size,
            "cache_load_ms": cache_load_ms,
            "updated_rows": update_count,
            "update_fraction_actual": update_count / size,
            "incremental_update_ms": update_ms,
            "update_max_absolute_error": update_error,
            "update_numerically_equivalent": update_equivalent,
            "gpu_allocated_mb": allocated_mb,
            "gpu_reserved_mb": reserved_mb,
            "gpu_peak_allocated_mb": peak_mb,
        })
        print(
            f"Cache update: {update_count} rows in {update_ms:.4f} ms | "
            f"verification error={update_error:.3g} | "
            f"VRAM peak={peak_mb:.2f} MB"
        )

        del gpu_vectors, update_indices, replacement_gpu
        torch.cuda.empty_cache()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.output_dir / "extended_scoring_results.csv"
    json_path = args.output_dir / "extended_scoring_summary.json"

    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    summary = {
        "gpu": torch.cuda.get_device_name(0),
        "pytorch": torch.__version__,
        "cuda": torch.version.cuda,
        "dimension": DIMENSION,
        "seed": SEED,
        "independent_vectors": True,
        "sizes": args.sizes,
        "query_batches": args.query_batches,
        "repetitions": args.repetitions,
        "update_fraction_requested": args.update_fraction,
        "batch_results": rows,
        "cache_results": cache_rows,
        "notes": [
            "All vectors are independently generated and L2-normalized; no tiling or duplicate padding.",
            "CPU and GPU score the same cosine-distance matrix.",
            "GPU cached wall time includes query host-to-device transfer and synchronization, but excludes result device-to-host copy.",
            "Cache load measures initial vector transfer and synchronization.",
            "Incremental update uploads and replaces only the selected cache rows.",
            "LanceDB and Alice/Cognee configuration and stored data are not accessed or modified.",
        ],
    }
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\n=== OUTPUT FILES ===")
    print(csv_path)
    print(json_path)
    print("\nExtended benchmark complete.")


if __name__ == "__main__":
    main()
