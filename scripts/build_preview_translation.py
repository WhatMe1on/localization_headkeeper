# -*- coding: utf-8 -*-
"""生成 Alt 预览用的原版英文表 overrides/translation/loc.en_orig.translation。

内容与原包 ``translation/loc.en.translation`` 逐条相同，只把二进制内的 locale 改为 ``en_US``。
Godot 加载 ``.translation`` 时会丢弃 locale 的 variant 段（``en_orig`` 会被读成 ``en``，与同在
``en`` 的中文表冲突），所以文件名沿用 ``loc.en_orig``，而 locale 必须用「语言_国家」的形式；
``Globals/text_formatter.gd`` 按住 Alt 时就是临时切到 ``en_US`` 来显示这张表。

用法::

    python scripts/build_preview_translation.py [--pck PATH] [--out PATH]
"""
import argparse
import os
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build_translation as bt  # noqa: E402
import extract_loc as el  # noqa: E402
import optimized_translation as ot  # noqa: E402
import pck_tool as pt  # noqa: E402

ROOT = pt.ROOT
PREVIEW_LOCALE = 'en_US'
DEFAULT_OUT = os.path.join(ROOT, 'overrides', 'translation', 'loc.en_orig.translation')


def main(argv=None):
    parser = argparse.ArgumentParser(description='生成 Alt 预览用的原版英文表（locale=en_US）')
    parser.add_argument('--pck', default=pt.DEFAULT_PCK, help='游戏包路径（默认：%(default)s）')
    parser.add_argument('--out', default=DEFAULT_OUT, help='输出文件（默认：%(default)s）')
    args = parser.parse_args(argv)
    try:
        archive = pt.PckArchive.load(args.pck)
        base = ot.OptimizedTranslation(archive.read(el.EN_PATH))
        # 全部条目不提供译文：原样保留英文数据，只改 locale
        data, _ = bt.build(base, [None] * len(base.entries), locale=PREVIEW_LOCALE)
        rebuilt = ot.OptimizedTranslation(data)
    except (pt.PckError, ot.FormatError, ValueError, OSError) as e:
        print('错误: %s' % e)
        return 1

    problems = []
    if rebuilt.locale != PREVIEW_LOCALE:
        problems.append('locale 是 %r，应为 %r' % (rebuilt.locale, PREVIEW_LOCALE))
    if not ot.same_layout(rebuilt, base):
        problems.append('哈希结构与原表不同构')
    changed = sum(base.text(old) != rebuilt.text(new) for old, new in zip(base.entries, rebuilt.entries))
    if changed:
        problems.append('%d 条译文与原表不同' % changed)
    if problems:
        for problem in problems:
            print('错误: %s' % problem)
        return 1

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    tmp_path = args.out + '.tmp'
    with open(tmp_path, 'wb') as f:
        f.write(data)
    os.replace(tmp_path, args.out)
    print('原表      : %s 内的 %s（%d 条，locale %s）' % (args.pck, el.EN_PATH, len(base.entries), base.locale))
    print('输出      : %s（%d 字节，locale %s，逐条与原版英文一致）' % (args.out, len(data), rebuilt.locale))
    return 0


if __name__ == '__main__':
    sys.exit(main())
