# 依赖、源码及第三方许可

本项目自有代码按 [GPL-3.0-only](../LICENSE) 提供，作者署名 joker。对应源码包为 `DS3_Covenant_Plan-source.zip`。分发修改版时请保留适用声明并按 [GPL 第 5 和第 6 节](https://www.gnu.org/licenses/gpl-3.0.en.html) 提供相应源码、构建文件等。第三方资源另见 [NOTICE](../NOTICE) 和[游戏素材说明](assets.md)。

## 桌面组件

- 便携运行库使用 CPython 3.12 x64。许可全文位于 `程序文件/runtime/LICENSE.txt`，参见 [Python 源码](https://github.com/python/cpython/tree/v3.12.16)。`程序文件/runtime/python312._pth` 将导入范围限制在包内。
- 两个主入口、只读检查及旧版修复由 `scripts/Start.cs` 与 `scripts/StartupHealth.cs` 编译。图鉴使用 .NET Framework 4.8、WPF。修复经确认后仅针对本次列出的组件调用 Windows PowerShell 的 `Unblock-File`。系统运行环境不随包安装。图鉴资料出处、修改说明及所用第三方许可保留在图鉴的 NOTICE.txt。
- 刷取界面使用 pywebview 和系统 WebView2 Runtime。随 Python 包提供的 Microsoft WebView2 接口库与加载器见 [Microsoft.Web.WebView2 1.0.3856.49](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3856.49) 的相应条款。没有捆绑完整 Edge 浏览器。
- 便携包按安装时的包目录保留第三方元数据与声明，见 `程序文件/runtime/Lib/site-packages` 内各 `.dist-info` 及其 `licenses` 子目录。有的发行文件内含多个项目，具体版权、免责声明及库的例外条款以原文件为准。

## Python 包

[依赖版本清单](../scripts/portable.lock) 与随包运行库逐项核对。链接指向相应版本的文件列表，可查源码发行件。

| 依赖 | 随包声明位置或补充说明 |
| --- | --- |
| [bottle 0.13.5](https://pypi.org/project/bottle/0.13.5/#files) | MIT，licenses/LICENSE |
| [cffi 2.1.1](https://pypi.org/project/cffi/2.1.1/#files) | MIT-0，licenses/LICENSE |
| [clr_loader 0.3.1](https://pypi.org/project/clr-loader/0.3.1/#files) | MIT，licenses/LICENSE |
| [mss 10.0.0](https://pypi.org/project/mss/10.0.0/#files) | MIT，licenses/LICENSE.txt |
| [numpy 2.2.4](https://pypi.org/project/numpy/2.2.4/#files) | LICENSE.txt，含编译时附带组件的声明 |
| [opencv-python 4.11.0.86](https://pypi.org/project/opencv-python/4.11.0.86/#files) | LICENSE.txt、LICENSE-3RD-PARTY.txt |
| [proxy_tools 0.1.0](https://pypi.org/project/proxy-tools/0.1.0/#files) | 元数据与实际模块声明有差异，保留[上游 BSD 原文](proxy_tools-BSD.txt)，[原项目](https://github.com/jtushman/proxy_tools/blob/master/LICENSE.txt) |
| [pycparser 3.12](https://pypi.org/project/pycparser/3.12/#files) | BSD-3-Clause，licenses/LICENSE |
| [pynput 1.8.1](https://pypi.org/project/pynput/1.8.1/#files) | LGPLv3，COPYING.LGPL。Python 源文件在 pynput/ 中，未合并进启动器 |
| [pythonnet 3.2.1](https://pypi.org/project/pythonnet/3.2.1/#files) | MIT，licenses/LICENSE 和 AUTHORS.md |
| [pywebview 6.2.1](https://pypi.org/project/pywebview/6.2.1/#files) | BSD-3-Clause，licenses/LICENSE，内附组件另依其条款 |
| [six 1.17.0](https://pypi.org/project/six/1.17.0/#files) | MIT，LICENSE |
| [typing_extensions 4.16.0](https://pypi.org/project/typing-extensions/4.16.0/#files) | PSF-2.0，licenses/LICENSE |
| [windows-capture 2.0.1](https://pypi.org/project/windows-capture/2.0.1/#files) | MIT，licenses/LICENCE，组件清单位于 sboms/ |

## OpenCV 伴随的 FFmpeg

本软件使用了 FFmpeg 4.4.5。OpenCV 的视频插件 `opencv_videoio_ffmpeg4110_64.dll` 作为单独文件随库保留。详见 [FFmpeg 许可](FFmpeg-LICENSE.txt) 和 [FFmpeg 分发说明](https://ffmpeg.org/legal.html)。

该插件与 [OpenCV 4.11.0 下载清单](https://github.com/opencv/opencv/blob/4.11.0/3rdparty/ffmpeg/ffmpeg.cmake) 指定的 64 位文件相符。[插件构建脚本与版本清单](https://github.com/opencv/opencv_3rdparty/tree/d63d7c154c57242bf2283be61166be2bd30ec47e/ffmpeg) 指向 FFmpeg n4.4.5、OpenH264 v1.8.0、libvpx v1.15.0、AOM v3.11.0。原始版本和构建脚本供核对，不表示项目修改了这些库。

从随包二进制读出的 FFmpeg 配置为

```text
--enable-cross-compile --arch=x86_64 --target-os=mingw32 --cross-prefix=x86_64-w64-mingw32- --pkg-config=pkg-config --enable-static --enable-avresample --enable-w32threads --enable-libopenh264 --enable-libvpx --disable-filters --disable-bsfs --disable-programs --disable-debug --disable-cuda --disable-cuvid --disable-nvenc --enable-libaom --prefix=/build/ffmpeg_x86_64/install
```

[下载 FFmpeg 4.4.5 源码及插件构建资料](https://github.com/Eeraphk/DS3_Covenant_Plan/releases/download/v1.0.0/DS3_Covenant_Plan-FFmpeg-source.zip)。该附件含上游发布的源码归档及签名、OpenCV 视频插件相关源码和构建脚本。普通用户仅运行工具时无需下载。再次分发时请核对适用的许可和源码交付要求。
