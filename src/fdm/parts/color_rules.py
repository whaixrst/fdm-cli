"""Deterministic HSV rules for automatic texture-to-filament color regions.

The rules are authored in the Pipeline parts stage. A rule matches only the
base-color pixels sampled from the source texture; the worker samples every
triangle at its UV centroid plus corner-biased points and takes a majority
vote. No semantic model or hidden palette is assumed.
"""

def hsv_components(r, g, b):
    mx = max(r, g, b)
    mn = min(r, g, b)
    delta = mx - mn
    if mx > 0:
        saturation = delta / mx
    else:
        saturation = 0.0
    if delta <= 0:
        hue = 0.0
    elif mx == r:
        hue = ((g - b) / delta) % 6.0
    elif mx == g:
        hue = (b - r) / delta + 2.0
    else:
        hue = (r - g) / delta + 4.0
    return hue * 60.0, saturation, mx


def rule_matches(rule, h, s, v):
    if rule.get('default') is True:
        return True
    if 'hue_ranges' in rule:
        if not any(float(low) <= h <= float(high) for low, high in rule['hue_ranges']):
            return False
    if 'min_saturation' in rule and s < float(rule['min_saturation']):
        return False
    if 'max_saturation' in rule and s > float(rule['max_saturation']):
        return False
    if 'min_value' in rule and v < float(rule['min_value']):
        return False
    if 'max_value' in rule and v > float(rule['max_value']):
        return False
    return True


def classify_rgb(r, g, b, rules, class_ids):
    """Return the class index for one sRGB pixel using first-match-wins rules."""
    components = hsv_components(float(r), float(g), float(b))
    for rule in rules:
        if rule_matches(rule, *components):
            return class_ids.index(rule['class'])
    raise ValueError('Color rules do not cover every pixel; add a default rule')


def classify_array(rgb, rules, class_ids):
    """Vectorized first-match-wins classification of an (..., 3) sRGB array."""
    import numpy as np
    values = np.asarray(rgb, dtype=np.float32)
    r, g, b = values[..., 0], values[..., 1], values[..., 2]
    mx = values.max(axis=-1)
    mn = values.min(axis=-1)
    delta = mx - mn
    saturation = np.divide(delta, mx, out=np.zeros_like(mx), where=mx > 0)
    safe = np.where(delta > 0, delta, 1.0)
    hr = np.mod((g - b) / safe, 6.0)
    hg = (b - r) / safe + 2.0
    hb = (r - g) / safe + 4.0
    hue = np.where(mx == r, hr, np.where(mx == g, hg, hb)) * 60.0
    hue = np.where(delta > 0, hue, 0.0)
    value = mx
    result = np.full(hue.shape, -1, dtype=np.int16)
    for rule in rules:
        pending = result < 0
        if not pending.any():
            break
        mask = np.ones(hue.shape, dtype=bool)
        if rule.get('default') is not True:
            if 'hue_ranges' in rule:
                hue_mask = np.zeros(hue.shape, dtype=bool)
                for low, high in rule['hue_ranges']:
                    hue_mask |= (hue >= float(low)) & (hue <= float(high))
                mask &= hue_mask
            if 'min_saturation' in rule:
                mask &= saturation >= float(rule['min_saturation'])
            if 'max_saturation' in rule:
                mask &= saturation <= float(rule['max_saturation'])
            if 'min_value' in rule:
                mask &= value >= float(rule['min_value'])
            if 'max_value' in rule:
                mask &= value <= float(rule['max_value'])
        result[pending & mask] = class_ids.index(rule['class'])
    if (result < 0).any():
        raise ValueError('Color rules do not cover every pixel; add a default rule')
    return result
