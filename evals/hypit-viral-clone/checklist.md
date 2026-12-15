# Hypit 爆款结构复刻验收单

适用 [Skill v0.1.0](../../skills/hypit-viral-clone/SKILL.md)。复制本清单到受控运行记录，逐项填“通过 / 失败 / 未执行 / 不适用”，附证据索引、负责人和日期。以下复测数值只适用于[15 秒虚构台灯样例](../../docs/viral-clone-poc-report.md)。换商品、节奏、字体、画幅或音轨要先确定新基准。

## 输入和权限

- [ ] 确认项目、成员、素材版本与授权期限。记录来源链接与手动上传的参考 MP4 版本。只给链接或损坏文件时停在 `waiting_input`，不排队、不扣费。
- [ ] 拆解记录标清四个切点、五个槽位与人工修正。商品事实、禁词、口播、分镜、版式、素材和预算都已由有权限的人员确认。
- [ ] 对输入执行 [JobManifest](../../skills/hypit-viral-clone/schemas/job-manifest.schema.json) 结构及 `#/$defs/ready` 检查。缺父版本的返修、无补丁的子版、越权版本、伪造路径、并发大于 1 和 `reference_only` 填槽都应被阻断。核对后端权属，不能只信输入枚举。
- [ ] 播放并核对来源。排除参考片、原人声、原 BGM、水印与未授权人物。新旁白和配乐各有来源及许可。不得直接将测试音色用于商业发布。

## 源码、构建与留存

- [ ] 在隔离的工程目录准备同一批授权输入与样式。核对 `v1.svml`、`v2.svml` 的唯一源码差异为第二镜的 `src`。本例五镜 ID、字幕窗、时钟和两条独立音轨不变。按 [SOP](../../skills/hypit-viral-clone/SKILL.md) 分别执行 `check`、`plan`、`build`、`get`。
- [ ] 保存两版构建 ID、工具版本、并发、耗时口径、峰值 RSS 采样口径、实际请求和缓存选择。检查远程请求为 0。热缓存 v2 应为 4/5 视频、2/2 音频复用和 5 个本地请求。独立便携包从源重算时记录实际计划，不能报告为缓存命中。
- [ ] v1 交付时保存 MP4 和 SVML 的 SHA-256。v2 完成后原件摘要不变。不同版本使用独立键，相同根交付 ID，保留原审核和费用。ZIP 解压校验通过，内外 MP4 和 SVML 摘要匹配。检查包内依赖、样式、SVRun、词表齐全，无外部参考片、密钥、签名链接、绝对本机路径或缓存依赖。
- [ ] 分别解压到空目录，运行对应的 `hypit check` 和 `hypit plan`。记录是否在另一台主机真正渲染。仅通过计划检查不能判定跨机复现通过。

## 解码与版本差异

在能读到两版 `output/` 的受控目录执行。命令失败立即停止，检查探测结果中每版恰有一条 H.264 视频流和一条混合 AAC 音频流。视频 720×1280、30/1、450 帧，时长 15 秒，音频 48 kHz，音视频时长差小于 50 ms。

```sh
set -eu
for f in output/v1.mp4 output/v2.mp4; do
  ffprobe -v error -show_entries stream=codec_name,width,height,avg_frame_rate,nb_frames,sample_rate,duration:format=duration,size -of compact=p=0 "$f"
  ffmpeg -nostdin -v error -xerror -i "$f" -map 0:v:0 -map 0:a:0 -f null -
  shasum -a 256 "$f"
done
```

- [ ] 全流解码成功。预览第 89、90、179、180 帧以及片尾，核对换镜、商品细节、字幕安全区和结尾无黑帧。听查人声清晰、音乐无重复混入、断点与削波。工程中每条音轨仅挂载一次，单条输出音频流本身无法证明没有重复混音。
- [ ] 仅换画面时检查两版解码单声道 PCM 哈希一致。按 180×320 RGB 逐帧计算 8 位平均绝对差，超过 5 的帧应恰好是零基 90–179。其他帧允许轻微编码差异。若改了口播或时长，改用新的确认稿和时间表重验同步，不强求 PCM 一致。
- [ ] 样例 15 个词组和 5 个退出点共 20 个边界。下面的复核脚本需要 Python、NumPy 和 FFmpeg，使用该样例特有的黄色下划线检测区域。两个版本均应逐帧对齐。还要听看 00:03 前后、00:06 后及末句，字幕落点相同不能证明读音或识别正确。

```python
from pathlib import Path
import hashlib, subprocess
import numpy as np

def raw(file, *args):
    return subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-xerror",
                                    "-i", str(file), *args, "-"])

def video(file, vf):
    buf = raw(file, "-an", "-vf", vf, "-pix_fmt", "rgb24", "-f", "rawvideo")
    return np.frombuffer(buf, np.uint8).reshape(450, -1, 3).astype(np.int16)

expected = [7,33,49,66,97,112,134,163,187,201,221,237,259,277,301,327,367,377,400,426]
rgb, pcm = [], []
for v in ("v1", "v2"):
    file = Path("output") / (v + ".mp4")
    rgb.append(video(file, "scale=180:320"))
    audio = raw(file, "-vn", "-ar", "48000", "-ac", "1", "-f", "s16le")
    level = np.frombuffer(audio, "<i2").astype(float) / 32768
    assert np.sqrt(np.mean(level**2)) > 0.01 and abs(level).max() < 1
    pcm.append(hashlib.sha256(audio).hexdigest())
    r, g, b = video(file, "crop=720:10:0:1114").transpose(2, 0, 1)
    mask = ((r > 150) & (r - b > 58) & (g > 100)).reshape(450, 10, 720)
    count = mask.sum(axis=(1, 2))
    center = (mask.sum(axis=1) * np.arange(720)).sum(axis=1) / np.maximum(1, count)
    cursor = np.where(count > 40, center, -1)
    observed = (np.flatnonzero(abs(np.diff(cursor)) > 20) + 1).tolist()
    print(v, "字幕边界", observed, "PCM", pcm[-1])
    assert observed == expected
delta = abs(rgb[0] - rgb[1]).mean(axis=(1, 2))
changed = np.flatnonzero(delta > 5).tolist()
print("各镜 MAE", delta.reshape(5, 90).mean(axis=1).round(3))
assert changed == list(range(90, 180)) and pcm[0] == pcm[1]
```

## 回流、费用和人工审核

- [ ] 对照 [ExecutionOutputManifest](../../skills/hypit-viral-clone/schemas/execution-output-manifest.schema.json) 校验成功与失败样本。逐镜反查素材版本、用量、脚本、字幕、音轨和返修原因。成功结果必须能读取 MP4 和工程包。失败输出保留已发生的用量，不给伪造路径。
- [ ] 按项目、尝试和计费幂等键核对用量、币种、回执、待核实项目和预留释放。重复回调不得重复入账。无外部计费事件可用空数组，未知费用保留 `pending`。本机重放不能覆盖真实账本验收。
- [ ] 检查 v1、v2 分别可追溯，复核后进入人工审核。编辑及管理员能下载所选版本，普通成员无工程包权限。Studio 仅在本机使用，回传另存新版本重新质检。没有人工批准不得发布。
