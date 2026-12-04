# -*- coding: utf-8 -*-
"""给原版 6 款字体挂载开源像素中文字体 fallback，输出到 overrides/。

原包里的 ``.fontdata`` 是 RSCC 容器（分块 zstd 压缩的 RSRC 二进制资源，FontFile）。做法是在 Godot 4.6
headless 下 ``load`` 原版 FontFile，只把 ``fallbacks`` 设为共享的中文字体，再用
``ResourceSaver.save(..., FLAG_COMPRESS)`` 存回同格式的 RSCC。保存器只写非默认值的属性，
所以其余属性（``data`` 字形数据、MSDF / 抗锯齿 / 子像素定位等渲染参数、缓存度量）逐字节不变——
build 结束时用 rsrc_tool 对照原包逐属性校验（见 check_fonts）。

.. note::
   保存之前不能调用任何会渲染字形的接口（``get_string_size``、``draw_*`` 等），否则已渲染的
   字形位图缓存会被一并序列化进文件（Monocraft 会从 9 KB 涨到 150 KB 以上）。

中文字体是 Fusion Pixel（融合像素字体，SIL OFL 1.1）的简体中文 proportional 版本。
``fonts/`` 里缺少字体文件时自动从 GitHub Release 下载，并校验压缩包与字体的 SHA-256。
像素字形只有在设计尺寸的整数倍字号下才均匀（10px 字体在 10 / 20 / 30 号），原工程的字号
以 7、8、10 为主，所以 fallback 固定用 10px；12px 等其它尺寸只是额外产物，默认不构建。

用法::

    python scripts/build_fonts.py [--pck PATH] [--godot PATH] [--cn-sizes 10 [12 …]] [--keep]

输出::

    overrides/.godot/imported/<6 款原版字体>.fontdata      fallbacks -> res://assets/Fonts/cn/cn_pixel_10.fontdata
    overrides/assets/Fonts/cn/cn_pixel_<尺寸>.fontdata     中文字体（antialiasing / subpixel / hinting 均关闭）
"""
import argparse
import hashlib
import os
import re
import shutil
import struct
import sys
import time
import urllib.request
import zipfile

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import godot_runner as gr  # noqa: E402
import pck_tool as pt  # noqa: E402
import rsrc_tool as rt  # noqa: E402

ROOT = pt.ROOT
FONTS_DIR = os.path.join(ROOT, 'fonts')
OVERRIDES_DIR = os.path.join(ROOT, 'overrides')
PROJECT_DIR = os.path.join(ROOT, 'tmp', 'build_fonts_project')
DOWNLOAD_DIR = os.path.join(ROOT, 'tmp', 'font_download')

# 原工程的 6 款英文字体（assets/Fonts/*.import 所指向的导入产物）
ENGLISH_FONTS = ('Vollda-Bold.otf', 'Vollda-Original.otf', 'Monocraft.otf', 'PressStart2P-Regular.ttf',
                 'column-font.ttf', 'shadowpixelF1.ttf')
CN_DIR = 'assets/Fonts/cn'
FALLBACK_PX = 10  # 6 款字体共同引用的中文字体设计尺寸

FONT_NAME = 'Fusion Pixel（融合像素字体）proportional zh_hans'
FONT_LICENSE = 'SIL Open Font License 1.1（fonts/OFL.txt）'
FONT_RELEASE = '2026.11.10'
FONT_URL = 'https://github.com/TakWolf/fusion-pixel-font/releases/download/' + FONT_RELEASE + '/'
# 设计尺寸 -> (压缩包名, 压缩包 SHA-256, 包内字体名, 字体 SHA-256)
CN_SOURCES = {
    10: ('fusion-pixel-font-10px-proportional-ttf-v%s.zip' % FONT_RELEASE,
         'cccdaef5abca366b014895981c1856e7831e617a0cff7f2326515848fd5c0935',
         'fusion-pixel-10px-proportional-zh_hans.ttf',
         'de4d8583f45d400313725321c80ce625f9ebecc2c9727518cb62feb300aceea1'),
    12: ('fusion-pixel-font-12px-proportional-ttf-v%s.zip' % FONT_RELEASE,
         'aa6b4da3f80d95af45f41d74b37db0fa3a832d7f428adeb7234b4758d50bbae9',
         'fusion-pixel-12px-proportional-zh_hans.ttf',
         '7e93fedda2c55bb37badb2262aaf43b08e3cb5976a0e3de2d90986ce59fe902e'),
}
# 压缩包里随字体一起发布的许可证（以 10px 包为准）
LICENSE_MEMBERS = ('OFL.txt', 'LICENSES/ark-pixel/OFL.txt', 'LICENSES/boutique-bitmap-9x9/OFL.txt',
                   'LICENSES/galmuri/LICENSE.txt')

