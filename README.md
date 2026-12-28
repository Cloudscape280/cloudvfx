# CloudVFX 0.2.0

给本地视频加一个移动聚焦圈。输入一次半径，让遮罩和描边一起变化。先预览，再把参数另存为可重开的 JSON，最后按需导出静音 MP4。也能使用已有的几何轨迹、光效、文字和转场。维护者为 Cloudscape280，源码由 AI 辅助开发。

这是 Linux 命令行早期版本。聚焦圈按写好的关键帧移动。尚无自动跟踪、AI 逆向分析、音频保留、时间轴界面或跨平台安装包。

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

版本应为 0.2.0。请保持在当前目录，后续指令沿用该虚拟环境。下面的线程设置与复测环境一致。

    export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 OPENCV_OPENCL_RUNTIME=disabled

## 2. 从零开始试一次

首次在空输出目录操作。第一条命令用几何图案生成可信测试片 examples/plate.mp4。第二条进入本地问答。

    python -m cloudvfx render examples/plate.json -o examples
    python -m cloudvfx.focus examples/plate.mp4

1. 半径输入 20，羽化直接回车。20 表示画面短边的 20%，短边 720 像素时半径为 144 像素。
2. 终端会显示第 45 帧的临时 PNG 路径。保持终端打开，在本机用图片查看器打开该文件。按 a 回车可在同一帧再试一个半径，比如 28。前几张预览在本次会话内仍可查看。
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

### 使用边界

- 不加 --save 或 --preview 会进入问答。直接指定 --save 表示同意另存，只保存 JSON。--preview 仅输出一张持久 PNG，两者不能并用。显式参数中的相对路径从当前目录解析，JSON 内的 video 从该 JSON 所在目录解析。新 JSON 必须位于视频目录或其上级目录，目的目录须存在。
- --radius 接受 0.1 到 200，--feather 接受 0.1 到 100，均为短边百分比，可带 %。过大的半径会使圆环超出画面。--frame 默认 45，从 0 开始计数。可用 python -m cloudvfx.focus --help 查看选项。
- 直接输入 MP4 将套用 [原版聚焦模板](examples/focus.json)，保留示例文字、轨迹、淡入淡出与裁切规则。需要其他标题时，请在新 JSON 中修改或去除 text 图层。示例先按 30 fps 读取，跳过 10 帧，再取帧号 10 到 99。需要至少 100 个对应帧，不会自动适配整条原片的长度。画幅不符时等比放大再居中裁切。
- 编辑已有预设只支持一个视频场景。labels 前两项依次为唯一的 focus 与 ring，二者的半径须为相同常数、位置轨迹须一致。移动与透明度关键帧保留。对无法安全写回的高精度值、其他结构和过短素材会给出错误。原有通用命令仍可独立使用。
- 新入口以 JSON 输出成功记录，提示写到标准错误流。常规输入错误返回 2，问答取消返回 130。保存采用临时文件及排他硬链接，不会覆盖原文件。多版本分别导出到不同目录。

### 手动编辑配置

| 你想改变什么 | 编辑 scenes[0].labels 中的字段 |
| --- | --- |
| 亮区半径 | 同步调整 focus 和 ring 的 size。0.153 和 0.280 分别为短边的 15.3% 与 28%。例如试用 0.20。 |
| 移动位置 | 同步调整两个图层的 x、y。x 的三组 [时间, 位置] 让中心从宽度的 38% 经过 63% 再回到 46%。时间 0 和 1 指首末帧。 |
| 边缘和淡入淡出 | focus.feather 控制过渡带宽度，示例为 0.068。两层 opacity 关键帧须同步。ring.width 控制描边粗细。 |

保留原配置以便撤回。用新配置路径重复 check、still、render，每次换新输出目录。check 验证配置、路径、FFmpeg 可用性和所需字体，完整解码需要实际导出。默认遇到已有文件会拒绝写入。仅在明确希望替换既有结果时使用 --replace。CLI 会拦截指向输入视频的输出路径。原子写入按单个文件进行，批处理中已经成功的项目不会因后续失败自动撤回。

## 4. 复测与维护

    python -m unittest discover -s tests -v
    python tests/verify_focus.py --evidence .audit/s7

第一条运行 20 项既有测试和 16 项新增测试。第二条在临时目录生成视频，调用上述实际命令验证三档共 270 帧的时序、重开一致性、输入保护及九张预览。使用自制样片第 45 帧的圆心，在同心像素环上寻找平均亮度峰值，检查 110、144 和 202 像素的半径。只适用于这份测试图。帧号 0、45、89 的 PNG 与对应视频帧的 RGB 平均绝对误差各应不超过 3/255。所有检查在相同环境内比较，无法代表其他素材的观感。

.audit/s7 必须是新目录。它含 results.json、三个预设和九张抽检图。测试视频不保留，如需单独打开测试预设，把第 2 节生成的 plate.mp4 复制到这些预设旁。重跑时换新证据目录，或省略 --evidence。不要使用 Python -O。

旧示例仍可用 python tests/verify_examples.py --evidence .audit/s6 单独验证。横屏 motion 为 312 帧，竖屏 plate、portrait、focus 分别为 105、177、90 帧。原始两档预设见 [focus.json](examples/focus.json) 和 [wide.json](examples/wide.json)。

多任务调用要求同一批次任务名称唯一。也可以用 python -m cloudvfx check - 从标准输入读一份 JSON，此时相对路径从当前目录解析。每项成功输出一行 JSON。配置或常规媒体错误通常在标准错误输出 JSON 并返回 2。手动中断或依赖无法启动可能返回其他状态。运行 python -m cloudvfx --help 可查看参数。

历史变化与恢复步骤见 [CHANGELOG.md](CHANGELOG.md)。原始代码按 [MIT](LICENSE) 许可，第三方依赖和素材另见 [NOTICE.md](NOTICE.md)。
