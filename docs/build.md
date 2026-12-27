# 从源码重建 Windows 便携版

日常使用直接看[玩家说明](../README.md)。本文面向维护者。版本 `1.0.0`，仓库名 `DS3_Covenant_Plan`。构建只操作本机文件，不推送、不创建 Release，也不依赖 GitHub Actions。

## 目录

| 源码目录 | 用途 |
| --- | --- |
| apps/covenant | 刷取工具。launch_controller.py 管理任务，capture.py 和 raw_input.py 采集，replay_route.py 和 replay_sync.py 回放，farm_campaign.py 运行多条路线 |
| apps/atlas | 图鉴。UI、Core、Catalog 与 Tests 分开存放。图鉴的实际窗口由 WPF 程序提供 |
| scripts | Start.cs 构建两个入口，portable.py 组装和校验，verify_routes.py 使用包内 Python 做离线检查 |
| docs、使用指南 | 依赖与素材来源、开发说明、玩家指南和支线核对表 |

## 重建前

1. 准备 Windows 11 x64、Python 3.12 x64、Visual Studio Build Tools 的 .NET 桌面生成工具，含 MSBuild 与 .NET Framework 4.8 目标包。测试界面时需要 WebView2，检查 JavaScript 语法时需要 Node.js。
2. 将 `DS3_Covenant_Plan-source.zip` 解压到新的工作目录。保留顶层 `DS3_Covenant_Plan`。源码目录不带上游 Git 历史、个人设置、运行库、原始 AVI 或游戏原图目录。请使用**同版本原始便携 ZIP** 作为资源输入，或由维护者准备完全匹配的出厂资源目录。不要指向用过的安装目录。
3. 建议使用短的可写路径，预留至少 3 GiB。两个 ZIP 放在源码目录外。先按随附 SHA256SUMS.txt 核对。仅处理自己验证过的源码和依赖。
4. 在干净源码根目录执行以下 PowerShell 命令。输出路径需要尚不存在。若用普通 Git 检出，允许顶层 .git，但不会把它加入压缩包。

```powershell
py -3.12 -B -X utf8 scripts/test_portable.py
py -3.12 -B -X utf8 scripts/portable.py ../build --inputs ../DS3_Covenant_Plan-Windows-x64.zip --archive ../rebuilt/DS3_Covenant_Plan-Windows-x64.zip --source-zip ../rebuilt/DS3_Covenant_Plan-source.zip
```

生成 `../build`、Windows ZIP 和无历史源码 ZIP。两个 ZIP 参数均可单独省略，不影响完整性检查。不会自动启动游戏或向其发送输入。

**资源输入。** [版本清单](../scripts/factory.sha256.json) 逐文件固定 3,141 份出厂资源和运行库，含 6 套战斗、12 份导航、识别与恢复默认样本、图鉴和界面资源。出厂目录模式使用清单中的相对路径，不允许其他文件。ZIP 模式要求完整文件列表，只取固定摘要的资源和运行库，不取旧版 EXE、代码、说明或配置。两个入口与图鉴从源码重新编译。图鉴素材导入脚本只供已有合法来源的维护者核对，重建不会调用它们。

**校验范围。** 读取 `scripts/source-files.txt` 检查源码边界。包内解释器校验 14 个依赖版本、六条路线的时间轴和关键帧、传送参考、样本恢复和空白任务。图鉴编译时运行测试。在暂存目录进行二次逐项比对，写入 ZIP 后再读回每一项，时间戳统一。编译器可能写入不同的 PE 时间戳和程序集标识，重建后请比较源文件、资源散列和功能，勿假定两个 ZIP 的二进制散列相同。

**维护清单。** 新增源码文件时先审查内容，再把路径加入 `scripts/source-files.txt`。静态资源有变化时应重新确认来源和权利、检查图片隐私与原始预设等价性，再复核资源清单和脚本里的摘要。禁止从玩家使用过的目录一键重建清单。启动器、发行文件名和版本号变更也需同步修订 README。源码开发的虚拟环境、调试输出与打包用的干净副本请分开。

## 回归和验收

在单独的开发副本中，使用含[相同依赖](../scripts/portable.lock)的 Python 3.12 x64 虚拟环境。若要自行安装开发依赖，在应用目录运行 setup.bat。它与无需安装的便携入口是两套用途。

```powershell
Set-Location apps/covenant
python -B capture.py --self-test
python -B -m unittest discover -v
python -m pip check
node --check ui/interface.js
python -B -m tests.preview_inventory --verify
python -B -m tests.preview_inventory --verify --compact
Set-Location ../atlas
.\build.ps1 -Test
```

默认测试使用模拟数据。个别依赖本地实景样本的测试在样本缺失时会显示跳过。隐藏窗口的库存检查用虚构角色，不需要存档。入口程序的离线检查请使用刚解压、没有运行过的副本及其中的解释器。不要在自己的常用目录运行首次启动检查。

实际验收要另解压一份，关掉旧窗口。分别试两个入口、图鉴查物品、从数量窗口预览并取消、再手动确认。刷取从环境检查、一个营火 F6 试跑、演示开始，最后才做实际计数和自动轮换。验证停止键、失焦恢复及死亡后重试。导入自己的存档前先备份。实测产生的目录不得回填原包。

## 发行文件名

[版本 v1.0.0](https://github.com/Eeraphk/DS3_Covenant_Plan/releases/tag/v1.0.0) 的 Windows 便携版与项目源码由上述命令生成。另附 DS3_Covenant_Plan-FFmpeg-source.zip，包含 [FFmpeg 源码与插件构建资料](dependencies.md)。SHA256SUMS.txt 列出三个压缩包的 SHA-256。

发布前先核对[素材来源](assets.md)、[运行库](dependencies.md)、实际下载与校验值。不要上传用过的程序目录。

## 演示诊断

仅路线演示在 `movement.demo_view` 中记录准备时间、首帧时间、前 30 秒的场景亮度指纹和前四次独立 Q 之后的采样信息。复用已有采集帧，松开键鼠后再分析，不写录像。坐标是可能的白点，不能单独证明接敌或判定成败。正式刷取与 F6 不启用这项记录。
