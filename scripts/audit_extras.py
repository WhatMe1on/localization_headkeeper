import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from godot_runner import find_godot_exe
from pck_tool import DEFAULT_PCK, PckArchive
from optimized_translation import OptimizedTranslation
import gdc_tool

GODOT_EXE = find_godot_exe()


def patch_options_panel(pck: PckArchive) -> Path:
    src = pck.read("scenes/OptionsPanel/options_panel.tscn").decode("utf-8")
    target = 'popup/item_1/text = "English"'
    replacement = 'popup/item_1/text = "简体中文"'
    if target not in src:
        raise RuntimeError("options_panel.tscn 中未找到预期的 English 选项定义")
    if src.count(target) != 1:
        raise RuntimeError(f"options_panel.tscn 中出现 {src.count(target)} 处 English，需人工确认")
    patched = src.replace(target, replacement, 1)
    out = ROOT / "overrides" / "scenes" / "OptionsPanel" / "options_panel.tscn"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(patched, encoding="utf-8", newline="\n")
    print(f"[OK] 生成设置菜单补丁: {out.relative_to(ROOT)}")
    return out


def audit_hardcoded(pck: PckArchive) -> list[dict]:
    en_table = OptimizedTranslation(pck.read("translation/loc.en.translation"))

    gdc_cache: dict[str, str] = {}

    def get_sibling_script(scene_path: str) -> str:
        gd_path = scene_path[:-5] + ".gdc" if scene_path.endswith(".tscn") else ""
        if gd_path and pck.has(gd_path):
            if gd_path not in gdc_cache:
                try:
                    gdc_cache[gd_path] = gdc_tool.format_script(gdc_tool.parse(pck.read(gd_path)))
                except Exception:
                    gdc_cache[gd_path] = ""
            return gdc_cache[gd_path]
        return ""

    candidates = []
    for path in sorted(e.path for e in pck.entries):
        if not (path.endswith(".tscn") or path.endswith(".tres")):
            continue
        raw = pck.read(path)
        if not raw.startswith(b"[gd_"):
            continue
        txt = raw.decode("utf-8", errors="replace")
        for m in re.finditer(r'^([a-zA-Z0-9_/]+)\s*=\s*"((?:[^"\\]|\\.)*)"', txt, re.M):
            prop, val = m.group(1), m.group(2)
            if not val or val.startswith(("res://", "uid://", "NodePath")):
                continue
            if en_table.lookup(val) is not None:
                continue
            if (
                prop in (
                    "text", "tooltip_text", "placeholder_text", "title",
                    "dialog_text", "description", "display_name", "label",
                    "act_name", "popup/item_0/text", "popup/item_1/text", "popup/item_2/text",
                )
                or prop.endswith("/text")
            ):
                if re.search(r"[A-Za-z]{2,}", val) and prop not in ("name", "animation", "resource_name"):
                    script_src = get_sibling_script(path)
                    needs_tr = False
                    reason = ""
                    if path == "scenes/OptionsPanel/options_panel.tscn" and val == "English":
                        needs_tr = True
                        reason = "语言下拉框显示名，已在 overrides/scenes/OptionsPanel/options_panel.tscn 改为 简体中文"
                    elif val in ("Title", "Description", "Ok", "Tutorial Name", "Test info line", "asdasd", "Player", "Stage 0", "Stage 1", "[diag amp=0.0]0[/diag]", "[center][/center]"):
                        needs_tr = False
                        reason = "编辑器预览占位符，运行期由脚本通过翻译键/数据动态赋值"
                    elif path == "scenes/GeneratedLabels/block_damage_label.tscn" and val == "BLOCK":
                        needs_tr = True
                        reason = "战斗格挡飘字场景直接写死的英文文本 BLOCK（需检查调用方是否覆写）"
                    elif path == "resources/acts/acts/act1.tres" and val == "Forest":
                        needs_tr = True
                        reason = "第一幕资源 act_name 字段写死为 Forest（需检查界面是否显示）"
                    elif path == "scenes/TopPanel/top_panel.tscn" and val == "The headless":
                        needs_tr = False
                        reason = "顶部栏默认占位文本，运行期按所选角色覆写（仍建议确认是否会短暂露白）"
                    else:
                        needs_tr = True
                        reason = "未命中翻译表，需人工核查"

                    # 额外检查脚本里是否出现 tr( 或 .text =
                    has_dynamic_set = bool(script_src and (".text =" in script_src or "tr(" in script_src))
                    candidates.append({
                        "path": path,
                        "property": prop,
                        "text": val,
                        "needs_translation": needs_tr,
                        "sibling_script_sets_text": has_dynamic_set,
                        "reason": reason,
                    })

    out = ROOT / "data" / "hardcoded_audit.json"
    out.write_text(json.dumps(candidates, ensure_ascii=False, indent=2), encoding="utf-8")
    need_cnt = sum(1 for c in candidates if c["needs_translation"])
    print(f"[OK] 硬编码审计完成: 共 {len(candidates)} 处候选，需重点关注/处理 {need_cnt} 处 -> {out.relative_to(ROOT)}")
    for c in candidates:
        if c["needs_translation"]:
            print(f"  * {c['path']} | {c['property']} = {c['text']!r} ({c['reason']})")
    return candidates


