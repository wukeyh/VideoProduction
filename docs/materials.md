# 智能素材管理

素材管理通过 SQLite、FFprobe、FFmpeg 和可选识别模型建立本地素材索引。它与分镜、渲染、配音流程共享项目的素材引用格式。

## 素材目录

- assets/images/：共享图片。
- assets/videos/：共享视频。
- 原始脚本所在目录：直接放置的图片、视频，以及其 assets/ 子目录。
- cache/materials/index.sqlite3：持久化素材、镜头数据、文本向量及使用记录。
- cache/materials/thumbnails/：按素材内容哈希生成的缩略图。

共享媒体数据、模型权重、缩略图和数据库均由 Git 忽略。可通过素材旁的 `文件名.asset.json` 维护标签与来源。

## 扫描与检索

在项目根目录运行：

```powershell
py -3.12 .\asset_tool.py scan
py -3.12 .\asset_tool.py list
py -3.12 .\asset_tool.py search "城市夜景" --kind video --limit 5
py -3.12 .\asset_tool.py inspect videos/city.mp4
```

使用 --script 指定原始脚本，同时扫描该脚本的本地素材：

```powershell
py -3.12 .\asset_tool.py scan --script .\projects\my_video\script.txt
py -3.12 .\asset_tool.py search "森林" --script .\projects\my_video\script.txt
```

首次扫描探测尺寸、时长、帧率、编码、画幅和音轨。视频使用 FFmpeg 场景变化检测分割镜头，再截取代表帧。扫描会复用文件大小、修改时间及分析配置均未改变的记录。修改标签只更新元数据。--force 可主动重分析。

检索支持中英文关键词、人工标签、识别标签、画幅和素材类型过滤。结果包含匹配评分、缩略图、来源和视频镜头时间范围。相同内容通过 SHA-256 去重，自动匹配时对同一视频内已使用内容降低排序权重。

## 手动标签和来源

```powershell
py -3.12 .\asset_tool.py tag .\assets\videos\city.mp4 --title "城市街道" --tags "城市" "交通" "汽车" --description "夜间城市道路实拍"
```

可附加 --author、--source-url、--license-url。生成的素材旁文件可以直接编辑：

```json
{
  "title": "城市街道",
  "description": "夜间城市道路实拍",
  "tags": ["城市", "交通", "汽车", "night city"],
  "source": {
    "provider": "local",
    "author": "素材作者",
    "url": "https://example.com/source",
    "license_url": "https://example.com/license"
  }
}
```

## 可选画面识别

默认 vision_backend 为 auto，优先使用已配置的视觉 API、其次尝试已缓存的本地模型，否则生成元数据、文件名及人工标签。

本地识别采用 torchvision MobileNet V3 Small，属于轻量级图像物体分类模型。它能为图片及代表帧生成物体类别候选和置信度，其中常用类别附带中文同义标签。它对具体动作、场景关系和复杂画面仍有局限。

若环境缺少本地识别依赖：

```powershell
py -3.12 -m pip install -r requirements-vision.txt
py -3.12 .\asset_tool.py scan --vision local
```

首次使用 local 模式时，官方模型权重保存在 cache/materials/models/，后续可以离线运行。仅使用基础元数据时指定 --vision metadata。

### 视觉模型 API

在 config/materials.json 的 vision_api 中设置 base_url、model，或通过环境变量配置：

```powershell
$env:VIDEO_ASSET_VISION_BASE_URL = 'http://127.0.0.1:11434/v1'
$env:VIDEO_ASSET_VISION_MODEL = 'your-installed-vision-model'
py -3.12 .\asset_tool.py scan --vision api
```

云端服务的密钥通过 VIDEO_ASSET_VISION_API_KEY 读取。该模式使用 OpenAI 兼容的多模态 Chat Completions 请求，把代表帧缩略图提交给配置的模型，生成中文描述和中英文标签。视频分析限于抽取的代表帧，默认每个视频最多分析 12 张缩略图，实际检测到的镜头范围全部保存。

### 向量语义检索

配置 config/materials.json 的 embedding 或相应环境变量：

```powershell
$env:VIDEO_ASSET_EMBEDDING_BASE_URL = 'http://127.0.0.1:11434/v1'
$env:VIDEO_ASSET_EMBEDDING_MODEL = 'your-installed-embedding-model'
py -3.12 .\asset_tool.py search "工业自动化"
```

远程 API 使用 VIDEO_ASSET_EMBEDDING_API_KEY。向量接口使用 /embeddings，将描述和查询编码为向量，以余弦相似度与关键词评分混合排名。结果的 semantic 字段表示向量得分，未配置或服务失败时回退到本地文本匹配。向量按模型和原始文本哈希持久化缓存。

## 与视频制作集成

默认 --materials auto，会把有相关素材的自动分镜匹配为媒体场景，并定位合适的视频镜头。手写 JSON 的已有模板和显式素材仍然有效。手写 JSON 可以使用 asset_query 与 asset_kind 触发搜索：

```json
{
  "title": "城市夜景",
  "scenes": [
    {
      "title": "城市交通",
      "narration": "城市的夜间道路仍然繁忙。",
      "layout": "media",
      "asset_query": "城市夜景 汽车",
      "asset_kind": "video"
    }
  ]
}
```

```powershell
py -3.12 .\produce.py .\projects\my_video\script.txt --planner rule --plan-only
py -3.12 .\produce.py .\projects\my_video\script.txt --storyboard .\projects\my_video\build\storyboard.json
```

分镜会写入匹配后的具体 asset 路径及 asset_range。若匹配的视频镜头短于场景时长，仅循环所选镜头。自动生成的媒体场景找不到素材时，回退为观点画面，并在 materials.json 中记录未匹配项；手写的显式 media 查询无法匹配时返回错误，便于更换素材。

--materials off 可以关闭素材索引及自动匹配，--asset-vision 可为本次制作指定识别模式。

## 网络授权素材

可选 Pexels 适配器支持图片、视频检索、按 ID 下载、自动缓存和来源记录。配置现有 API 密钥 VIDEO_PEXELS_API_KEY（也支持 PEXELS_API_KEY）：

```powershell
py -3.12 .\asset_tool.py stock-search "city night" --kind video --orientation landscape
py -3.12 .\asset_tool.py stock-download 123456 --kind video --tags "city" "night"
```

制作时使用 --stock pexels 启用网络补充，默认关闭，且每次制作限制最多下载 3 条素材。仅当显式素材查询或有素材需求的模板无法匹配本地资源时执行在线搜索。下载内容保存在 assets/images/pexels/ 或 assets/videos/pexels/，自动记录原页面、作者及许可证。

Pexels 的素材及 API 使用受其自身条款约束。输出 credits.txt 提供来源链接与署名。

- [Pexels API 文档](https://www.pexels.com/api/documentation/)
- [Pexels 素材许可证](https://www.pexels.com/license/)

## 素材使用记录

预览阶段的 build/materials.json 包含搜索选中的素材和未匹配项。成功生成视频后，outputs/<name>/materials.json 保存此次成片所用参考信息与 run_id。若存在来源链接，会同时生成 credits.txt。

```powershell
py -3.12 .\asset_tool.py history --project my_video --limit 20
```

历史记录包含项目、场景、素材、源时间范围、成片路径和使用时间。扫描中删除的素材不会清空既有使用记录。
