# -*- coding: utf-8 -*-
"""端到端实测：用 Godot 4.6 headless 验证最终 892 条中文翻译表 + 原版英文预览表切换。"""
import shutil
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from godot_runner import find_godot_exe  # noqa: E402

GODOT = find_godot_exe()


def main() -> int:
    tmp = ROOT / "tmp" / "e2e_final"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    (tmp / "project.godot").write_text('config_version=5\n[application]\nconfig/name="e2e"\n', encoding="utf-8")
    shutil.copy2(ROOT / "overrides/translation/loc.en.translation", tmp / "loc.en.translation")
    shutil.copy2(ROOT / "overrides/translation/loc.en_orig.translation", tmp / "loc.en_orig.translation")
    (tmp / "check.gd").write_text(
        """extends SceneTree
func _init():
\tvar zh = ResourceLoader.load("res://loc.en.translation")
\tvar en = ResourceLoader.load("res://loc.en_orig.translation")
\tassert(zh != null and en != null)
\tassert(zh.locale == "en" and en.locale == "en_US")
\tTranslationServer.add_translation(zh)
\tTranslationServer.add_translation(en)
\tvar samples = [
\t\t"TUTORIAL_BATTLE1_TITLE",
\t\t"MARK_GOLD_CURSE_NAME",
\t\t"ID_LANG",
\t\t"ST_FURY_NAME",
\t\t"ST_BONE_ARMOR_NAME",
\t\t"EVENT_GOLD_NAME",
\t\t"TUTORIAL_ROTATION2_TITLE",
\t\t"DOMINO_CHOOSE_BUTTON",
\t]
\tfor k in samples:
\t\tTranslationServer.set_locale("en")
\t\tvar z = TranslationServer.translate(k)
\t\tTranslationServer.set_locale("en_US")
\t\tvar e = TranslationServer.translate(k)
\t\tprint("KEY=", k, " | ZH=", z, " | EN=", e)
\t\tassert(z != e and z.length() > 0 and e.length() > 0)
\tprint("E2E_ALL_OK")
\tquit()
""",
        encoding="utf-8",
    )
    res = subprocess.run(
        [GODOT, "--headless", "--path", str(tmp), "--script", "res://check.gd"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    print(res.stdout.strip())
    if res.stderr.strip():
        print("STDERR:", res.stderr.strip())
    shutil.rmtree(tmp, ignore_errors=True)
    if res.returncode != 0 or "E2E_ALL_OK" not in res.stdout or res.stderr.strip():
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
