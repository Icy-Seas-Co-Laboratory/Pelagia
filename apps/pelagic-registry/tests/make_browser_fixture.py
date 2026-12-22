"""Create a small, deterministic ROI gallery in the actual Oracle schema."""

import io
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import numpy as np
from oracle_data_contracts.datasets import initialize_database
from oracle_data_contracts.datasets.repository import SQLiteDatasetRepository
from oracle_data_contracts.datasets.workspace import (
    add_annotation_label,
    add_model_evidence,
    complete_inference_run,
    create_inference_run,
)
from PIL import Image, ImageDraw, ImageFilter


def specimen(index):
    rng = np.random.default_rng(index)
    width, height = 132 + index % 3 * 14, 118 + index % 4 * 12
    cx, cy = width // 2, height // 2
    raster = np.clip(rng.normal(30, 5, (height, width)), 0, 255).astype(np.uint8)
    image = Image.fromarray(raster)
    draw = ImageDraw.Draw(image)
    for step in range(6):
        y = cy - 24 + 8 * step
        inset = abs(step - 2) * (2 + index % 3)
        draw.ellipse(
            (cx - 15 + inset, y, cx + 15 - inset, y + 19),
            fill=110 + step * 9,
            outline=181,
        )
        draw.line(
            (cx - 6, y + 7, cx - 28 + inset, y + 15, cx - 37 + inset, y + 21), fill=121
        )
        draw.line(
            (cx + 6, y + 7, cx + 28 - inset, y + 15, cx + 37 - inset, y + 21), fill=121
        )
    draw.line((cx - 5, cy - 20, cx - 24, cy - 49), fill=174)
    draw.line((cx + 5, cy - 20, cx + 27, cy - 46), fill=174)
    image = image.rotate(
        (index * 57) % 180, resample=Image.Resampling.BICUBIC, fillcolor=30
    )
    return image.filter(ImageFilter.GaussianBlur(0.3 + index % 4 * 0.15))


def build_fixture(path, count=10):
    with closing(sqlite3.connect(path)) as connection, connection:
        initialize_database(
            connection,
            "classification",
            name="roi-gallery-fixture",
            title="ROI gallery fixture",
        )
        dataset = SQLiteDatasetRepository(connection)
        labels = [
            dataset.add_classification_label(index, name)
            for index, name in enumerate(
                ("copepod", "detritus", "copepod_calanoid", "copepod calanoid juvenile")
            )
        ]
        item_ids = []
        for index in range(count):
            image = (
                specimen(index % 10) if index % 13 else specimen(0).resize((28, 184))
            )
            output = io.BytesIO()
            image.save(output, format="PNG")
            filename = f"station-03-roi-{index:03d}.png"
            asset = dataset.add_asset(
                output.getvalue(),
                encoding="png",
                media_type="image/png",
                shape=(image.height, image.width),
                dtype="|u1",
                original_filename=filename,
            )
            item_id = dataset.add_item(
                source_key=filename, image_shape=(image.height, image.width)
            )
            dataset.add_classification_item(
                item_id=item_id,
                image_asset_id=asset.asset_id,
                label_id=labels[2 if index == 6 else 3 if index == 8 else index % 2],
            )
            item_ids.append(item_id)
        if count == 10:
            copepod = add_annotation_label(connection, "copepod")
            detritus = add_annotation_label(connection, "detritus")
            initial = create_inference_run(connection, name="Model Alpha")
            add_model_evidence(
                connection,
                initial,
                item_ids[0],
                predicted_label_id=copepod,
                prediction_confidence=0.91,
                packet={"prototype": {"nearest_similarity": 0.42}},
            )
            add_model_evidence(
                connection,
                initial,
                item_ids[1],
                predicted_label_id=detritus,
                prediction_confidence=0.55,
                packet={"prototype_similarity": {"nearest_similarity": 0.88}},
            )
            complete_inference_run(connection, initial)
            second = create_inference_run(connection, name="Model Beta")
            add_model_evidence(
                connection,
                second,
                item_ids[0],
                predicted_label_id=detritus,
                prediction_confidence=0.81,
                nearest_neighbor_similarity=0.97,
            )
            complete_inference_run(connection, second)


def build_mask_fixture(path):
    with closing(sqlite3.connect(path)) as connection, connection:
        initialize_database(connection, "mask_refinement", name="browser-mask")
        repo = SQLiteDatasetRepository(connection)
        image = specimen(0)
        pixels = np.asarray(image)
        shape = [image.height, image.width]
        asset = repo.add_asset(
            pixels.tobytes(), encoding="raw", shape=shape, dtype="uint8"
        )
        candidate = repo.add_asset(
            (pixels > 100).astype(np.uint8).tobytes(),
            encoding="raw",
            shape=shape,
            dtype="uint8",
        )
        item = repo.add_item(source_key="mask-roi", image_shape=shape)
        repo.add_mask_item(
            item_id=item,
            image_asset_id=asset.asset_id,
            candidate_mask_asset_id=candidate.asset_id,
        )


if __name__ == "__main__":
    build_fixture(sys.argv[1])
    if len(sys.argv) > 2:
        library = Path(sys.argv[2])
        for index, name in enumerate(("copepod", "detritus")):
            folder = library / name
            folder.mkdir(parents=True)
            specimen(index).save(folder / f"roi-{index}.png")
        (library / "metadata.toml").write_text(
            '[dataset]\ntitle = "Folder source metadata"\n', encoding="utf-8"
        )
    if len(sys.argv) > 3:
        build_mask_fixture(sys.argv[3])
    if len(sys.argv) > 4:
        build_fixture(sys.argv[4], count=650)
