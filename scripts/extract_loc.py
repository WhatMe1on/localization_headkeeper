# -*- coding: utf-8 -*-
"""从原包提取英/俄双语对照，生成 data/loc_source.json。

OptimizedTranslation 只存 key 的完美哈希，不存 key 原文，所以 matched_key 是用 Godot FNV-1a
哈希在包内明文资源（.tscn / .tres）里反查出来的；反查不到的条目 matched_key 为 null。

用法::

    python scripts/extract_loc.py [--pck PATH] [--out data/loc_source.json]

每条含：index（遍历序号，英俄同构）、key_hash（桶内 key，即 hash(func, key)）、matched_key、en、ru、placeholders。
"""
import argparse
import collections
import hashlib
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import optimized_translation as ot  # noqa: E402
import pck_tool as pt  # noqa: E402

ROOT = pt.ROOT
EN_PATH = 'translation/loc.en.translation'
RU_PATH = 'translation/loc.ru.translation'
EXPECTED_COUNT = 892
# 明文资源：.tscn / .tres 一定扫描；其余为成本极低的补充来源
SCAN_EXTS = ('.tscn', '.tres', '.gdshader', '.cfg', '.json', '.gd')

QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')
ESCAPES = {'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f', 'v': '\v', 'a': '\a',
           '\\': '\\', '"': '"', "'": "'", '`': '`'}
# Godot sprintf 支持的格式：%[flags][width][.precision][length]s d o x X c f v。
# 不把空格当 flag、不接受 e/g/i 等转换符，以免把 "25% less"、"50% damage" 这类普通百分号误判为占位符。
PRINTF = re.compile(r'%%|%[-+#0]*\d*(?:\.\d+)?(?:hh|h|ll|l)?[sdoxXcfv]')
BRACES = re.compile(r'\{[^{}]*\}')
IMG = re.compile(r'\[img[^\]]*\].*?\[/img\]', re.S)


def unescape(body):
    """还原 Godot 文本资源里双引号字符串的转义。"""
    out = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != '\\':
            out.append(ch)
            i += 1
            continue
        code = body[i + 1] if i + 1 < len(body) else ''
        if code in ESCAPES:
            out.append(ESCAPES[code])
            i += 2
        elif code in 'uU' and i + 2 < len(body) and body[i + 2] in '{':
            end = body.index('}', i + 2)
            out.append(chr(int(body[i + 3:end], 16)))
            i = end + 1
        elif code in 'uU':
            width = 4 if code == 'u' else 6
            out.append(chr(int(body[i + 2:i + 2 + width], 16)))
            i += 2 + width
        else:
            out.append(ch)
            i += 1
    return ''.join(out)


def placeholders(*texts):
    """按出现顺序去重提取占位符：%s/%d 等 printf、{变量}、[img]…[/img]。"""
    found = []
    for text in texts:
        found += [match.group(0) for match in PRINTF.finditer(text) if match.group(0) != '%%']
        found += BRACES.findall(text)
        found += IMG.findall(text)
    return list(dict.fromkeys(found))


def collect_candidates(archive):
    """返回 {候选字符串: 首次出现的包内路径}。"""
    candidates = {}

    def add(text, path):
        if text and '\0' not in text and text not in candidates:
            candidates[text] = path

    for entry in archive.entries:
        ext = os.path.splitext(entry.path)[1]
        if ext in SCAN_EXTS:
            text = entry.data.decode('utf-8', errors='replace')
            for quoted in QUOTED.finditer(text):
                add(unescape(quoted.group(1)), entry.path)
    return candidates


def match_keys(translation, candidates):
    """对每个候选算两次哈希定位桶内 key；返回 {条目序号: (key 原文, 来源路径)}。"""
    size = len(translation.hash_table)
    found = {}
    collisions = []
    for text, path in candidates.items():
        slot = ot.godot_hash(0, text) % size
        head = translation.hash_table[slot]
        if head == ot.EMPTY_SLOT:
            continue
        entry = translation._by_bucket_key.get((head, ot.godot_hash(translation.bucket_table[head + 1], text)))
        if entry is None:
            continue
        if entry.index in found and found[entry.index][0] != text:
            collisions.append((entry.index, found[entry.index][0], text))
        found.setdefault(entry.index, (text, path))
    return found, collisions


