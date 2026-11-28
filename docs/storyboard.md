# 结构化分镜格式

`produce.py` 使用 JSON 分镜描述视频。手写 JSON、规则生成和 LLM 编导结果共享同一格式，后续时间线根据实际配音 WAV 时长生成。

## 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| title | string | 视频标题 |
| scenes | array | 按播放顺序排列的场景 |
| brief | object，可选 | AI 分析出的 theme、tone、audience、visual_style |
| planner | object，可选 | 规划来源，engine 可为 rule 或 llm，LLM 模式包含 model |

## 通用场景字段

| 字段 | 类型 | 默认值 | 说明 |
|---|---|---|---|
| title | string | 必填 | 画面标题 |
| narration | string | 必填 | 原始旁白 |
| layout | string | statement | 模板名称 |
| detail | string | 空 | 补充说明 |
| purpose | string | 空 | 场景目的 |
| visual_direction | string | 空 | 视觉设计说明 |
| asset_keywords | string[] | 空 | 素材搜索关键词 |
| asset_query | string | 空 | 显式素材搜索请求 |
| asset_kind | string | any | any / image / video |
| asset_range | object | 空 | 单视频源区间 {start, end}（秒） |
| asset_ranges | array | 空 | 分屏或画中画对应两素材的源时间区间，可包含 null |
| pace | string | normal | fast / normal / slow |
| transition | string | cut | cut / fade / slide / crossfade / blur / wipe / push |
| motion | string | none | none / zoom_in / zoom_out / pan_left / pan_right |
| unit_ids | integer[] | AI 生成 | 原始文本单元编号 |

构建时自动生成 id。剪辑时间线另有 start、duration，单位为秒。fade 与 slide 在场景边界作用于画面，音频和字幕时间戳由实际配音确定。motion 用于图片素材。

## 模板参数

| layout | 附加字段 |
|---|---|
| title、statement | 无 |
| steps | items：2–4 个短字符串 |
| media | asset：图片或视频路径，或 asset_query：自动搜索素材 |
| number | value：有限数值，unit：可选单位 |
| bar_chart、line_chart | points：2–6 个 {label, value}，unit：可选单位 |
| timeline | items：2–4 个 {label, text} |
| quote | quote：引文，attribution：可选署名 |
| comparison | items：2 个 {label, text} |
| product | items：2–4 个短字符串，asset：可选素材 |
| split、pip | assets：两个素材路径，pip 顺序为主画面、嵌入画面 |

图片支持 PNG、JPEG、WebP；视频支持 MP4、MOV、WebM、MKV。手写 JSON 的素材路径可以相对原始脚本目录或者项目根目录下的 assets，也可以使用绝对路径。编导仅使用目录中列出的明确素材路径，也可通过 asset_query 提交搜索请求。视频素材可指定 asset_range；时长不足时仅循环选中的源区间。未指定范围时沿用从头截取或循环完整文件的行为。原始素材声音静音，图片运镜由 GSAP 实现。

示例：

```json
{
  "title": "示例",
  "scenes": [
    {
      "title": "增长量",
      "narration": "本次演示中，甲类增长24，乙类下降12。",
      "layout": "bar_chart",
      "points": [
        {"label": "甲", "value": 24},
        {"label": "乙", "value": -12}
      ],
      "unit": "项",
      "transition": "fade",
      "pace": "normal"
    },
    {
      "title": "实拍展示",
      "narration": "接下来展示实际画面。",
      "layout": "media",
      "asset": "videos/product.mp4",
      "transition": "slide"
    }
  ]
}
```

## AI 导演的输入和输出

AI 接收原始文本单元、模板说明和本地素材目录，并输出 brief 与 scenes。模型需要以 unit_ids 连续引用每个原始单元，程序验证顺序、完整性、模板参数和素材路径后重建 narration。素材管理再解析 asset_query 并匹配具体本地素材及镜头范围。模型的 title、detail、图表数据及视觉描述可以在审核分镜阶段修改。

先使用 --plan-only 获取分镜，再通过 --storyboard 路径复用审核后的 JSON。整个流程无需视频生成模型。

高级剪辑参数、音频轨道和字幕样式见 [专业剪辑与音频](editing.md)。
