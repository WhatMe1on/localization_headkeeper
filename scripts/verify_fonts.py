# -*- coding: utf-8 -*-
"""用 Godot 4.6 headless 校验 overrides/ 里的字体：6 款英文字体都挂上了像素中文字体 fallback。

把 ``overrides/.godot/imported/*.fontdata`` 与 ``overrides/assets/Fonts/cn/`` 按包内相对路径放进临时工程
（原版的 6 款字体另放一份作对照组），在 Godot 4.6 headless 下加载并断言：

* ``fallbacks.size() >= 1``，且指向 ``res://assets/Fonts/cn/cn_pixel_10.fontdata``；
* 英文 ``"DMG +15"`` 与中文 ``"骨牌狂怒+10 易伤 骨甲 腐化"`` 的 ``get_string_size()`` 宽高都大于 0；
* 原版有字形的拉丁字母与数字，字形编号和度量与原版完全一致（维持原版观感）；原版没有的中文字形由 fallback 提供
  （column-font、shadowpixelF1 本身缺部分大写字母，这些字符同样由 fallback 补上）；
* 中文字体关闭了抗锯齿与子像素定位，设计尺寸下字宽是整数；
* 零 ERROR / WARNING。

判定通过的必要条件：Python 侧结构断言（build_fonts.check_fonts）全部成立、Godot 退出码 0、断言 100% 通过。

用法::

    python scripts/verify_fonts.py [--pck PATH] [--godot PATH] [--keep]
"""
import argparse
import os
import shutil
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build_fonts as bf  # noqa: E402
import godot_runner as gr  # noqa: E402
import pck_tool as pt  # noqa: E402
import rsrc_tool as rt  # noqa: E402

ROOT = pt.ROOT
PROJECT_DIR = os.path.join(ROOT, 'tmp', 'verify_fonts_project')
SIZES = (8, 10, 16)

CHECK_BODY = '''
const FONTS := __FONTS__
const CN_PATH := "__CN_PATH__"
const CN_BYTES := __CN_BYTES__
const EN := "DMG +15"
const ZH := "骨牌狂怒+10 易伤 骨甲 腐化"
const SIZES := __SIZES__

func _init():
	process_frame.connect(_run, CONNECT_ONE_SHOT)

func positive(v: Vector2) -> bool:
	return v.x > 0.0 and v.y > 0.0

func width(font: Font, text: String, size: int) -> Vector2:
	return font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, size)

func covered(font: Font, text: String) -> String:
	var out := ""
	for i in text.length():
		if font.has_char(text.unicode_at(i)):
			out += text[i]
	return out

func _run() -> void:
	if not _sanity():
		return
	var cn: FontFile = load(CN_PATH)
	expect(cn != null, true, "中文字体可加载")
	if cn == null:
		finish()
		return
	expect(cn.get_class(), "FontFile", "中文字体类型")
	expect(cn.data.size(), CN_BYTES, "中文字体字形数据大小")
	expect(cn.antialiasing, TextServer.FONT_ANTIALIASING_NONE, "中文字体关闭抗锯齿")
	expect(cn.subpixel_positioning, TextServer.SUBPIXEL_POSITIONING_DISABLED, "中文字体关闭子像素定位")
	expect(cn.hinting, TextServer.HINTING_NONE, "中文字体关闭 hinting")
	expect(width(cn, "骨牌", __PX__).x, __PX__ * 2.0, "中文字宽为整数像素")
	expect_true(positive(width(cn, ZH, 16)) and positive(width(cn, ZH, 8)), "中文字体自身中英文测宽")
	for item in FONTS:
		var label: String = item[0]
		var patched: FontFile = load("res://.godot/imported/" + item[1])
		var original: FontFile = load("res://original/.godot/imported/" + item[1])
		expect(original != null, true, label + " 对照组可加载")
		expect(patched != null, true, label + " 可加载")
		if patched == null or original == null:
			continue
		expect(patched.get_class(), "FontFile", label + " 类型")
		expect(original.fallbacks.size(), 0, label + " 对照组无 fallback")
		expect_true(patched.fallbacks.size() >= 1, label + " fallbacks.size() >= 1")
		expect(patched.fallbacks.size(), 1, label + " fallbacks 数量")
		expect(patched.fallbacks[0].resource_path, CN_PATH, label + " fallback 路径")
		expect(patched.fallbacks[0].data.size(), CN_BYTES, label + " fallback 字形数据")
		expect(original.has_char("骨".unicode_at(0)), false, label + " 原版无中文字形")
		var kept: String = covered(original, EN)
		expect(kept.length() > 0, true, label + " 对照组有拉丁或数字字形")
		for size in SIZES:
			expect_true(positive(width(patched, EN, size)), label + " 英文测宽@" + str(size))
			expect_true(positive(width(patched, ZH, size)), label + " 中文测宽@" + str(size))
			expect(width(patched, kept, size), width(original, kept, size), label + " 英文度量不变@" + str(size))
			for i in EN.length():
				var code: int = EN.unicode_at(i)
				if original.has_char(code):  # 原版有字形的字符必须沿用原字形；原版缺字的字符允许由 fallback 补上
					expect_true(patched.has_char(code), label + " 原版字形保留 " + EN[i])
					expect(patched.get_glyph_index(size, code, 0), original.get_glyph_index(size, code, 0), label + " 字形编号不变 " + EN[i] + "@" + str(size))
					expect(width(patched, EN[i], size), width(original, EN[i], size), label + " 单字符宽度不变 " + EN[i] + "@" + str(size))
			for i in ZH.length():
				expect(patched.has_char(ZH.unicode_at(i)), true, label + " 中文可显示 " + ZH[i])
		print("SHOW ", label, " EN@16=", width(patched, EN, 16), " ZH@16=", width(patched, ZH, 16), " ZH@10=", width(patched, ZH, 10), " 原版缺字形的字符数=", EN.length() - kept.length())
	finish()
'''


