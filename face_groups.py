"""Local InsightFace (SCRFD + ArcFace) grouping. Create a library and engine per
worker thread. Nothing starts scanning, loads a model, or accesses the network
on import.
"""
from __future__ import annotations

import math
import os
import re
import sqlite3
import stat
import struct
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from app_storage import data_root, migrate_sqlite, root_data_dir, root_key, check_database_path


CLOTHING_BINS = (12, 4, 4)
# v3: boxes are stored in raw stored-pixel coordinates, but detection, landmark
# alignment, embeddings and clothing descriptors run on the EXIF-upright image;
# v2 detected on sideways stored pixels and produced rotated/garbage embeddings.
FACE_MODEL_ID = "insightface_buffalo_l_scrfd10g_arcface_r50_v3"
FACE_EMBEDDING_DIM = 512
CLOTHING_RESCUE_MARGIN = 0.03
CLOTHING_RESCUE_FLOOR = 0.52
SMALL_FACE_RATIO = 0.05
SMALL_FACE_SCORE = 0.80


def _iou_xywh(a, b):
    ax, ay, aw, ah = (float(v) for v in a)
    bx, by, bw, bh = (float(v) for v in b)
    ix1, iy1 = max(ax, bx), max(ay, by)
    ix2, iy2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    intersection = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    union = max(0.0, aw) * max(0.0, ah) + max(0.0, bw) * max(0.0, bh) - intersection
    return intersection / union if union > 0 else 0.0


def orient_face_box(box, raw_w, raw_h, orientation, *, inverse=False):
    """Map an axis-aligned box between stored pixels and EXIF display pixels.

    Forward by default (raw pixels -> upright display); pass inverse=True to
    map a display-space box detected on the upright image back to the raw
    stored-pixel coordinates used by the database and overlay.
    """
    x, y, w, h = (float(v) for v in box)
    W, H = max(1, int(raw_w)), max(1, int(raw_h))
    try:
        orientation = int(orientation or 1)
    except (TypeError, ValueError):
        orientation = 1
    corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]

    if not inverse:
        def transform(px, py):
            if orientation == 2:
                return W - px, py
            if orientation == 3:
                return W - px, H - py
            if orientation == 4:
                return px, H - py
            if orientation == 5:
                return py, px
            if orientation == 6:
                return H - py, px
            if orientation == 7:
                return H - py, W - px
            if orientation == 8:
                return py, W - px
            return px, py
    else:
        def transform(px, py):
            if orientation == 2:
                return W - px, py
            if orientation == 3:
                return W - px, H - py
            if orientation == 4:
                return px, H - py
            if orientation == 5:
                return py, px
            if orientation == 6:
                return py, H - px
            if orientation == 7:
                return W - py, H - px
            if orientation == 8:
                return W - py, px
            return px, py

    mapped = [transform(px, py) for px, py in corners]
    xs = [point[0] for point in mapped]
    ys = [point[1] for point in mapped]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def decode_upright_image(path, cv, np):
    """Decode a file as EXIF-upright BGR plus (orientation, raw_w, raw_h).

    SCRFD and ArcFace expect upright faces.  Detection and embedding therefore
    use this image; boxes are converted back to stored raw pixels before being
    returned to FaceLibrary.  Falls back to OpenCV decoding for formats Pillow
    cannot open.
    """
    orientation, raw_w, raw_h = 1, 0, 0
    try:
        from PIL import Image, ImageOps
        with Image.open(path) as source:
            orientation = int(source.getexif().get(274, 1) or 1)
            raw_w, raw_h = source.size
            upright = ImageOps.exif_transpose(source).convert("RGB")
            array = np.asarray(upright)
        image = cv.cvtColor(array, cv.COLOR_RGB2BGR)
        return image, orientation, (raw_w, raw_h)
    except Exception:
        data = np.fromfile(path, dtype=np.uint8)
        flags = cv.IMREAD_COLOR | getattr(cv, "IMREAD_IGNORE_ORIENTATION", 0)
        image = cv.imdecode(data, flags) if data.size else None
        if image is None:
            raise ValueError("无法解码图片")
        height, width = image.shape[:2]
        # Unknown EXIF rotation: prefer OpenCV's auto-oriented decode when it
        # differs from the raw pixel layout.
        oriented = cv.imdecode(data, cv.IMREAD_COLOR) if data.size else None
        if oriented is not None and oriented.shape[:2] != (height, width):
            orientation = 1
        return oriented if oriented is not None else image, orientation, (width, height)


def normalize_person_name(name: str) -> str:
    """Canonical comparison form for one root library's person names."""
    text = unicodedata.normalize("NFKC", str(name or ""))
    return re.sub(r"\s+", " ", text).strip()


def clothing_feature(cv, np, image, box):
    """Coarse HSV histogram of the torso area under a face box; () if unusable.
    It is only auxiliary evidence: same outfit bursts score high, a changed
    outfit scores low, and an unknown descriptor simply never boosts."""
    x, y, w, h = box
    height, width = image.shape[:2]
    left, right = max(0, int(x - 0.35 * w)), min(width, int(x + 1.35 * w))
    top, bottom = min(height, int(y + h)), min(height, int(y + 2.7 * h))
    if right - left < 6 or bottom - top < 6:
        return ()
    crop = cv.resize(image[top:bottom, left:right], (32, 32), interpolation=cv.INTER_AREA)
    hist = cv.calcHist([cv.cvtColor(crop, cv.COLOR_BGR2HSV)], [0, 1, 2], None,
                       list(CLOTHING_BINS), [0, 180, 0, 256, 0, 256]).ravel()
    norm = float(np.linalg.norm(hist))
    if not norm:
        return ()
    return tuple(map(float, hist / norm))


@dataclass(frozen=True)
class Detection:
    bbox: tuple[int, int, int, int]
    embedding: tuple[float, ...]
    clothing: tuple[float, ...] = ()
    brightness: float = 0.0


