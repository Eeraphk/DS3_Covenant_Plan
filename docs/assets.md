# 素材来源和使用范围

DARK SOULS® III & ©BANDAI NAMCO Entertainment Inc. / ©2011-2016 FromSoftware, Inc.

本工具是非官方玩家项目。游戏名称、商标、物品图、原画和游戏画面等权利归万代南梦宫娱乐、FromSoftware 及其他相应权利人所有。游戏署名见 [Steam 商店](https://store.steampowered.com/app/374320/DARK_SOULS_III/?l=english)。另请参阅 [FromSoftware 网站使用条款](https://www.fromsoftware.jp/ww/policy_site.html)。

**游戏原图不适用项目代码的开源许可。** 目前没有涵盖这些游戏美术随软件再分发的额外授权。项目的 GPL-3.0-only、资料仓库的许可和本页署名均不授予此类权利。如需再次分发附件或带图说明，请先核实相关权利。

| 文件或类别 | 数量和用途 | 可追溯的来源 |
| --- | --- | --- |
| 刷取首页物品图 | 6 张，复用图鉴原图 | 下列图鉴图标中的 40000174、40000177、40000176、4000016e、40000175、4000016f |
| 图鉴物品图 | 1,068 个 PNG | 按编号转换自 [DarkSouls-Tome 固定版本](https://github.com/h1s97x/DarkSouls-Tome/tree/ce7ff7977be05a2ad3baee3310d4ccae9fd7de2c/public/icons/ds3)，可追溯到 [Dark-Souls-Documents](https://github.com/LeMinerva/Dark-Souls-Documents) 同源资料 |
| 图鉴动作图 | 33 个 PNG | [Game Checklists 动作清单](https://game-checklists.com/darksouls3/all-gestures/) |
| library_hero.jpg | 图鉴顶部横幅 | Steam 游戏库的 DARK SOULS III 图像，应用编号 374320 |
| Inventory.ico | 图鉴内外两个应用入口，含多种分辨率 | 取自 [FromSoftware PC 手册](https://www.fromsoftware.jp/manual/darksouls3/win/menu1.html) 的背包图 |
| 亚斯特拉大剑、烙铁 | 刷取和启动检查的 Windows 图标 | 基于图鉴物品图 005c9ef0、008b7720，构建时生成 10 种尺寸。16 至 64 像素使用加粗的简化轮廓，96 至 256 像素显示物品细节，分别搭配钢蓝、暖铜底板。见 Tests/BrandIcon.cs |
| Ember.ico | 旧版启动修复工具的篝火图标 | 项目自绘，见图鉴源码 UI/Artwork.cs 和 Tests/BrandIcon.cs |
| ds3-poster.webp | 刷取顶部背景 | [FromSoftware 产品资料](https://www.fromsoftware.jp/ww/detail.html?csm=097) |
| ember-arch.webp | 备用背景，保留与原界面资源一致 | 来源尚未确认，未认定为可自由分发 |
| 两张指南截图 | 界面用法示例 | 在首次启动的空白状态重新采集。截图所含游戏美术仍归原权利人 |
| 马善政楷书 | 界面标题，随包附离线字形子集 | [字体项目](https://github.com/googlefonts/mashanzheng)，SIL OFL 1.1。全文放在字体旁的 OFL-Ma-Shan-Zheng.txt |

图标总计 **1,101 张**，含武器 305、防具 361、道具 225、法术 106、戒指 71、动作 33。图鉴页面按可收集条目统计，同一个条目可与素材对应方式不同。图标数不代表成就数。

### 六套预设包含什么

- 战斗保留键鼠操作和相对时间、画面采样时间、每条 5 张关键画面、判断魂量与捡魂所需的局部画面。没有原始整段 AVI、桌面录像或音轨。
- 六个营火各有两份位置参考，包含菜单和落点的局部图像与参数。回传祭祀场走道具流程，不要求玩家录制传送。
- 保留 15 张校准图、硬币与拾取样本、击杀样本、默认恢复副本及其校验信息。游戏画面中可能看到角色、装备和游戏内 HUD 数值，这些画面不会写入玩家的实际进度。
- 源码目录含预设清单、导入工具和界面指南截图。完整预设与运行库从匹配的便携包取得。各文件的相对位置及 SHA-256 见[资源清单](../scripts/factory.sha256.json)。

### 使用后的隐私

首次解压不附带作者的设置、账户、存档、角色进度、计时、日志或个人录像。运行后产生的截图、日志、配置、备份、输入时间轴以及个人录制可能含路径、角色名或弹窗。不要转发使用过的目录。反馈时仅提供必要片段并先脱敏。
