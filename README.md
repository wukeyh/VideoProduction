# VideoProduction

本地脚本转视频工程。Python 组织脚本、分镜、配音和剪辑时间线，HyperFrames + GSAP 合成可编辑的 HTML 动画，FFmpeg 渲染并封装 MP4，FFprobe 检查视频属性。

## 快速开始

本机已经安装并使用 Node.js 24、Python 3.12、HyperFrames 0.9.104、GSAP 3.15.1 和项目内的 FFmpeg、FFprobe。Windows 系统语音 Microsoft Huihui Desktop 用于中文配音，Chrome 用于本地渲染。

在 PowerShell 中运行：

```powershell
Set-Location E:\VideoProduction
py -3.12 .\produce.py .\projects\demo\script.json
```

首次在其他 Windows 电脑部署时，安装 Node.js 22+、Python 3.12、Chrome、中文语音，再运行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1
```

setup 优先复用已安装的媒体工具，否则从已固定版本的 npm 二进制包安装到本项目的 cache/tools。项目依赖通过 package-lock.json 固定。若 Chrome 安装在其他位置，可在启动前设置 HYPERFRAMES_BROWSER_PATH。

## 输入脚本

支持 UTF-8 的 TXT 和 JSON。

- TXT：第一行作为视频总标题，后续每一行作为一个场景的旁白，自动提取短标题。
- JSON：可指定每个场景的标题、旁白、画面布局、补充文字及本地素材。

```json
{
  "title": "一段脚本，如何变成视频？",
  "scenes": [
    {
      "layout": "title",
      "title": "脚本到视频",
      "detail": "自动化制作流程",
      "narration": "一段脚本可以拆解成多个画面。"
    },
    {
      "layout": "steps",
      "title": "制作流程",
      "items": ["脚本", "配音", "剪辑", "渲染"],
      "narration": "然后生成配音，完成剪辑和渲染。"
    }
  ]
}
```

可用布局包括 title（标题）、statement（观点）、steps（2 至 4 步流程）和 media（本地素材）。素材类型支持 PNG、JPEG、WebP 以及 MP4、MOV、WebM、MKV。media 的 asset 可使用脚本目录相对路径，或者 assets 目录相对路径，例如 videos/product.mp4。视频素材从头截取或循环以填充场景，源视频声音静音。

只生成分镜时使用：

```powershell
py -3.12 .\produce.py .\projects\demo\script.json --plan-only
```

采用文本规则拆分分镜及字幕。每段配音用实际 WAV 帧数对齐，生成连续视频时间线以及 SRT 字幕。

## 文件位置

- config/defaults.json：画幅、帧率、语音、语速、片段间隔、渲染品质。
- templates/scenes/：HyperFrames HTML 场景和 GSAP 动画。
- templates/styles/：统一视觉样式。
- projects/demo/script.json：可修改的示例输入。
- projects/demo/build/storyboard.json：结构化分镜。
- projects/demo/build/timeline.json：带时间戳的剪辑计划。
- projects/demo/build/composition/index.html：可编辑 HyperFrames 视频画面工程。
- projects/demo/build/narration.wav：合成的完整旁白。
- outputs/demo/video.mp4：最终成片。
- outputs/demo/subtitles.srt：独立字幕。
- outputs/demo/report.json：FFprobe 质量检查报告。

可编辑画面工程使用 HyperFrames 本地预览器：

```powershell
Set-Location E:\VideoProduction
$env:HYPERFRAMES_BROWSER_PATH = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
$env:HYPERFRAMES_FFMPEG_PATH = "$PWD\cache\tools\ffmpeg.exe"
$env:HYPERFRAMES_FFPROBE_PATH = "$PWD\cache\tools\ffprobe.exe"
.\node_modules\.bin\hyperframes.cmd preview .\projects\demo\build\composition
```

完整旁白在最终 FFmpeg 封装阶段加入。成片可直接用本地播放器预览。

当前版本为最小可运行流程，使用本地语音、固定视觉模板和规则化分镜。下一阶段可加入大语言模型编导、语义素材检索、更多动态模板、背景配乐、多轨道时间线和剪映工程导出。

## 开源许可证

本项目采用 [MIT License](LICENSE)。第三方依赖及素材分别遵循各自的许可证。
