# 人脸识别模型

本仓库不直接提交模型权重（`w600k_r50.onnx` 约 166 MB，超过 GitHub 单文件 100 MB 限制；同时模型权重有单独的许可限制）。

## 需要的两个文件

请从 InsightFace 官方 `v0.7` 的 `buffalo_l.zip` 中取出以下两个文件，放到本目录：

- `det_10g.onnx` — SCRFD-10G 人脸检测
- `w600k_r50.onnx` — ArcFace ResNet50 人脸识别

官方发布页：<https://github.com/deepinsight/insightface/releases/tag/v0.7>

校验值（SHA-256）：

```text
det_10g.onnx   5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91
w600k_r50.onnx 4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43
```

## 许可说明

InsightFace 代码为 MIT；其训练得到并发布的模型权重（包括 `buffalo_l`）按上游说明仅供非商业研究用途。商业发布前需要获得 InsightFace 授权或替换为许可兼容的模型。详见 `models/licenses/INSIGHTFACE-LICENSE.txt` 和 `models/licenses/THIRD_PARTY_NOTICES.md`。
