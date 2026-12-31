"""Warm local synthetic JPEG; measure source-to-QImage, not UI or disk cold starts."""
import random, tempfile, statistics, time
from pathlib import Path
from PIL import Image
from PySide6.QtGui import QImage
from archive_core import decode_image, decode_pixels

def raw(path, size, fast):
    img = decode_pixels(path, size, fast); data = img.tobytes()
    return QImage(data, img.width, img.height, img.width * 4, QImage.Format_RGBA8888).copy()

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "input.jpg"
        img = Image.frombytes("RGB", (3600,2400), random.Random(42).randbytes(3600*2400*3))
        img.save(path, quality=92); del img
        for label, fn in [("PNG transport", lambda: QImage.fromData(decode_image(path,(1800,1400)))),
                          ("RGBA transport", lambda: raw(path,(1800,1400),False)),
                          ("thumbnail", lambda: raw(path,(320,220),True))]:
            assert not fn().isNull(); samples=[]
            for _ in range(7):
                start=time.perf_counter(); assert not fn().isNull(); samples.append((time.perf_counter()-start)*1000)
            print(f"{label}: {statistics.median(samples):.1f} ms median (7 warm runs)")
