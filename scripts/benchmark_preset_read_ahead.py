#!/usr/bin/env python3
"""Compare bounded grayscale read-ahead with synchronous preset processing."""

from __future__ import annotations

import argparse
from collections import deque
from contextlib import closing
from hashlib import sha256
from itertools import islice
import json
import math
import multiprocessing
from pathlib import Path
from threading import Condition, Thread
from time import perf_counter

from benchmark_source_reads import interface_received_bytes, prepare_source

import cv2
import numpy as np

from Pelagia.processing.frame_preprocess import as_grayscale_array
from Pelagia.processing.ingest_background import finalize_mean_flatfield_profile
from Pelagia.processing.memory_recipe import InMemoryCorrectionArtifacts, execute_in_memory_recipe
from Pelagia.services.preset_recipe_execution import MAX_WINDOW_BYTES, _frames, _verify_source, centered_frames
from Pelagia.services.processing_recipe_io import _stage_products
from Pelagia.services.scientific_array_io import ArrayEncoding, ProjectArrayStoragePolicy, write_array

MIB = 1024 * 1024
POLICY = ProjectArrayStoragePolicy(
    "read-ahead-benchmark", ArrayEncoding("jpg", 75), ArrayEncoding("jpg", 75),
    ArrayEncoding("jpg", 75), 4096, ArrayEncoding("zstd"), ArrayEncoding("zstd"),
)


class DiscardStore:
    """Keep production encoding and hashing in the benchmark without publishing data."""

    def put_many(self, payloads):
        return ["benchmark"] * len(payloads)


def read_ahead(source, budget_bytes, stats):
    """One sequential decoder, with one byte-counted queue of equal-sized arrays."""
    first = next(source, None)
    if first is None:
        return
    frame_bytes = first.nbytes
    capacity = budget_bytes // frame_bytes
    if not capacity:
        yield first
        del first
        yield from source
        return

    buffer = deque([first])
    del first
    stats["peak_buffer_bytes"] = frame_bytes
    condition = Condition()
    stopped = finished = False
    failure = None

    def produce():
        nonlocal finished, failure
        try:
            while True:
                with condition:
                    condition.wait_for(lambda: stopped or len(buffer) < capacity)
                    if stopped:
                        return
                # A single producer reserves the available slot before decoding.
                frame = next(source)
                if frame.nbytes != frame_bytes:
                    raise ValueError("Read-ahead requires fixed-size decoded frames.")
                with condition:
                    buffer.append(frame)
                    stats["peak_buffer_bytes"] = max(stats["peak_buffer_bytes"], len(buffer) * frame_bytes)
                    condition.notify_all()
                del frame
        except StopIteration:
            pass
        except Exception as exc:
            failure = exc
        finally:
            with condition:
                finished = True
                condition.notify_all()

    thread = Thread(target=produce, name="benchmark-source-reader")
    thread.start()
    try:
        while True:
            with condition:
                condition.wait_for(lambda: buffer or finished)
                if not buffer:
                    if failure:
                        raise failure
                    return
                frame = buffer.popleft()
                condition.notify_all()
            yield frame
            del frame
    finally:
        with condition:
            stopped = True
            condition.notify_all()
        thread.join()


