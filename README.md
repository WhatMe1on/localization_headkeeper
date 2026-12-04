# HeadKeeper Playtest 简体中文汉化补丁

针对 Steam 游戏 **HeadKeeper Playtest**（Godot 4.7.1，v0.6.2.1）的简体中文汉化补丁与开源可复用构建工具链。

## 汉化特性

- **892 / 892 条全量双语精翻**：同步对照英文与俄文原表（开发团队含俄语背景，双语印证修正多处歧义），译文风格**简明直白、便于肉鸽战斗快速读数**。
- **按住 `Alt` 临时查看原版英文**：中文模式下，随时**按住 `Alt`** 即可实时切回英文原文与英文关键词高亮，**松开 `Alt`**（或 `Alt+Tab` 切窗失焦）立即还原简体中文，方便核对原版机制与数值，且不会污染存档。
- **像素中文字体无损挂载**：保留原版 6 款英文字体的数字与拉丁字形，仅通过 Godot `fallbacks` 挂载开源 **Fusion Pixel 融合像素字体**（10px / 12px 简体中文），像素锐利不糊字。
- **关键词彩色高亮完整适配**：还原并扩展 `Globals/text_formatter.gd`，全部 4 类彩色标签（攻击/防御/技能/能力）与 17 组核心状态词（狂怒、骨甲、腐化、易伤、荆棘等）均保持原版彩色高亮。
- **安全可逆**：仅通过覆写原包中的本地化与字体资源生效，**不修改 `head_keeper.exe`**；安装前自动备份原包为 `head_keeper.pck.bak`，随时可一键还原。

---

## 普通玩家安装指南（无需安装 Godot / 无需安装第三方库）

> 仅需 **Python 3.10+**（纯标准库运行，不需要 `pip install` 任何依赖，也不需要下载 Godot 引擎）。

### 方式一：Windows 一键双击安装（推荐）