def extract(archive, pck_path):
    en = ot.OptimizedTranslation(archive.read(EN_PATH))
    ru = ot.OptimizedTranslation(archive.read(RU_PATH))
    if not ot.same_layout(en, ru):
        raise SystemExit('英/俄两表的哈希结构不同构，无法按序号对照')
    if len(en.entries) != EXPECTED_COUNT:
        raise SystemExit('条目数为 %d，预期 %d' % (len(en.entries), EXPECTED_COUNT))
    matched, collisions = match_keys(en, collect_candidates(archive))
    if collisions:
        raise SystemExit('反查出现哈希碰撞：%r' % collisions[:5])

    rows = []
    for index, (en_entry, ru_entry) in enumerate(zip(en.entries, ru.entries)):
        en_text, ru_text = en.text(en_entry), ru.text(ru_entry)
        rows.append({
            'index': index,
            'key_hash': en_entry.key,
            'matched_key': matched[index][0] if index in matched else None,
            'en': en_text,
            'ru': ru_text,
            'placeholders': placeholders(en_text or ru_text),
        })
    with open(pck_path, 'rb') as f:
        pck_md5 = hashlib.md5(f.read()).hexdigest()
    return {
        'meta': {
            'source_pck': os.path.basename(pck_path),
            'source_pck_md5': pck_md5,
            'tables': [EN_PATH, RU_PATH],
            'hash_table_size': len(en.hash_table),
            'count': len(rows),
            'fields': {
                'index': '按 hash_table → bucket 遍历的序号，英/俄两表同构，可作主键',
                'key_hash': '桶内存储的 key，即 hash(func, matched_key)，无符号 32 位',
                'matched_key': '由明文资源反查出的 key 原文；反查不到为 null',
                'en': '英文原文',
                'ru': '俄文原文',
                'placeholders': '译文中须原样保留的占位符',
            },
        },
        'entries': rows,
    }, matched


def main(argv=None):
    parser = argparse.ArgumentParser(description='提取英/俄双语对照为 data/loc_source.json')
    parser.add_argument('--pck', default=pt.DEFAULT_PCK, help='游戏包路径（默认：%(default)s）')
    parser.add_argument('--out', default=os.path.join(ROOT, 'data', 'loc_source.json'))
    args = parser.parse_args(argv)
    try:
        archive = pt.PckArchive.load(args.pck)
        result, matched = extract(archive, args.pck)
    except (pt.PckError, ot.FormatError, OSError) as e:
        print('错误: %s' % e)
        return 1
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
        f.write('\n')

    rows = result['entries']
    unmatched = [row['index'] for row in rows if row['matched_key'] is None]
    mismatched = sum(placeholders(row['en']) != placeholders(row['ru']) for row in rows)
    sources = collections.Counter(os.path.splitext(path)[1] for _, path in matched.values())
    print('输出      : %s' % args.out)
    print('条目数    : %d（预期 %d）' % (len(rows), EXPECTED_COUNT))
    print('key 反查  : 命中 %d，未命中 %d，来源 %s' % (
        len(matched), len(unmatched), ', '.join('%s×%d' % item for item in sorted(sources.items()))))
    print('空译文    : en %d 条，ru %d 条' % (sum(not row['en'] for row in rows), sum(not row['ru'] for row in rows)))
    print('英俄相同  : %d 条' % sum(row['en'] == row['ru'] for row in rows))
    print('占位符    : 含占位符 %d 条，英俄占位符不一致 %d 条' % (sum(bool(row['placeholders']) for row in rows), mismatched))
    key_like = sum(bool(re.fullmatch(r'[A-Z0-9_]+', row['matched_key'])) for row in rows if row['matched_key'])
    print('key 形态  : 全大写标识符 %d，其他（含空白/标点/非 ASCII）%d' % (
        key_like, len(matched) - key_like))
    if unmatched:
        print('未命中样例: ' + ' | '.join(repr(rows[index]['en'])[:40] for index in unmatched[:6]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
