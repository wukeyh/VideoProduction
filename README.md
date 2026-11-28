# VideoProduction

本地脚本转视频引擎。Python 组织脚本、AI 编导、分镜、配音和剪辑时间线，HyperFrames + GSAP 生成可编辑的 HTML 动画，FFmpeg 输出 MP4，FFprobe 检查视频属性。项目使用程序化动画和本地素材，无需视频生成模型。

## 快速开始

需要 Windows、Node.js 22+、Python 3.12、Chrome 及中文系统语音。FFmpeg、FFprobe 可由安装脚本准备。

```powershell
git clone https://github.com/wukeyh/VideoProduction.git
cd VideoProduction
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1
py -3.12 .\produce.py .\projects\demo\script.json
```

setup 优先复用已安装的媒体工具，否则从固定版本的 npm 二进制包安装到本项目的 cache/tools。项目依赖通过 package-lock.json 固定。可通过 HYPERFRAMES_BROWSER_PATH 指定 Chrome 安装位置。

## AI 编导与脚本输入

支持 UTF-8 的 TXT 和 JSON。

- TXT：第一行作为视频总标题，后续每一行作为原始旁白。编导自动拆解并组织分镜。
- JSON：直接指定已经编好的分镜、画面布局、数据和本地素材。

TXT 有三种编导模式：

| 模式 | 行为 |
|---|---|
| `auto` | 默认。配置了大语言模型时使用 LLM；没有配置或调用失败时使用规则分镜，失败时输出提示。 |
| `rule` | 完全本地，根据段落生成分镜并识别明确列出的流程步骤。 |
| `llm` | 调用 LLM 编导，配置或输出存在错误时返回失败。 |

### 连接大语言模型

编导支持 OpenAI 兼容的 Chat Completions 接口。可编辑 config/director.json 或使用以下环境变量。API Key 只从环境变量读取。

以已经启动的本地 Ollama 服务为例：

```powershell
$env:VIDEO_LLM_BASE_URL = 'http://127.0.0.1:11434/v1'
$env:VIDEO_LLM_MODEL = 'your-installed-model'
py -3.12 .\produce.py .\projects\director_demo\script.txt --planner llm --plan-only
```

使用云端 API 时，将 VIDEO_LLM_BASE_URL 和 VIDEO_LLM_MODEL 改为服务商提供的 API 地址和模型名，并设置 VIDEO_LLM_API_KEY。配置中的 json_mode 可以关闭，以兼容不支持 JSON Object 响应模式的接口。

编导输出包含主题、情绪、受众、视觉方向、镜头布局、素材关键词、转场和节奏。原始旁白由连续的源文本编号还原，模型输出会经过结构校验，校验失败时请求模型重新生成。

编导可从已索引的素材标题、描述、标签及镜头信息中选择图片或视频，也可以提出 asset_query 交给素材管理系统匹配。使用 LLM 时相关目录信息随请求发送给对应模型服务。

### 审核分镜后再渲染

```powershell
py -3.12 .\produce.py .\projects\director_demo\script.txt --planner llm --plan-only
# 编辑 projects/director_demo/build/storyboard.json
py -3.12 .\produce.py .\projects\director_demo\script.txt --storyboard .\projects\director_demo\build\storyboard.json
```

保留原始脚本作为第一个参数，可以继续解析脚本目录中的本地素材。

## 智能素材管理

本地素材库支持增量扫描、图片物体识别、视频镜头检测、缩略图、关键词检索、可选向量语义检索与使用记录。默认启用本地素材匹配，网络素材服务按需配置。

```powershell
py -3.12 .\asset_tool.py scan
py -3.12 .\asset_tool.py search "城市夜景" --kind video
py -3.12 .\asset_tool.py history --project demo
```

首次启用本地视觉识别可安装可选依赖并扫描：

```powershell
py -3.12 -m pip install -r requirements-vision.txt
py -3.12 .\asset_tool.py scan --vision local
```

可选识别、向量模型、Pexels 配置和素材查询完整用法见 [素材管理文档](docs/materials.md)。
## 画面模板

内置 13 种可参数化模板：

| 布局 | 效果 |
|---|---|
| title | 开场标题与几何动画 |
| statement | 核心观点 |
| steps | 2 至 4 步流程 |
| media | 图片或视频，图片支持缩放和平移 |
| number | 数字滚动 |
| bar_chart | 柱状图，支持负值 |
| line_chart | 折线趋势 |
| timeline | 时间线与阶段动画 |
| quote | 引用与来源 |
| comparison | 双栏对比 |
| product | 产品特性列表，可带本地素材 |
| split | 两段素材分屏 |
| pip | 画中画 |