class FaceEngine:
    """InsightFace buffalo_l: SCRFD-10G detector + ArcFace R50 recognizer."""

    MODEL_ID = FACE_MODEL_ID
    EMBEDDING_DIM = FACE_EMBEDDING_DIM
    INPUT_SIZE = 640
    DETECTOR_SCORE_THRESHOLD = 0.50
    DETECTOR_NMS_THRESHOLD = 0.4
    MERGE_IOU_THRESHOLD = 0.4
    DARK_LIGHTNESS = 150.0
    # Five-point template used by ArcFace (112x112 aligned crop).
    ARCFACE_DST = (
        (38.2946, 51.6963),
        (73.5318, 51.5014),
        (56.0252, 71.7366),
        (41.5493, 92.3655),
        (70.7299, 92.2041),
    )

    def __init__(self, detector_path, recognizer_path):
        self.paths = Path(detector_path), Path(recognizer_path)
        self.detector = self.recognizer = None
        self.detector_input = "input.1"
        self.recognizer_input = "input.1"
        self.model_id = FACE_MODEL_ID
        self.dimension = FACE_EMBEDDING_DIM

    def load(self):
        for path in self.paths:
            if not path.is_file():
                raise FileNotFoundError(f"找不到本地人脸模型：{path}")
        try:
            import cv2
            import numpy as np
            import onnxruntime as ort

            model_paths = [str(path) for path in self.paths]
            if os.name == "nt" and not all(path.isascii() for path in model_paths):
                import tempfile
                temp_root = data_root()
                if not str(temp_root).isascii():
                    raise OSError(f"载入本地人脸模型需要 ASCII 数据目录：{temp_root}")
                with tempfile.TemporaryDirectory(prefix="lf-model-", dir=temp_root) as directory:
                    staged = []
                    for index, path in enumerate(self.paths):
                        destination = Path(directory) / f"face-{index}.onnx"
                        destination.write_bytes(path.read_bytes())
                        staged.append(str(destination))
                    detector = ort.InferenceSession(
                        staged[0], providers=["CPUExecutionProvider"]
                    )
                    recognizer = ort.InferenceSession(
                        staged[1], providers=["CPUExecutionProvider"]
                    )
            else:
                detector = ort.InferenceSession(
                    model_paths[0], providers=["CPUExecutionProvider"]
                )
                recognizer = ort.InferenceSession(
                    model_paths[1], providers=["CPUExecutionProvider"]
                )
        except FileNotFoundError:
            raise
        except (ImportError, AttributeError, OSError) as exc:
            raise RuntimeError("本地人脸组件不可用，需要 ONNX Runtime、OpenCV 和 NumPy") from exc
        except Exception as exc:
            raise RuntimeError(f"本地人脸模型加载失败：{exc}") from exc
        self.cv, self.np = cv2, np
        self.detector, self.recognizer = detector, recognizer
        try:
            self.detector_input = detector.get_inputs()[0].name
            self.recognizer_input = recognizer.get_inputs()[0].name
        except Exception:
            # Test doubles may not expose get_inputs(); default names work.
            pass
        return self

    @staticmethod
    def _box_iou(first, second):
        return _iou_xywh(first, second)

    def _decode(self, path):
        data = self.np.fromfile(path, dtype=self.np.uint8)  # Unicode filenames on Windows
        # Boxes are stored in the file's raw stored-pixel coordinates; the UI
        # applies EXIF orientation for display. Never let OpenCV auto-rotate.
        flags = self.cv.IMREAD_COLOR | getattr(self.cv, "IMREAD_IGNORE_ORIENTATION", 0)
        image = self.cv.imdecode(data, flags) if data.size else None
        if image is None:
            raise ValueError("无法解码图片")
        return image

    def _detect_probe(self, probe):
        """Run SCRFD on one BGR image and return boxes/keypoints in probe pixels."""
        cv, np = self.cv, self.np
        h, w = probe.shape[:2]
        size = self.INPUT_SIZE
        scale = min(size / max(1, w), size / max(1, h))
        nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        if (nw, nh) != (w, h):
            interpolation = cv.INTER_AREA if scale < 1 else cv.INTER_LINEAR
            resized = cv.resize(probe, (nw, nh), interpolation=interpolation)
        else:
            resized = probe
        canvas = np.zeros((size, size, 3), dtype=np.uint8)
        canvas[:nh, :nw] = resized
        blob = cv.dnn.blobFromImage(
            canvas, 1.0 / 128.0, (size, size), (127.5, 127.5, 127.5), swapRB=True
        )
        outputs = self.detector.run(None, {self.detector_input: blob})
        groups = {}
        for array in outputs:
            value = np.asarray(array)
            if value.ndim == 3:
                value = value[0]
            if value.ndim != 2 or value.shape[-1] not in (1, 4, 10):
                continue
            groups.setdefault(int(value.shape[0]), {})[int(value.shape[-1])] = value
        detections = []
        for count, group in groups.items():
            if not all(key in group for key in (1, 4, 10)):
                continue
            stride = anchors_per_cell = None
            for candidate in (8, 16, 32):
                cells = (size // candidate) ** 2
                if cells and count % cells == 0 and count // cells in (1, 2, 4):
                    stride, anchors_per_cell = candidate, count // cells
                    break
            if stride is None:
                continue
            side = size // stride
            centers = np.stack(
                np.mgrid[:side, :side][::-1], axis=-1
            ).astype(np.float32).reshape(-1, 2) * stride
            if anchors_per_cell > 1:
                centers = np.stack([centers] * anchors_per_cell, axis=1).reshape(-1, 2)
            scores = group[1].reshape(-1)
            positions = np.where(scores >= self.DETECTOR_SCORE_THRESHOLD)[0]
            if positions.size == 0:
                continue
            boxes = group[4][positions] * stride
            keypoints = group[10][positions] * stride
            selected_centers = centers[positions]
            x1s = selected_centers[:, 0] - boxes[:, 0]
            y1s = selected_centers[:, 1] - boxes[:, 1]
            x2s = selected_centers[:, 0] + boxes[:, 2]
            y2s = selected_centers[:, 1] + boxes[:, 3]
            for index, position in enumerate(positions):
                x1, y1 = float(x1s[index] / scale), float(y1s[index] / scale)
                x2, y2 = float(x2s[index] / scale), float(y2s[index] / scale)
                bw, bh = x2 - x1, y2 - y1
                if bw <= 1 or bh <= 1:
                    continue
                points = (
                    keypoints[index].reshape(5, 2) + selected_centers[index]
                ) / scale
                detections.append(
                    (x1, y1, bw, bh, float(scores[position]), points.astype(np.float32))
                )
        return detections

    def _enhance_image(self, image):
        """Shadow-lifting local-contrast variant for dim / backlit photos."""
        cv, np = self.cv, self.np
        try:
            lab = cv.cvtColor(image, cv.COLOR_BGR2LAB)
            lightness, a_channel, b_channel = cv.split(lab)
            mean_lightness = float(lightness.mean())
            gamma = 0.55 if mean_lightness < 95 else (0.72 if mean_lightness < 140 else 0.88)
            table = np.clip(
                ((np.arange(256, dtype=np.float32) / 255.0) ** gamma) * 255.0, 0, 255
            ).astype(np.uint8)
            lightness = cv.LUT(lightness, table)
            lightness = cv.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(lightness)
            return cv.cvtColor(cv.merge((lightness, a_channel, b_channel)), cv.COLOR_LAB2BGR)
        except Exception:
            return None

    def _enhance_crop(self, crop):
        """Lift an underexposed aligned face crop before extracting features."""
        cv, np = self.cv, self.np
        try:
            lab = cv.cvtColor(crop, cv.COLOR_BGR2LAB)
            lightness, a_channel, b_channel = cv.split(lab)
            mean_lightness = float(lightness.mean())
            if mean_lightness >= 85:
                return crop
            gamma = 0.68 if mean_lightness < 55 else 0.82
            table = np.clip(
                ((np.arange(256, dtype=np.float32) / 255.0) ** gamma) * 255.0, 0, 255
            ).astype(np.uint8)
            lightness = cv.LUT(lightness, table)
            lightness = cv.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4)).apply(lightness)
            return cv.cvtColor(cv.merge((lightness, a_channel, b_channel)), cv.COLOR_LAB2BGR)
        except Exception:
            return crop

    def _nms_candidates(self, candidates):
        ranked = sorted(candidates, key=lambda item: float(item[4]), reverse=True)
        kept = []
        for candidate in ranked:
            if any(
                self._box_iou(candidate[:4], other[:4]) >= self.MERGE_IOU_THRESHOLD
                for other in kept
            ):
                continue
            kept.append(candidate)
        return kept

    def _align_face(self, image, points):
        cv, np = self.cv, self.np
        source = np.asarray(points, dtype=np.float32).reshape(5, 2)
        target = np.asarray(self.ARCFACE_DST, dtype=np.float32)
        try:
            matrix, _ = cv.estimateAffinePartial2D(source, target, method=cv.LMEDS)
        except Exception:
            matrix = None
        if matrix is None or not np.isfinite(matrix).all():
            return None
        return cv.warpAffine(
            image, matrix, (112, 112), flags=cv.INTER_LINEAR,
            borderMode=cv.BORDER_CONSTANT, borderValue=0,
        )

    def _box_landmarks(self, box):
        x, y, w, h = (float(value) for value in box)
        return (
            (x + 0.32 * w, y + 0.38 * h),
            (x + 0.68 * w, y + 0.38 * h),
            (x + 0.50 * w, y + 0.55 * h),
            (x + 0.36 * w, y + 0.74 * h),
            (x + 0.64 * w, y + 0.74 * h),
        )

    def _embed_crop(self, crop):
        cv, np = self.cv, self.np
        blob = cv.dnn.blobFromImage(
            crop, 1.0 / 127.5, (112, 112), (127.5, 127.5, 127.5), swapRB=True
        )
        output = self.recognizer.run(None, {self.recognizer_input: blob})[0]
        vector = np.asarray(output, dtype=np.float32).reshape(-1)
        return np.asarray(_unit(vector), dtype=np.float32)

    def _embed_image_box(self, image, box, points=None):
        crop = self._align_face(image, points) if points is not None else None
        if crop is None:
            x, y, w, h = (int(round(float(value))) for value in box)
            height, width = image.shape[:2]
            left, top = max(0, x), max(0, y)
            right, bottom = min(width, x + w), min(height, y + h)
            if right <= left or bottom <= top:
                raise ValueError("手动人脸框无效")
            crop = self.cv.resize(image[top:bottom, left:right], (112, 112))
        crop = self._enhance_crop(crop)
        return self._embed_crop(crop)

    def detect(self, path) -> list[Detection]:
        if self.detector is None or self.recognizer is None:
            raise RuntimeError("请先加载本地人脸模型")
        cv, np = self.cv, self.np
        # Run the detector and recognizer on an EXIF-upright image so sideway
        # stored photos still get upright landmarks and reliable ArcFace
        # features.  Returned boxes are converted back to raw stored pixels.
        image, orientation, (raw_w, raw_h) = decode_upright_image(path, cv, np)
        h, w = image.shape[:2]
        max_side = 1600
        scale = min(1.0, max_side / max(w, h))
        small = (
            cv.resize(image, (max(1, round(w * scale)), max(1, round(h * scale))),
                      interpolation=cv.INTER_AREA)
            if scale < 1 else image
        )
        sh, sw = small.shape[:2]
        to_full_x, to_full_y = w / sw, h / sh

        candidates = []

        def collect(probe, enhanced):
            for x, y, bw, bh, score, points in self._detect_probe(probe):
                mapped = points.copy()
                mapped[:, 0] *= to_full_x
                mapped[:, 1] *= to_full_y
                candidates.append(
                    (x * to_full_x, y * to_full_y, bw * to_full_x, bh * to_full_y,
                     score, mapped, bool(enhanced))
                )

        collect(small, False)
        lightness = float(cv.cvtColor(small, cv.COLOR_BGR2LAB)[:, :, 0].mean())
        if not candidates or lightness < self.DARK_LIGHTNESS:
            enhanced = self._enhance_image(small)
            if enhanced is not None:
                collect(enhanced, True)
        result = []
        min_image_side = max(1, min(w, h))
        for x, y, bw, bh, _score, points, enhanced in self._nms_candidates(candidates):
            # Tiny low-confidence detections are usually background posters or
            # accidental faces in a crowd; keep clear tiny faces (high score).
            if min(bw, bh) < min_image_side * SMALL_FACE_RATIO and _score < SMALL_FACE_SCORE:
                continue
            left, top = max(0, math.floor(x)), max(0, math.floor(y))
            right, bottom = min(w, math.ceil(x + bw)), min(h, math.ceil(y + bh))
            if right <= left or bottom <= top:
                continue
            display_box = (left, top, right - left, bottom - top)
            raw_face = image[top:bottom, left:right]
            brightness = (
                float(cv.cvtColor(raw_face, cv.COLOR_BGR2GRAY).mean())
                if raw_face.size else 0.0
            )
            crop = self._align_face(image, points)
            if crop is not None and enhanced:
                crop = self._enhance_crop(crop)
            if crop is None:
                crop = cv.resize(raw_face, (112, 112))
            feature = self._embed_crop(crop)
            clothing = clothing_feature(cv, np, image, display_box)
            raw = orient_face_box(display_box, raw_w, raw_h, orientation, inverse=True)
            rx1 = max(0, int(round(raw[0])))
            ry1 = max(0, int(round(raw[1])))
            rx2 = min(max(1, raw_w), int(round(raw[0] + raw[2])))
            ry2 = min(max(1, raw_h), int(round(raw[1] + raw[3])))
            if rx2 <= rx1 or ry2 <= ry1:
                continue
            box = (rx1, ry1, rx2 - rx1, ry2 - ry1)
            result.append(
                Detection(box, tuple(map(float, feature)), clothing, brightness)
            )
        return result

    def embed_box(self, path, box):
        """Extract an ArcFace embedding and clothing descriptor for a drawn box.

        ``box`` is in raw stored-pixel coordinates (the canonical database and
        overlay space).  Detection/alignment/cropping run on the EXIF-upright
        image so the resulting embedding stays consistent with detect().
        """
        if self.detector is None or self.recognizer is None:
            raise RuntimeError("请先加载本地人脸模型")
        cv, np = self.cv, self.np
        image, orientation, (raw_w, raw_h) = decode_upright_image(path, cv, np)
        height, width = image.shape[:2]
        x, y, w, h = (float(value) for value in box)
        if raw_w and raw_h and orientation not in (0, 1):
            dx, dy, dw, dh = orient_face_box(
                (x, y, w, h), raw_w, raw_h, orientation, inverse=False
            )
            x, y, w, h = dx, dy, dw, dh
        x, y = max(0.0, x), max(0.0, y)
        w, h = min(float(width) - x, w), min(float(height) - y, h)
        if w < 4 or h < 4:
            raise ValueError("手动人脸框太小")
        box = (x, y, w, h)
        points = None
        # Re-run SCRFD on an upscaled local crop to recover landmarks even when
        # the global detection missed this face (small / dark / occluded).
        pad = 0.75 * max(w, h)
        cx, cy = x + w / 2.0, y + h / 2.0
        left = max(0, int(math.floor(cx - w / 2.0 - pad)))
        top = max(0, int(math.floor(cy - h / 2.0 - pad)))
        right = min(width, int(math.ceil(cx + w / 2.0 + pad)))
        bottom = min(height, int(math.ceil(cy + h / 2.0 + pad)))
        if right - left > 4 and bottom - top > 4:
            crop_image = image[top:bottom, left:right]
            probes = [crop_image]
            enhanced = self._enhance_image(crop_image)
            if enhanced is not None:
                probes.append(enhanced)
            best = None
            for probe in probes:
                for bx, by, bw, bh, score, kp in self._nms_candidates(
                    self._detect_probe(probe)
                ):
                    full_box = (bx + left, by + top, bw, bh)
                    iou = _iou_xywh(box, full_box)
                    center_x, center_y = bx + left + bw / 2.0, by + top + bh / 2.0
                    inside = x <= center_x <= x + w and y <= center_y <= y + h
                    if iou >= 0.25 or inside:
                        mapped = kp.copy()
                        mapped[:, 0] += left
                        mapped[:, 1] += top
                        if best is None or score > best[0]:
                            best = (score, mapped)
                if best is not None:
                    break
            if best is not None:
                points = best[1]
        if points is None:
            points = self._box_landmarks(box)
        feature = self._embed_image_box(image, box, points)
        clothing = clothing_feature(cv, np, image, box)
        left, top = max(0, int(round(x))), max(0, int(round(y)))
        right = min(width, max(left + 1, int(round(x + w))))
        bottom = min(height, max(top + 1, int(round(y + h))))
        face = image[top:bottom, left:right]
        brightness = (
            float(cv.cvtColor(face, cv.COLOR_BGR2GRAY).mean()) if face.size else 0.0
        )
        return tuple(map(float, feature)), tuple(map(float, clothing)), brightness


