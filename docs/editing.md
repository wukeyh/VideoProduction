# 专业剪辑与音频

使用多轨时间线（schema_version = 2）描述素材、图形、文字叠加、字幕、旁白、背景音乐和音效。默认使用 Windows 系统语音和本地 FFmpeg，画面由 HyperFrames 与 GSAP 制作。

## 生成、修改、重新渲染

```powershell
py -3.12 .\produce.py .\projects\demo\script.json
# 修改 outputs/demo/timeline.json 内的 tracks
py -3.12 .\produce.py --timeline .\outputs\demo\timeline.json --name demo_revised
```

时间线的 tracks 是渲染输入，顶层 scenes、captions 为衍生视图。所有片段都有 id、type、start、duration（秒）。可修改片段起止、删除或增加片段、调整轨道顺序及 transform、keyframes 和音量。轨道设置 muted 为 true 可隐藏画面或静音，音频轨支持 gain_db。视觉轨数组顺序定义由底到顶的图层顺序。编辑时间线时请保留已有素材及配音文件，source_root 记录原脚本目录；音频 source 可使用绝对路径或相对时间线的路径。若修改字幕文本，程序会重新估算逐字时间；如需手动同步，可同步修改 words 或将其清空。

## 分镜剪辑字段

```json
{
  "title": "本地剪辑示例",
  "audio": {
    "music": {"asset": "assets/music/example.wav", "volume_db": -20, "loop": true},
    "beat_sync": {"enabled": true, "max_shift": 0.25}
  },
  "scenes": [
    {
      "title": "素材与动画",
      "narration": "画面、字幕和音频可以独立编辑。",
      "layout": "media",
      "asset": "assets/video.mp4",
      "asset_range": {"start": 1, "end": 5},
      "transition": "crossfade",
      "transition_duration": 0.45,
      "media_edits": [{
        "playback": {"speed": 1.5, "reverse": true},
        "grade": {"contrast": 1.1, "saturation": 1.2, "temperature": 5500},
        "keyframes": [
          {"at": 0, "scale": 1},
          {"at": 1, "scale": 1.08, "x": -20, "ease": "power2.out"}
        ]
      }],
      "overlays": [{
        "type": "text",
        "text": "EDIT",
        "box": {"x": 0.65, "y": 0.72, "width": 0.2, "height": 0.1},
        "font_size": 36,
        "color": "#74e6d1",
        "at": 0.2,
        "duration": 0.7
      }],
      "sound_effects": [{"asset": "assets/effect.wav", "at": 0.1, "volume_db": -12}],
      "subtitle_keywords": ["字幕", "音频"]
    }
  ]
}
```

| 字段 | 说明 |
|---|---|
| transition | cut、fade、slide、crossfade、blur、wipe、push。后四种与前一镜头重叠，首镜无进入重叠转场 |
| transition_duration | 期望重叠秒数，实际按相邻镜头时长限制 |
| transform | x、y（像素），scale、rotation（度）、opacity |
| keyframes | 分镜中 at 是片段的 0～1 比例；时间线中 time 使用相对片段秒数；未指定属性沿用当前值 |
| media_edits | 每项对应一个素材槽，支持 at、duration（场景比例）、transform、keyframes、box、playback、grade |
| playback | speed（0.25～4）、reverse、freeze_at（源区间相对秒数）；定格单独使用 |
| grade | brightness、contrast、saturation、temperature（开尔文），由 FFmpeg 处理素材 |
| overlays | type 为 text 或 media，支持独立 at、duration、box、transform、keyframes；素材叠加需要 asset |
| box | 以画布比例指定 x、y、width、height |
| subtitle | mode（karaoke/plain）、position（bottom/center/top）、color、active_color、keyword_color、animation（pop/fade/none）、font_size、font_family |

## 背景音乐与音效

在 config/editing.json 设置项目默认参数，也可通过脚本顶层 audio 覆盖。

