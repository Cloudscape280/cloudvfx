# 署名与第三方组件

CloudVFX © 2026 Cloudscape280。原始项目及随附的原创源码保持 [MIT 声明](LICENSE)，复制全部或实质部分时请保留版权和许可全文。开发有 AI 辅助。这里的版本说明针对源码和测试配置，项目许可不会改变任何独立依赖的条款。

## 实际调用的组件

| 组件 | 用途和许可线索 | 再分发前还需核实 |
| --- | --- | --- |
| [CPython 3.12.16](https://docs.python.org/3/license.html) | 解释器，PSF License 2 及历史许可 | 若随包提供解释器，须逐项保留所用构建的声明。 |
| [NumPy 2.3.5](https://github.com/numpy/numpy/blob/v2.3.5/LICENSE.txt) | 像素数组，主项目 BSD-3-Clause | Linux wheel 含 OpenBLAS、libgfortran、libquadmath。另审各库、运行库例外和源码提供义务。 |
| [OpenCV 4.13.0](https://github.com/opencv/opencv/blob/4.13.0/LICENSE) 与 [opencv-python-headless 4.13.0.92](https://pypi.org/project/opencv-python-headless/4.13.0.92/) | 绘图和图像计算。核心 Apache-2.0，打包脚本 MIT，Olli-Pekka Heinisuo | 参阅 wheel 中 cv2/LICENSE.txt 及 LICENSE-3RD-PARTY.txt。内含独立 FFmpeg 库、OpenSSL 和其他原生组件。不可与另一份 cv2 混装。 |
| [Pillow 13.0.0](https://pypi.org/project/pillow/13.0.0/) | 字体、文字、PNG，MIT-CMU | 参阅 wheel 中 dist-info/licenses/LICENSE，另审 FreeType、HarfBuzz、各图片编解码库。 |
| [FFmpeg 与 ffprobe](https://ffmpeg.org/legal.html) 7.1.6-0+deb13u1 | 外部进程处理视频和探测。实测 Debian 构建启用 GPL 与 libx264，程序自述 GPL-2.0-or-later | 该构建与 cv2 自带库不同。先核实 GPL、对应源码、构建信息、x264 条款和 H.264 适用专利要求，再评估任何安装包。 |

此版本只含源码、配置和测试，不附解释器、wheel、FFmpeg、模型权重、媒体或字体。源码通过公开的 Python API 和外部程序调用组件。历史探索参考过 [MoviePy](https://github.com/Zulko/moviepy) 的工作方式，运行及验收无需 MoviePy。未并入 Natron、ComfyUI、SAM 2、Blender 的源码或权重。

## 字体与素材

示例中的图形、镜头和短句来自本项目 JSON。plate.mp4 是由 plate.json 在本地计算的几何图案。测试不下载影视作品、图像、音乐或用户素材。使用自己的素材前请确认著作权、隐私和对外展示权限。

字体使用系统提供的 [DejaVu](https://dejavu-fonts.github.io/License.html)（Bitstream Vera 许可、DejaVu 修改的相应声明）和 [Noto Sans CJK](https://github.com/notofonts/noto-cjk)（SIL OFL 1.1）。字体渲染结果与重新打包字体文件是两种不同的使用情形。需要分发字体时请根据所用字库的实际文件核对适用条款、署名、字体命名和许可全文。