def check_script(fonts, fallback_px):
    """生成 check.gd。fonts 是 [(字体名, 导入产物文件名)]。"""
    rows = [['%s#%d' % (label.split('-')[0].split('.')[0], index), name] for index, (label, name) in enumerate(fonts)]
    body = CHECK_BODY
    for key, value in (('__FONTS__', rows), ('__CN_PATH__', 'res://' + bf.cn_font_path(fallback_px)),
                       ('__CN_BYTES__', os.path.getsize(os.path.join(bf.FONTS_DIR, bf.CN_SOURCES[fallback_px][2]))),
                       ('__SIZES__', list(SIZES)), ('__PX__', fallback_px)):
        body = body.replace(key, str(value))
    return gr.check_script(body)


def verify(pck_path, godot, keep=False):
    print('Godot     : %s（%s）' % (godot, gr.check_version(godot)))
    archive = pt.PckArchive.load(pck_path, verify_md5=False)
    sources = bf.font_sources(archive)
    fallback_px = bf.FALLBACK_PX

    problems, _ = bf.check_fonts(archive)
    print('结构断言  : %s' % ('6 款原版属性逐字节保留，仅新增 fallbacks' if not problems else '与原包对照发现问题'))
    for problem in problems:
        print('  结构断言失败: %s' % problem)
    if problems:
        print('verify_fonts 失败')
        return 1

    def place(relative, data):
        target = os.path.join(PROJECT_DIR, relative.replace('/', os.sep))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, 'wb') as f:
            f.write(data)

    shutil.rmtree(PROJECT_DIR, ignore_errors=True)
    gr.write_project(PROJECT_DIR, 'hk_verify_fonts')
    cn_directory = os.path.join(bf.OVERRIDES_DIR, bf.CN_DIR.replace('/', os.sep))
    for name in os.listdir(cn_directory):
        with open(os.path.join(cn_directory, name), 'rb') as f:
            place(bf.CN_DIR + '/' + name, f.read())
    filenames = []
    for name, path, original in sources:
        filename = path.rsplit('/', 1)[-1]
        with open(os.path.join(bf.OVERRIDES_DIR, path.replace('/', os.sep)), 'rb') as f:
            place('.godot/imported/' + filename, f.read())
        place('original/.godot/imported/' + filename, original)  # 未打补丁的原版，作对照组
        filenames.append((name, filename))
    gr.write_script(PROJECT_DIR, 'check.gd', check_script(filenames, fallback_px))
    try:
        passed = gr.report('Godot 加载与测宽', gr.run(godot, PROJECT_DIR, 'check.gd'))
    finally:
        if not keep:
            shutil.rmtree(PROJECT_DIR, ignore_errors=True)
    print('verify_fonts %s' % ('通过：6 款字体均挂载像素中文字体，中英文测宽正常，零 ERROR/WARNING' if passed else '失败'))
    return 0 if passed else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description='用 Godot 4.6 headless 校验字体 fallback')
    parser.add_argument('--pck', default=pt.DEFAULT_PCK, help='游戏包路径（默认：%(default)s）')
    parser.add_argument('--godot', default=gr.DEFAULT_GODOT, help='Godot 4.6 控制台可执行文件（默认：%(default)s）')
    parser.add_argument('--keep', action='store_true', help='结束后保留临时工程 %s' % os.path.relpath(PROJECT_DIR, ROOT))
    args = parser.parse_args(argv)
    try:
        if not os.path.isfile(args.godot):
            print('错误: 找不到 Godot：%s' % args.godot)
            return 1
        if not os.path.isdir(bf.OVERRIDES_DIR):
            print('错误: 找不到 %s，请先运行 python scripts/build_fonts.py' % bf.OVERRIDES_DIR)
            return 1
        return verify(args.pck, args.godot, args.keep)
    except (pt.PckError, rt.FormatError, OSError, RuntimeError) as e:
        print('错误: %s' % e)
        return 1


if __name__ == '__main__':
    sys.exit(main())