默认采用统一的深色视觉风格。所有布局支持 cut、fade、slide、crossfade、blur、wipe、push 转场，以及 fast、normal、slow 节奏。节奏会调整本地配音语速、场景停顿和动效时长。

运行模板演示：

```powershell
py -3.12 .\produce.py .\projects\template_demo\script.json
```

详细字段及示例见 [分镜格式文档](docs/storyboard.md)。

## 专业剪辑与音频

支持可重新编辑的 JSON 多轨时间线、关键帧、素材叠加、变速、倒放、定格、调色、动态逐字字幕、音乐与音效、旁白自动压低音乐、响度标准化及节拍辅助对齐。默认 Windows 本地配音，也可配置 CosyVoice 语音服务。

```powershell
py -3.12 .\produce.py .\projects\demo\script.json
py -3.12 .\produce.py --timeline .\outputs\demo\timeline.json --name demo_revised
py -3.12 -m pip install -r requirements-export.txt
py -3.12 .\produce.py .\projects\demo\script.json --export otio jianying
```

具体配置及工程格式见 [专业剪辑与音频](docs/editing.md)。

## Agent 视频生产引擎

Agent 工作流支持源脚本、选题和素材目录输入，编导、语音、剪辑、渲染与质量审核自动衔接。按问题报告自动调整对应片段，支持局部重渲染、阶段重试、任务恢复和版本保留。通过质量门槛后才发布成片。

```powershell
py -3.12 .\agent.py .\projects\agent_demo\script.json --name agent_demo_run --materials off --review rules
py -3.12 .\agent.py --name agent_demo_run --status
py -3.12 .\agent.py --name agent_demo_run --resume
```

详细指标、模型配置和自动修改规则见 [Agent 视频生产引擎](docs/agents.md)。

## 文件位置

- config/defaults.json：画幅、帧率、语音、语速、片段间隔、渲染品质。
- config/director.json：LLM 接口地址、模型名、超时、校验重试次数。
- config/agent.json：Agent 编排、质量门槛和审核配置。
- config/editing.json：语音、动态字幕、混音和音乐卡点。
- config/materials.json：素材检测、识别、向量检索和网络素材配置。
- templates/scenes/：HyperFrames HTML 场景和 GSAP 动画。
- templates/styles/：统一视觉样式。
- projects/agent_demo/script.json：自动质量修复演示。
- projects/demo/script.json：基础流程示例。
- projects/director_demo/script.txt：AI 编导输入示例。
- projects/template_demo/script.json：动态图形模板演示。
- projects/<name>/build/storyboard.json：结构化分镜。
- projects/<name>/build/timeline.json：实际配音时间戳与剪辑计划。
- projects/<name>/build/composition/index.html：可编辑 HyperFrames 画面工程。
- projects/<name>/build/narration.wav：完整旁白。
- outputs/<name>/video.mp4：最终成片。
- outputs/<name>/subtitles.srt：独立字幕。
- outputs/<name>/timeline.json：可编辑的多轨道时间线。
- outputs/<name>/report.json：FFprobe 质量检查报告。
- outputs/<name>/materials.json：成片使用的素材及镜头范围。
- outputs/<name>/credits.txt：素材来源链接和署名（存在来源信息时生成）。

### 画面预览

在项目目录中运行：

```powershell
$env:HYPERFRAMES_BROWSER_PATH = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
$env:HYPERFRAMES_FFMPEG_PATH = "$PWD\cache\tools\ffmpeg.exe"
$env:HYPERFRAMES_FFPROBE_PATH = "$PWD\cache\tools\ffprobe.exe"
.\node_modules\.bin\hyperframes.cmd preview .\projects\demo\build\composition
```

画面工程使用 HyperFrames 预览，混音由 FFmpeg 独立处理，成片可直接使用本地播放器预览。

### 自动测试

```powershell
py -3.12 -m unittest discover -s tests -v
```

测试覆盖编导接口、响应校验与重试、规则回退、原始旁白保留、素材增量索引与检索、镜头裁剪、使用记录、可选服务适配、模板校验、字幕切分和剪辑节奏。

## 开源许可证

本项目采用 [MIT License](LICENSE)。第三方依赖及素材分别遵循各自的许可证。
