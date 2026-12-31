# LocalFrame 1.0.3 Portable (Models Included) / 便携版（含模型）

Windows 10/11 64 位本地摄影选片与归档工具。解压后双击 `LocalFrame.exe` 即可运行，无需安装。

Windows 10/11 x64 local photo culling and archiving tool. Unzip and run `LocalFrame.exe`; no installer required.

## 下载 / Download

- 文件 / File：`LocalFrame-1.0.3-Portable-Models.zip`
- 大小 / Size：271.11 MB
- SHA-256：`7C9D9C246003EB2E4B68775E5E1971270B5B441C6EE7640611A950CDA8407A88`

压缩包根目录包含 / Package root contains：

```text
LocalFrame.exe
LICENSE
update.json
_internal/
```

## 1.0.3 更新 / Changes

- 新增更新包版本校验：缺少 `update.json` 的旧包，或版本号低于当前版本的更新包会被拒绝
- 避免误拖旧的 `LocalFrame.zip` 覆盖新版本导致降级到没有进度窗口的旧版更新器
- 版本无效或过旧时弹出明确提示，并说明当前版本对应的正确更新包文件名
- 保留 1.0.2 的更新进度窗口：解压时显示实时字节进度，独立更新助手显示备份、安装、重启和回滚状态
- 修复更新完成后自动重启新版本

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
- 更新时请拖入当前版本对应的 `LocalFrame-1.0.3-Portable-Models.zip`；缺少版本信息的旧 `LocalFrame.zip` 会被拒绝
- Windows 可能显示“未知发布者”或 SmartScreen 提示，因为程序尚未进行商业代码签名；确认文件来自本仓库 Releases 后选择“仍要运行”