BUILD_SCRIPT = '''extends SceneTree

const CN := %s
const FALLBACK := "res://%s/cn_pixel_%%d.fontdata" %% %d
const FONTS := %s

func _init():
	var ok := 0
	var fail := 0
	# 保存之前不能调用任何会渲染字形的接口，否则字形位图缓存会被写进文件。
	for px in CN:
		var font := FontFile.new()
		font.data = FileAccess.get_file_as_bytes("res://fonts/cn_pixel_%%d.ttf" %% px)
		font.antialiasing = TextServer.FONT_ANTIALIASING_NONE
		font.subpixel_positioning = TextServer.SUBPIXEL_POSITIONING_DISABLED
		font.hinting = TextServer.HINTING_NONE
		font.generate_mipmaps = false
		var err: int = ResourceSaver.save(font, "res://%s/cn_pixel_%%d.fontdata" %% px, ResourceSaver.FLAG_COMPRESS)
		if err == OK:
			ok += 1
		else:
			fail += 1
			print("FAIL save cn_pixel_", px, " err=", err)
	var shared: FontFile = load(FALLBACK)
	if shared == null:
		fail += 1
		print("FAIL load ", FALLBACK)
	for name in FONTS:
		if shared == null:
			fail += 1
			continue
		var font: FontFile = load("res://.godot/imported/" + name + ".fontdata")
		if font == null:
			fail += 1
			print("FAIL load ", name)
			continue
		font.fallbacks = [shared]
		var err: int = ResourceSaver.save(font, "res://out/.godot/imported/" + name + ".fontdata", ResourceSaver.FLAG_COMPRESS)
		if err == OK:
			ok += 1
		else:
			fail += 1
			print("FAIL save ", name, " err=", err)
	print("RESULT ok=%%d fail=%%d" %% [ok, fail])
	quit(1 if fail > 0 else 0)
'''

# fallbacks 的值字段：ARRAY { 1 个元素, OBJECT, 外部资源下标引用, 下标 0 }
FALLBACK_VALUE = struct.pack('<IIII', 1, rt.OBJECT, rt.OBJECT_EXTERNAL_RESOURCE_INDEX, 0)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def file_sha256(path):
    with open(path, 'rb') as f:
        return sha256(f.read())


def font_sources(archive):
    """6 款英文字体在包内的 (字体名, 导入产物路径, 原版字节)。"""
    sources = []
    for name in ENGLISH_FONTS:
        match = re.search(r'^path="res://([^"]+)"', archive.read('assets/Fonts/%s.import' % name).decode('utf-8'), re.M)
        if match is None:
            raise pt.PckError('%s.import 中没有导入产物路径' % name)
        path = match.group(1)
        sources.append((name, path, archive.read(path)))
    return sources