@dataclass(frozen=True)
class Group:
    id: int
    name: str | None
    face_count: int
    photo_count: int
    locked: bool = False


@dataclass(frozen=True)
class Member:
    id: int
    group_id: int
    path: str
    bbox: tuple[int, int, int, int]


@dataclass
class ScanReport:
    scanned: int = 0
    skipped: int = 0
    removed: int = 0
    errors: dict[str, str] = field(default_factory=dict)
    cancelled: bool = False


def _unit(values):
    values = tuple(map(float, values))
    n = math.hypot(*values)
    if not math.isfinite(n) or not n:
        raise ValueError("无效的人脸特征")
    return tuple(v/n for v in values)


def _stamp(path):
    st = path.stat()
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("不是普通文件")
    return st.st_size, st.st_mtime_ns


# OpenCV/Pillow can decode these directly. Camera RAW and layered formats often
# cannot, but the camera/export sidecar JPG has the same composition and EXIF.
DIRECT_DECODE_SUFFIXES = {
    ".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp", ".gif",
}
PROXY_SUFFIX_PRIORITY = (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff")


def face_detection_source(path: str | Path) -> Path:
    """Return a same-stem decoded proxy for RAW/PSD when one exists.

    The returned file is only used for detection pixels and dimensions.  The
    caller decides which library identity/path the resulting face records use.
    """
    source = Path(path)
    if source.suffix.lower() in DIRECT_DECODE_SUFFIXES:
        return source
    try:
        siblings = [
            candidate for candidate in source.parent.iterdir()
            if candidate.is_file()
            and candidate.stem.casefold() == source.stem.casefold()
            and candidate.suffix.lower() in PROXY_SUFFIX_PRIORITY
        ]
    except OSError:
        return source
    for suffix in PROXY_SUFFIX_PRIORITY:
        for candidate in siblings:
            if candidate.suffix.lower() == suffix:
                return candidate
    return source


def measure_face_brightness(path: str | Path, box) -> float | None:
    """Mean luma (0-255) of a stored-pixel face box in its upright display image."""
    try:
        from PIL import Image
        from archive_core import decode_pixels
        source = Path(path)
        with Image.open(source) as image:
            orientation = int(image.getexif().get(274, 1) or 1)
            raw_w, raw_h = image.size
        display_box = orient_face_box(box, raw_w, raw_h, orientation)
        picture = decode_pixels(source, (480, 480), True)
        display_w, display_h = (
            (raw_h, raw_w) if orientation in (5, 6, 7, 8)
            else (max(1, raw_w), max(1, raw_h))
        )
        sx, sy = picture.width / max(1, display_w), picture.height / max(1, display_h)
        x, y, w, h = display_box
        left = max(0, min(picture.width, int(round(x * sx))))
        top = max(0, min(picture.height, int(round(y * sy))))
        right = max(left + 1, min(picture.width, int(round((x + w) * sx))))
        bottom = max(top + 1, min(picture.height, int(round((y + h) * sy))))
        face = picture.crop((left, top, right, bottom)).convert("L")
        if face.width < 1 or face.height < 1:
            return None
        face = face.resize((16, 16), Image.Resampling.BILINEAR)
        data = face.tobytes()
        return float(sum(data) / len(data)) if data else None
    except Exception:
        return None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS photos(path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, model TEXT);
CREATE TABLE IF NOT EXISTS photo_overrides(path TEXT PRIMARY KEY, skip_detect INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS people(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, locked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS faces(id INTEGER PRIMARY KEY AUTOINCREMENT,
    person INTEGER NOT NULL REFERENCES people(id),
    path TEXT NOT NULL REFERENCES photos(path) ON DELETE CASCADE,
    x INTEGER, y INTEGER, w INTEGER, h INTEGER, feature BLOB NOT NULL, clothing BLOB,
    manual INTEGER NOT NULL DEFAULT 0, brightness REAL);
CREATE INDEX IF NOT EXISTS face_person ON faces(person,id);
CREATE INDEX IF NOT EXISTS face_photo ON faces(path);
"""


class FaceLibrary:
    """SQLite operations; own and close this object on its creating thread.

    Looser than the original build: the same person was being split into several
    groups because only the oldest exemplar of each group was compared and an
    ambiguous runner-up forced a new group. Now every stored face of a group is a
    candidate, ties go to the best score, and a matching outfit adds a small
    bonus near the threshold. coalesce() then merges leftover fragments.
    """
    @classmethod
    def database_path(cls, root) -> Path:
        resolved = Path(root).expanduser().resolve(strict=False)
        return root_data_dir("faces", resolved) / "faces.sqlite3"

    @classmethod
    def database_exists(cls, root) -> bool:
        return cls.database_path(root).is_file()

    def __init__(self, root, *, named_threshold=0.52, unknown_threshold=0.56, merge_threshold=0.55,
                 clothing_bonus=0.10, clothing_match=0.85):
        self.root = Path(root).resolve(strict=True)
        if not all(0 <= value <= 1 for value in (named_threshold, unknown_threshold, merge_threshold, clothing_match, clothing_bonus)):
            raise ValueError("余弦阈值应在 0 到 1 之间")
        self.named_threshold, self.unknown_threshold = named_threshold, unknown_threshold
        self.merge_threshold = merge_threshold
        self.clothing_bonus, self.clothing_match = clothing_bonus, clothing_match
        folder = root_data_dir("faces", self.root)
        folder.mkdir(parents=True, exist_ok=True)
        self.db_path = folder / "faces.sqlite3"
        check_database_path(self.db_path)
        local = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LocalFrame"
        for legacy in (self.root / ".localframe" / "faces.sqlite3",
                       local / "data" / "faces" / root_key(self.root) / "faces.sqlite3"):
            if migrate_sqlite(legacy, self.db_path):
                break
        self.db = sqlite3.connect(self.db_path, timeout=3)
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(_SCHEMA)
            self._migrate()
        except BaseException:
            self.close()
            raise

    def _migrate(self):
        """Add columns introduced after the first library layout in place."""
        with self.db:
            face_columns = {row[1] for row in self.db.execute("PRAGMA table_info(faces)")}
            if "clothing" not in face_columns:
                self.db.execute("ALTER TABLE faces ADD COLUMN clothing BLOB")
            if "manual" not in face_columns:
                self.db.execute("ALTER TABLE faces ADD COLUMN manual INTEGER NOT NULL DEFAULT 0")
            if "brightness" not in face_columns:
                self.db.execute("ALTER TABLE faces ADD COLUMN brightness REAL")
            photo_columns = {row[1] for row in self.db.execute("PRAGMA table_info(photos)")}
            if "model" not in photo_columns:
                self.db.execute("ALTER TABLE photos ADD COLUMN model TEXT")
            people_columns = {row[1] for row in self.db.execute("PRAGMA table_info(people)")}
            if "locked" not in people_columns:
                self.db.execute("ALTER TABLE people ADD COLUMN locked INTEGER NOT NULL DEFAULT 0")

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def groups(self) -> list[Group]:
        return [Group(*row) for row in self.db.execute("""
            SELECT p.id,name,count(f.id),count(DISTINCT f.path),COALESCE(p.locked,0)
            FROM people p
            JOIN faces f ON p.id=f.person GROUP BY p.id ORDER BY name IS NULL,name,p.id""")]

    def members(self, group_id) -> list[Member]:
        return [Member(fid, group_id, str(self.root / path), tuple(box))
                for fid, path, *box in self.db.execute(
                    "SELECT id,path,x,y,w,h FROM faces WHERE person=? ORDER BY path,id", (group_id,))]

    def group_covers(self) -> dict[int, Member]:
        """One cover face per group: the brightest indexed face, ties by face id."""
        rows = self.db.execute(
            """SELECT f.id, f.person, f.path, f.x, f.y, f.w, f.h
               FROM faces f JOIN people p ON p.id=f.person
               ORDER BY f.person, COALESCE(f.brightness, -1) DESC, f.id ASC"""
        ).fetchall()
        covers = {}
        for face_id, group_id, path, x, y, w, h in rows:
            if group_id not in covers:
                covers[int(group_id)] = Member(
                    int(face_id), int(group_id), str(self.root / path), (x, y, w, h)
                )
        return covers

    def backfill_brightness(self, *, cancel=lambda: False, progress=None) -> int:
        """Fill face brightness for libraries created before covers used it."""
        rows = self.db.execute(
            "SELECT id, path, x, y, w, h FROM faces WHERE brightness IS NULL ORDER BY path, id"
        ).fetchall()
        if not rows:
            return 0
        from PIL import Image
        from archive_core import decode_pixels
        grouped = {}
        for face_id, path, x, y, w, h in rows:
            grouped.setdefault(str(path), []).append(
                (int(face_id), (int(x), int(y), int(w), int(h)))
            )
        updates = []
        done = 0
        for relative, faces in grouped.items():
            if cancel():
                break
            full = self.root / relative
            try:
                with Image.open(full) as source_image:
                    orientation = int(source_image.getexif().get(274, 1) or 1)
                    raw_w, raw_h = source_image.size
                picture = decode_pixels(full, (480, 480), True)
                display_w, display_h = (
                    (raw_h, raw_w) if orientation in (5, 6, 7, 8)
                    else (max(1, raw_w), max(1, raw_h))
                )
                sx = picture.width / display_w
                sy = picture.height / display_h
                for face_id, box in faces:
                    try:
                        display_box = orient_face_box(box, raw_w, raw_h, orientation)
                        x, y, w, h = display_box
                        left = max(0, min(picture.width, int(round(x * sx))))
                        top = max(0, min(picture.height, int(round(y * sy))))
                        right = max(left + 1, min(picture.width, int(round((x + w) * sx))))
                        bottom = max(top + 1, min(picture.height, int(round((y + h) * sy))))
                        face = picture.crop((left, top, right, bottom)).convert("L")
                        face = face.resize((16, 16), Image.Resampling.BILINEAR)
                        data = face.tobytes()
                        value = float(sum(data) / len(data)) if data else 0.0
                    except Exception:
                        value = 0.0
                    updates.append((value, face_id))
            except Exception:
                # Mark undecodable legacy faces so every reload does not retry them.
                updates.extend((0.0, face_id) for face_id, _box in faces)
            done += len(faces)
            if progress:
                progress(done, len(rows))
        if updates:
            with self.db:
                self.db.executemany("UPDATE faces SET brightness=? WHERE id=?", updates)
        return len(updates)

    def _require_group(self, gid):
        if not self.db.execute("SELECT 1 FROM people WHERE id=?", (gid,)).fetchone():
            raise ValueError("人物分组不存在")

    def rename(self, group_id, name):
        with self.db:
            self._require_group(group_id)
            self.db.execute("UPDATE people SET name=?, locked=1 WHERE id=?", ((name or "").strip() or None, group_id))

    def set_locked(self, group_id, locked: bool) -> None:
        with self.db:
            self._require_group(group_id)
            self.db.execute("UPDATE people SET locked=? WHERE id=?", (1 if locked else 0, group_id))

    def set_all_locked(self, locked: bool) -> int:
        """Lock or unlock every populated person group in this root library."""
        with self.db:
            cursor = self.db.execute(
                """UPDATE people SET locked=?
                   WHERE id IN (SELECT DISTINCT person FROM faces)""",
                (1 if locked else 0,),
            )
            return int(cursor.rowcount)

    def reset(self) -> None:
        """Clear scan marks for unlocked groups, preserving locked groups.

        Used by the explicit "重新扫描" action: unlocked groups, faces, photo
        stamps and skip-detect overrides are forgotten so the next scan rebuilds
        them from scratch.  Locked groups and their faces/photo stamps stay
        untouched so the subsequent scan skips their photos and never rewrites
        or merges into them.  Original photos, catalog marks and XMP sidecars
        are untouched.
        """
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            locked_ids = [
                int(row[0]) for row in self.db.execute(
                    "SELECT DISTINCT p.id FROM people p JOIN faces f ON f.person=p.id "
                    "WHERE COALESCE(p.locked,0)=1"
                )
            ]
            if locked_ids:
                marks = ",".join("?" for _ in locked_ids)
                locked_paths = [
                    row[0] for row in self.db.execute(
                        f"SELECT DISTINCT path FROM faces WHERE person IN ({marks})",
                        locked_ids,
                    )
                ]
                self.db.execute(
                    f"DELETE FROM faces WHERE person NOT IN ({marks})", locked_ids
                )
                self.db.execute(
                    f"DELETE FROM people WHERE id NOT IN ({marks})", locked_ids
                )
                if locked_paths:
                    path_marks = ",".join("?" for _ in locked_paths)
                    self.db.execute(
                        f"DELETE FROM photos WHERE path NOT IN ({path_marks})",
                        locked_paths,
                    )
                    self.db.execute(
                        f"DELETE FROM photo_overrides WHERE path NOT IN ({path_marks})",
                        locked_paths,
                    )
                else:
                    self.db.execute("DELETE FROM photos")
                    self.db.execute("DELETE FROM photo_overrides")
                return
            self.db.execute("DELETE FROM faces")
            self.db.execute("DELETE FROM people")
            self.db.execute("DELETE FROM photos")
            self.db.execute("DELETE FROM photo_overrides")
            try:
                self.db.execute(
                    "DELETE FROM sqlite_sequence WHERE name IN ('faces','people')"
                )
            except sqlite3.Error:
                pass

    def delete_all_groups(self) -> dict:
        """Delete every unlocked person group and its face boxes.

        Locked groups are kept intact (members, names and photos) so a clear
        action can never wipe groups the user explicitly locked.  Photos and
        their catalog/sidecar data are retained.  Paths whose unlocked faces
        were removed are marked as manually cleared so a later incremental
        scan does not silently recreate them; the explicit "重新扫描" action
        clears that marker and recognizes everything again.
        """
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            locked_ids = [
                int(row[0]) for row in self.db.execute(
                    "SELECT DISTINCT p.id FROM people p JOIN faces f ON f.person=p.id "
                    "WHERE COALESCE(p.locked,0)=1"
                )
            ]
            if locked_ids:
                marks = ",".join("?" for _ in locked_ids)
                locked_face_paths = {
                    row[0] for row in self.db.execute(
                        f"SELECT DISTINCT path FROM faces WHERE person IN ({marks})",
                        locked_ids,
                    )
                }
                deleted_paths = [
                    row[0] for row in self.db.execute(
                        f"SELECT DISTINCT path FROM faces "
                        f"WHERE person IS NULL OR person NOT IN ({marks})",
                        locked_ids,
                    )
                ]
                faces = int(self.db.execute(
                    f"SELECT COUNT(*) FROM faces "
                    f"WHERE person IS NULL OR person NOT IN ({marks})",
                    locked_ids,
                ).fetchone()[0])
                groups = int(self.db.execute(
                    f"SELECT COUNT(*) FROM people WHERE id NOT IN ({marks})",
                    locked_ids,
                ).fetchone()[0])
                self.db.execute(
                    f"DELETE FROM faces WHERE person IS NULL OR person NOT IN ({marks})",
                    locked_ids,
                )
                self.db.execute(
                    f"DELETE FROM people WHERE id NOT IN ({marks})", locked_ids
                )
                paths = [p for p in deleted_paths if p not in locked_face_paths]
            else:
                paths = [
                    row[0] for row in self.db.execute(
                        "SELECT DISTINCT path FROM faces"
                    )
                ]
                groups = int(self.db.execute(
                    "SELECT COUNT(*) FROM people"
                ).fetchone()[0])
                faces = int(self.db.execute(
                    "SELECT COUNT(*) FROM faces"
                ).fetchone()[0])
                self.db.execute("DELETE FROM faces")
                self.db.execute("DELETE FROM people")
            for path_key in paths:
                self.db.execute(
                    "INSERT OR REPLACE INTO photo_overrides(path, skip_detect) VALUES(?,1)",
                    (path_key,),
                )
            return {"groups": groups, "faces": faces}

    def _clear_stale_auto_faces(self, model_id: str, preserve_locked=False) -> int:
        """Before a model-upgrade rescan, drop old automatic faces from stale
        unnamed groups so their polluted centroids cannot attract new faces.

        Named groups and manual boxes are kept (manual boxes have their
        embeddings refreshed by _manual_embedding_updates(force=True)).
        With preserve_locked, locked groups are never touched either.
        """
        if not model_id:
            return 0
        locked_clause = (
            " AND person NOT IN (SELECT id FROM people WHERE COALESCE(locked,0)=1)"
            if preserve_locked else ""
        )
        with self.db:
            cursor = self.db.execute(
                """DELETE FROM faces
                   WHERE COALESCE(manual,0)=0
                     AND person NOT IN (
                         SELECT id FROM people
                         WHERE name IS NOT NULL AND TRIM(name)<>''
                     )
                     AND path IN (
                         SELECT path FROM photos
                         WHERE COALESCE(model,'') <> ?
                     )""" + locked_clause,
                (model_id,),
            )
            self._prune()
            return int(cursor.rowcount)

    def locked_photo_keys(self) -> set[str]:
        return {
            row[0]
            for row in self.db.execute("""
                SELECT DISTINCT f.path
                FROM faces f JOIN people p ON p.id=f.person
                WHERE COALESCE(p.locked,0)=1
            """)
        }

    def merge(self, source_id, target_id):
        """Move all members to target and keep the target name."""
        if source_id == target_id:
            raise ValueError("不能合并同一组")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self._require_group(source_id)
            self._require_group(target_id)
            self.db.execute("UPDATE faces SET person=? WHERE person=?", (target_id, source_id))
            self.db.execute("UPDATE people SET locked=1 WHERE id=?", (target_id,))
            self.db.execute("DELETE FROM people WHERE id=?", (source_id,))

    def move_faces(self, face_ids, target_id, source_id=None) -> int:
        """Move selected face records into an already named person group.

        This changes only the local face-library assignment. Original image
        files and catalog marks are never moved. A non-empty source is locked
        so automatic coalescing does not immediately undo the manual choice;
        an emptied source group is removed.
        """
        ids = {int(face_id) for face_id in face_ids}
        if not ids:
            raise ValueError("请选择要移动的人脸")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            target = self.db.execute(
                "SELECT name FROM people WHERE id=?", (target_id,)
            ).fetchone()
            if target is None:
                raise ValueError("目标人物分组不存在")
            if not (target[0] or "").strip():
                raise ValueError("目标分组尚未命名，请先命名后再移动")

            placeholders = ",".join("?" for _ in ids)
            existing_ids = {
                row[0] for row in self.db.execute(
                    f"SELECT id FROM faces WHERE id IN ({placeholders})", tuple(ids)
                )
            }
            if existing_ids != ids:
                raise ValueError("部分人脸记录不存在")

            if source_id is not None:
                self._require_group(source_id)
                source_face_ids = {
                    row[0] for row in self.db.execute(
                        "SELECT id FROM faces WHERE person=?", (source_id,)
                    )
                }
                if not ids <= source_face_ids:
                    raise ValueError("所选人脸不属于当前分组")

            self.db.executemany(
                "UPDATE faces SET person=? WHERE id=?",
                ((target_id, face_id) for face_id in ids),
            )
            self.db.execute("UPDATE people SET locked=1 WHERE id=?", (target_id,))
            if source_id is not None and source_id != target_id:
                remaining = self.db.execute(
                    "SELECT COUNT(*) FROM faces WHERE person=?", (source_id,)
                ).fetchone()[0]
                if remaining == 0:
                    self.db.execute("DELETE FROM people WHERE id=?", (source_id,))
                else:
                    self.db.execute("UPDATE people SET locked=1 WHERE id=?", (source_id,))
        return len(ids)

    def delete_group(self, group_id) -> int:
        """Delete one local person group and its face-index records.

        Original photos, catalog ratings and sidecar files are never deleted.
        The photos scan-state rows are also retained so rescanning an unchanged
        library does not unexpectedly recreate deleted face detections.
        """
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self._require_group(group_id)
            affected_paths = [
                row[0] for row in self.db.execute(
                    "SELECT DISTINCT path FROM faces WHERE person=?", (group_id,)
                )
            ]
            face_count = self.db.execute(
                "SELECT COUNT(*) FROM faces WHERE person=?", (group_id,)
            ).fetchone()[0]
            self.db.execute("DELETE FROM faces WHERE person=?", (group_id,))
            self.db.execute("DELETE FROM people WHERE id=?", (group_id,))
            for path_key in affected_paths:
                remaining = self.db.execute(
                    "SELECT COUNT(*) FROM faces WHERE path=?", (path_key,)
                ).fetchone()[0]
                if remaining == 0:
                    self.db.execute(
                        "INSERT OR REPLACE INTO photo_overrides(path, skip_detect) VALUES(?,1)",
                        (path_key,),
                    )
            return int(face_count)

    def find_named_group(self, name: str):
        """Find a same-name person group in this root library only."""
        wanted = normalize_person_name(name).casefold()
        if not wanted:
            return None
        rows = self.db.execute(
            """SELECT id, name FROM people
               WHERE name IS NOT NULL AND TRIM(name)<>''
               ORDER BY COALESCE(locked,0) DESC, id"""
        )
        for group_id, stored_name in rows:
            if normalize_person_name(stored_name).casefold() == wanted:
                return int(group_id)
        return None

    def delete_face(self, face_id: int) -> dict:
        """Remove one face box from the local index without touching disk files.

        When the last box on a photo is removed, remember that the photo was
        manually cleared so on-demand detection does not immediately recreate it.
        """
        row = self.db.execute(
            "SELECT person, path FROM faces WHERE id=?", (int(face_id),)
        ).fetchone()
        if row is None:
            raise ValueError("人脸记录不存在")
        person_id, path_key = int(row[0]), str(row[1])
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("DELETE FROM faces WHERE id=?", (int(face_id),))
            remaining = self.db.execute(
                "SELECT COUNT(*) FROM faces WHERE path=?", (path_key,)
            ).fetchone()[0]
            if remaining == 0:
                self.db.execute(
                    "INSERT OR REPLACE INTO photo_overrides(path, skip_detect) VALUES(?,1)",
                    (path_key,),
                )
            self._prune()
        return {
            "key": path_key,
            "deleted_face_id": int(face_id),
            "remaining": int(remaining),
            "person_id": person_id,
        }

    @staticmethod
    def relative_key(root: Path, path: str | Path) -> str:
        resolved_root = Path(root).expanduser().resolve(strict=False)
        resolved_path = Path(path).expanduser().resolve(strict=False)
        rel = resolved_path.relative_to(resolved_root)
        return Path(os.path.normcase(str(rel))).as_posix()

    def photo_model(self, relative_path: str) -> str:
        key = Path(os.path.normcase(str(relative_path))).as_posix()
        row = self.db.execute("SELECT model FROM photos WHERE path=?", (key,)).fetchone()
        return str(row[0] or "") if row else ""

    def _manual_embedding_updates(self, key, engine, source_path, *, force=False):
        """Recompute embeddings for legacy manual boxes when the model changes."""
        dimension = getattr(engine, "dimension", None)
        embed = getattr(engine, "embed_box", None)
        if not isinstance(dimension, int) or not callable(embed):
            return {}
        rows = self.db.execute(
            "SELECT id,x,y,w,h,feature,brightness FROM faces WHERE path=? AND manual=1", (key,)
        ).fetchall()
        updates = {}
        for face_id, x, y, w, h, blob, brightness in rows:
            if not force and len(blob or b"") == dimension * 4 and brightness is not None:
                continue
            try:
                values = embed(source_path, (x, y, w, h))
                vector, clothing = values[:2]
                measured = float(values[2]) if len(values) > 2 else brightness
                updates[int(face_id)] = (tuple(vector), tuple(clothing), measured)
            except Exception:
                continue
        return updates

    def photo_face_boxes(self, relative_path: str) -> list[dict]:
        key = Path(os.path.normcase(str(relative_path))).as_posix()
        rows = self.db.execute(
            """SELECT f.id, f.person, COALESCE(p.name, ''), f.x, f.y, f.w, f.h
               FROM faces f JOIN people p ON p.id=f.person
               WHERE f.path=? ORDER BY f.id""",
            (key,),
        ).fetchall()
        return [
            {
                "face_id": fid,
                "group_id": gid,
                "name": name or "",
                "bbox": (x, y, w, h),
            }
            for fid, gid, name, x, y, w, h in rows
        ]

    def ensure_photo_faces(self, relative_path: str, path: str | Path, detections,
                           *, model_id=None, engine=None) -> list[dict]:
        """Detect/index one opened photo on demand without a full-folder scan."""
        key = Path(os.path.normcase(str(relative_path))).as_posix()
        if not isinstance(model_id, str):
            model_id = None
        existing = self.db.execute("SELECT COUNT(*) FROM faces WHERE path=?", (key,)).fetchone()[0]
        current_model = self.photo_model(key)
        photo_exists = bool(self.db.execute(
            "SELECT 1 FROM photos WHERE path=?", (key,)
        ).fetchone())
        if existing > 0 and (model_id is None or current_model == model_id):
            return self.photo_face_boxes(key)
        if existing == 0:
            skipped = self.db.execute(
                "SELECT skip_detect FROM photo_overrides WHERE path=?", (key,)
            ).fetchone()
            if skipped and skipped[0]:
                return []
            if model_id is not None and photo_exists and current_model == model_id:
                return []
        image_path = Path(path)
        stamp = _stamp(image_path)
        prepared = []
        for detection in detections:
            box, vector = detection[0], detection[1]
            clothing = detection[2] if len(detection) > 2 else ()
            brightness = float(detection[3]) if len(detection) > 3 else 0.0
            prepared.append((
                box, _unit(vector), _unit(clothing) if clothing else (), brightness
            ))
        manual_updates = (
            self._manual_embedding_updates(
                key, engine, image_path,
                force=bool(model_id is not None and photo_exists and current_model != model_id),
            )
            if engine else {}
        )
        # 单图按需检测可能与后台全量人物扫描并发；原子检查，避免用空结果
        # 覆盖扫描刚写入的人脸框，也避免重复覆盖已升级过的照片。
        if existing == 0:
            self._replace(
                key, stamp, prepared, only_if_empty=True,
                model=model_id, manual_updates=manual_updates,
            )
        else:
            self._replace(
                key, stamp, prepared, only_if_model=current_model,
                model=model_id, manual_updates=manual_updates,
            )
        return self.photo_face_boxes(key)

    def add_manual_face(self, relative_path: str, source_path: str | Path, box,
                        *, feature=(), clothing=(), model=None, brightness=None) -> int:
        """Store a user-drawn face on the canonical proxy photo key.

        A real ArcFace embedding is stored when available so the manual box can
        immediately participate in cross-photo matching; an empty feature is
        still accepted as a degraded fallback when models are unavailable.
        """
        key = Path(os.path.normcase(str(relative_path))).as_posix()
        x, y, w, h = (int(round(float(value))) for value in box)
        if w < 4 or h < 4:
            raise ValueError("手动人脸框太小")
        x, y = max(0, x), max(0, y)
        w, h = max(4, w), max(4, h)
        source = Path(source_path)
        try:
            stamp = _stamp(source)
        except OSError:
            stamp = (None, None)
        vector = _unit(feature) if feature else ()
        feature_blob = struct.pack(f"<{len(vector)}f", *vector) if vector else b""
        cloth_value = _unit(clothing) if clothing else ()
        cloth_blob = (
            struct.pack(f"<{len(cloth_value)}f", *cloth_value) if cloth_value else None
        )
        model_id = model if isinstance(model, str) else None
        brightness_value = float(brightness) if brightness is not None else None
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO photos(path,size,mtime,model) VALUES(?,?,?,?)",
                (key, *stamp, model_id),
            )
            person_id = self.db.execute(
                "INSERT INTO people(name,locked) VALUES(NULL,1)"
            ).lastrowid
            cursor = self.db.execute(
                """INSERT INTO faces(person,path,x,y,w,h,feature,clothing,manual,brightness)
                   VALUES(?,?,?,?,?,?,?,?,1,?)""",
                (person_id, key, x, y, w, h, feature_blob, cloth_blob, brightness_value),
            )
            return int(cursor.lastrowid)

    def label_face_and_match(self, face_id: int, name: str) -> dict:
        """Name one face and propagate to confident unlocked unknown matches.

        Manual/named groups are never stolen.  A person is not assigned twice in
        the same photo, because two detected faces there usually belong to
        different people.
        """
        cleaned = normalize_person_name(name)
        if not cleaned:
            deleted = self.delete_face(int(face_id))
            return {
                "deleted": True,
                "group_id": None,
                "name": "",
                "face_ids": [],
                "auto_matched": 0,
                **deleted,
            }
        face = self.db.execute(
            "SELECT person, feature FROM faces WHERE id=?", (face_id,)
        ).fetchone()
        if face is None:
            raise ValueError("人脸记录不存在")
        current_id, feature_blob = face
        feature = struct.unpack(f"<{len(feature_blob)//4}f", feature_blob)

        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            existing = self.find_named_group(cleaned)
            if existing:
                target_id = existing
            else:
                current_name = self.db.execute(
                    "SELECT name FROM people WHERE id=?", (current_id,)
                ).fetchone()
                if current_name is not None and not (current_name[0] or "").strip():
                    self.db.execute(
                        "UPDATE people SET name=?, locked=1 WHERE id=?",
                        (cleaned, current_id),
                    )
                    target_id = current_id
                else:
                    target_id = self.db.execute(
                        "INSERT INTO people(name,locked) VALUES(?,1)", (cleaned,)
                    ).lastrowid

            affected_people = {current_id} if current_id != target_id else set()
            self.db.execute(
                "UPDATE faces SET person=? WHERE id=?", (target_id, face_id)
            )

            occupied_paths = {
                row[0]
                for row in self.db.execute(
                    "SELECT path FROM faces WHERE person=?", (target_id,)
                )
            }
            target_features = []
            for (blob,) in self.db.execute(
                "SELECT feature FROM faces WHERE person=?", (target_id,)
            ):
                values = struct.unpack(f"<{len(blob or b'')//4}f", blob or b"")
                if values and len(values) == len(feature):
                    target_features.append(values)

            candidates = self.db.execute(
                """SELECT f.id, f.feature, f.path
                   FROM faces f JOIN people p ON p.id=f.person
                   WHERE f.person != ?
                     AND p.name IS NULL
                     AND COALESCE(p.locked,0)=0
                   ORDER BY f.id""",
                (target_id,),
            ).fetchall()
            scored = []
            for candidate_id, blob, photo_path in candidates:
                if photo_path in occupied_paths or not blob:
                    continue
                vector = struct.unpack(f"<{len(blob)//4}f", blob)
                if not vector or not target_features or len(vector) != len(target_features[0]):
                    continue
                score = max(
                    (sum(a * b for a, b in zip(vector, target)) for target in target_features),
                    default=0.0,
                )
                if score >= self.named_threshold:
                    scored.append((score, candidate_id, photo_path))
            scored.sort(reverse=True)

            matched_ids = []
            for _score, candidate_id, photo_path in scored:
                if photo_path in occupied_paths:
                    continue
                person_id = self.db.execute(
                    "SELECT person FROM faces WHERE id=?", (candidate_id,)
                ).fetchone()[0]
                affected_people.add(person_id)
                self.db.execute(
                    "UPDATE faces SET person=? WHERE id=?", (target_id, candidate_id)
                )
                occupied_paths.add(photo_path)
                matched_ids.append(candidate_id)

            self.db.execute("UPDATE people SET locked=1 WHERE id=?", (target_id,))
            all_face_ids = [int(face_id), *matched_ids]
            if affected_people:
                placeholders = ",".join("?" for _ in affected_people)
                self.db.execute(
                    f"DELETE FROM people WHERE id IN ({placeholders}) "
                    "AND NOT EXISTS(SELECT 1 FROM faces WHERE person=people.id)",
                    tuple(affected_people),
                )
            self._prune()
            target_name = self.db.execute(
                "SELECT name FROM people WHERE id=?", (target_id,)
            ).fetchone()[0]

        return {
            "group_id": target_id,
            "name": target_name or cleaned,
            "face_ids": all_face_ids,
            "auto_matched": len(matched_ids),
        }

    def named_groups(self) -> list[tuple[int, str, int]]:
        return [
            (group.id, group.name, group.photo_count)
            for group in self.groups()
            if (group.name or "").strip()
        ]

    def named_path_map(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        rows = self.db.execute(
            """SELECT f.path, p.name FROM faces f
               JOIN people p ON p.id=f.person
               WHERE p.name IS NOT NULL AND TRIM(p.name)<>''
               ORDER BY p.name, f.path"""
        )
        for relative_path, name in rows:
            result.setdefault(relative_path, [])
            if name not in result[relative_path]:
                result[relative_path].append(name)
        return result

    def split(self, group_id, face_ids, name=None) -> int:
        ids = set(face_ids)
        if not ids:
            raise ValueError("请选择要拆分的人脸")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            members = {r[0] for r in self.db.execute("SELECT id FROM faces WHERE person=?", (group_id,))}
            if not ids < members:
                raise ValueError("必须选择原组的一部分人脸")
            gid = self.db.execute("INSERT INTO people(name,locked) VALUES(?,1)", ((name or "").strip() or None,)).lastrowid
            self.db.execute("UPDATE people SET locked=1 WHERE id=?", (group_id,))
            self.db.executemany("UPDATE faces SET person=? WHERE id=?", ((gid, i) for i in ids))
        return gid

    def _candidates(self, exclude_path, exclude_locked=False):
        """Return one normalized centroid per (group, feature dimension).

        Comparing a new face with the group centroid instead of its single
        nearest neighbour prevents chain drift: A matches B and B matches C no
        longer puts A and C (clearly different people) in the same group.
        """
        query = """SELECT f.person, p.name, f.feature, f.clothing
                   FROM faces f JOIN people p ON p.id=f.person WHERE f.path != ?"""
        if exclude_locked:
            query += " AND COALESCE(p.locked,0)=0"
        totals = {}
        for gid, name, blob, cloth_blob in self.db.execute(query, (exclude_path,)):
            if not blob or len(blob) % 4:
                continue
            dimension = len(blob) // 4
            key = (gid, dimension)
            entry = totals.get(key)
            if entry is None:
                entry = [name, [0.0] * dimension, 0, None, 0]
                totals[key] = entry
            values = struct.unpack(f"<{dimension}f", blob)
            for index, value in enumerate(values):
                entry[1][index] += value
            entry[2] += 1
            if cloth_blob and len(cloth_blob) % 4 == 0:
                cloth_values = struct.unpack(f"<{len(cloth_blob)//4}f", cloth_blob)
                if entry[3] is None:
                    entry[3] = [0.0] * len(cloth_values)
                if len(entry[3]) == len(cloth_values):
                    for index, value in enumerate(cloth_values):
                        entry[3][index] += value
                    entry[4] += 1
        result = []
        for (gid, dimension), (name, sums, count, cloth_sums, cloth_count) in totals.items():
            norm = math.sqrt(sum(value * value for value in sums))
            if norm <= 0:
                continue
            centroid = tuple(value / norm for value in sums)
            clothing = ()
            if cloth_sums is not None and cloth_count:
                cloth_norm = math.sqrt(sum(value * value for value in cloth_sums))
                if cloth_norm > 0:
                    clothing = tuple(value / cloth_norm for value in cloth_sums)
            result.append((gid, name, centroid, clothing))
        return result

    def _replace(self, key, stamp, detections, *, only_if_empty=False,
                 only_if_model=None, model=None, manual_updates=None,
                 exclude_locked=False):
        model_id = model if isinstance(model, str) else None
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if only_if_empty and self.db.execute(
                "SELECT 1 FROM faces WHERE path=? LIMIT 1", (key,)
            ).fetchone():
                return False
            if only_if_model is not None:
                row = self.db.execute(
                    "SELECT model FROM photos WHERE path=?", (key,)
                ).fetchone()
                if row is None or str(row[0] or "") != only_if_model:
                    return False
            old_rows = self.db.execute(
                """SELECT f.id, f.person, COALESCE(p.name,''), f.x, f.y, f.w, f.h,
                          f.feature, f.clothing, COALESCE(f.manual,0),
                          COALESCE(f.brightness,-1)
                   FROM faces f JOIN people p ON p.id=f.person
                   WHERE f.path=? ORDER BY f.id""",
                (key,),
            ).fetchall()
            old_named = [
                (int(person_id), (x, y, w, h))
                for _fid, person_id, name, x, y, w, h, _blob, _cloth, _manual, _brightness in old_rows
                if (name or "").strip()
            ]
            candidates = list(self._candidates(key, exclude_locked=exclude_locked)) if detections else []
            self.db.execute("DELETE FROM photo_overrides WHERE path=?", (key,))
            self.db.execute("DELETE FROM photos WHERE path=?", (key,))
            self.db.execute(
                "INSERT INTO photos(path,size,mtime,model) VALUES(?,?,?,?)",
                (key, *stamp, model_id),
            )
            used = set()
            new_boxes = []
            for detection in detections:
                box, v = detection[0], detection[1]
                cloth = detection[2] if len(detection) > 2 else ()
                brightness = float(detection[3]) if len(detection) > 3 else 0.0
                gid = None
                best_iou = 0.25
                for old_pid, old_box in old_named:
                    if old_pid in used:
                        continue
                    overlap = _iou_xywh(box, old_box)
                    if overlap > best_iou:
                        best_iou = overlap
                        gid = old_pid
                if gid is None:
                    best = None  # (ranking score, clothing, face, group id)
                    for candidate_gid, name, centroid, other in candidates:
                        if candidate_gid in used or len(centroid) != len(v):
                            continue
                        face_score = sum(a * b for a, b in zip(v, centroid))
                        clothing_score = (
                            sum(a * b for a, b in zip(cloth, other))
                            if cloth and other and len(other) == len(cloth) else 0.0
                        )
                        threshold = self.named_threshold if name else self.unknown_threshold
                        clothing_strong = bool(
                            cloth and other and len(other) == len(cloth)
                            and clothing_score >= self.clothing_match
                        )
                        qualified = face_score >= threshold
                        # Clothing is only a small auxiliary: for unnamed groups it
                        # may rescue a face just below the face threshold, but never
                        # below a hard floor; named groups always need a face match.
                        if (
                            not qualified and not name and clothing_strong
                            and self.clothing_bonus > 0
                        ):
                            floor = min(threshold, CLOTHING_RESCUE_FLOOR)
                            required = max(
                                floor,
                                threshold - min(self.clothing_bonus, CLOTHING_RESCUE_MARGIN),
                            )
                            qualified = face_score >= required
                        if not qualified:
                            continue
                        ranking = face_score + (self.clothing_bonus if clothing_strong else 0.0)
                        candidate = (ranking, clothing_score, face_score, candidate_gid)
                        if best is None or candidate[:3] > best[:3]:
                            best = candidate
                    if best is not None:
                        gid = best[3]
                if gid is None:
                    gid = self.db.execute("INSERT INTO people DEFAULT VALUES").lastrowid
                used.add(gid)
                blob = struct.pack(f"<{len(v)}f", *v)
                cloth_blob = struct.pack(f"<{len(cloth)}f", *cloth) if cloth else None
                self.db.execute(
                    """INSERT INTO faces(person,path,x,y,w,h,feature,clothing,manual,brightness)
                       VALUES(?,?,?,?,?,?,?,?,0,?)""",
                    (gid, key, *box, blob, cloth_blob, brightness),
                )
                new_boxes.append(tuple(box))
            # Preserve user-drawn boxes that the detector still misses; refresh
            # their embedding when the model was upgraded.
            updates = manual_updates or {}
            for fid, person_id, _name, x, y, w, h, blob, cloth, manual, brightness in old_rows:
                if not manual:
                    continue
                old_box = (x, y, w, h)
                if any(_iou_xywh(old_box, box) >= 0.25 for box in new_boxes):
                    continue
                updated = updates.get(int(fid))
                if updated is not None:
                    vector, clothing, measured = updated
                    blob = struct.pack(f"<{len(vector)}f", *vector) if vector else b""
                    cloth = struct.pack(f"<{len(clothing)}f", *clothing) if clothing else None
                    if measured is not None:
                        brightness = measured
                self.db.execute(
                    """INSERT INTO faces(person,path,x,y,w,h,feature,clothing,manual,brightness)
                       VALUES(?,?,?,?,?,?,?,?,1,?)""",
                    (int(person_id), key, x, y, w, h, blob or b"", cloth,
                     None if float(brightness) < 0 else brightness),
                )
            self._prune()
            return True

    def backfill_clothing(self, *, cancel=lambda: False, progress=None,
                          exclude_locked=False) -> int:
        """Describe clothing for faces indexed before the descriptor existed."""
        try:
            import cv2
            import numpy as np
        except ImportError:
            return 0
        query = "SELECT id,path,x,y,w,h FROM faces WHERE clothing IS NULL"
        if exclude_locked:
            query += (
                " AND person NOT IN "
                "(SELECT id FROM people WHERE COALESCE(locked,0)=1)"
            )
        rows = self.db.execute(query).fetchall()
        if not rows:
            return 0
        by_path = {}
        for fid, path, *box in rows:
            by_path.setdefault(path, []).append((fid, tuple(box)))
        filled = 0
        for done, (path, faces) in enumerate(by_path.items(), 1):
            if cancel():
                break
            try:
                image, orientation, (raw_w, raw_h) = decode_upright_image(
                    self.root / path, cv2, np
                )
                updates = []
                if image is not None:
                    for fid, box in faces:
                        display_box = (
                            orient_face_box(box, raw_w, raw_h, orientation)
                            if raw_w and raw_h and orientation not in (0, 1) else box
                        )
                        cloth = clothing_feature(cv2, np, image, display_box)
                        if cloth:
                            updates.append((struct.pack(f"<{len(cloth)}f", *cloth), fid))
                if updates:
                    with self.db:
                        self.db.executemany("UPDATE faces SET clothing=? WHERE id=?", updates)
                    filled += len(updates)
            except (OSError, ValueError):
                pass
            if progress:
                progress(done, len(by_path))
        return filled

    def coalesce(self, *, preserve_locked=False) -> int:
        """Merge groups that are fragments of one person.

        Two groups merge when the cosine similarity of their mean face features
        reaches merge_threshold, they share no photo (one person appears at most
        once per photo), and they were not both arranged by hand (rename, merge
        or split locks a group). Returns the number of groups absorbed.
        With preserve_locked, any locked group is left untouched.
        """
        try:
            import numpy as np
        except ImportError:
            return 0
        rows = self.db.execute(
            """SELECT f.person, p.name, p.locked, f.path, f.feature
               FROM faces f JOIN people p ON p.id=f.person
               WHERE length(f.feature)>0 ORDER BY f.id"""
        ).fetchall()
        partitions = {}
        for gid, name, lock, path, blob in rows:
            vector = struct.unpack(f"<{len(blob)//4}f", blob)
            if not vector:
                continue
            bucket = partitions.setdefault(len(vector), {})
            bucket.setdefault(gid, {"vectors": [], "paths": set(), "name": name, "locked": bool(lock)})
            bucket[gid]["vectors"].append(vector)
            bucket[gid]["paths"].add(path)
        merged = 0
        for bucket in partitions.values():
            groups = {gid: data["vectors"] for gid, data in bucket.items()}
            paths = {gid: data["paths"] for gid, data in bucket.items()}
            names = {gid: data["name"] for gid, data in bucket.items()}
            locked = {gid: data["locked"] for gid, data in bucket.items()}
            while len(groups) > 1:
                ids = sorted(groups)
                matrix = np.array([np.mean(groups[g], axis=0) for g in ids], dtype=np.float64)
                norms = np.linalg.norm(matrix, axis=1, keepdims=True)
                matrix = np.divide(matrix, norms, out=np.zeros_like(matrix), where=norms > 0)
                sims = matrix @ matrix.T
                np.fill_diagonal(sims, -1.0)
                pair = None
                while True:
                    i, j = np.unravel_index(int(np.argmax(sims)), sims.shape)
                    if sims[i, j] < self.merge_threshold:
                        break
                    sims[i, j] = sims[j, i] = -1.0
                    a, b = ids[i], ids[j]
                    if (
                        (locked[a] and locked[b])
                        or (preserve_locked and (locked[a] or locked[b]))
                        or (paths[a] & paths[b])
                    ):
                        continue
                    pair = a, b
                    break
                if pair is None:
                    break
                a, b = pair
                if names[a] and not names[b]:
                    target, source = a, b
                elif names[b] and not names[a]:
                    target, source = b, a
                else:
                    target, source = (a, b) if len(groups[a]) >= len(groups[b]) else (b, a)
                with self.db:
                    self.db.execute("BEGIN IMMEDIATE")
                    self.db.execute("UPDATE faces SET person=? WHERE person=?", (target, source))
                    self.db.execute("DELETE FROM people WHERE id=?", (source,))
                groups[target] += groups.pop(source)
                paths[target] |= paths.pop(source)
                merged += 1
        return merged

    def _prune(self):
        self.db.execute("DELETE FROM people WHERE NOT EXISTS(SELECT 1 FROM faces WHERE person=people.id)")

    def scan(self, paths, engine, *, cancel=lambda: False, progress=None,
             preserve_locked=False) -> ScanReport:
        """Scan supplied paths, committing each finished image. Only confirmed missing
        files are pruned after uninterrupted scans; input may be a partial listing.
        Bad images remain retryable; DB and callback exceptions propagate.
        """
        report = ScanReport()
        paths = list(paths)
        locked_keys = self.locked_photo_keys()
        model_id = getattr(engine, "model_id", None)
        if not isinstance(model_id, str):
            model_id = None
        if model_id:
            self._clear_stale_auto_faces(model_id, preserve_locked=preserve_locked)
        for done, raw in enumerate(paths, 1):
            if cancel():
                report.cancelled = True
                return report
            try:
                path = (self.root / raw).resolve()
                rel = path.relative_to(self.root)
                if not rel.parts or rel.parts[0].casefold() == ".localframe":
                    raise ValueError("不能扫描索引目录或素材根本身")
                key = Path(os.path.normcase(str(rel))).as_posix()
                stamp = _stamp(path)
                old = self.db.execute(
                    "SELECT size,mtime,model FROM photos WHERE path=?", (key,)
                ).fetchone()
                old_model = str(old[2] or "") if old else None
                if key in locked_keys and (
                    preserve_locked or model_id is None or old_model == model_id
                ):
                    report.skipped += 1
                    continue
                up_to_date = (
                    old is not None
                    and (old[0], old[1]) == stamp
                    and (model_id is None or old_model == model_id)
                )
                if up_to_date:
                    report.skipped += 1
                else:
                    detections = []
                    for face in engine.detect(path):
                        box = tuple(map(int, face.bbox))
                        if len(box) != 4 or min(box[2:]) <= 0:
                            raise ValueError("无效的人脸检测框")
                        clothing = getattr(face, "clothing", ())
                        brightness = float(getattr(face, "brightness", 0.0) or 0.0)
                        detections.append((
                            box, _unit(face.embedding),
                            _unit(clothing) if clothing else (), brightness,
                        ))
                    if cancel():
                        report.cancelled = True
                        return report
                    if _stamp(path) != stamp:
                        raise ValueError("扫描期间图片发生变化，请重试")
                    manual_updates = self._manual_embedding_updates(
                        key, engine, path,
                        force=bool(model_id is not None and old_model != model_id),
                    )
                    self._replace(
                        key, stamp, detections, model=model_id,
                        manual_updates=manual_updates,
                        exclude_locked=preserve_locked,
                    )
                    report.scanned += 1
            except sqlite3.Error:
                raise
            except Exception as exc:
                report.errors[str(raw)] = str(exc)
            if progress:
                progress(done, len(paths))
        missing = []
        for (key,) in self.db.execute("SELECT path FROM photos"):
            if cancel():
                report.cancelled = True
                return report
            try:
                (self.root / key).stat()
            except (FileNotFoundError, NotADirectoryError):
                missing.append((key,))
            except OSError as exc:
                report.errors[key] = str(exc)
        if cancel():
            report.cancelled = True
        elif missing:
            with self.db:
                # Fail closed if the whole drive/root disappeared.
                self.root.stat()
                report.removed = self.db.executemany("DELETE FROM photos WHERE path=?", missing).rowcount
                self._prune()
        return report
