# -*- coding: utf-8 -*-
"""生成中文冒烟测试表，交给 Godot 4.6 headless 加载并逐条断言 get_message() 返回精确中文。

全量 892 条都改写成中文（含空串、4 字节表情、长文本、占位符等边界用例），其中三个指定 key 用真实译文：
TUTORIAL_BATTLE1_TITLE、MARK_GOLD_CURSE_NAME、ID_LANG。

Godot 侧共运行四轮，每轮单独加载一张表（四张表 UID 相同，不能放在同一次运行里）::

    1. 原版英文表回归：确认测试环境有效，不是假阳性
    2. 中文冒烟表（locale=en）：按 key 查询 + 按遍历顺序全量比对
    3. 中文冒烟表（locale=en_orig）：Godot 4.6 会把 en_orig 标准化为 en
    4. 中文冒烟表（locale=en_US）：自定义 locale 能原样保留的样例

判定通过的必要条件：四轮退出码均为 0、断言 100% 通过、Godot 输出中没有任何 ERROR / WARNING。

用法::

    python scripts/verify_translation.py [--pck PATH] [--godot PATH] [--keep]
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build_translation as bt  # noqa: E402
import godot_runner as gr  # noqa: E402
import optimized_translation as ot  # noqa: E402
import pck_tool as pt  # noqa: E402
import extract_loc as el  # noqa: E402

ROOT = pt.ROOT
DEFAULT_GODOT = gr.DEFAULT_GODOT
PROJECT_DIR = os.path.join(ROOT, 'tmp', 'verify_project')
RUN_TIMEOUT = 120

# 指定 key 的真实中文译文
SMOKE_TRANSLATIONS = {
    'TUTORIAL_BATTLE1_TITLE': '玩转骨牌',
    'MARK_GOLD_CURSE_NAME': '贪婪诅咒',
    'ID_LANG': '语言',
}
# 其余条目的边界用例：{index: 译文}
EDGE_CASES = {
    1: '',  # 空串
    2: '四字节表情😀',  # UTF-8 4 字节字符
    4: '汉' * 300,  # 900 字节，超过单条原样串 255 字节上限
    6: '第一行\n第二行\t带制表符 "引号" \\反斜杠',
    8: '恢复 %d 点生命，获得 %s，{health}，[img]res://icons/heal.png[/img]',
    10: '不换行空格\u00a0与\u2060word joiner',  # 原文里出现过的特殊空白
    12: '  首尾空白  ',
}
ABSENT_KEY = '__NO_SUCH_KEY_ZH_PATCH__'

PROJECT_FILE = '''config_version=5

[application]

config/name="verify_translation"
config/features=PackedStringArray("4.6", "GL Compatibility")

[rendering]

renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
'''

CHECK_SCRIPT = r'''extends SceneTree

var checks := 0
var fails := 0
var silent := false

func expect(actual, wanted, label):
	checks += 1
	if actual != wanted:
		fails += 1
		if fails <= 10 and not silent:
			print("FAIL ", label, ": got ", JSON.stringify(str(actual)).left(160), " want ", JSON.stringify(str(wanted)).left(160))

func _init():
	# 自检：断言逻辑必须真的会判不相等，否则后面的通过可能是假阳性
	silent = true
	expect("a", "b", "sanity")
	silent = false
	if fails != 1:
		print("SANITY_BROKEN")
		quit(3)
		return
	fails = 0
	checks = 0

	var spec = JSON.parse_string(FileAccess.get_file_as_string("res://expected.json"))
	if typeof(spec) != TYPE_DICTIONARY:
		print("BAD_SPEC")
		quit(3)
		return
	var t: Translation = load(spec["resource"])
	expect(t.get_class(), "OptimizedTranslation", "class")
	expect(t.get_locale(), spec["locale"], "locale")
	var by_key: Dictionary = spec["by_key"]
	for key in by_key:
		expect(String(t.get_message(key)), String(by_key[key]), "key " + str(key))
	for key in spec["absent"]:
		expect(String(t.get_message(key)), "", "absent " + str(key))
	if spec.has("in_order"):
		var msgs: Array = t.get_translated_message_list()
		expect(msgs.size(), (spec["in_order"] as Array).size(), "message count")
		for i in mini(msgs.size(), (spec["in_order"] as Array).size()):
			expect(msgs[i], spec["in_order"][i], "order#%d" % i)
	for key in spec["show"]:
		print("SHOW ", key, " -> ", t.get_message(key))
	print("VERIFY_RESULT ok=%d fail=%d" % [checks - fails, fails])
	quit(1 if fails > 0 else 0)
'''

GODOT_NOISE = re.compile(r'^\s*(SCRIPT ERROR|ERROR|WARNING)\b|Parse Error|GDScript backtrace|^\s+at:\s', re.M)


def smoke_texts(base, matched):
    """892 条全部改成中文；返回 (译文列表, {index: 用例说明})。"""
    protected = {base.lookup(key).index for key in SMOKE_TRANSLATIONS}
    if protected & set(EDGE_CASES):
        raise SystemExit('边界用例与指定 key 的条目冲突：%s' % sorted(protected & set(EDGE_CASES)))
    texts, cases = [], {}
    for entry in base.entries:
        if entry.index in EDGE_CASES:
            text = EDGE_CASES[entry.index]
            cases[entry.index] = '边界用例'
        elif matched.get(entry.index, (None,))[0] in SMOKE_TRANSLATIONS:
            text = SMOKE_TRANSLATIONS[matched[entry.index][0]]
            cases[entry.index] = '指定 key'
        else:
            text = '【中%03d】%s' % (entry.index, base.text(entry))
        texts.append(text)
    return texts, cases


def check_structure(base, rebuilt, texts):
    """Python 侧的结构断言：头部、hash_table、桶结构与 key 哈希全部保留。"""
    problems = []
    head_end = base.prop_count_offset + 4
    if rebuilt.data[:head_end] != base.data[:head_end]:
        problems.append('RSRC 头部与原表不一致')
    if rebuilt.hash_table != base.hash_table:
        problems.append('hash_table 与原表不一致')

    def skeleton(translation):
        rows = []
        for entry in translation.entries:
            if entry.elem_index == entry.bucket_index + 2:  # 桶首元素
                rows.append((translation.bucket_table[entry.bucket_index], entry.func))
            rows.append(entry.key)
        return rows

    if skeleton(rebuilt) != skeleton(base):
        problems.append('桶结构或 key 哈希值与原表不一致')
    for entry, text in zip(rebuilt.entries, texts):
        raw = text.encode('utf-8') + b'\0'
        if entry.comp_size != entry.uncomp_size:
            problems.append('第 %d 条不是明文' % entry.index)
        elif rebuilt.strings[entry.str_offset:entry.str_offset + len(raw)] != raw:
            problems.append('第 %d 条 strings 内容不符' % entry.index)
    if rebuilt.tail != base.tail:
        problems.append('文件尾魔数不一致')
    return problems


def run_godot(godot, label):
    """运行一轮；返回 (退出码, 断言通过数, 断言失败数, Godot 报错行, 输出文本)。超时视为退出码 -1。"""
    process = subprocess.Popen([godot, '--headless', '--path', PROJECT_DIR, '-s', 'check.gd', '--quit-after', '5'],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        raw, _ = process.communicate(timeout=RUN_TIMEOUT)
    except subprocess.TimeoutExpired:
        kill_tree(process)
        return -1, 0, 0, ['Godot 超过 %d 秒未退出' % RUN_TIMEOUT], ''
    output = raw.decode('utf-8', errors='replace')
    result = re.search(r'^VERIFY_RESULT ok=(\d+) fail=(\d+)', output, re.M)
    noise = [line for line in output.splitlines() if GODOT_NOISE.search(line)]
    return process.returncode, int(result.group(1)) if result else 0, int(result.group(2)) if result else 0, noise, output


def kill_tree(process):
    if os.name == 'nt':  # 控制台版 Godot 会再拉起真正的引擎进程，需要整棵进程树结束
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True)
    else:
        process.kill()


def write_spec(name, resource, locale, by_key, in_order=None, show=()):
    spec = {'resource': resource, 'locale': locale, 'by_key': by_key, 'absent': [ABSENT_KEY], 'show': list(show)}
    if in_order is not None:
        spec['in_order'] = in_order
    with open(os.path.join(PROJECT_DIR, name), 'w', encoding='utf-8', newline='\n') as f:
        json.dump(spec, f, ensure_ascii=False)


def verify(pck_path, godot):
    version = subprocess.run([godot, '--version'], capture_output=True, timeout=RUN_TIMEOUT).stdout.decode(errors='replace').strip()
    if not version.startswith('4.6.'):
        print('错误: 需要 Godot 4.6，实际为 %s' % version)
        return 1
    print('Godot     : %s（%s）' % (godot, version))

    archive = pt.PckArchive.load(pck_path)
    base = ot.OptimizedTranslation(archive.read(el.EN_PATH))
    matched, collisions = el.match_keys(base, el.collect_candidates(archive))
    if collisions:
        print('错误: key 反查出现哈希碰撞：%r' % collisions[:3])
        return 1
    texts, cases = smoke_texts(base, matched)
    zh, warnings = bt.build(base, texts, locale='en')
    zh_enorig, _ = bt.build(base, texts, locale='en_orig')
    zh_enus, _ = bt.build(base, texts, locale='en_US')
    if any(entry.index not in EDGE_CASES for entry, _, _ in warnings):
        print('警告: 有非边界用例的译文与原文占位符不一致')
    problems = check_structure(base, ot.OptimizedTranslation(zh), texts)
    for built, wanted in ((ot.OptimizedTranslation(zh_enorig), 'en_orig'), (ot.OptimizedTranslation(zh_enus), 'en_US')):
        if built.locale != wanted or not ot.same_layout(built, base):
            problems.append('locale=%s 的表结构或 locale 不符' % wanted)
    print('冒烟表    : %d 条全部改写（指定 key %d 条，边界用例 %d 条；占位符与原文不同的是 %d 条边界用例）' % (
        len(texts), sum(c == '指定 key' for c in cases.values()), len(EDGE_CASES), len(warnings)))
    print('结构断言  : RSRC 头部 / hash_table / 桶结构 / key 哈希值 %s' % ('全部保留' if not problems else '不一致'))
    for problem in problems:
        print('  结构断言失败: %s' % problem)

    shutil.rmtree(PROJECT_DIR, ignore_errors=True)
    os.makedirs(PROJECT_DIR)
    with open(os.path.join(PROJECT_DIR, 'project.godot'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(PROJECT_FILE)
    with open(os.path.join(PROJECT_DIR, 'check.gd'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(CHECK_SCRIPT)

    passed_all = not problems

    def stage(label, data, locale, by_key, in_order=None, show=()):
        nonlocal passed_all
        with open(os.path.join(PROJECT_DIR, 'under_test.translation'), 'wb') as f:
            f.write(data)
        write_spec('expected.json', 'res://under_test.translation', locale, by_key, in_order, show)
        code, ok, failed, noise, output = run_godot(godot, label)
        stage_ok = code == 0 and failed == 0 and not noise and ok > 0
        passed_all = passed_all and stage_ok
        print('%s %-30s 断言 %d 通过 / %d 失败，退出码 %d，Godot 报错 %d 条' % (
            '通过' if stage_ok else '失败', label, ok, failed, code, len(noise)))
        for line in noise:
            print('    ' + line)
        for line in output.splitlines():
            if line.startswith(('SHOW ', 'FAIL ')):
                print('    ' + line)
        if not stage_ok:
            print(output.rstrip())  # 失败时保留完整输出便于排查

    original_keys = {key: base.text(base.lookup(key)) for key in SMOKE_TRANSLATIONS}
    smoke_keys = {matched[entry.index][0]: text for entry, text in zip(base.entries, texts) if entry.index in matched}
    named = {matched[base.lookup(key).index][0]: text for key, text in SMOKE_TRANSLATIONS.items()}
    stage('1/4 原版英文表回归', base.data, 'en', original_keys, [base.text(entry) for entry in base.entries])
    stage('2/4 中文冒烟表 locale=en', zh, 'en', smoke_keys, texts, SMOKE_TRANSLATIONS)
    # Godot 的 Translation::set_locale() 会经 standardize_locale() 丢弃 locale 的 variant 段，
    # 所以写进二进制的 "en_orig" 被 Godot 4.6 读成 "en"（与中文表同 locale）。
    stage('3/4 中文冒烟表 locale=en_orig', zh_enorig, 'en', named, None, ['ID_LANG'])
    stage('4/4 中文冒烟表 locale=en_US', zh_enus, 'en_US', named, None, ['ID_LANG'])
    print('locale 说明: 二进制内写入的是 en_orig / en_US；Godot 4.6 把 en_orig 标准化为 en，en_US 原样保留')
    return 0 if passed_all else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description='用 Godot 4.6 headless 校验重建的中文 .translation')
    parser.add_argument('--pck', default=pt.DEFAULT_PCK, help='游戏包路径（默认：%(default)s）')
    parser.add_argument('--godot', default=DEFAULT_GODOT, help='Godot 4.6 控制台可执行文件（默认：%(default)s）')
    parser.add_argument('--keep', action='store_true', help='结束后保留临时工程 tmp/verify_project')
    args = parser.parse_args(argv)
    try:
        if not os.path.isfile(args.godot):
            print('错误: 找不到 Godot：%s' % args.godot)
            return 1
        try:
            code = verify(args.pck, args.godot)
        finally:
            if not args.keep:
                shutil.rmtree(PROJECT_DIR, ignore_errors=True)
        print('verify_translation %s' % ('通过：Godot 4.6 headless 加载并校验中文词条 100% 通过' if code == 0 else '失败'))
        return code
    except (pt.PckError, ot.FormatError, ValueError, OSError, subprocess.TimeoutExpired) as e:
        print('错误: %s' % e)
        return 1


if __name__ == '__main__':
    sys.exit(main())
