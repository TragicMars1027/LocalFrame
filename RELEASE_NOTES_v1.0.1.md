# LocalFrame 1.0.1 Portable (Models Included) / 便携版（含模型）

Windows 10/11 64 位本地摄影选片与归档工具。解压后双击 `LocalFrame.exe` 即可运行，无需安装。

Windows 10/11 x64 local photo culling and archiving tool. Unzip and run `LocalFrame.exe`; no installer required.

## 下载 / Download

- 文件 / File：`LocalFrame-1.0.1-Portable-Models.zip`
- 大小 / Size：273.89 MB
- SHA-256：`8BCCE6952BA1C3A349E83ED6EEFFDE3D23FB7C439FD04064523D8CDC6F1F9D2C`

压缩包根目录包含 / Package root contains：

```text
LocalFrame.exe
LICENSE
_internal/
```

## 主要更新 / Highlights

- 本地选片灯箱：大图预览、胶片栏、星级与旗标、键盘快捷键
- 文件夹树递归筛选，多格式合卡与格式切换
- SQLite 索引 + XMP 边车，支持归档与冲突处理
- 本地人脸分组：SCRFD + ArcFace，支持锁定、重新扫描、一键清除、手动框选命名
- 设置页新增「关于 / 许可证」入口，可查看版本、作者、GPL-3.0、模型许可和隐私说明
- 拖拽 ZIP 更新，保留 `LocalFrameData` 和照片，失败自动回滚
- 用户数据集中保存在软件根目录的 `LocalFrameData` 文件夹

## 随包模型 / Bundled Models

- `_internal/models/det_10g.onnx`（16.14 MB）— SCRFD-10G 人脸检测
  - SHA-256：`5838F7FE053675B1C7A08B633DF49E7AF5495CEE0493C7DCF6697200B85B5B91`
- `_internal/models/w600k_r50.onnx`（166.31 MB）— ArcFace ResNet50 人脸特征提取
  - SHA-256：`4C06341C33C2CA1F86781DAB0E829F88AD5B64BE9FBA56E56BC9EBDEFC619E43`

## 许可证 / Licenses

- LocalFrame 代码：GNU General Public License v3.0（GPL-3.0），完整条款见包内 `LICENSE`
- InsightFace `buffalo_l` 模型权重：仅供非商业研究用途，详见包内 `_internal/models/licenses/`
- 第三方组件许可证随包附带

## 使用提示 / Notes

- 首次运行会在软件根目录创建 `LocalFrameData` 保存设置、索引和人脸数据
- 软件离线运行，不上传照片或人脸数据；详见仓库的 `PRIVACY.md`
- Windows 可能显示“未知发布者”或 SmartScreen 提示，因为程序尚未进行商业代码签名；确认文件来自本仓库 Releases 后选择“仍要运行”
