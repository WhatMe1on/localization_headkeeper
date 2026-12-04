# -*- coding: utf-8 -*-
"""用翻译 JSON 与原版 loc.en.translation 重建中文 OptimizedTranslation 二进制。

保留原表的 RSRC 头部、hash_table、桶结构与 key 哈希值，只把每条译文改写为明文 UTF-8
（末尾加 NUL，comp_size == uncomp_size），并更新 bucket_table 的偏移/长度与属性长度。

用法::

    python scripts/build_translation.py 翻译.json --out 输出.translation [--locale en] [--base 原表] [--pck 包]

原表默认取自游戏包内的 translation/loc.en.translation，也可用 --base 指定原版 .translation 文件。

翻译 JSON 支持三种写法::

    {"entries": [{"index": 0, "key_hash": 3297859506, "zh": "…"}, …]}   # 与 data/loc_source.json 同构
    [{"index": 0, "zh": "…"}, …]                                          # 列表
    {"TUTORIAL_BATTLE1_TITLE": "…", …}                                    # key -> 中文

未提供 zh（或为 null）的条目原样保留英文数据。
"""
import argparse
import collections
import json
import os
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import optimized_translation as ot  # noqa: E402
import pck_tool as pt  # noqa: E402
from extract_loc import BRACES, EN_PATH, IMG, PRINTF  # noqa: E402


def placeholder_counts(text):
    """不去重的占位符计数：%s/%d、{变量}、[img]…[/img]。"""
    counter = collections.Counter()
    counter.update(match.group(0) for match in PRINTF.finditer(text) if match.group(0) != '%%')
    counter.update(BRACES.findall(text))
    counter.update(IMG.findall(text))
    return counter


def load_translations(path, base):
    """读取翻译 JSON，返回与 base.entries 等长的译文列表（未提供译文的条目为 None）。"""
    with open(path, 'r', encoding='utf-8-sig') as f:
        data = json.load(f)
    if isinstance(data, dict) and 'entries' in data:
        items = data['entries']
    elif isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = [{'matched_key': key, 'zh': value} for key, value in data.items()]
    else:
        raise ValueError('翻译 JSON 顶层应是对象或列表')

    texts = [None] * len(base.entries)
    provided = set()
    unknown_keys = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('翻译 JSON 的条目应是对象：%r' % (item,))
        text = item.get('zh')
        if text is None:
            continue
        if not isinstance(text, str):
            raise ValueError('第 %r 条的 zh 不是字符串' % item.get('index', item.get('matched_key')))
        if 'index' in item:
            index = item['index']
            if not isinstance(index, int) or not 0 <= index < len(texts):
                raise ValueError('index 越界：%r' % index)
        elif item.get('matched_key'):
            entry = base.lookup(item['matched_key'])
            if entry is None:
                unknown_keys.append(item['matched_key'])
                continue
            index = entry.index
        else:
            raise ValueError('条目缺少 index 与 matched_key：%r' % item)
        if item.get('key_hash') is not None and item['key_hash'] != base.entries[index].key:
            raise ValueError('第 %d 条 key_hash 不符：%d ≠ %d（翻译 JSON 与原表不匹配）'
                             % (index, item['key_hash'], base.entries[index].key))
        if index in provided:
            raise ValueError('第 %d 条重复提供译文' % index)
        provided.add(index)
        texts[index] = text.lstrip('\ufeff')
    if unknown_keys:
        raise ValueError('以下 key 不在原表中：%s' % ', '.join(sorted(set(unknown_keys))))
    return texts


def build(base, texts, locale=None):
    """重建二进制并自检；返回 (新二进制, 占位符不一致的 [(条目, 原文占位符, 译文占位符)])。"""
    rebuilt = ot.OptimizedTranslation(base.rebuild(texts, locale))
    if not ot.same_layout(base, rebuilt) or rebuilt.hash_table != base.hash_table:
        raise ot.FormatError('重建后的哈希结构与原表不一致')
    for entry, text in zip(rebuilt.entries, texts):
        if text is not None and rebuilt.text(entry) != text.split('\0')[0]:
            raise ot.FormatError('第 %d 条重建后读回的译文不一致' % entry.index)
    warnings = [(entry, placeholder_counts(base.text(entry)), placeholder_counts(text))
                for entry, text in zip(base.entries, texts) if text is not None
                and placeholder_counts(base.text(entry)) != placeholder_counts(text)]
    return rebuilt.data, warnings


def main(argv=None):
    parser = argparse.ArgumentParser(description='用翻译 JSON 重建中文 OptimizedTranslation')
    parser.add_argument('translation_json', help='翻译 JSON')
    parser.add_argument('--out', required=True, help='输出的 .translation 文件')
    parser.add_argument('--locale', default=ot.DEFAULT_LOCALE,
                        help='写入的 locale（默认 %(default)s；例如 en_orig 可供后续预览使用）')
    parser.add_argument('--base', help='原版 .translation 文件（默认从游戏包读取 %s）' % EN_PATH)
    parser.add_argument('--pck', default=pt.DEFAULT_PCK, help='游戏包路径（默认：%(default)s）')
    parser.add_argument('--strict', action='store_true', help='占位符不一致视为错误')
    args = parser.parse_args(argv)
    try:
        if args.base:
            with open(args.base, 'rb') as f:
                base = ot.OptimizedTranslation(f.read())
        else:
            base = ot.OptimizedTranslation(pt.PckArchive.load(args.pck).read(EN_PATH))
        texts = load_translations(args.translation_json, base)
        data, warnings = build(base, texts, args.locale)
    except (ValueError, ot.FormatError, pt.PckError, OSError, json.JSONDecodeError) as e:
        print('错误: %s' % e)
        return 1

    if args.strict and warnings:
        print('错误: --strict 下有 %d 条译文占位符与原文不一致' % len(warnings))
        return 1

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    tmp_path = args.out + '.tmp'
    with open(tmp_path, 'wb') as f:
        f.write(data)
    os.replace(tmp_path, args.out)

    translated = [text for text in texts if text is not None]
    print('原表      : %s（%d 条，locale %s）' % (args.base or '%s 内的 %s' % (args.pck, EN_PATH), len(base.entries), base.locale))
    print('译文      : %d 条（空串 %d 条），回退英文 %d 条' % (len(translated), sum(t == '' for t in translated), len(texts) - len(translated)))
    print('locale    : %s' % ot.OptimizedTranslation(data).locale)
    print('输出      : %s（%d 字节，原表 %d 字节）' % (args.out, len(data), len(base.data)))
    if warnings:
        print('占位符不一致 %d 条（译文应原样保留原文的占位符）:' % len(warnings))
        for entry, before, after in warnings[:10]:
            print('  第 %d 条 %s：%s -> %s' % (entry.index, entry.key, dict(before), dict(after)))
        if len(warnings) > 10:
            print('  …另有 %d 条' % (len(warnings) - 10))
    return 0


if __name__ == '__main__':
    sys.exit(main())
