"""Image preprocessing for OCR of poor-quality scans (OpenCV).

Steps: grayscale -> upscale small scans -> flatten uneven lighting (divide by a blurred
background) -> denoise -> deskew small angles. Binarisation is done last.
"""
from __future__ import annotations

import cv2
import numpy as np


def to_gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 3:
        return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY if img.shape[2] == 3 else cv2.COLOR_BGRA2GRAY)
    return img


def upscale(gray: np.ndarray, target_width: int = 2400) -> np.ndarray:
    h, w = gray.shape[:2]
    if w >= target_width:
        return gray
    f = target_width / w
    return cv2.resize(gray, (int(w * f), int(h * f)), interpolation=cv2.INTER_CUBIC)


def flatten_background(gray: np.ndarray) -> np.ndarray:
    """Remove gradients/shadows: divide by a heavily blurred copy (background estimate)."""
    k = max(31, (min(gray.shape[:2]) // 20) | 1)
    bg = cv2.medianBlur(gray, k if k < 255 else 255)
    norm = cv2.divide(gray, bg, scale=255)
    return norm


def denoise(gray: np.ndarray) -> np.ndarray:
    return cv2.fastNlMeansDenoising(gray, None, h=12, templateWindowSize=7, searchWindowSize=21)


def estimate_skew(gray: np.ndarray) -> float:
    """Estimate small skew angle (degrees) from text pixels."""
    thr = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    coords = np.column_stack(np.where(thr > 0))
    if len(coords) < 500:
        return 0.0
    angle = cv2.minAreaRect(coords.astype(np.float32))[-1]
    if angle < -45:
        angle = -(90 + angle)
    elif angle > 45:
        angle = 90 - angle
    else:
        angle = -angle
    # Only trust small corrections; large values come from page borders, not text.
    return float(angle) if abs(angle) <= 8 else 0.0


def rotate(gray: np.ndarray, angle: float) -> np.ndarray:
    if abs(angle) < 0.3:
        return gray
    h, w = gray.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(gray, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def rotate90(gray: np.ndarray, degrees: int) -> np.ndarray:
    degrees %= 360
    if degrees == 90:
        return cv2.rotate(gray, cv2.ROTATE_90_CLOCKWISE)
    if degrees == 180:
        return cv2.rotate(gray, cv2.ROTATE_180)
    if degrees == 270:
        return cv2.rotate(gray, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return gray


def binarize(gray: np.ndarray) -> np.ndarray:
    return cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]


def preprocess(img: np.ndarray, target_width: int = 2400) -> np.ndarray:
    g = to_gray(img)
    g = upscale(g, target_width)
    g = flatten_background(g)
    g = denoise(g)
    return g


def crop_dark_border(gray: np.ndarray) -> np.ndarray:
    """Scanner edges leave black bars; replace them with white so they don't confuse OCR."""
    out = gray.copy()
    col_mean = out.mean(axis=0)
    row_mean = out.mean(axis=1)
    out[:, col_mean < 60] = 255
    out[row_mean < 60, :] = 255
    return out