- music.mode 为 off、auto 或 file；file 通过 asset 指定文件。auto 从脚本局部 assets/music 或共享 assets/music 根据名称与标签选择。
- 音乐支持 source_start（源素材偏移秒数）、volume_db、loop、fade_in、fade_out。
- audio.effects 放置全局音效，使用 start（秒）；场景 sound_effects 使用 at（0～1）。指定 asset 或 query，从 sound_effects 目录匹配。
- auto_effects=true 时尝试为转场匹配本地音效。
- ducking 使用 sidechaincompress，根据旁白音量自动压低音乐，支持 threshold、ratio、attack_ms、release_ms。
- beat_sync 采用 FFmpeg 解码后的能量峰值检测，调整旁白之后的静音尾部，使切点靠近节拍；max_shift 限制调节范围。复杂音乐可能需要手工修正切点。
- 最终混音以 loudness_lufs（默认 -16 LUFS）进行响度标准化，输出 AAC。各角色音频轨保存在 build/audio，其中 music-ducked.wav 已包含自动压低效果。

## 语音与时间码

Windows SAPI 可使用已安装的不同音色：

```json
{
  "tts": {
    "profiles": {
      "narrator": {"provider": "windows", "speaker": "Microsoft Huihui Desktop", "rate": 1},
      "guest": {"provider": "windows", "speaker": "Microsoft Huihui Desktop", "rate": -1}
    }
  }
}
```

每个场景的 voice 可填写 profile 名称或直接提供音色参数。Windows 音色必须已经安装。字幕默认使用 SAPI SpeakProgress 提供的时间点，并对中文字符插值。也支持 alignment.mode=estimated 及 whisper。Whisper 对齐需要安装模型与依赖：

```powershell
py -3.12 -m pip install -r requirements-alignment.txt
```

### CosyVoice

先运行 [CosyVoice 官方 FastAPI 服务](https://github.com/FunAudioLLM/CosyVoice/tree/main/runtime/python/fastapi)，填写 config/editing.json 中的 tts.cosyvoice 或环境变量 VIDEO_COSYVOICE_BASE_URL，再运行：

```powershell
py -3.12 .\produce.py .\projects\demo\script.json --tts cosyvoice
```

支持 sft、instruct、instruct2、zero_shot 请求模式。speaker 对应服务中的音色；情绪可由场景 emotion 或音色 instruct_text 指定（需选择支持指令的模式）。参考音色模式需提供 reference_audio；zero_shot 还需 prompt_text。sample_rate 必须与服务返回的原始 PCM 采样率匹配。配音经 FFmpeg 转为统一格式。实际音色、情绪效果依赖所部署的模型；服务器不提供时间码时可使用 Whisper 或估算字幕时间。

## 导出与后期编辑

```powershell
py -3.12 -m pip install -r requirements-export.txt
py -3.12 .\produce.py .\projects\demo\script.json --export otio jianying
```

| 文件/目录 | 用途 |
|---|---|
| outputs/<name>/video.mp4 | 完整混音与动态字幕成片 |
| outputs/<name>/subtitles.srt | 独立文本字幕 |
| outputs/<name>/timeline.json | 带关键帧、具体素材、源区间、逐字时间和音频轨的可重新渲染工程 |
| projects/<name>/build/composition | 独立 HyperFrames 视觉工程 |
| outputs/<name>/project.otio | OpenTimelineIO 工程，包含可剪切的视频段及独立音频轨，字幕通过 SRT 及元数据提供 |
| outputs/<name>/jianying/<name>/ | 由 pyJianYingDraft 生成的剪映草稿，包含视频段、独立音轨、文本字幕 |
| outputs/<name>/editor_media/ | 外部编辑器引用的无字幕画面和各音频轨素材 |

OTIO 与剪映导出采用无字幕的合成画面，按分镜边界切分。原画面上的动态图形、转场、变速、调色等已经渲染到视频，音轨级别的增益、压低、淡入淡出亦已处理，最终整片响度标准化仍在 MP4 生成时完成。若需要独立修改每个视觉元素及动态逐字字幕，使用 JSON 时间线及 HyperFrames 工程。剪映草稿生成在项目输出目录；实际客户端导入方式与草稿兼容性取决于安装的剪映版本。导出保留了绝对素材路径，移动工程后需要重链接素材。
