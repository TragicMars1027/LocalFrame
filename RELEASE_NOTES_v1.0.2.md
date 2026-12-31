# LocalFrame 1.0.2 Portable (Models Included) / 便携版（含模型）

Windows 10/11 64 位本地摄影选片与归档工具。解压后双击 `LocalFrame.exe` 即可运行，无需安装。

Windows 10/11 x64 local photo culling and archiving tool. Unzip and run `LocalFrame.exe`; no installer required.

## 下载 / Download

- 文件 / File：`LocalFrame-1.0.2-Portable-Models.zip`
- 大小 / Size：271.10 MB
- SHA-256：`D68189259FADDFBC2E61C577A3E4F343EB890061602498C7F9A58B2671AC5BA3`

压缩包根目录包含 / Package root contains：

```text
LocalFrame.exe
LICENSE
update.json
_internal/
```

## 1.0.2 修复 / Fixes

- 拖拽更新新增进度窗口：解压时显示实时字节进度、当前文件与百分比
- 独立更新助手新增 WPF 进度窗口：显示等待关闭、备份、安装新版本、重启和回滚状态
- 修复 PowerShell 助手启动参数导致进程立即退出、更新未执行的问题
- 修复更新完成后未自动重启新版本的问题；更新完成后会关闭旧窗口并启动新版 `LocalFrame.exe`
- 更新包附带 `update.json`，确认窗口和进度窗口显示目标版本号
- 更新过程仍只替换 `LocalFrame.exe` 与 `_internal/`，不会改动 `LocalFrameData` 和照片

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