def export_suspect_textures(pck: PckArchive) -> list[dict]:
    # 筛选疑似含文字的 .png.import -> 找到对应 .ctex 路径
    targets = []
    for path in sorted(e.path for e in pck.entries):
        if not path.endswith(".png.import"):
            continue
        pl = path.lower()
        if (
            pl.startswith("assets/tutor/")
            or pl.startswith("assets/ui/buttons/")
            or pl.startswith("assets/ui/optionsmenu/")
            or pl == "assets/shop/removedominobtn.png.import"
            or any(k in pl for k in ("title", "logo", "banner", "text", "sign"))
        ):
            if pl.startswith("tools/"):
                continue
            imp_txt = pck.read(path).decode("utf-8", errors="replace")
            m = re.search(r'^path="(res://[^"]+\.ctex)"', imp_txt, re.M)
            if m:
                ctex_res = m.group(1)
                ctex_rel = ctex_res[len("res://"):]
                if pck.has(ctex_rel):
                    targets.append((path[:-7], ctex_rel))

    tmp_proj = ROOT / "tmp" / "export_tex_proj"
    if tmp_proj.exists():
        shutil.rmtree(tmp_proj)
    tmp_proj.mkdir(parents=True)
    (tmp_proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="tex_export"\n', encoding="utf-8")

    out_tex_dir = ROOT / "audit" / "textures"
    out_tex_dir.mkdir(parents=True, exist_ok=True)

    job_list = []
    for orig_png, ctex_rel in targets:
        dst_ctex = tmp_proj / ctex_rel
        dst_ctex.parent.mkdir(parents=True, exist_ok=True)
        dst_ctex.write_bytes(pck.read(ctex_rel))
        safe_png = orig_png.replace("/", "__")
        job_list.append({
            "orig": orig_png,
            "ctex": "res://" + ctex_rel,
            "out": str((out_tex_dir / safe_png).resolve()).replace("\\", "/"),
        })

    (tmp_proj / "jobs.json").write_text(json.dumps(job_list, ensure_ascii=False), encoding="utf-8")
    gd = """extends SceneTree
func _init():
\tvar jobs = JSON.parse_string(FileAccess.get_file_as_string("res://jobs.json"))
\tvar manifest = []
\tfor j in jobs:
\t\tvar tex = ResourceLoader.load(j["ctex"])
\t\tif tex and tex is Texture2D:
\t\t\tvar img = tex.get_image()
\t\t\tif img:
\t\t\t\timg.save_png(j["out"])
\t\t\t\tmanifest.append({"res_path": "res://" + j["orig"], "png_path": j["out"], "width": img.get_width(), "height": img.get_height()})
\tvar f = FileAccess.open("res://manifest_out.json", FileAccess.WRITE)
\tf.store_string(JSON.stringify(manifest, "\\t"))
\tf.close()
\tquit()
"""
    (tmp_proj / "run.gd").write_text(gd, encoding="utf-8")
    res = subprocess.run(
        [GODOT_EXE, "--headless", "--path", str(tmp_proj), "--script", "res://run.gd"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60
    )
    if res.returncode != 0:
        raise RuntimeError(f"Godot 导出贴图失败: {res.stdout}\n{res.stderr}")

    manifest = json.loads((tmp_proj / "manifest_out.json").read_text(encoding="utf-8"))
    # 转为项目相对路径
    for item in manifest:
        item["png_path"] = str(Path(item["png_path"]).relative_to(ROOT)).replace("\\", "/")
    m_out = ROOT / "audit" / "textures_manifest.json"
    m_out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.rmtree(tmp_proj, ignore_errors=True)
    print(f"[OK] 已导出 {len(manifest)} 张疑似含字贴图 -> {m_out.relative_to(ROOT)}")
    for item in manifest:
        print(f"  - {item['res_path']} ({item['width']}x{item['height']}) -> {item['png_path']}")
    return manifest


def main():
    pck = PckArchive.load(DEFAULT_PCK)
    patch_options_panel(pck)
    audit_hardcoded(pck)
    export_suspect_textures(pck)


if __name__ == "__main__":
    main()
