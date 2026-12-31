LocalFrame includes these offline face grouping components:

- InsightFace `buffalo_l` detector `det_10g.onnx` (SCRFD-10G) and recognizer `w600k_r50.onnx` (ArcFace ResNet50@WebFace600K), from the official InsightFace v0.7 model pack. SHA-256: `5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91` and `4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43`.
- ONNX Runtime 1.20.1: MIT License.
- NumPy 1.26.4: BSD 3-Clause License.
- `opencv-python-headless` 4.10.0.84: its Python binding wrapper is MIT-licensed; the bundled OpenCV library is Apache License 2.0. The wheel also carries FFmpeg (LGPL 2.1) and third-party components. Full wheel `LICENSE.txt` and `LICENSE-3RD-PARTY.txt` are included in the application.

Upstream model sources:
- <https://github.com/deepinsight/insightface/releases/tag/v0.7> (`buffalo_l.zip`)
- <https://github.com/deepinsight/insightface>

InsightFace's code is MIT-licensed. InsightFace states that models trained on its training data (including the `buffalo_l` model weights) are provided for non-commercial research purposes only; users who need commercial use must obtain separate permission from InsightFace. Face embeddings are sensitive biometric data; LocalFrame processes and stores them locally under the application directory's `LocalFrameData\faces\<root-hash>\faces.sqlite3` database, only after the user enables face grouping. The model licenses do not grant rights to any image, identity, or face data supplied by the user, nor do they establish the provenance or consent status of training data.
- Generated with: Python 3.12, PyInstaller 6.11.1, PySide6 6.7.3, Pillow 12.3.0, NumPy 1.26.4, OpenCV Python headless 4.10.0.84, ONNX Runtime 1.20.1.