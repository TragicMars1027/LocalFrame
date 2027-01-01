# LocalFrame 隐私说明

LocalFrame 是一个离线运行的 Windows 本地选片与归档工具。软件不会收集、上传或与任何服务器共享用户数据。

## 不收集什么

- 不上传照片、缩略图、视频或文件路径
- 不上传人脸特征、人物分组或姓名
- 不收集使用统计、崩溃报告或遥测数据
- 不要求注册账号，不连接云端服务
- 不会自动检查更新或访问网络

## 本地保存哪些数据

LocalFrame 的数据只保存在软件所在目录的 `LocalFrameData` 文件夹中：

```text
LocalFrameData/
├─ preferences.ini                         界面与行为设置
├─ catalogs/<根目录哈希>/catalog.sqlite3   素材索引、星级与旗标
└─ faces/<根目录哈希>/faces.sqlite3        人脸框、人物分组与特征向量
```

- 照片原文件不会被复制到 `LocalFrameData`
- 在软件中设置星级时，JPG/TIFF 的评分会写入文件自身的 Windows 系统评分属性（`System.Rating`），以便资源管理器按星级排序和分组；这不会改变照片像素，但会更新文件元数据
- 旗标和人物标签会写入或更新照片旁边的 `.xmp` 边车文件；纯星级操作不会生成新的 `.xmp`
- PNG、PSD、RAW 等不支持 Windows 系统评分的格式，星级只保存在 LocalFrame 索引中
- 可通过环境变量 `LOCALFRAME_DATA_DIR` 改变数据目录位置

## 如何删除本地数据

关闭 LocalFrame 后：

- 删除 `LocalFrameData\faces` 可清除人脸特征、人脸框和人物分组
- 删除 `LocalFrameData\catalogs` 可清除素材索引和标记记录
- 删除整个 `LocalFrameData` 会清除软件保存的全部本地数据（不会删除你的照片）

## 人脸数据提醒

人脸特征属于敏感生物识别数据：

- LocalFrame 只在用户主动启用人物分组功能后，在本机提取并保存人脸特征
- 这些特征不会离开你的电脑
- 请确保你有权处理所导入照片中的人脸，并遵守你所在地区的隐私法规

## 第三方组件

LocalFrame 使用 PySide6、Pillow、NumPy、OpenCV、ONNX Runtime 和 InsightFace 模型组件，它们都在本地运行。相关许可证见 `models/licenses/` 和 `models/licenses/THIRD_PARTY_NOTICES.md`。