def ensure_fonts(sizes):
    """保证 fonts/ 下有指定尺寸的字体文件与许可证；返回下载过的文件列表。"""
    downloaded = []
    for px in sizes:
        package, package_sha256, member, font_sha256 = CN_SOURCES[px]
        target = os.path.join(FONTS_DIR, member)
        if os.path.isfile(target) and file_sha256(target) == font_sha256:
            continue
        package_dir = os.path.join(DOWNLOAD_DIR, package[:-4])
        shutil.rmtree(package_dir, ignore_errors=True)  # 每个压缩包放各自的空目录
        os.makedirs(package_dir)
        package_path = os.path.join(package_dir, package)
        print('下载      : %s%s' % (FONT_URL, package))
        error = None
        for attempt in range(5):
            try:
                with urllib.request.urlopen(FONT_URL + package, timeout=120) as response:
                    data = response.read()
                break
            except OSError as e:  # 代理不稳时重试
                error = e
                print('  第 %d 次失败: %s' % (attempt + 1, e))
                time.sleep(2)
        else:
            raise OSError('下载失败：%s（%s）' % (package, error))
        if sha256(data) != package_sha256:
            raise OSError('压缩包 SHA-256 不符：%s' % package)
        with open(package_path, 'wb') as f:
            f.write(data)
        os.makedirs(FONTS_DIR, exist_ok=True)
        with zipfile.ZipFile(package_path) as archive:
            for name in (member,) + (LICENSE_MEMBERS if not os.path.exists(os.path.join(FONTS_DIR, 'OFL.txt')) else ()):
                parts = name.split('/')
                if name.startswith('/') or '..' in parts or any('\\' in part for part in parts):
                    raise OSError('压缩包内的路径不合法：%s' % name)
                content = archive.read(name)
                if name == member and sha256(content) != font_sha256:
                    raise OSError('字体 SHA-256 不符：%s' % name)
                target = os.path.join(FONTS_DIR, *parts)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, 'wb') as f:
                    f.write(content)
        shutil.rmtree(package_dir, ignore_errors=True)
        downloaded.append(member)
    return downloaded


def cn_font_path(px):
    return '%s/cn_pixel_%d.fontdata' % (CN_DIR, px)


