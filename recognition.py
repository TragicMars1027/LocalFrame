"""Optional, strictly local InsightFace adapter. It never downloads models."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Optional


class RecognitionUnavailable(RuntimeError):
    pass


class LocalRecognizer:
    def __init__(self, model_dir: str | Path, samples_dir: str | Path, threshold: float = 0.45):
        self.model_dir = Path(model_dir).expanduser().resolve()
        self.samples_dir = Path(samples_dir).expanduser().resolve()
        self.threshold = float(threshold)
        self._app = None
        self._profiles: dict[str, object] = {}
        self._embedding_cache = self.model_dir.parent / "embeddings.npz"
        self._status = "未启动"

    @property
    def status(self) -> str:
        return self._status

    def prepare(self) -> str:
        if importlib.util.find_spec("insightface") is None or importlib.util.find_spec("onnxruntime") is None:
            self._status = "离线人脸识别不可用：未安装 insightface / onnxruntime。"
            raise RecognitionUnavailable(self._status)
        models = list(self.model_dir.glob("*.onnx")) if self.model_dir.is_dir() else []
        if not models:
            self._status = f"离线人脸识别不可用：本地模型目录没有 ONNX 文件（{self.model_dir}）。"
            raise RecognitionUnavailable(self._status)
        if not self.samples_dir.is_dir():
            self._status = f"离线人脸识别不可用：样本目录不存在（{self.samples_dir}）。"
            raise RecognitionUnavailable(self._status)
        try:
            # Build the graph objects strictly from local ONNX files. Avoid
            # FaceAnalysis's model-pack downloader path entirely.
            from insightface.model_zoo import get_model
            from insightface.app.common import Face
            class LocalFaceAnalysis:
                def __init__(inner, detector, recognizer):
                    inner.detector = detector
                    inner.recognizer = recognizer
                def get(inner, image):
                    bboxes, kpss = inner.detector.detect(image, max_num=0, metric='default')
                    found = []
                    for idx, bbox in enumerate(bboxes):
                        kps = kpss[idx] if kpss is not None and len(kpss) > idx else None
                        face = Face(bbox=bbox, kps=kps)
                        inner.recognizer.get(image, face)
                        found.append(face)
                    return found
            detector_file = next((p for p in models if 'det' in p.stem.casefold()), None)
            recognizer_file = next((p for p in models if 'rec' in p.stem.casefold()), None)
            if recognizer_file is None:
                recognizer_file = next((p for p in models if p != detector_file), None)
            if detector_file is None or recognizer_file is None:
                raise RecognitionUnavailable("模型目录必须含文件名带 det 与 rec 的本地 ONNX 检测和识别模型。")
            self._app = LocalFaceAnalysis(
                get_model(str(detector_file), providers=["CPUExecutionProvider"]),
                get_model(str(recognizer_file), providers=["CPUExecutionProvider"]),
            )
            self._app.detector.prepare(ctx_id=-1, input_size=(640, 640))
            self._app.recognizer.prepare(ctx_id=-1)
        except Exception as exc:
            self._status = f"离线人脸识别不可用：本地模型加载失败（{exc}）。"
            raise RecognitionUnavailable(self._status) from exc
        self.rebuild_samples()
        self._status = f"本地人脸库已载入：{len(self._profiles)} 人，仅在此设备上推理。"
        return self._status

    def rebuild_samples(self) -> int:
        if self._app is None:
            raise RecognitionUnavailable("请先载入本地模型。")
        import numpy as np
        try:
            import cv2
        except ImportError as exc:
            raise RecognitionUnavailable("OpenCV 不可用，无法读取样本。") from exc
        signatures = []
        for person_dir in sorted((p for p in self.samples_dir.iterdir() if p.is_dir()), key=lambda p: p.name.casefold()):
            for path in sorted(person_dir.iterdir(), key=lambda p: p.name.casefold()):
                if path.suffix.casefold() in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}:
                    try:
                        stat = path.stat(); signatures.append((person_dir.name, str(path.resolve()), stat.st_size, stat.st_mtime_ns))
                    except OSError:
                        pass
        model_signatures = []
        for model_path in sorted(self.model_dir.glob("*.onnx"), key=lambda p: p.name.casefold()):
            try:
                model_stat = model_path.stat()
                model_signatures.append((model_path.name, model_stat.st_size, model_stat.st_mtime_ns))
            except OSError:
                pass
        signature_text = repr((self.model_dir.name, tuple(model_signatures), tuple(signatures)))
        if self._embedding_cache.is_file():
            try:
                with np.load(self._embedding_cache, allow_pickle=False) as saved:
                    if str(saved["signature"].item()) == signature_text:
                        names = saved["names"].tolist(); vectors = saved["vectors"]
                        self._profiles = {str(name): vectors[i] for i,name in enumerate(names)}
                        return len(self._profiles)
            except Exception:
                pass
        profiles: dict[str, object] = {}
        for person_dir in sorted((p for p in self.samples_dir.iterdir() if p.is_dir()), key=lambda p: p.name.casefold()):
            vectors = []
            for path in sorted(person_dir.iterdir(), key=lambda p: p.name.casefold()):
                if path.suffix.casefold() not in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}:
                    continue
                image = cv2.imread(str(path))
                if image is None:
                    continue
                faces = self._app.get(image)
                if faces:
                    face = max(faces, key=lambda f: float((f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1])))
                    vector = np.asarray(face.normed_embedding, dtype=np.float32)
                    if vector.size:
                        vectors.append(vector)
            if vectors:
                mean = np.mean(vectors, axis=0)
                norm = float(np.linalg.norm(mean))
                if norm:
                    profiles[person_dir.name] = mean / norm
        self._profiles = profiles
        try:
            self._embedding_cache.parent.mkdir(parents=True, exist_ok=True)
            names = list(profiles)
            if names:
                import tempfile
                handle, temp_name = tempfile.mkstemp(suffix=".npz", dir=self._embedding_cache.parent); os.close(handle)
                np.savez_compressed(temp_name, signature=signature_text, names=np.array(names), vectors=np.stack([profiles[name] for name in names]))
                os.replace(temp_name, self._embedding_cache)
        except OSError:
            pass
        return len(profiles)

    def match(self, image_path: str | Path) -> tuple[Optional[str], float, str]:
        if self._app is None:
            return None, 0.0, "离线识别未启用"
        if not self._profiles:
            return None, 0.0, "未建立可用人脸样本；请检查每人文件夹中的清晰正脸照片"
        import numpy as np
        try:
            import cv2
            image = cv2.imread(os.fspath(image_path))
            if image is None:
                return None, 0.0, "当前格式无法用于人脸识别"
            faces = self._app.get(image)
            if not faces:
                return None, 0.0, "未检测到人脸"
            face = max(faces, key=lambda f: float((f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1])))
            vector = np.asarray(face.normed_embedding, dtype=np.float32)
            best_name, best_score = max(((name, float(np.dot(vector, profile))) for name, profile in self._profiles.items()), key=lambda item: item[1])
            if best_score < self.threshold:
                return None, best_score, "未识别"
            return best_name, best_score, f"可能为 {best_name} · {best_score:.1%}"
        except Exception as exc:
            return None, 0.0, f"识别失败：{exc}"