def process_file(source, num_frames, budget_mib, settings, metadata):
    path, identity = source
    before = perf_counter()
    revision = _verify_source(path, "video", identity, lambda: None)
    count, decoded = _frames(path, "video", revision)
    window = settings["preprocessing"]["correction_window_size"]
    required_inputs = max(0, num_frames - 1 - (window - 1) // 2) + window
    grayscale = (as_grayscale_array(image) for image in islice(decoded, required_inputs))
    metrics = {"peak_buffer_bytes": 0, "input_seconds": 0.0, "products": 0}
    source_frames = read_ahead(grayscale, budget_mib * MIB, metrics) if budget_mib else grayscale
    store = DiscardStore()
    fingerprint = sha256()
    axis = int(metadata["line_scan_geometry"]["scan_axis"] == "x")
    try:
        with closing(centered_frames(source_frames, count, window)) as inputs:
            for _ in range(num_frames):
                start_input = perf_counter()
                index, frame, support, _ = next(inputs)
                metrics["input_seconds"] += perf_counter() - start_input
                total = np.zeros(frame.shape[1 - axis], dtype=np.float64)
                for support_frame in support:
                    total += support_frame.sum(axis=axis, dtype=np.float64)
                profile = finalize_mean_flatfield_profile(total, source_value_count=window * frame.shape[axis])
                result = execute_in_memory_recipe(
                    frame, settings, source_metadata={**metadata, "frame_index": index},
                    correction_artifacts=InMemoryCorrectionArtifacts(flatfield_profile=profile, flatfield_axis=axis),
                    max_total_bytes=MAX_WINDOW_BYTES - sum(item.nbytes for item in support) - total.nbytes,
                    return_source=False,
                )
                stored_frame = write_array(store, frame, policy=POLICY, role="frame")
                fingerprint.update(stored_frame.sha256.encode())
                products = _stage_products(store, result, POLICY, None)
                for product in products:
                    fingerprint.update(product["descriptor"]["sha256"].encode())
                metrics["products"] += len(products)
                del result, frame, support
    finally:
        source_frames.close()
        close = getattr(decoded, "close", None)
        if close:
            close()
    return {**metrics, "seconds": perf_counter() - before, "products_sha256": fingerprint.hexdigest()}


def init_worker(ready):
    cv2.setNumThreads(1)
    ready.put(None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("videos", nargs="+", type=Path)
    parser.add_argument("--preset-report", type=Path, required=True, help="A preset AVI benchmark manifest or report.")
    parser.add_argument("--refinement-method", choices=["heuristic_v2", "heuristic_v2b"])
    parser.add_argument("--frames", type=int, default=32)
    parser.add_argument("--workers", type=int, default=32, help="Number of distinct files processed in each trial.")
    parser.add_argument("--buffer-mib", type=int, nargs="+", default=[0, 128, 128, 0])
    parser.add_argument("--reuse-files", action="store_true", help="Repeat identical files for an output parity check.")
    parser.add_argument("--interface", help="Network interface taken to the share.")
    args = parser.parse_args()
    if args.frames < 1 or args.workers < 1 or any(size < 0 or size > 128 for size in args.buffer_mib):
        parser.error("Use positive frames and workers with buffer sizes between 0 and 128 MiB.")
    paths = [path.resolve(strict=True) for path in args.videos]
    expected = args.workers if args.reuse_files else args.workers * len(args.buffer_mib)
    file_ids = {(stat.st_dev, stat.st_ino) for stat in (path.stat() for path in paths)}
    if len(paths) != expected or len(file_ids) != expected or not all(path.is_file() for path in paths):
        parser.error(f"Supply exactly {expected} distinct video files.")
    report = json.loads(args.preset_report.read_text())
    manifest = report.get("manifest", report)
    settings = manifest["settings"]
    if args.refinement_method:
        settings["roi_refinement"]["method"] = args.refinement_method
    if settings["preprocessing"]["correction_mode"] != "flatfield_profile":
        parser.error("Use a preset with flat-field profile correction for this comparison.")
    metadata = {
        "source_scan_mode": manifest["source_context"]["scan_mode"],
        "source_foreground_polarity": manifest["source_context"]["source_foreground_polarity"],
        "line_scan_geometry": {"scan_axis": manifest["source_context"]["line_scan_axis"]},
    }
    print(json.dumps({"workers": args.workers, "frames_per_file": args.frames, "buffer_mib": args.buffer_mib,
                      "preset": manifest["preset_name"], "refinement": settings["roi_refinement"]["method"],
                      "repeat_files": args.reuse_files, "opencv": cv2.__version__}), flush=True)

    ctx = multiprocessing.get_context("spawn")
    ready = ctx.Queue()
    reference = None
    with ctx.Pool(args.workers, initializer=init_worker, initargs=(ready,)) as pool:
        for _ in range(args.workers):
            ready.get(timeout=60)
        for index, budget in enumerate(args.buffer_mib):
            start = 0 if args.reuse_files else index * args.workers
            cohort = pool.map(prepare_source, paths[start:start + args.workers], chunksize=1)
            received_before = interface_received_bytes(args.interface) if args.interface else None
            began = perf_counter()
            results = pool.starmap(process_file, [(item, args.frames, budget, settings, metadata) for item in cohort],
                                   chunksize=1)
            duration = perf_counter() - began
            received = interface_received_bytes(args.interface) - received_before if received_before is not None else None
            signatures = [item["products_sha256"] for item in results]
            if args.reuse_files:
                if reference is None:
                    reference = signatures
                elif signatures != reference:
                    raise ValueError("Read-ahead changed encoded products for the same files.")
            print(json.dumps({
                "buffer_mib": budget, "seconds": duration, "frames_per_second": args.workers * args.frames / duration,
                "per_file_p95_seconds": sorted(item["seconds"] for item in results)[math.ceil(0.95 * args.workers) - 1],
                "input_wait_worker_seconds": sum(item["input_seconds"] for item in results),
                "peak_buffer_mib": max(item["peak_buffer_bytes"] for item in results) / MIB,
                "products": sum(item["products"] for item in results),
                "interface_receive_mib": received / MIB if received is not None else None,
                "identical_repeated_file_products": reference == signatures if args.reuse_files else None,
            }), flush=True)


if __name__ == "__main__":
    main()
