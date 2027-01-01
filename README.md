# LocalFrame · 本地选片归档

LocalFrame 是一个 Windows 本地摄影选片与归档工具，使用 PySide6 构建。它专注于在本地浏览大量照片、快速评级筛选、按人物分组整理照片；选片和标记阶段不联网，归档移动由你手动触发。

**当前版本：`1.0.5`　作者签名：`TragicMars`**

## 下载

前往 [GitHub Releases](https://github.com/TragicMars1027/LocalFrame/releases/latest) 
或 链接：https://pan.quark.cn/s/23fe11d5a9f5?pwd=TTn1提取码：TTn1           下载 Windows 便携版：

- `LocalFrame-1.0.5-Portable-Models.zip`：包含 `LocalFrame.exe`、`_internal/`（含两个离线模型）和 `LICENSE`
- 解压后双击 `LocalFrame.exe` 即可运行，无需安装
- 首次运行会在软件根目录创建 `LocalFrameData` 文件夹保存设置、索引和人脸数据

> Windows 可能提示“未知发布者”或 SmartScreen 警告，这是因为程序暂未进行商业代码签名。确认文件来自本仓库 Releases 后选择“仍要运行”即可。

## 界面截图

### 主界面

![LocalFrame 主界面](assets/screenshot-main.png)

### 人物分组

![LocalFrame 人物分组](assets/screenshot-people.png)

### 归档文件夹

![LocalFrame 归档文件夹](assets/screenshot-archive-folders.png)

### 拖拽更新

![LocalFrame 拖拽更新](assets/screenshot-update.png)

### 筛选与格式切换

![LocalFrame 筛选与格式切换](assets/screenshot-filter.png)

## 功能

- **本地选片灯箱**：大图预览、胶片栏、星级与旗标、快捷键盘操作、适应/填充切换。
- **文件夹树与递归筛选**：选择任意文件夹时显示该文件夹及所有子文件夹内的照片；支持搜索、星级和旗标筛选。
- **多格式合卡**：同目录同主文件名（忽略大小写）的 RAW/JPG/PSD 等视为一张卡片，可在格式间切换，双击按照系统默认应用打开。
- **标记与归档**：SQLite 素材索引；JPG/TIFF 星级同步到 Windows“分级”属性，可在资源管理器按星级排序和分组；旗标/人物继续使用 XMP 边车，纯星级操作不生成新的 `.xmp`。支持同目录格式归档、文件名冲突处理与人物归档到文件夹。
- **本地人脸分组**：SCRFD 人脸检测 + ArcFace 512 维特征，支持手动框选命名、按人物锁定/重新扫描/清除、跨图匹配和人物组归档。
- **数据集中存放**：运行时设置、素材索引、人脸库都保存在软件根目录的 `LocalFrameData` 文件夹。
- **拖拽更新**：将新版更新包 `.zip` 拖入窗口，仅替换程序目录并保留 `LocalFrameData` 和照片，失败可回滚。
- **关于与许可证**：设置页可查看 GPL-3.0 代码许可证、模型许可和隐私说明。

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

可通过环境变量 `LOCALFRAME_DATA_DIR` 覆盖数据目录。照片文件仍位于原始素材目录；在软件中设置星级时，JPG/TIFF 会把评分写入文件自身的 Windows 系统评分元数据（像素内容不变），PNG/PSD/RAW 等格式仅记录在 LocalFrame 索引中。旗标/人物使用的已有 `.xmp` 边车仍会保留并随归档移动。

## 隐私说明

LocalFrame 离线运行，不收集、不上传照片、缩略图、人脸特征或使用数据，也不包含遥测、账号或自动联网更新逻辑。人脸特征和索引只保存在本机的 `LocalFrameData\faces` 文件夹中；详细说明见 [`PRIVACY.md`](PRIVACY.md)。

## 构建便携版

准备好两个模型文件后，在仓库根目录运行：

```powershell
.\build_portable.bat
```

输出目录：`dist-1.0.5\LocalFrame\`，其中包含 `LocalFrame.exe`、`_internal/` 和 `LICENSE`。需要安装 `requirements.txt` 中的构建依赖。

更新包 ZIP 的根目录（或单层文件夹内）应包含：

```text
LocalFrame.exe
_internal/
LICENSE
update.json
```

其中 `update.json` 为可选。把 ZIP 拖到 LocalFrame 窗口即可触发更新校验和重启替换。

## 测试

```powershell
python -B -X utf8 -m unittest discover -v
```

## 目录结构

```text
main.py                  主窗口、界面与交互
app_storage.py           数据目录、迁移与数据库校验
archive_core.py          素材索引、标记与归档核心
windows_rating.py        Windows 资源管理器 System.Rating 读写
face_groups.py           SCRFD 检测、ArcFace 特征与人物分组
recognition.py           模型推理与图像预处理
folder_organizer.py      按人物/文件夹归档
folder_selector_*.py     文件夹树与预测菜单
film_widgets.py          胶片栏控件
motion.py                界面动效
updater.py               ZIP 更新校验、替换与回滚
models/licenses/         模型与第三方许可证
assets/                  应用图标与界面截图
.github/ISSUE_TEMPLATE/  Issue 模板
test_*.py                回归测试
```

## 许可证

- 本仓库代码采用 **GNU General Public License v3.0**（GPL-3.0），完整条款见 [`LICENSE`](LICENSE)。
- InsightFace 代码为 MIT。
- `buffalo_l` 模型权重（`det_10g.onnx`、`w600k_r50.onnx`）按其上游说明仅供非商业研究用途；本仓库不提交模型权重，预编译便携版在 Releases 页面随包提供。
- 模型与第三方许可的详细说明见 [`models/README.md`](models/README.md) 和 [`models/licenses/THIRD_PARTY_NOTICES.md`](models/licenses/THIRD_PARTY_NOTICES.md)。

## 更新记录

见 [`CHANGELOG.md`](CHANGELOG.md)。
