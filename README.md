# CloudVFX 0.4.0

给本地视频加一个聚焦圈。指定两个帧号和位置，让圆圈平滑移动。也可以固定位置或沿用已有路线。圈外文字太暗时可以单独调低遮暗强度。先预览，再把参数另存为可重开的 JSON，最后按需导出静音 MP4。也能使用已有的几何轨迹、光效、文字和转场。维护者为 Cloudscape280，源码由 AI 辅助开发。

这是 Linux 命令行早期版本。移动路线由手动关键帧控制。尚无自动跟踪、AI 逆向分析、音频保留、时间轴界面或跨平台安装包。

> **使用前请读 [SECURITY.md](SECURITY.md)。** 固定版本用于还原测试环境，存在已知安全风险。请在断网的独立环境使用可信配置与自产素材。不要处理未知来源的文件或对外提供在线服务。

## 1. 准备独立环境

验证环境为 Linux x86-64、glibc ≥ 2.28、CPython 3.12.16。需有 FFmpeg、ffprobe 7.1.6-0+deb13u1，编码器为 libx264。英文字体使用系统 DejaVu Sans、Sans Mono 和 Serif。中文竖屏示例还需 NotoSansCJK-Regular.ttc 的简体中文字体。以上程序和字体均不随源码提供。

在新解压的源码目录打开终端。先将审核过的三个 Linux wheel 放入单独的只读目录，替换下方路径。来源分别为 [NumPy 2.3.5](https://pypi.org/project/numpy/2.3.5/#files)、[opencv-python-headless 4.13.0.92](https://pypi.org/project/opencv-python-headless/4.13.0.92/#files)、[Pillow 13.0.0](https://pypi.org/project/pillow/13.0.0/#files)。由 pip 用 [平台锁](linux-cp312.lock) 验证三个文件的 SHA-256。若无法匹配，请停止核对环境，保留锁文件。

    python3.12 -m venv .venv
    . .venv/bin/activate
    python -m pip install --no-index --only-binary=:all: --find-links /path/to/approved-wheels --require-hashes -r linux-cp312.lock
    python -m pip check
    python -c 'import cloudvfx; print(cloudvfx.__version__)'
    ffmpeg -version
    ffprobe -version

版本应为 0.4.0。请保持在当前目录，后续指令沿用该虚拟环境。下面的线程设置与复测环境一致。

    export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 OPENCV_OPENCL_RUNTIME=disabled

## 2. 从零开始试一次

首次在空输出目录操作。第一条命令用几何图案生成可信测试片 examples/plate.mp4。第二条进入本地问答。

    python -m cloudvfx render examples/plate.json -o examples
    python -m cloudvfx.focus examples/plate.mp4

1. 半径输入 20，羽化直接回车。20 表示画面短边的 20%，短边 720 像素时半径为 144 像素。
2. 终端会显示第 45 帧的临时 PNG 路径。保持终端打开，在本机用图片查看器打开该文件。按 a 再调半径，按 p 再依次输入 50 和 50 固定到中心，按 d 再输入 40 减轻圈外遮暗。每次输入后回车。可在同一帧反复调整，前几张预览在会话内仍可查看。
3. 满意时按 s 回车，输入一个新文件名，如 my-focus.json。只写文件名时存放在视频旁。若要放在上层，请输入完整路径。旧文件名被占用时换一个即可。输入 q、EOF 或 Ctrl+C 可在确认前取消。退出后临时预览清理，已保存的 JSON 保留。
4. 使用上一步保存的文件检查、另存静帧和导出。若换过文件名，请同步替换命令中的文件名。

    python -m cloudvfx check examples/my-focus.json
    python -m cloudvfx still examples/my-focus.json --frame 45 -o out/first
    python -m cloudvfx render examples/my-focus.json -o out/first

打开 out/first/focus-000045.png 和 out/first/focus.mp4。三秒成片为 720×1280、30 fps、90 帧、H.264、yuv420p、无音轨。文件名来自配置中的任务名 focus。预览首尾两帧时聚焦圈会淡出。

## 3. 复用、换片和撤回

无需问答时使用下列命令。它们从第 2 节生成的 plate.mp4 开始，先输出 20% 的静帧，再保存两版独立的配置，最后重开旧版。运行 cmp 应返回 0。

    python -m cloudvfx.focus examples/plate.mp4 --radius 20 --preview original.png
    python -m cloudvfx.focus examples/plate.mp4 --radius 20 --save examples/focus-20.json
    python -m cloudvfx.focus examples/focus-20.json --radius 28 --feather 8 --save examples/focus-28.json
    python -m cloudvfx.focus examples/focus-20.json --preview back.png
    cmp original.png back.png

要把效果套到其他可信片段，指定已有 JSON 和新 MP4。下面用另一条自制样片验证换片。它自带字幕，所以选用 [不叠示例标题的 20% 预设](examples/focus-only.json)，只改变素材引用。预设不会识别画面中的文字，聚焦圈外的内容仍会变暗。

    python -m cloudvfx render examples/portrait.json -o out
    python -m cloudvfx.focus examples/focus-only.json --video out/portrait.mp4 --save out/second.json
    python -m cloudvfx.focus out/second.json --frame 45 --preview swapped.png

退回旧版只需再次打开原来的 JSON。若原素材移走，可以用 --video 指向明确选定的文件并另存。若移动整个工程，请保持 JSON 与素材的相对位置。

### 固定在一个位置，让原片的字更亮

接着使用上一步生成的 out/second.json。先看效果，再另存。以下命令默认保留半径、羽化、描边和淡入淡出时序。第 45 帧对应这条 30 fps 原片的第 55 帧。

    python -m cloudvfx.focus out/second.json --center 50 50 --darken 40 --preview out/center.png
    python -m cloudvfx.focus out/second.json --center 50 50 --darken 40 --save out/fixed.json
    python -m cloudvfx.focus out/fixed.json --preview out/reopened.png
    cmp out/center.png out/reopened.png
    python -m cloudvfx render out/fixed.json -o out/fixed

两张 PNG 应完全相同。打开 out/fixed/focus.mp4 检查成片。再试一次偏左下的位置，或从旧预设取回原路线。下面两条命令都保留 40% 的遮暗设置。

    python -m cloudvfx.focus out/fixed.json --center 31.25 62.5 --preview out/offset.png
    python -m cloudvfx.focus out/fixed.json --motion-from out/second.json --save out/moving-again.json
    python -m cloudvfx.focus out/moving-again.json --frame 18 --preview out/moving.png

### 让聚焦圈从中间移到左下角

在问答里打开 out/fixed.json，两次回车沿用半径和羽化。看到预览后输入 t，第一行输入 `20 50 50`，下一行输入 `70 31.25 62.5`。每行依次是从 0 开始的**输出帧号**、横向百分比、纵向百分比。检查第 20、45、70 帧，按 s 另存，或按 q 取消。

也可以直接运行下面五条命令。依次生成三张预览、另存新配置、重开预览、导出视频，以及恢复 out/second.json 的路线。移动前后都保留 20% 半径和 40% 圈外遮暗。

    python -m cloudvfx.focus out/fixed.json --move 20 50 50 70 31.25 62.5 --preview-three out/three
    python -m cloudvfx.focus out/fixed.json --move 20 50 50 70 31.25 62.5 --save out/move.json
    python -m cloudvfx.focus out/move.json --preview-three out/reopened-three
    python -m cloudvfx render out/move.json -o out/motion
    python -m cloudvfx.focus out/move.json --motion-from out/second.json --save out/returned.json

打开 out/motion/focus.mp4。圆心在第 20 帧前停在 (360, 640)，之后沿直线平滑起步和减速，到第 70 帧抵达 (225, 800) 并停住。淡入淡出仍由原配置控制。遮罩和描边共享位置关键帧。重开后的三张 PNG 应与第一次输出相同。

- 帧号必须是整数，起点早于终点。示例允许 0 到 89。坐标各为 0 到 100，可带 %。这里指定两点即可，没有物体跟踪。
- --preview-three 仅适用于两条轴都设定相同两个时间点的路线，使用从未创建过的目录。中点遇半帧取较早帧。相邻两帧时起点和中点图像相同，文件名不同。单帧预览仍可用 --frame 和 --preview。

| 预览后按键 | 参数 | 实际行为 |
| --- | --- | --- |
| p | `--center X Y` | 先输入距左边的宽度百分比，再输入距上边的高度百分比。各为 0 到 100，可带 %。遮罩与描边一起移动。 |
| t | `--move 起点帧 X1 Y1 终点帧 X2 Y2` | 输入起止位置，同时预览起点、中点和终点。 |
| d | `--darken 40` | 设定遮罩的峰值不透明度，0 到 100。示例从 80% 降到 40%，圈外文字会变亮，描边不变。 |
| m | `--motion-from 旧版.json` | 只还原旧 JSON 的 X、Y 轨迹。菜单中直接回车会用内置示例路线。自定义路线请指定原文件。 |
| a、s、q | | 分别调整半径与羽化、另存新配置、取消本次问答。 |

- 以导出画面为准。720×1280 时，50 和 50 对应 (360, 640)，31.25 和 62.5 对应 (225, 800)。圆心取整到像素，100% 落在右侧或下侧边界，超出画面的圆弧会被裁掉。
- 不输入新位置时保留当前路线。固定位置、两点移动、恢复路线只能选一项。恢复移动不会读取旧视频，也不会更换当前素材。轨迹时间按当前片段的总帧数归一化。需要同时还原其他参数时，直接重开旧 JSON。
- 遮暗只改变 focus 的 opacity。对于非零关键帧曲线，各值随峰值等比缩放，时间点保持不变。颜色自定义后明暗效果取决于所选颜色。全零曲线没有原来的比例，重新增大时会借用同时点的非零描边曲线。无法匹配会拒绝该次调整。自定义淡变请保留原版。
- JSON 结果的 center_px 给出当前预览帧圆心，darken_peak_percent 给出整段遮罩峰值。淡入淡出时实际不透明度会更低。工具不会检测或增强字幕。请先检查关键画面。

### 使用边界

- --save 只另存 JSON，--preview 只输出一张 PNG，--preview-three 只导出三张 PNG。三项互斥，均未指定时进入问答。--preview-three 不能同时指定 --frame。显式参数中的相对路径从当前目录解析，JSON 内的 video 从该 JSON 所在目录解析。新 JSON 必须位于视频目录或其上级目录，目的目录须存在。
- --radius 接受 0.1 到 200，--feather 接受 0.1 到 100，均为短边百分比，可带 %。过大的半径会使圆环超出画面。--frame 从 0 开始计数。单帧默认 45，不足 46 帧的配置取中间帧，遇半帧取较早帧。可用 python -m cloudvfx.focus --help 查看选项。
- 直接输入 MP4 将套用 [原版聚焦模板](examples/focus.json)，保留示例文字、轨迹、淡入淡出与裁切规则。需要其他标题时，请在新 JSON 中修改或去除 text 图层。示例先按 30 fps 读取，跳过 10 帧，再取帧号 10 到 99。需要至少 100 个对应帧，不会自动适配整条原片的长度。画幅不符时等比放大再居中裁切。
- 编辑已有预设只支持一个视频场景。labels 前两项依次为唯一的 focus 与 ring，二者的半径须为相同常数、位置轨迹须一致。未选择的参数保持原值。对无法安全写回的高精度值、其他结构和过短素材会给出错误。原有通用命令仍可独立使用。
- 新入口以 JSON 输出成功记录，提示写到标准错误流。常规输入错误返回 2，问答取消返回 130。保存采用临时文件及排他硬链接，不会覆盖原文件。多版本分别导出到不同目录。

### 手动编辑配置

| 你想改变什么 | 编辑 scenes[0].labels 中的字段 |
| --- | --- |
| 亮区半径 | 同步调整 focus 和 ring 的 size。0.153 和 0.280 分别为短边的 15.3% 与 28%。例如试用 0.20。 |
| 移动位置 | 同步调整两个图层的 x、y。x 的三组 [时间, 位置] 让中心从宽度的 38% 经过 63% 再回到 46%。时间 0 和 1 指首末帧。 |
| 边缘和淡入淡出 | focus.feather 控制过渡带宽度，示例为 0.068。可单独调整 focus.opacity，保留 ring.opacity。ring.width 控制描边粗细。 |

保留原配置以便撤回。用新配置路径重复 check、still、render，每次换新输出目录。check 验证配置、路径、FFmpeg 可用性和所需字体，完整解码需要实际导出。默认遇到已有文件会拒绝写入。仅在明确希望替换既有结果时使用 --replace。CLI 会拦截指向输入视频的输出路径。原子写入按单个文件进行，批处理中已经成功的项目不会因后续失败自动撤回。

## 4. 复测与维护

    python -m unittest discover -s tests -v
    python tests/verify_focus.py --evidence .audit/s7
    python tests/verify_position.py --evidence .audit/s8
    python tests/verify_move.py --evidence .audit/s9

第一条运行原有 46 项和新增 10 项测试。第二条在临时目录生成视频，调用上述实际命令验证三档共 270 帧的时序、重开一致性、输入保护及九张预览。使用自制样片第 45 帧的圆心，在同心像素环上寻找平均亮度峰值，检查 110、144 和 202 像素的半径。只适用于这份测试图。帧号 0、45、89 的 PNG 与对应视频帧的 RGB 平均绝对误差各应不超过 3/255。所有检查在相同环境内比较，无法代表其他素材的观感。

第三条自行生成带字幕的竖屏样片。两组位置各导出 90 帧，按显示顺序抽检第 0、18、45、71、89 帧，对比重开结果、成片和预览。用第 18、45、71 帧实际变亮的描边像素拟合圆心及半径，允许各偏差 1 像素。第 45 帧的字幕取样来自原片第 55 帧。在矩形 x∈[140,580)、y∈[180,280) 选择 RGB 均值至少 185 的位置。参考构建共 7,046 点，40% 遮暗后的预览和解码均值都应至少为 145。还需打开 .audit/s8 中的图片目测文字、描边及亮区边缘。

第四条验证两点移动。对第 18 至 71 帧逐帧拟合成片圆环，与独立计算的平滑起停轨迹比较，允许圆心和半径各偏差 1 像素。第 18、20、32、45、58、70、71 帧的预览在重开后应逐像素一致，且与成片的 RGB 平均绝对误差各不超过 3/255。请在 .audit/s9 查看这些帧及 results.json。所有证据目录均须使用新路径。

样片的取样点取决于字体与编解码构建。如果脚本提示取样不一致，请先核对渲染环境。测试用 NotoSansCJK-Regular.ttc 的 SHA-256 为 `b76b0433203017ca80401b2ee0dd69350349871c4b19d504c34dbdd80541690a`。验收脚本不下载素材，若要重开 .audit/s8 或 .audit/s9 中的 JSON，请复制第 3 节的 portrait.mp4 到预设旁。

.audit/s7 必须是新目录。它含 results.json、三个预设和九张抽检图。测试视频不保留，如需单独打开测试预设，把第 2 节生成的 plate.mp4 复制到这些预设旁。重跑时换新证据目录，或省略 --evidence。不要使用 Python -O。

旧示例可单独验证。

    python tests/verify_examples.py --evidence .audit/s6

横屏 motion 为 312 帧，竖屏 plate、portrait、focus 分别为 105、177、90 帧。原始两档预设见 [focus.json](examples/focus.json) 和 [wide.json](examples/wide.json)。

多任务调用要求同一批次任务名称唯一。也可以用 python -m cloudvfx check - 从标准输入读一份 JSON，此时相对路径从当前目录解析。每项成功输出一行 JSON。配置或常规媒体错误通常在标准错误输出 JSON 并返回 2。手动中断或依赖无法启动可能返回其他状态。运行 python -m cloudvfx --help 可查看参数。

历史变化与恢复步骤见 [CHANGELOG.md](CHANGELOG.md)。原始代码按 [MIT](LICENSE) 许可，第三方依赖和素材另见 [NOTICE.md](NOTICE.md)。
