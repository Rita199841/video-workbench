# 轨 B · 配音、商用 BGM 与逐词字幕

## 工作台操作

1. 在 Live 工作台选择项目，打开已锁定的原创分镜，点击「生成审核片」。默认静音。编辑和管理员可选「有声 · 逐词字幕」。
2. 选择新录制的配音与有商用授权的 BGM，试听并分别填入授权凭据编号。仅填可追溯编号，勿填原件、签名链接或隐私信息。选入逐词 JSON，展开查看每镜文案。格式如下，每个词使用相对整片起点的毫秒数。

```json
[
  {"shot_number": 1, "text": "Blue", "start_ms": 450, "end_ms": 825},
  {"shot_number": 1, "text": "rising", "start_ms": 1400, "end_ms": 1975},
  {"shot_number": 2, "text": "Gold", "start_ms": 3450, "end_ms": 3840},
  {"shot_number": 2, "text": "falling", "start_ms": 4400, "end_ms": 5014}
]
```

3. 人工核对权利与分轨交付许可，勾选确认后点击「确认上传并生成」。生成后在制作历史中选择对应版本，核对台词、字幕、音量和切点，再按[成片审核流程](hypit-render.md)通过或退回。没有自动合成语音、自动听写、许可真伪鉴定或发布功能。
4. 从退回意见修改一个镜头。原版有声时，需重新选择整片两条 WAV 和词表。BGM 必须与原版同一文件，其他镜头的旁白采样和词表必须保留。改词同时修订目标镜的口播，需更新该镜录音。仅改句末的句号、问号或感叹号可沿用录音。小数点、百分号、正负号及词内标点变化须更新相应词段的配音。按 30 fps 累计帧边界保护其他镜头的采样，录音内容仍须人工听审。总装重新计算全轨峰值，需听审整片。不能单独以换音轨发起返修。

## 服务端接入

- HTTP 前缀为 `/api/v1`。按 `narration` 和 `score` 分别调用 `POST /storyboards/{run_id}/audio/{kind}?script_version_id=…&sha256=…`，以 `audio/wav` 传原始文件，每个最多 6,000,000 字节。按项目、锁稿版本、上传成员、用途和摘要隔离。上传、入队、执行和回流时均检查权限。未提交制作或校验失败的上传仍可能占用存储，清理须避开历史任务引用。
- 在原制作或返修请求中附加可选 `soundtrack`，内含两个 `{sha256, evidence}` 对象 `narration` 和 `score`、词表 `words` 和布尔确认 `rights_confirmed`。保留 `request_key` 幂等校验。凭据编号写入私有任务快照，工程包使用派生 ID，列表只增加 `audio_mode` 和 `word_count`。外部制作费用仍须单独登记。
- 共用专用渲染队列，API 与 Worker 必须一起升级并共享私有素材目录。无新增环境变量和数据库迁移。旧任务默认为静音。禁止旧版 Worker 领取有声任务。

## 接入条件

- 使用已锁定的实拍分镜及其本项目授权素材副本。每段画面先去声，禁止从结构参考片取得配音或 BGM。
- 两个独立 WAV，分别为新录制或新生成的配音、具备商用许可的音乐。使用 48 kHz 单声道 16 位 PCM，从成片 0 秒开始，均与整片等长，停顿用静音补足。请在导入前完成音乐裁剪、淡入淡出和旁白节奏处理。本地仅做两路峰值调整。
- 调用方须先按项目复核声音使用权、音乐商用范围、有效期和工程包内分轨交付权，绑定原文件 SHA-256 与真实凭证 ID。适配器校验格式、声明与指纹，不能鉴定许可证。仅有成片使用权时不要走该路径。工程 ZIP 包含处理后的独立音轨，应限制下载权限。
- 每个词以整片绝对毫秒计时，起点包含、终点不包含，镜号从 1 开始。可用配音制作方提供的词表或人工校对后的时间码，不能按字数平均切分冒充对齐。每词占至少一帧，不得跨镜或重叠。词表覆盖每镜，与字幕和非空口播文案相符，包含对应标点。口播空白时按字幕核对。文案或节奏变化后需重新校对。

## 调用约定

受信任的本地调用方先校验权限与素材来源，再将授权的私有副本传给渲染器。使用 [Hypit 部署说明](hypit-render.md) 中的本机环境。以下为调用示例，变量由调用方提供。

```python
from app.integrations.hypit import render
from app.integrations.hypit_audio import AudioPlan

plan = AudioPlan.model_validate({
    "narration": {
        "rights": "original_voice", "sha256": voice_sha, "evidence_id": voice_proof_id,
        "allow_project_export": voice_export_allowed,
    },
    "score": {
        "rights": "commercial_music", "sha256": music_sha, "evidence_id": music_proof_id,
        "allow_project_export": music_export_allowed,
    },
    "words": verified_words,
})
mp4, svml = render(
    fresh_directory, locked_shots, authorized_clip_paths,
    soundtrack=(plan, narration_path, score_path),
)
```

单词示例为 `{"shot_number": 2, "text": "Gold", "start_ms": 3450, "end_ms": 3840}`。渲染器按 30 fps 累计取整，将该词放在帧区间 [104, 115)。有声路径使用逐词图层，避免叠加整镜字幕。两条 SVML 音轨在成片中混成一条 AAC。保留原静音分支，在有声版本失败时返回错误，禁止用静音版冒充有声版本。

仅在生成 `delivery.json` 并通过审核后交接。工程包中的 `audio.json` 保留**归一化前**音频指纹、权利声明、凭证 ID 与词表，处理后的 WAV 字节会不同。音频内容与权利仍需人工核对。禁止将资产、凭证原件、工程包或运行日志提交到 Git。

## 验收

```sh
uv run --directory backend --locked pytest tests/test_hypit.py tests/test_hypit_audio.py tests/test_render_audio.py
uv run --directory backend --locked ruff check .
```

1. 核对拒绝缺凭证、缺分轨交付权、错误指纹、相同采样、纯静音、配音词内无信号、跨镜或零帧词、旧稿时间码。无空格的英文词不可随意拆分。缺失、纯静音或超长混音必须报错。
2. 检查 SVML 两条原始视频素材均未继承源声音。核对每个词的首尾帧、3 秒切点与留白。比较实际混音与两个分轨的波形，人工听检内容及音量。
3. 2026-12-16 在独立测试目录使用两段自制几何动画、离线测试语音和自制音调。两镜各 3 秒，720 × 1280，30 fps，180 帧。实测 4 个词共 57 帧可见，逐帧比对无差异。AAC 48 kHz 双声道，时长 6 秒。停顿段保留 330 Hz 伴奏，源片的 1700 Hz 校验音在混音中降至噪声水平。Hypit 计划 11 个本地请求、0 个外部请求。使用测试凭证占位，未核验商业使用权，样片仅供离线技术检查。
4. 使用独立验收库与测试凭据，经 Chrome 上传上述两轨和词表。真实队列产出有声 v1，按 3 秒批注退回后将第二镜末词改为 `falling.`，重交词表与音轨，产出 v2。验证两版工程的词表、音轨、完整解码、重新登录回看、模拟审核与台账不变。改词换配音及跨镜拦截另有 API 测试。
