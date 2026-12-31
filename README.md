# LocalFrame · 本地选片归档

LocalFrame 是一个 Windows 本地摄影选片与归档工具，使用 PySide6 构建。它专注于在本地浏览大量照片、快速评级筛选、按人物分组整理照片；选片和标记阶段不联网、不修改原图，归档移动由你手动触发。


## 功能

- **本地选片灯箱**：大图预览、胶片栏、星级与旗标、快捷键盘操作、适应/填充切换。
- **文件夹树与递归筛选**：选择任意文件夹时显示该文件夹及所有子文件夹内的照片；支持搜索、星级和旗标筛选。
<img width="1920" height="1056" alt="20261231234049_25_2" src="https://github.com/user-attachments/assets/a69e9201-7b0a-41a6-858a-45472d8d356c" />

- **多格式合卡**：同目录同主文件名（忽略大小写）的 RAW/JPG/PSD 等视为一张卡片，可在格式间切换，双击按照系统默认应用打开。
- <img width="362" height="212" alt="20261231233753_24_2" src="https://github.com/user-attachments/assets/b4c570d7-343f-4a55-a8d7-74f15fffb320" />

- **标记与归档**：SQLite 素材索引 + XMP 边车；支持人物归档到文件夹。
- <img width="1017" height="627" alt="20261231234556_26_2" src="https://github.com/user-attachments/assets/b22b311b-c801-47b5-a0e5-22b9642b1168" />

- **本地人脸分组**：SCRFD 人脸检测 + ArcFace 512 维特征，支持手动框选命名、按人物锁定/重新扫描/清除、跨图匹配和人物组归档。
- <img width="1920" height="1056" alt="20261231234856_27_2" src="https://github.com/user-attachments/assets/3dfaf9d0-7593-4394-811b-70e55934fca3" />

- **数据集中存放**：运行时设置、素材索引、人脸库都保存在软件根目录的 `LocalFrameData` 文件夹。
- **拖拽更新**：将新版更新包 `.zip` 拖入窗口，仅替换程序目录并保留 `LocalFrameData` 和照片，失败可回滚。
- <img width="362" height="212" alt="20261231233753_24_2" src="https://github.com/user-attachments/assets/27e316ac-7f21-45fb-bbc2-95362a0cf13a" />


当前版本：`1.0.1`　作者签名：`TragicMars`

## 系统要求

- Windows 10/11 64 位
- 源码运行：Python 3.12
- 主要依赖：PySide6 6.7.3、Pillow 12.3.0、NumPy 1.26.4、opencv-python-headless 4.10.0.84、onnxruntime 1.20.1

## 从源码运行

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py
```

使用人脸分组前，请按 [`models/README.md`](models/README.md) 将 `det_10g.onnx` 和 `w600k_r50.onnx` 放入 `models/`。没有模型时，普通选片、标记和归档功能仍可使用。

## 数据存放位置

便携版运行时，数据默认写入程序根目录：

```text
LocalFrameData/
├─ preferences.ini
├─ catalogs/<根目录哈希>/catalog.sqlite3
└─ faces/<根目录哈希>/faces.sqlite3
```

可通过环境变量 `LOCALFRAME_DATA_DIR` 覆盖数据目录。照片文件本身和相邻的 `.xmp` 边车仍位于原始素材目录。

## 构建便携版

准备好两个模型文件后，在仓库根目录运行：

```powershell
.\build_portable.bat
```

输出目录：`dist-1.0.1\LocalFrame\`。需要安装 `requirements.txt` 中的构建依赖。

更新包 ZIP 的根目录（或单层文件夹内）应包含：

```text
LocalFrame.exe
_internal/
update.json
```

把 ZIP 拖到 LocalFrame 窗口即可触发更新校验和重启替换。

## 测试

```powershell
python -B -X utf8 -m unittest discover -v
```

## 目录结构

```text
main.py                  主窗口、界面与交互
app_storage.py           数据目录、迁移与数据库校验
archive_core.py          素材索引、XMP 与归档核心
face_groups.py           SCRFD 检测、ArcFace 特征与人物分组
recognition.py           模型推理与图像预处理
folder_organizer.py      按人物/文件夹归档
folder_selector_*.py     文件夹树与预测菜单
film_widgets.py          胶片栏控件
motion.py                界面动效
updater.py               ZIP 更新校验、替换与回滚
models/licenses/         模型与第三方许可证
assets/                  应用图标
test_*.py                回归测试
```

## 许可证

- 本仓库代码采用 **GNU General Public License v3.0**（GPL-3.0），完整条款见 [`LICENSE`](LICENSE)。
- InsightFace 代码为 MIT。
- `buffalo_l` 模型权重（`det_10g.onnx`、`w600k_r50.onnx`）按其上游说明仅供非商业研究用途；本仓库不提交模型权重，需要自行下载。
- 模型与第三方许可的详细说明见 [`models/README.md`](models/README.md) 和 [`models/licenses/THIRD_PARTY_NOTICES.md`](models/licenses/THIRD_PARTY_NOTICES.md)。