1. 下载本仓库（点击 GitHub 的 `Code -> Download ZIP` 并解压，或 `git clone`）。
2. 确保已安装 Python 3.10+（[官方下载](https://www.python.org/downloads/)，安装时勾选 **Add Python to PATH**）。
3. 直接双击根目录下的 **`install_cn.bat`**：
   - 脚本会自动读取 Steam 注册表与 `libraryfolders.vdf`，遍历你电脑上所有盘符的 Steam 游戏库，定位 `HeadKeeper Playtest`。
   - 自动将原版 `head_keeper.pck` 备份为 `head_keeper.pck.bak`，并写入汉化版 `head_keeper.pck`。
4. **如果未自动找到游戏目录**：直接把 Steam 游戏文件夹里的 `head_keeper.pck` 拖放到 **`install_cn.bat`** 图标上即可安装。
5. 通过 Steam 启动游戏：
   - 本补丁采用**覆写英文槽位**方案，游戏语言选择 **`简体中文`**（原 English 槽位）即可显示简体中文；仍保留 `Русский`（俄语）可自由切换。
   - 游玩时**按住 `Alt`** 临时查看英文原文，松开即还原中文。

### 方式二：命令行安装

```powershell
# 自动探测 Steam 游戏库并备份安装
python scripts/build_all.py install

# 若需手动指定游戏目录或 head_keeper.pck 路径
python scripts/build_all.py install --game-pck "D:\SteamLibrary\steamapps\common\HeadKeeper Playtest\head_keeper.pck"

# 或通过环境变量指定
set HEADKEEPER_PCK=D:\SteamLibrary\steamapps\common\HeadKeeper Playtest\head_keeper.pck
python scripts/build_all.py install
```

### 卸载 / 还原原版

任选以下方式之一即可 100% 恢复原版：
- 双击根目录下的 **`restore_original.bat`**（如未自动定位可拖放 `head_keeper.pck` 到该脚本上）；
- 或命令行执行：`python scripts/build_all.py restore`；
- 或在 Steam 库右键游戏 → **属性 → 已安装文件 → 验证游戏文件的完整性**。

---

## 进阶指南（词条微调 / 版本迁移 / 开发者验证）

### 1. 修改翻译词条并重新生效

1. 编辑 `data/loc_zh.json` 中对应条目的 `"zh"` 字段（注意保留原有的 `%s`、`%d`、`{damage}`、`[img]...[/img]` 等占位符）。
2. 若修改了高亮状态词（见 `data/glossary.json`），同步更新 `overrides/Globals/text_formatter.gd` 中的 `SPECIAL_COLORS["en"]` 与 `KEYWORDS["en"]`。
3. 运行 `python scripts/build_all.py install` 重新打包并安装。

### 2. Steam 游戏版本更新后如何迁移汉化

当官方更新 `HeadKeeper Playtest` 覆盖了 `head_keeper.pck` 后：

1. 删除游戏目录下旧版本的 `head_keeper.pck.bak`（否则构建脚本会沿用旧原包作为基底）；
2. 运行 `python scripts/extract_loc.py` 从新版原包提取最新 `data/loc_source.json`；
3. 按 `en` 原文或 `key_hash` 将旧版 `data/loc_zh.json` 译文合并到新表并补译新增词条；
4. 运行 `python scripts/build_all.py install` 重新打入新版汉化。

### 3. 运行 Godot 端到端自动化校验（可选，仅开发者需要）

以下验证脚本会调用 **Godot 4.x 控制台版** 在 headless 模式下实测加载字体、翻译表和脚本覆写。请将 Godot 4.x 控制台可执行文件加入系统 `PATH`，或设置环境变量 `GODOT_EXE`：

```powershell
# 可选：若 Godot 未在 PATH 中，手动指定控制台版路径
$env:GODOT_EXE = "D:\Tools\Godot_v4.6-stable_win64_console.exe"

python scripts/verify_translation.py      # 校验 OptimizedTranslation 重建与加载
python scripts/verify_fonts.py            # 校验 6 款原版字体 + 像素中文 Fallback 测宽
python scripts/verify_script_override.py  # 校验明文 text_formatter.gd、关键词高亮与 Alt 切换
python scripts/e2e_verify.py              # 校验最终 892 条中文/原版英文双表加载
```

---

## 项目目录说明

```text
.
├── install_cn.bat                # Windows 双击一键安装（支持拖放 head_keeper.pck）
├── restore_original.bat          # Windows 双击一键还原原版
├── data/
│   ├── glossary.json             # 统一术语表与高亮关键词规范
│   ├── loc_source.json           # 从原包提取的 892 条英/俄双语基线
│   ├── loc_zh.json               # 892 条简体中文精翻词库
│   └── hardcoded_audit.json      # 全工程硬编码文本审计结果
├── fonts/                        # 开源像素中文字体源文件与 SIL OFL 许可证
├── overrides/                    # 打包进 PCK 的全部增量覆写资源（字体、脚本、菜单、翻译表）
└── scripts/
    ├── build_all.py              # 一键构建 / 备份安装 / 还原主入口
    ├── pck_tool.py               # Godot PCK v4 读写重建与 Steam 目录自动探测
    ├── optimized_translation.py  # Godot 4 RSRC OptimizedTranslation / SMAZ 解析与重建
    ├── extract_loc.py            # 英/俄双语词条提取器
    ├── build_translation.py      # 中文 OptimizedTranslation 构建器
    ├── build_preview_translation.py # Alt 预览用原版英文表 (en_US) 构建器
    ├── build_fonts.py            # 6 款原版字体 Fallback 挂载构建器
    ├── gdc_tool.py               # Godot 4 .gdc 二进制 Token 反编译工具
    ├── godot_runner.py           # Godot 控制台自动发现与 headless 测试封装
    ├── merge_and_qa.py           # 翻译合流与占位符/漏译 QA 校验
    └── verify_*.py / e2e_verify.py # 自动化验收测试套件
```

## 开源字体与许可致谢

- **Fusion Pixel Font（融合像素字体）**：[TakWolf/fusion-pixel-font](https://github.com/TakWolf/fusion-pixel-font)，采用 **SIL Open Font License 1.1** 开源协议（完整许可证见 `fonts/OFL.txt` 及 `fonts/LICENSES/`）。
- 本项目仅包含汉化译文、开源像素字体与补丁构建脚本，**不包含**游戏本体任何版权资产。
