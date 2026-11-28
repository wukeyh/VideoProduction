# Agent 视频生产引擎

Agent 工作流将原有分镜、素材管理、语音、多轨道剪辑和渲染能力串联起来，通过结构化质量报告决定是否自动修正。可以本地运行，无需 AI 视频生成模型。

## 快速开始

运行根目录 setup.ps1 完成 FFmpeg、Node 依赖等环境配置。默认使用 Windows SAPI 和本地进行规则审核。可通过 HYPERFRAMES_BROWSER_PATH 指定 Chrome/Chromium 路径。

```powershell
# 完整生产、审核和自动修改
py -3.12 .\agent.py .\projects\demo\script.json --name my_agent_job

# 演示：首镜故意设置了横向偏移，审核发现文字溢出并进行修正
py -3.12 .\agent.py .\projects\agent_demo\script.json --name agent_demo_run --materials off --review rules

# 达标后导出剪映和 OTIO
py -3.12 -m pip install -r requirements-export.txt
py -3.12 .\agent.py .\projects\demo\script.json --name agent_export --export otio jianying

# 查看执行状态、恢复因异常或中断停止的任务
py -3.12 .\agent.py --name my_agent_job --status
py -3.12 .\agent.py --name my_agent_job --resume
```

Agent 入口独立于 produce.py，已有的手动制作流程仍可使用。项目名称应唯一，重复使用同一任务名时使用 --resume。若需使用修改后的输入或质量阈值，创建新任务。

## 输入形式

- TXT 或 JSON 源脚本。已有的具体旁白内容会保留，分镜和最终字幕必须与源脚本文本相符。
- 选题。配置文本模型后可用 --topic 自动生成脚本；--reference 可重复指定 UTF-8 参考文件。
- 本地素材目录。--assets 支持递归检索目录中的图片和视频。可以与脚本或选题结合，也可单独提交素材目录，由文本模型依据素材目录及参考资料拟稿。

```powershell
$env:VIDEO_LLM_BASE_URL = 'http://127.0.0.1:11434/v1'
$env:VIDEO_LLM_MODEL = 'your-text-model'
py -3.12 .\agent.py --topic "介绍本地视频剪辑流程" --reference .\reference.txt --name agent_topic
py -3.12 .\agent.py --assets E:\my_media --name agent_from_assets
```

用云端服务时配置对应 API 地址、模型和 VIDEO_LLM_API_KEY。自动编剧需要已配置的文本模型。素材识别、搜索、语音和模型选项沿用原有制作工具，包括 --planner rule/auto/llm、--materials off/auto、--asset-vision、--stock 和 --tts。

## 生产流程

| 阶段 | 输入输出 |
|---|---|
| writer | 保存原始脚本或根据选题和参考资料生成脚本 |
| director | 规划结构、镜头和风格，校验旁白完整性 |
| materials | 选择素材、保存来源与候选素材 |
| voice | 多角色语音合成、原始音频与词时间码 |
| timeline | 构建多轨道 JSON，保存源素材哈希 |
| preflight | 校验字幕、旁白和画面轨道 |
| render | 生成候选视频和独立混音轨 |
| review | 技术检测、浏览器排版检测、可选模型审核 |
| repair | 对阻断问题应用受限制的修改指令 |
| delivery | 通过审核后发布 MP4、SRT、时间线、报告和可选编辑器工程 |

每个任务将状态、阶段尝试次数、事件、产物和 SHA-256 记录于 state.json。重新运行阶段时验证已完成的检查点，输入素材指纹也会在渲染前后验证。默认每个阶段允许两次执行尝试；自动调整最多三轮。可通过 --max-revisions 设置 0～10。

修复操作支持场景和叠加文字的缩放与位置回正、缩小或移动字幕、降低背景音频、收紧真峰值限制、使用源材料中的标题摘录、替换已匹配候选素材。修改范围限定于对应片段及音轨，保留原始旁白。只改变视觉片段时，HyperFrames 仅捕获受影响帧区间，FFmpeg 将候选片段与原画面合成；需要时回退到全片渲染。仅修改音频时复用画面，未修改音频时复用原混音。

## 质量门槛

config/agent.json 保存可调整的规则阈值。