def check_fonts(archive, override_dir=OVERRIDES_DIR):
    """逐属性对照原包校验 overrides 里的字体产物；返回 (问题列表, 中文检查结果 {尺寸: BinaryResource})。"""
    problems, chinese = [], {}
    referenced = set()
    for name, path, original in font_sources(archive):
        label = name.split('-')[0].split('.')[0]
        output = os.path.join(override_dir, path.replace('/', os.sep))
        if not os.path.isfile(output):
            problems.append('%s：缺少 %s' % (label, path))
            continue
        with open(output, 'rb') as f:
            data = f.read()
        try:
            old = rt.load_binary_resource(original)
            new = rt.load_binary_resource(data)
        except rt.FormatError as e:
            problems.append('%s：%s' % (label, e))
            continue
        if data[:4] != rt.RSCC_MAGIC:
            problems.append('%s：不是 RSCC 容器' % label)
        if new.resource_class != 'FontFile' or new.engine_version[0] > old.engine_version[0]:
            problems.append('%s：资源类型 %s 或引擎版本 %s 不适用' % (label, new.resource_class, new.engine_version))
        old_props = {prop.name: (prop.vtype, bytes(prop.raw(old.data))) for prop in old.properties}
        new_props = {prop.name: (prop.vtype, bytes(prop.raw(new.data))) for prop in new.properties}
        for key in old_props:
            if key not in new_props:
                problems.append('%s：丢失属性 %s' % (label, key))
            elif old_props[key] != new_props[key]:
                problems.append('%s：属性 %s 的值被改动' % (label, key))
        added = sorted(set(new_props) - set(old_props))
        if added != ['fallbacks']:
            problems.append('%s：新增的属性不是只有 fallbacks：%s' % (label, added))
        fallback = new.get('fallbacks')
        expected = None
        if fallback is None or fallback.vtype != rt.ARRAY or bytes(fallback.raw(new.data)) != FALLBACK_VALUE:
            problems.append('%s：fallbacks 不是单元素的外部资源引用' % label)
        else:
            if len(new.external) != 1:
                problems.append('%s：外部资源表应只有 1 项，实际 %d' % (label, len(new.external)))
            else:
                expected = new.external[0]
                match = re.fullmatch(r'res://assets/Fonts/cn/cn_pixel_(\d+)\.fontdata', expected[1])
                if expected[0] != 'FontFile' or match is None or expected[2] != -1:
                    problems.append('%s：外部资源引用不符：%r' % (label, (expected,)))
                else:
                    referenced.add(int(match.group(1)))
        leaked = [prop.name for prop in new.properties if '/glyphs/' in prop.name or '/textures' in prop.name]
        if leaked or new.subresources:
            problems.append('%s：混入了字形缓存（%d 个属性，%d 个子资源）' % (label, len(leaked), len(new.subresources)))
        if expected is not None:
            print('  %-18s %7d -> %7d 字节，属性 %d -> %d（仅新增 fallbacks）' % (label, len(original), len(data), len(old_props), len(new_props)))

    if referenced != {FALLBACK_PX}:
        problems.append('6 款字体引用的中文字体应为 cn_pixel_%d，实际引用 %s' % (FALLBACK_PX, sorted(referenced) or '无'))
    # 目录里实际存在的中文字体（可能还有未被引用的可选产物）都要有效
    present = set(referenced)
    cn_directory = os.path.join(override_dir, CN_DIR.replace('/', os.sep))
    for name in os.listdir(cn_directory) if os.path.isdir(cn_directory) else ():
        match = re.fullmatch(r'cn_pixel_(\d+)\.fontdata', name)
        if match:
            present.add(int(match.group(1)))
    for px in sorted(present):
        path = os.path.join(override_dir, cn_font_path(px).replace('/', os.sep))
        if not os.path.isfile(path):
            problems.append('缺少被引用的中文字体 %s' % cn_font_path(px))
            continue
        with open(path, 'rb') as f:
            data = f.read()
        try:
            font = rt.load_binary_resource(data)
        except rt.FormatError as e:
            problems.append('cn_pixel_%d：%s' % (px, e))
            continue
        chinese[px] = font
        if px not in CN_SOURCES:
            problems.append('cn_pixel_%d：不是本脚本能校验的尺寸' % px)
            continue
        ttf = os.path.join(FONTS_DIR, CN_SOURCES[px][2])
        if font.resource_class != 'FontFile' or data[:4] != rt.RSCC_MAGIC:
            problems.append('cn_pixel_%d：不是 RSCC 压缩的 FontFile' % px)
        data_property = font.get('data')
        embedded = bytes(data_property.raw(font.data)) if data_property is not None else b''
        embedded = embedded[4:4 + struct.unpack_from('<I', embedded)[0]] if len(embedded) >= 4 else b''
        with open(ttf, 'rb') as f:
            if embedded != f.read():
                problems.append('cn_pixel_%d：data 与 %s 不一致' % (px, CN_SOURCES[px][2]))
        for prop_name in ('antialiasing', 'subpixel_positioning', 'hinting'):
            prop = font.get(prop_name)
            if prop is None or font.value(prop) != 0:
                problems.append('cn_pixel_%d：%s 应为 0（关闭）' % (px, prop_name))
        if font.subresources:
            problems.append('cn_pixel_%d：混入了字形缓存子资源' % px)
    return problems, chinese


