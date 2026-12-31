# -*- mode: python ; coding: utf-8 -*-


from importlib.metadata import distribution
from pathlib import Path

dependency_license_data = []
for package, license_names in (
    ("numpy", {"LICENSE.txt"}),
    ("opencv-python-headless", {"LICENSE.txt", "LICENSE-3RD-PARTY.txt"}),
):
    dist = distribution(package)
    for item in dist.files or []:
        relative = str(item)
        filename = Path(relative).name
        if ".dist-info/" not in relative or filename not in license_names:
            continue
        source = Path(dist.locate_file(item))
        if not source.is_file():
            raise FileNotFoundError(source)
        destination = "models/licenses/" + package + "/" + filename
        dependency_license_data.append((str(source), destination.rsplit("/", 1)[0]))
        license_names.remove(filename)
    if license_names:
        raise FileNotFoundError(f"Missing licenses for {package}: {sorted(license_names)}")

ort_dist = distribution("onnxruntime")
for filename in ("LICENSE", "ThirdPartyNotices.txt"):
    source = Path(ort_dist.locate_file("onnxruntime/" + filename))
    if not source.is_file():
        raise FileNotFoundError(source)
    dependency_license_data.append(
        (str(source), "models/licenses/onnxruntime")
    )

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('assets/localframe.ico', 'assets'),
        ('assets/localframe.png', 'assets'),
        ('models/det_10g.onnx', 'models'),
        ('models/w600k_r50.onnx', 'models'),
        ('models/licenses/INSIGHTFACE-LICENSE.txt', 'models/licenses'),
        ('models/licenses/THIRD_PARTY_NOTICES.md', 'models/licenses'),
        *dependency_license_data,
    ],
    hiddenimports=[
        'PySide6.QtWidgets', 'PySide6.QtGui', 'PySide6.QtCore', 'PIL.ImageCms',
        'onnxruntime',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='LocalFrame',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/localframe.ico',
    version='version_info.txt',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='LocalFrame',
)