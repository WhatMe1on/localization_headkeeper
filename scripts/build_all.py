# -*- coding: utf-8 -*-
"""HeadKeeper Playtest 简体中文汉化补丁一键构建/安装/还原入口。

用法：
  python scripts/build_all.py build     # 生成 overrides/translation/loc.en.translation 并打包到 dist/head_keeper.pck
  python scripts/build_all.py install   # 构建 + 自动备份原版为 head_keeper.pck.bak + 安装到 Steam 目录
  python scripts/build_all.py restore   # 从 head_keeper.pck.bak 一键还原原版
"""
import argparse
import hashlib
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import pck_tool as pt  # noqa: E402

DELETE_FROM_PCK = [
    "Globals/text_formatter.gdc",
    "Globals/text_formatter.gd.remap",
]

DIST_PCK = ROOT / "dist" / "head_keeper.pck"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run_step(cmd: list[str], desc: str) -> None:
    print(f"\n>>> {desc}: {' '.join(cmd)}")
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        raise SystemExit(f"[FAIL] {desc} 失败，退出码 {res.returncode}")


def collect_overrides() -> dict[str, bytes]:
    ov_dir = ROOT / "overrides"
    files: dict[str, bytes] = {}
    for p in sorted(ov_dir.rglob("*")):
        if p.is_file():
            rel = p.relative_to(ov_dir).as_posix()
            files[rel] = p.read_bytes()
    return files


def do_build(base_pck: Path, out_pck: Path) -> None:
    # 1. 重建简体中文 loc.en.translation 到 overrides/translation/loc.en.translation
    zh_out = ROOT / "overrides" / "translation" / "loc.en.translation"
    zh_out.parent.mkdir(parents=True, exist_ok=True)
    run_step(
        [
            sys.executable,
            "scripts/build_translation.py",
            "data/loc_zh.json",
            "--pck", str(base_pck),
            "--out", str(zh_out),
            "--locale", "en",
            "--strict",
        ],
        "构建简体中文 OptimizedTranslation (loc.en.translation)",
    )

    # 2. 确保原版英文预览表 loc.en_orig.translation (locale=en_US) 存在
    orig_en_out = ROOT / "overrides" / "translation" / "loc.en_orig.translation"
    if not orig_en_out.exists():
        run_step(
            [sys.executable, "scripts/build_preview_translation.py", "--pck", str(base_pck)],
            "构建 Alt 英文预览表 (loc.en_orig.translation)",
        )

    # 3. 收集全部 overrides 并打包 PCK v4
    overrides = collect_overrides()
    print(f"\n>>> 收集到 {len(overrides)} 个覆写/新增文件：")
    for k, v in overrides.items():
        print(f"  + {k} ({len(v):,} B)")
    print(">>> 删除以下原包文件（使明文 text_formatter.gd 生效）：")
    for d in DELETE_FROM_PCK:
        print(f"  - {d}")

    out_pck.parent.mkdir(parents=True, exist_ok=True)
    pck = pt.PckArchive.load(str(base_pck))
    pck.save(str(out_pck), overrides=overrides, deletes=DELETE_FROM_PCK)

    # 4. 往返重新解析校验新包完整性
    reloaded = pt.PckArchive.load(str(out_pck))
    for k, v in overrides.items():
        got = reloaded.read(k)
        assert got == v, f"校验失败: {k} 字节不一致"
    for d in DELETE_FROM_PCK:
        assert not reloaded.has(d), f"校验失败: {d} 未被删除"
    print(
        f"\n[OK] 构建并校验完成: {out_pck} "
        f"(文件数 {len(reloaded.entries)}, 大小 {out_pck.stat().st_size:,} B, SHA256={sha256_file(out_pck)[:16]}...)"
    )


def resolve_game_pck(arg_val: str) -> Path:
    val = (arg_val or "").strip().strip('"')
    if not val:
        raise SystemExit(
            "[ERR] 未能自动在 Steam 游戏库中找到 HeadKeeper 安装目录。\n"
            "请通过以下任一方式手动指定 head_keeper.pck 路径：\n"
            '  1) 命令行参数: python scripts/build_all.py install --game-pck "D:\\SteamLibrary\\steamapps\\common\\HeadKeeper Playtest\\head_keeper.pck"\n'
            '  2) 环境变量:   set HEADKEEPER_PCK=你的游戏目录\\head_keeper.pck\n'
            "  3) 直接把游戏目录里的 head_keeper.pck 拖放到 install_cn.bat 图标上"
        )
    p = Path(val)
    if p.is_dir():
        p = p / "head_keeper.pck"
    bak = Path(str(p) + ".bak")
    if not p.is_file() and not bak.is_file():
        raise SystemExit(
            f"[ERR] 指定的游戏包不存在: {p}\n"
            "请检查路径是否正确，或传入正确的 --game-pck 路径。"
        )
    return p


def main() -> int:
    ap = argparse.ArgumentParser(description="HeadKeeper Playtest 汉化补丁一键工具")
    ap.add_argument("action", choices=["build", "install", "restore"])
    ap.add_argument(
        "--game-pck",
        default=pt.DEFAULT_PCK,
        help="Steam 游戏目录中的 head_keeper.pck 路径（默认自动通过 Steam 注册表与 libraryfolders.vdf 探测）",
    )
    args = ap.parse_args()

    game_pck = resolve_game_pck(args.game_pck)
    bak_pck = Path(str(game_pck) + ".bak")
    base_pck = bak_pck if bak_pck.exists() else game_pck
    print(f">>> 已定位游戏目录: {game_pck.parent}")

    if args.action == "build":
        do_build(base_pck, DIST_PCK)
    elif args.action == "install":
        do_build(base_pck, DIST_PCK)
        pt.install_pck(str(DIST_PCK), str(game_pck))
        print(f"[OK] 汉化补丁已安装至: {game_pck}")
        print(f"     原版备份位于: {bak_pck}")
    elif args.action == "restore":
        pt.restore_pck(str(game_pck))
        print(f"[OK] 已从备份还原原版: {game_pck}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