| 指标 | 默认要求 |
|---|---|
| 视频技术质量 | 分辨率、帧率、时长匹配，完整音视频解码，流起始及长度差不超过 0.12s |
| 响度 | 接近音频配置目标（默认 -16 LUFS），容差 2.5 LU |
| 编码后真峰值 | 不高于 -0.3 dBTP |
| 语音可听度 | 每段旁白 RMS 至少 -45 dBFS |
| 音乐/音效平衡 | 语音活动区间的响度相对差值下四分位至少 6 dB |
| 黑帧 | 持续 0.3s 的近全黑画面视为阻断问题 |
| 异常定格 | 持续 2s 且与应播放的视频片段重叠时提示 |
| 字幕 | 文本覆盖、段落同步、逐字时间顺序、可读速度 |
| 排版 | Chrome 采样布局，检查文字越界、字幕相互重叠、场景文字和字幕遮挡、文字过小提示 |
| 素材 | 来源记录、未匹配素材、低分辨率和素材重复提示 |
| 节奏 | 默认单镜 1～20s，超出范围提示 |

每次审核将 FFmpeg 检测日志、布局数据、镜头截图与结构化问题保留在对应版本中。error 阻断交付；warning 记录在报告中，使用 --strict 可将警告也视为阻断问题。未解决阻断问题的任务返回退出码 2 并进入 needs_review，保留候选与报告供人工修订后创建新任务。执行失败返回 1，修复环境后使用 --resume；通过并交付返回 0。

规则检测为可量化指标提供验收条件。浏览器几何检测使用若干时间点的实际 DOM，模型视觉审核使用每镜代表帧，无法覆盖所有时间点、人物主体或字幕背景的视觉语义。

## 模型审核与语音识别

可选的独立审核服务使用 OpenAI 兼容 Chat Completions 接口，服务配置与编导独立。

```powershell
$env:VIDEO_REVIEW_BASE_URL = 'http://127.0.0.1:11434/v1'
$env:VIDEO_REVIEW_MODEL = 'your-review-model'
py -3.12 .\agent.py .\projects\demo\script.json --name review_demo --review model

# 视觉模型需支持 image_url 多模态输入
py -3.12 .\agent.py .\projects\demo\script.json --name vision_demo --review-vision
```

使用云端模型时设置 VIDEO_REVIEW_API_KEY。--review rules 只执行本地规则检测；auto 在配置完整的情况下启用审核模型，未配置时报告 not_configured；model 要求审核服务可用，服务失败会阻断任务。--review-vision 启用实际帧图像输入，相关脚本、素材信息及采样帧发送至配置的服务。

审核模型输出具体问题、严重程度、目标片段与有限的修复动作。模型不能通过给出主观评分跳过规则检测，也不能直接执行命令或修改源旁白。参考文件供编剧和审核模型检查事实一致性，报告会说明独立事实核验尚未执行。

如果需要独立识别成片中的语音，可安装可选 Faster Whisper：

```powershell
py -3.12 -m pip install -r requirements-alignment.txt
py -3.12 .\agent.py .\projects\demo\script.json --name speech_checked --speech-review
```

启用后基于成片声轨识别结果与源旁白计算去标点的字符一致度，默认至少 0.85。模型识别存在误差，待审任务会保留识别文本供人工核对。

## 工程目录

```text
projects/<name>/agent/
  state.json
  source.txt 或 source.json
  references.json
  planned.json
  storyboard.json
  materials.json
  asset_candidates.json
  source_assets.json
  voice/
  revisions/
    000/
      timeline.json
      composition/
      picture.mp4
      video.mp4
      audio/
      preflight.json
      quality_report.json
      review/
    001/
      changes.json
      render.json
      ...
  delivery.json
outputs/<name>/agent/
  video.mp4
  subtitles.srt
  timeline.json
  quality_report.json
  render.json
  materials.json
  ...
```

最终审核通过版本的质量报告和工程输出保存在 outputs/<name>/agent。候选视频始终留在 revisions 以便比较、排查和继续人工制作。OTIO、剪映和独立 HyperFrames 视觉工程的格式及限制参见 [专业剪辑与音频](editing.md)。