def build(pck_path, godot, sizes, keep=False):
    sizes = sorted(set(sizes) | {FALLBACK_PX})
    try:
        downloaded = ensure_fonts(sizes)
    except (OSError, zipfile.BadZipFile) as e:
        print('错误: %s' % e)
        return 1
    print('中文字体  : %s，版本 %s，%s' % (FONT_NAME, FONT_RELEASE, FONT_LICENSE))
    print('来源      : %s' % FONT_URL)
    for px in sizes:
        print('  %dpx     : fonts/%s（SHA-256 %s）%s' % (
            px, CN_SOURCES[px][2], CN_SOURCES[px][3][:16], '本次下载' if CN_SOURCES[px][2] in downloaded else '已存在'))

    archive = pt.PckArchive.load(pck_path, verify_md5=False)
    sources = font_sources(archive)
    print('原版字体  : %d 款，来自 %s' % (len(sources), pck_path))

    shutil.rmtree(PROJECT_DIR, ignore_errors=True)
    gr.write_project(PROJECT_DIR, 'hk_build_fonts')
    for folder in ('out/.godot/imported', '.godot/imported', 'fonts', CN_DIR):  # 保存器不会自动建父目录
        os.makedirs(os.path.join(PROJECT_DIR, folder.replace('/', os.sep)))
    for px in sizes:
        shutil.copy(os.path.join(FONTS_DIR, CN_SOURCES[px][2]), os.path.join(PROJECT_DIR, 'fonts', 'cn_pixel_%d.ttf' % px))
    names = []
    for name, path, data in sources:
        with open(os.path.join(PROJECT_DIR, path.replace('/', os.sep)), 'wb') as f:
            f.write(data)
        names.append(path.rsplit('/', 1)[-1][:-len('.fontdata')])
    gr.write_script(PROJECT_DIR, 'build.gd', BUILD_SCRIPT % (sizes, CN_DIR, FALLBACK_PX, names, CN_DIR))
    try:
        print('Godot     : %s（%s）' % (godot, gr.check_version(godot)))
        result = gr.run(godot, PROJECT_DIR, 'build.gd')
    except Exception:
        if not keep:
            shutil.rmtree(PROJECT_DIR, ignore_errors=True)
        raise
    if not result.passed:
        gr.report('构建字体资源', result)
        if not keep:
            shutil.rmtree(PROJECT_DIR, ignore_errors=True)
        print('build_fonts 失败')
        return 1

    written = []
    for px in sizes:
        target = cn_font_path(px)
        written.append((os.path.join(PROJECT_DIR, target.replace('/', os.sep)), target))
    for name, path, data in sources:
        written.append((os.path.join(PROJECT_DIR, 'out', path.replace('/', os.sep)), path))
    for source, target in written:
        destination = os.path.join(OVERRIDES_DIR, target.replace('/', os.sep))
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        shutil.copyfile(source, destination)
        if not keep:
            os.remove(source)
    extra = [px for px in sizes if px != FALLBACK_PX]
    if not keep:
        shutil.rmtree(PROJECT_DIR, ignore_errors=True)

    problems, chinese = check_fonts(archive)
    print('逐属性校验: %s' % ('全部保留，仅新增 fallbacks' if not problems else '发现问题'))
    for problem in problems:
        print('  问题: %s' % problem)
    for px, font in chinese.items():
        data_property = font.get('data')
        print('  cn_pixel_%d: %d 字节，字形数据 %d 字节，被 6 款字体引用=%s' % (
            px, os.path.getsize(os.path.join(OVERRIDES_DIR, cn_font_path(px).replace('/', os.sep))),
            len(data_property.raw(font.data)) - 4 if data_property is not None else 0, px == FALLBACK_PX))
    if extra:
        print('提示      : %s 未被任何字体引用，只是可选产物' % '、'.join('cn_pixel_%d' % px for px in extra))
    print('输出      : %s（%d 个文件）' % (OVERRIDES_DIR, len(written)))
    print('build_fonts %s' % ('完成' if not problems else '失败'))
    return 0 if not problems else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description='给原版字体挂载像素中文字体 fallback')
    parser.add_argument('--pck', default=pt.DEFAULT_PCK, help='游戏包路径（默认：%(default)s）')
    parser.add_argument('--godot', default=gr.DEFAULT_GODOT, help='Godot 4.6 控制台可执行文件（默认：%(default)s）')
    parser.add_argument('--cn-sizes', type=int, nargs='*', default=[FALLBACK_PX], metavar='PX',
                        help='要构建的中文字体设计尺寸（默认只构建被引用的 %d）' % FALLBACK_PX)
    parser.add_argument('--keep', action='store_true', help='结束后保留临时工程 %s' % os.path.relpath(PROJECT_DIR, ROOT))
    args = parser.parse_args(argv)
    try:
        if not os.path.isfile(args.godot):
            print('错误: 找不到 Godot：%s' % args.godot)
            return 1
        unknown = [px for px in args.cn_sizes if px not in CN_SOURCES]
        if unknown:
            print('错误: 不支持的中文字体尺寸：%s（可选 %s）' % (unknown, sorted(CN_SOURCES)))
            return 1
        return build(args.pck, args.godot, args.cn_sizes, args.keep)
    except (pt.PckError, rt.FormatError, OSError, RuntimeError) as e:
        print('错误: %s' % e)
        return 1


if __name__ == '__main__':
    sys.exit(main())
