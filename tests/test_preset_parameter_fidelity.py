"""Explicit null is a scientific value, never an implicit default switch."""
from types import SimpleNamespace

import pytest

from Pelagia.config import CoreConfig
from Pelagia.services.processing_presets import normalize_preset_settings


@pytest.mark.parametrize('stage,key', [
    ('preprocessing', 'crop_enabled'),
    ('preprocessing', 'apply_mask'),
    ('preprocessing', 'invert_intensity'),
    ('segmentation', 'mask_augmentation_enabled'),
    ('segmentation', 'threshold_method'),
    ('roi_refinement', 'allow_frame_expansion'),
    ('roi_refinement', 'v2_max_growth_pixels'),
])
def test_null_cannot_change_nonnullable_parameter_semantics(stage, key):
    settings = {
        'preprocessing': {'correction_mode': 'none'},
        stage: {key: None},
    }
    settings['preprocessing'].setdefault('correction_mode', 'none')
    with pytest.raises(ValueError, match=rf'{key} must (not be null|be a boolean)'):
        normalize_preset_settings(settings, SimpleNamespace(config=CoreConfig()))


def test_nullable_values_and_explicit_false_survive_full_snapshot_round_trip():
    context = SimpleNamespace(config=CoreConfig())
    settings = normalize_preset_settings({
        'preprocessing': {'correction_mode': 'none', 'crop_x': None},
        'segmentation': {'sobel_threshold': None},
        'roi_refinement': {
            'method': 'identity', 'allow_frame_expansion': False,
            'model_ref': None, 'v2_minimum_foreground_intensity': None,
        },
    }, context)
    assert settings['preprocessing']['crop_x'] is None
    assert settings['segmentation']['sobel_threshold'] is None
    assert settings['roi_refinement']['allow_frame_expansion'] is False
    assert settings['roi_refinement']['v2_minimum_foreground_intensity'] is None
    assert settings['roi_refinement']['model_ref'] is None
    assert normalize_preset_settings(settings, context) == settings


def test_flatfield_field_limits_preserve_valid_range_and_reject_only_inversion():
    context = SimpleNamespace(config=CoreConfig())
    settings = normalize_preset_settings({
        'preprocessing': {
            'correction_mode': 'flatfield_profile',
            'min_field_value': 20,
            'max_field_value': 255,
        },
    }, context)

    assert settings['preprocessing']['min_field_value'] == 20
    assert settings['preprocessing']['max_field_value'] == 255

    with pytest.raises(ValueError, match='min_field_value must not exceed max_field_value'):
        normalize_preset_settings({
            'preprocessing': {
                'correction_mode': 'flatfield_profile',
                'min_field_value': 255,
                'max_field_value': 20,
            },
        }, context)
