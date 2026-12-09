#!/usr/bin/env python3
"""Measure bounded identity verification and video decoding across distinct files."""

from __future__ import annotations

import argparse
from itertools import islice
import json
import math
import multiprocessing
import platform
from pathlib import Path
import statistics
import subprocess
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2
import psutil

from Pelagia.processing.ingest_analysis import bounded_source_identity
from Pelagia.services.preset_recipe_execution import _frames, _verify_source, source_revision


def initialize_worker(ready):
    ready.put(None)


def prepare_source(path):
    return path, bounded_source_identity(path, "video")


def read_files(sources, maximum_frames):
    results = []
    for path, identity in sources:
        started = perf_counter()
        revision = _verify_source(path, "video", identity, lambda: None)
        if source_revision(path, "video") != revision:
            raise ValueError(f"Source changed before decoding: {path.name}")
        verified = perf_counter()
        _, frames = _frames(path, "video", revision)
        try:
            first_frame = next(frames, None)
            first_decoded = perf_counter()
            if first_frame is None:
                raise ValueError(f"No frames decoded: {path.name}")
            shape = list(first_frame.shape)
            del first_frame
            frame_count = 1 + sum(1 for _ in islice(frames, maximum_frames - 1))
            if frame_count != maximum_frames:
                raise ValueError(f"Only {frame_count} frames decoded: {path.name}")
        finally:
            close = getattr(frames, "close", None)
            if close:
                close()
        finished = perf_counter()
        results.append({
            "verify_seconds": verified - started,
            "first_frame_seconds": first_decoded - started,
            "decode_seconds": finished - verified,
            "total_seconds": finished - started,
            "frames": frame_count,
            "shape": shape,
        })
    return results


def interface_received_bytes(interface):
    if sys.platform != "darwin":
        return psutil.net_io_counters(pernic=True)[interface].bytes_recv
    # The macOS psutil interface counters roll over after 4 GiB. One concurrent
    # read trial can exceed that amount between samples.
    output = subprocess.check_output(["netstat", "-ibn", "-I", interface], text=True).splitlines()
    received_column = output[0].split().index("Ibytes")
    return int(next(row.split()[received_column] for row in output[1:] if "<Link#" in row))


def trial(pool, sources, workers, maximum_frames, interface):
    groups = [sources[index::workers] for index in range(workers)]
    received_before = interface_received_bytes(interface) if interface else None
    started = perf_counter()
    groups_done = pool.starmap(read_files, [(group, maximum_frames) for group in groups], chunksize=1)
    elapsed = perf_counter() - started
    received = interface_received_bytes(interface) - received_before if received_before is not None else None
    samples = [sample for group in groups_done for sample in group]
    read_count = sum(sample["frames"] for sample in samples)
    return {
        "workers": workers,
        "seconds": elapsed,
        "files": len(samples),
        "frames": read_count,
        "frames_per_second": read_count / elapsed,
        "interface_receive_mib": received / 2**20 if received is not None else None,
        "interface_receive_mib_per_second": received / 2**20 / elapsed if received is not None else None,
        "latency": {
            key: {
                "p50": statistics.median(sample[key] for sample in samples),
                "p95": sorted(sample[key] for sample in samples)[math.ceil(0.95 * len(samples)) - 1],
            }
            for key in ("verify_seconds", "first_frame_seconds", "decode_seconds", "total_seconds")
        },
        "frame_shapes": sorted({tuple(sample["shape"]) for sample in samples}),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("videos", nargs="+", type=Path)
    parser.add_argument("--workers", nargs="+", type=int, default=[4, 8, 16, 32])
    parser.add_argument("--frames", type=int, default=32, help="Decode this many frames from each file.")
    parser.add_argument("--interface", help="Network interface to sample, including unrelated traffic.")
    parser.add_argument("--disjoint-trials", action="store_true",
                        help="Split videos into equal, disjoint cohorts in command-line order.")
    args = parser.parse_args()

    paths = [path.resolve(strict=True) for path in args.videos]
    identities = {(stat.st_dev, stat.st_ino) for stat in (path.stat() for path in paths)}
    if len(identities) != len(paths) or not all(path.is_file() for path in paths):
        parser.error("Supply distinct video files.")
    files_per_trial = len(paths)
    if args.disjoint_trials:
        files_per_trial, remainder = divmod(len(paths), len(args.workers))
        if remainder:
            parser.error("Disjoint trials require the same number of files for every trial.")
    if args.frames < 1 or min(args.workers) < 1 or max(args.workers) > files_per_trial:
        parser.error("Supply a positive frame count and at least one distinct video per worker.")
    if args.interface and args.interface not in psutil.net_io_counters(pernic=True):
        parser.error("Network interface does not exist.")

    print(json.dumps({
        "platform": platform.platform(),
        "logical_cpus": psutil.cpu_count(),
        "opencv_version": cv2.__version__,
        "files": len(paths),
        "files_per_trial": files_per_trial,
        "frames_per_file": args.frames,
        "source_bytes": sum(path.stat().st_size for path in paths),
        "interface": args.interface,
        "disjoint_trials": args.disjoint_trials,
        "note": "Identity setup reads source prefixes before timing. OS and share caches remain active. "
                "Timings exclude processing and publication.",
    }), flush=True)

    ctx = multiprocessing.get_context("spawn")
    ready = ctx.Queue()
    with ctx.Pool(max(args.workers), initializer=initialize_worker, initargs=(ready,)) as pool:
        for _ in range(max(args.workers)):
            ready.get(timeout=60)
        if not args.disjoint_trials:
            sources = pool.map(prepare_source, paths)
        for index, count in enumerate(args.workers):
            if args.disjoint_trials:
                start = index * files_per_trial
                sources = pool.map(prepare_source, paths[start:start + files_per_trial])
            print(json.dumps(trial(pool, sources, count, args.frames, args.interface)), flush=True)


if __name__ == "__main__":
    main()
