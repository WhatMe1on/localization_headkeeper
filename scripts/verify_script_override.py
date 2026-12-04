# -*- coding: utf-8 -*-
"""校验「明文 GDScript 覆盖原版 .gdc」的打包方案，以及 text_formatter.gd 的中文高亮与 Alt 英文预览。

原包里的关系（Python 侧取证并打印）::

    .godot/uid_cache.bin            uid://cmg8og8huhp86  ->  res://Globals/text_formatter.gd
    project.binary                  autoload/TextFormatter = "*uid://cmg8og8huhp86"
    Globals/text_formatter.gd.remap path="res://Globals/text_formatter.gdc"

引擎加载 autoload 时先把 uid 解析成 res://Globals/text_formatter.gd，再查找同路径的 .remap：有就改指向
.gdc，没有就直接加载这个路径上的文件。所以确定方案是打包时删除 Globals/text_formatter.gdc 与
Globals/text_formatter.gd.remap，再放入 overrides/Globals/text_formatter.gd；uid_cache.bin 不用改。

Godot 4.6 不支持 PCK 格式版本 4（4.7 的新格式），无法用 --main-pack 挂载游戏包，所以把原包的
uid_cache.bin 与相关文件按包内相对路径放进临时工程，并用与 project.binary 相同的写法
（autoload/TextFormatter="*uid://cmg8og8huhp86"）让引擎真实地实例化 autoload。Godot 侧依次运行：

    布局 A   删除 .gdc / .gd.remap，放入明文 .gd（确定方案，完整场景）
    残留启动 布局 A + 存档里的 locale 是 en_US（模拟按住 Alt 时退出游戏）
    布局 B   保留 .gd.remap 但改指 .gd（备选方案，加载层与冒烟）
    布局 C   明文 .gd 与原版 .gd.remap / .gdc 并存（反例：这样加载到的仍是 .gdc）

布局 A 的完整场景：

1. 中文态 en：tr() 返回中文，format_description 给中文关键词加 [color=#FFAA00]
2. Alt 按下：切到 en_US，tr() 返回原版英文，英文关键词加色，locale_changed 信号触发
3. Alt 松开 / NOTIFICATION_APPLICATION_FOCUS_OUT 失焦 / _process 轮询：切回 en 并触发信号
4. 俄语态 ru：按 Alt 不被切换；预览期间玩家改语言不被覆盖
5. 与原版 .gdc 对照：5 个函数的签名与函数体文本一致，在英文词表与俄文词表上的行为逐样本一致；
   全程没有调用 Global.save_settings()

判定通过的必要条件：Python 侧断言全部成立、各轮 Godot 退出码 0、断言 100% 通过、零 ERROR / WARNING。

用法::

    python scripts/verify_script_override.py [--pck PATH] [--godot PATH] [--keep]
"""
import argparse
import os
import re
import shutil
import struct
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build_translation as bt  # noqa: E402
import extract_loc as el  # noqa: E402
import gdc_tool as gt  # noqa: E402
import godot_runner as gr  # noqa: E402
import optimized_translation as ot  # noqa: E402
import pck_tool as pt  # noqa: E402

ROOT = pt.ROOT
OVERRIDES_DIR = os.path.join(ROOT, 'overrides')
PROJECT_DIR = os.path.join(ROOT, 'tmp', 'verify_override_project')

SCRIPT_PATH = 'Globals/text_formatter.gd'
GDC_PATH = 'Globals/text_formatter.gdc'
REMAP_PATH = 'Globals/text_formatter.gd.remap'
UID_CACHE_PATH = '.godot/uid_cache.bin'
AUTOLOAD = 'autoload/TextFormatter'
UID = 'uid://cmg8og8huhp86'
LOCAL_SCRIPT = os.path.join(OVERRIDES_DIR, 'Globals', 'text_formatter.gd')
ENGLISH_TABLE = os.path.join(OVERRIDES_DIR, 'translation', 'loc.en_orig.translation')

PUBLIC_METHODS = ('format_description', 'highlight_number', 'highlight_keywords', 'insert_colored_value')
KEYWORDS_ZH = ('石化', '淬炼', '骨甲', '狂怒', '虚弱', '荆棘', '腐化', '易伤', '再生', '抽牌',
               '暴击', '暴怒', '笨拙', '巨口', '创伤', '蜂巢', '蜜蜂')
SPECIAL_ZH = ('攻击', '防御', '技能', '能力')
ZH_TITLE = '玩转骨牌'
ZH_LANG = '语言'
EN_TITLE = 'Playing a Domino'
RU_TITLE = 'Разыгрывание'

PROJECT_FILE = '''config_version=5

[application]

config/name="hk_verify_override"
config/features=PackedStringArray("4.6", "GL Compatibility")

[autoload]

Global="*res://fake_global.gd"
Signals="*res://fake_signals.gd"
TextFormatter="*__UID__"

[internationalization]

locale/translations=PackedStringArray("res://translation/loc.en.translation", "res://translation/loc.ru.translation")

[rendering]

renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
'''

# 只模拟 Global 里与语言有关的部分：记录 save_settings() 的调用次数，存档里残留 locale 时在启动时设置。
FAKE_GLOBAL = '''extends Node

var saves := 0

func _ready() -> void:
	if FileAccess.file_exists("res://stale_locale.txt"):
		TranslationServer.set_locale(FileAccess.get_file_as_string("res://stale_locale.txt").strip_edges())

func save_settings() -> void:
	saves += 1
'''

FAKE_SIGNALS = '''extends Node

signal locale_changed
var count := 0

func _ready() -> void:
	locale_changed.connect(func(): count += 1)
'''

CHECK_BODY = '''
const MODE := "__MODE__"
const UID := "uid://cmg8og8huhp86"
const SCRIPT_PATH := "res://Globals/text_formatter.gd"
const EN_SAMPLES := [
	"Gain Bone Armor and apply Vulnerable 2",
	"Bees! A Bee stings; the Hive is full",
	"Petrification, Tempering, Corruption, Weak, Thorns, Regen, Draw, Crit, Wrath, Clumsiness, Maw, Wounds",
	"Attack 3 / Defense 2 / Skill 1 / Power 5",
	"[img]res://x.png[/img] Fury [img]res://y.png[/img] Bee",
	"[color=green]Bone Armor[/color] and [color=red]Fury[/color]",
	"Deal %s damage and gain Thorns",
	"already [color=#FFAA00]Fury[/color] here",
	"no keywords at all",
	"Beehive",
	"",
]
const RU_SAMPLES := [
	"Окаменение и Закалка, Костяная броня",
	"Ярость, Ярости, Слабость, Слабости, Шипы, Шипов",
	"Скверна, Скверны, Уязвимость, Уязвимости, Регенерация, Добор",
	"Крит, Неистовство, Неповоротливость, Пасть, Раны, Улей, Пчелы, Пчела",
	"Атаки 3, Защиты 2, Навыков 1, Талантов 5",
	"[img]res://x.png[/img] Ярость [img]res://y.png[/img] Улей",
	"[color=green]Шипы[/color] и [color=red]Раны[/color]",
	"Нанесите %s урона и получите Шипы",
	"",
]
const FORMAT_SAMPLES := [
	"Deal %s damage and gain Thorns",
	"%s Fury",
	"Bone Armor %s",
	"[img]res://x.png[/img] %s Bee",
	"Нанесите %s урона и получите Шипы",
	"Шипы %s",
]
const KEYWORDS_ZH := __KEYWORDS_ZH__
const SPECIAL_ZH := __SPECIAL_ZH__

var _tf: Node
var _signals: Node
var _original: Node

func _init():
	process_frame.connect(_run, CONNECT_ONE_SHOT)

func key(pressed: bool, echo: bool = false) -> void:
	var ev := InputEventKey.new()
	ev.keycode = KEY_ALT
	ev.pressed = pressed
	ev.echo = echo
	Input.parse_input_event(ev)

func expect_locale(wanted: String, active: bool, label: String) -> void:
	expect(TranslationServer.get_locale(), wanted, label + " locale")
	expect(_tf._alt_preview_active, active, label + " _alt_preview_active")

func check_methods(label: String) -> void:
	for method in ["format_description", "highlight_number", "highlight_keywords", "insert_colored_value"]:
		expect_true(_tf.has_method(method), label + " 方法 " + method)

func load_layer() -> void:
	_signals = get_root().get_node_or_null("Signals")
	expect(_signals != null, true, "autoload Signals 已加载")
	_tf = get_root().get_node_or_null("TextFormatter")
	expect(_tf != null, true, "autoload TextFormatter 已加载")
	if _tf == null:
		return
	var script: GDScript = _tf.get_script()
	var plaintext: bool = "ALT_PREVIEW_LOCALE" in script.get_script_constant_map()
	expect(script.get_global_name(), "GameTextFormatter", "类名")
	expect(script.resource_path, SCRIPT_PATH, "脚本路径")
	if MODE == "control":
		expect(plaintext, false, "明文与原版 .remap 并存时加载到的仍是 .gdc")
		expect(FileAccess.file_exists("res://Globals/text_formatter.gdc"), true, "布局 C 含 .gdc")
		return
	expect(plaintext, true, "加载到的是明文覆盖")
	check_methods("明文脚本")
	expect(ResourceLoader.load(UID).resource_path, SCRIPT_PATH, "按 uid:// 加载")
	expect(ProjectSettings.get_setting("autoload/TextFormatter"), "*" + UID, "autoload 设置")
	expect(ResourceUID.get_id_path(ResourceUID.text_to_id(UID)), SCRIPT_PATH, "uid_cache 解析")
	expect(FileAccess.file_exists("res://Globals/text_formatter.gdc"), false, "布局中不含 .gdc")
	expect(_tf._english_ready, true, "原版英文表已注册")
	if MODE == "stale":
		expect(TranslationServer.get_locale(), "en", "存档残留 en_US 时启动后复位")
		expect(_tf._alt_preview_active, false, "启动时不处于预览态")
		expect(tr("TUTORIAL_BATTLE1_TITLE"), "__ZH_TITLE__", "残留启动后显示中文")
		return
	if MODE == "quick":
		TranslationServer.set_locale("en")
		expect(tr("TUTORIAL_BATTLE1_TITLE"), "__ZH_TITLE__", "备选方案中文态")
		key(true)
		await process_frame
		expect_locale("en_US", true, "备选方案 Alt 按下")
		key(false)
		await process_frame
		expect_locale("en", false, "备选方案 Alt 松开")

func tables() -> void:
	_original = load("res://original/text_formatter.gdc").new()
	expect(_original != null, true, "原版 .gdc 对照可加载")
	if _original == null:
		return
	var script: GDScript = _tf.get_script()
	expect(script.KEYWORD_COLOR, _original.KEYWORD_COLOR, "KEYWORD_COLOR")
	expect(script.KEYWORD_COLOR, "#FFAA00", "KEYWORD_COLOR 的值")
	expect(script.SPECIAL_COLORS["en_US"], _original.SPECIAL_COLORS["en"], "SPECIAL_COLORS 的原版英文槽位")
	expect(script.KEYWORDS["en_US"], _original.KEYWORDS["en"], "KEYWORDS 的原版英文槽位")
	expect(script.SPECIAL_COLORS["ru"], _original.SPECIAL_COLORS["ru"], "SPECIAL_COLORS 的俄文槽位")
	expect(script.KEYWORDS["ru"], _original.KEYWORDS["ru"], "KEYWORDS 的俄文槽位")
	expect(script.SPECIAL_COLORS.has("en_US"), true, "补丁版有 en_US 槽位")
	expect(script.KEYWORDS.has("en_US"), true, "补丁版 KEYWORDS 有 en_US 槽位")
	var chinese: Array = script.KEYWORDS["en"]
	expect(chinese.size(), KEYWORDS_ZH.size(), "中文关键词数量")
	for word in KEYWORDS_ZH:
		expect_true(word in chinese, "中文关键词 " + word)
	for i in range(1, chinese.size()):
		expect_true(chinese[i - 1].length() >= chinese[i].length(), "中文关键词按词长降序 @%d" % i)
	expect(script.SPECIAL_COLORS["en"].size(), SPECIAL_ZH.size(), "中文分类词数量")
	for word in SPECIAL_ZH:
		expect_true(script.SPECIAL_COLORS["en"].has(word), "中文分类词 " + word)
	for method in ["format_description", "highlight_number", "highlight_keywords", "insert_colored_value", "_replace_safely"]:
		expect_true(_original.has_method(method), "原版方法 " + method)

func equivalence() -> void:
	# 俄文词表：两边都在 ru 槽位，直接比较
	TranslationServer.set_locale("ru")
	for s in RU_SAMPLES:
		expect(_tf.highlight_keywords(s), _original.highlight_keywords(s), "ru highlight_keywords " + s.left(24))
		expect(_tf.format_description(s, 5, 3), _original.format_description(s, 5, 3), "ru format_description " + s.left(24))
	# 英文词表：原版在 en 槽位，补丁版在 en_US 槽位。先在原版的 locale 下取期望值，再切到补丁版的 locale 比较
	for s in EN_SAMPLES:
		TranslationServer.set_locale("en")
		var wanted: String = _original.highlight_keywords(s)
		var wanted_desc: String = _original.format_description(s, 5, 3)
		TranslationServer.set_locale("en_US")
		expect(_tf.highlight_keywords(s), wanted, "en highlight_keywords " + s.left(24))
		expect(_tf.format_description(s, 5, 3), wanted_desc, "en format_description " + s.left(24))
	# insert_colored_value 会无条件执行 text % [数值]，样本必须都带一个 %s
	for s in FORMAT_SAMPLES:
		var russian: bool = s.unicode_at(0) > 0x7F
		TranslationServer.set_locale("ru" if russian else "en")
		var wanted_insert: String = _original.insert_colored_value(s, 5, 3)
		TranslationServer.set_locale("ru" if russian else "en_US")
		expect(_tf.insert_colored_value(s, 5, 3), wanted_insert, "insert_colored_value " + s.left(24))
	for pair in [[15, 10], [3, 5], [5, 5], [0, -1], [-4, -4]]:
		expect(_tf.highlight_number(pair[0], pair[1]), _original.highlight_number(pair[0], pair[1]), "highlight_number %d/%d" % pair)
	TranslationServer.set_locale("en_US")
	expect(_tf.highlight_keywords("Gain Bone Armor"), "Gain [color=#FFAA00]Bone Armor[/color]", "英文高亮")
	_original.free()  # 对照节点不在场景树里，需要手动释放
	_original = null

func chinese() -> void:
	TranslationServer.set_locale("en")
	expect(TranslationServer.get_locale(), "en", "中文态 locale")
	expect(tr("TUTORIAL_BATTLE1_TITLE"), "__ZH_TITLE__", "中文态 tr")
	expect(tr("ID_LANG"), "__ZH_LANG__", "中文态 tr ID_LANG")
	expect(_tf.format_description("获得 %s 层骨甲", 15, 10), "[center]获得 [color=green]15[/color] 层[color=#FFAA00]骨甲[/color][/center]", "中文 format_description 带数值")
	expect(_tf.format_description("骨甲", -1, -1), "[center][color=#FFAA00]骨甲[/color][/center]", "中文 format_description")
	expect(_tf.highlight_keywords("获得 3 层骨甲，施加 2 层易伤与腐化"), "获得 3 层[color=#FFAA00]骨甲[/color]，施加 2 层[color=#FFAA00]易伤[/color]与[color=#FFAA00]腐化[/color]", "中文关键词高亮")
	expect(_tf.highlight_keywords("攻击 +2，防御 +1，技能，能力"), "[color=#FF5555]攻击[/color] +2，[color=#5599FF]防御[/color] +1，[color=#55FF55]技能[/color]，[color=#AA55FF]能力[/color]", "中文分类词高亮")
	for word in KEYWORDS_ZH:
		expect(_tf.highlight_keywords(word), "[color=#FFAA00]" + word + "[/color]", "中文关键词单独高亮 " + word)
	expect(_tf.highlight_number(15, 10), "[color=green]15[/color]", "highlight_number 大于基准")
	expect(_tf.highlight_number(3, 5), "[color=red]3[/color]", "highlight_number 小于基准")
	expect(_tf.highlight_number(5, 5), "5", "highlight_number 等于基准")
	expect(_tf.insert_colored_value("恢复 %s 点生命并获得再生", 3, 5), "恢复 [color=red]3[/color] 点生命并获得[color=#FFAA00]再生[/color]", "中文 insert_colored_value")
	expect(_tf.highlight_keywords("[img]res://骨甲.png[/img]骨甲"), "[img]res://骨甲.png[/img][color=#FFAA00]骨甲[/color]", "[img] 内不高亮")
	expect(_tf.highlight_keywords("[color=red]骨甲[/color] 骨甲"), "[color=red]骨甲[/color] [color=#FFAA00]骨甲[/color]", "已着色的词不重复包裹")

func alt_preview() -> void:
	var base: int = _signals.count
	key(true)
	await process_frame
	expect_locale("en_US", true, "Alt 按下")
	expect(_signals.count, base + 1, "Alt 按下触发 locale_changed")
	expect(tr("TUTORIAL_BATTLE1_TITLE"), "__EN_TITLE__", "Alt 按下 tr 为原版英文")
	expect(_tf.format_description("Gain Bone Armor and apply Vulnerable 2"), "[center]Gain [color=#FFAA00]Bone Armor[/color] and apply [color=#FFAA00]Vulnerable[/color] 2[/center]", "Alt 按下英文关键词加色")
	key(false)
	await process_frame
	expect_locale("en", false, "Alt 松开")
	expect(_signals.count, base + 2, "Alt 松开触发 locale_changed")
	expect(tr("TUTORIAL_BATTLE1_TITLE"), "__ZH_TITLE__", "Alt 松开 tr 为中文")
	key(true, true)
	await process_frame
	expect_locale("en", false, "echo 事件不触发切换")
	expect(_signals.count, base + 2, "echo 事件不触发信号")
	key(false, true)
	await process_frame
	key(true)
	await process_frame
	get_root().propagate_notification(NOTIFICATION_APPLICATION_FOCUS_OUT)
	await process_frame
	expect_locale("en", false, "失焦")
	expect(_signals.count, base + 4, "失焦触发 locale_changed")
	# 收不到松开事件（如 Alt+Tab）时，由 _process 按 Input 的按键状态兜底
	key(true)
	await process_frame
	_tf.set_process_input(false)
	key(false)
	await process_frame
	print("SHOW 轮询兜底中间态 locale=", TranslationServer.get_locale(), " active=", _tf._alt_preview_active)
	_tf.set_process_input(true)
	await process_frame
	await process_frame
	expect_locale("en", false, "_process 轮询")
	expect(_signals.count, base + 6, "_process 轮询触发 locale_changed")
	expect_true(Input.is_key_pressed(KEY_ALT) == false, "Alt 已松开")
	key(false)
	await process_frame
	expect_locale("en", false, "多余的松开事件")
	expect(_signals.count, base + 6, "多余的松开事件不触发信号")

func russian() -> void:
	TranslationServer.set_locale("ru")
	expect(tr("TUTORIAL_BATTLE1_TITLE"), "__RU_TITLE__", "俄语态 tr")
	var base: int = _signals.count
	key(true)
	await process_frame
	expect_locale("ru", false, "俄语态 Alt 按下")
	key(false)
	await process_frame
	expect_locale("ru", false, "俄语态 Alt 松开")
	expect(_signals.count, base, "俄语态不触发 locale_changed")
	# 预览期间玩家在设置里改了语言：松开 Alt 时不要覆盖玩家的选择
	TranslationServer.set_locale("en")
	key(true)
	await process_frame
	expect_locale("en_US", true, "改语言前处于预览态")
	TranslationServer.set_locale("ru")
	key(false)
	await process_frame
	expect_locale("ru", false, "预览期间改语言后保留玩家选择")

func _run() -> void:
	if not _sanity():
		return
	await load_layer()
	if fails == 0 and MODE == "full":
		tables()
		if fails == 0 and _original != null:
			equivalence()
			chinese()
			await alt_preview()
			russian()
			expect(get_root().get_node("Global").saves, 0, "Global.save_settings() 的调用次数")
			print("SHOW locale_changed 触发次数=", _signals.count, " save_settings 调用次数=", get_root().get_node("Global").saves)
	if _original != null:
		_original.free()
	finish()
'''

STALE_MARKER = 'stale_locale.txt'


def uid_text(uid):
    """ResourceUID::id_to_text()：34 进制，字符集 a-y 与 0-8。"""
    if uid < 0:
        return 'uid://<invalid>'
    text = ''
    while uid:
        digit = uid % 34
        text += chr(ord('a') + digit) if digit < 25 else chr(ord('0') + digit - 25)
        uid //= 34
    return 'uid://' + text[::-1]


def read_uid_cache(data):
    """uid_cache.bin：u32 magic 0x7FD，随后直到文件尾都是 [i64 id][u32 长度][路径]。"""
    if data[:4] != b'\xfd\x07\x00\x00':
        raise pt.PckError('uid_cache.bin 的 magic 不符：%s' % data[:4].hex())
    entries = {}
    pos = 4
    while pos < len(data):
        uid, length = struct.unpack_from('<qI', data, pos)
        pos += 12
        if pos + length > len(data):
            raise pt.PckError('uid_cache.bin 在偏移 %d 处截断' % pos)
        entries[data[pos:pos + length].decode('utf-8')] = uid
        pos += length
    return entries


def remap_target(data):
    match = re.search(r'^path="([^"]+)"', data.decode('utf-8'), re.M)
    return match.group(1) if match else None


UNSUPPORTED = object()


def _decode_setting(blob):
    """project.binary 的值 blob：encode_variant 编码，即 u32 头（低 16 位是 Variant::Type，高位是标志）+ 载荷。

    只解码 NIL / BOOL / INT / FLOAT / STRING / PackedStringArray，autoload/* 与 display/* 都在这些类型里；
    其他类型返回 UNSUPPORTED。"""
    if len(blob) < 4:
        return UNSUPPORTED
    header = struct.unpack_from('<I', blob, 0)[0]
    kind, flags = header & 0xFFFF, header >> 16
    data, pos = blob, 4
    if kind == 0:  # NIL
        return None
    if kind == 1:  # BOOL
        return bool(struct.unpack_from('<I', data, pos)[0])
    if kind == 2:  # INT
        return struct.unpack_from('<q' if flags & 1 else '<i', data, pos)[0]
    if kind == 3:  # FLOAT
        return struct.unpack_from('<f', data, pos)[0]
    if kind == 4:  # STRING：[u32 长度][含 NUL 的字节]
        length = struct.unpack_from('<I', data, pos)[0]
        pos += 4
        if pos + length > len(data):
            return UNSUPPORTED
        return data[pos:pos + length].split(b'\0', 1)[0].decode('utf-8')
    if kind == 34:  # PackedStringArray：[u32 项数]，每项同 STRING 并填充到 4 字节
        values = []
        count = struct.unpack_from('<I', data, pos)[0]
        pos += 4
        for _ in range(count):
            size = struct.unpack_from('<I', data, pos)[0]
            pos += 4 + size + (-size % 4)
            if pos > len(data):
                return UNSUPPORTED
            values.append(data[pos - size - (-size % 4):pos - (-size % 4)].split(b'\0', 1)[0].decode('utf-8'))
        return values
    return UNSUPPORTED


def read_project_settings(data):
    """读取 project.binary（ECFG）：magic、u32 条目数，随后每条是 [u32 键长][键的字节][u32 值总长][值 blob]。

    键没有类型头也没有结尾 NUL；值 blob 用 encode_variant 编码，不支持的类型记为 UNSUPPORTED。"""
    if data[:4] != b'ECFG':
        raise pt.PckError('project.binary 的 magic 不符：%r' % data[:4])
    settings = {}
    pos = 8
    for _ in range(struct.unpack_from('<I', data, 4)[0]):
        key_len = struct.unpack_from('<I', data, pos)[0]
        pos += 4
        key = data[pos:pos + key_len].decode('utf-8')
        pos += key_len
        blob_len = struct.unpack_from('<I', data, pos)[0]
        pos += 4
        settings[key] = _decode_setting(data[pos:pos + blob_len])
        pos += blob_len
    return settings


def compact(source):
    """去掉整行注释与全部空白，用于比较函数体文本（字符串字面量内的空白两边同样被去掉）。"""
    lines = [line for line in source.splitlines() if not line.lstrip().startswith('#')]
    return re.sub(r'\s+', '', '\n'.join(lines))


def functions(source):
    """按顶层 func 切分源码：{函数名: 去空白的函数文本}。"""
    result = {}
    for match in re.finditer(r'^func (\w+)\(.*?(?=^func |\Z)', source, re.S | re.M):
        result[match.group(1)] = compact(match.group(0))
    return result


def python_checks(archive):
    """取证与静态断言；返回 (问题列表, 取证信息字典)。"""
    problems = []
    facts = {}
    cache = read_uid_cache(archive.read(UID_CACHE_PATH))
    if 'res://' + SCRIPT_PATH not in cache:
        problems.append('uid_cache.bin 中没有 res://%s' % SCRIPT_PATH)
        uid = None
    else:
        uid = cache['res://' + SCRIPT_PATH]
        if uid_text(uid) != UID:
            problems.append('uid_cache.bin 把 res://%s 解析为 %s，预期 %s' % (SCRIPT_PATH, uid_text(uid), UID))
    facts['uid'] = uid_text(uid) if uid is not None else None
    facts['remap'] = remap_target(archive.read(REMAP_PATH)) if archive.has(REMAP_PATH) else None
    if facts['remap'] != 'res://' + GDC_PATH:
        problems.append('%s 指向 %r，预期 res://%s' % (REMAP_PATH, facts['remap'], GDC_PATH))
    gdc = archive.read(GDC_PATH)
    if gdc[:4] != b'GDSC':
        problems.append('%s 不是 GDSC 字节码' % GDC_PATH)
    else:
        facts['bytecode'] = struct.unpack_from('<I', gdc, 4)[0]
    facts['has_plaintext'] = archive.has(SCRIPT_PATH)
    if facts['has_plaintext']:
        problems.append('原包里已有 %s，与预期不符' % SCRIPT_PATH)
    settings = read_project_settings(archive.read('project.binary'))
    facts['autoload'] = settings.get(AUTOLOAD)
    if facts['autoload'] != '*' + UID:
        problems.append('project.binary 的 %s = %r，预期 *%s' % (AUTOLOAD, facts['autoload'], UID))

    # uid_text() 的编码是否正确：用包内 .import 文件声明的 uid 与 uid_cache 的整数 id 交叉验证
    verified = 0
    for entry in archive.entries:
        if not entry.path.endswith('.import'):
            continue
        match = re.search(rb'^uid="(uid://[a-z0-8]+)"', entry.data, re.M)
        path = 'res://' + entry.path[:-len('.import')]
        if match and path in cache and match.group(1).decode() == uid_text(cache[path]):
            verified += 1
    facts['uid_crosscheck'] = verified
    if verified < 100:
        problems.append('uid 文本编码只通过了 %d 条交叉验证' % verified)

    if not os.path.isfile(LOCAL_SCRIPT):
        problems.append('缺少 %s' % LOCAL_SCRIPT)
        return problems, facts
    with open(LOCAL_SCRIPT, 'r', encoding='utf-8') as f:
        local = f.read()
    original = gt.read_from_pck(archive, GDC_PATH).source()
    old, new = functions(original), functions(local)
    for name in old:
        if name not in new:
            problems.append('覆盖脚本缺少原版的 func %s' % name)
        elif old[name] != new[name]:
            problems.append('func %s 的签名或函数体与原版不一致' % name)
    for name in PUBLIC_METHODS:
        if name not in new:
            problems.append('覆盖脚本缺少公开方法 %s' % name)
    facts['functions'] = sorted(old)
    code = '\n'.join(line for line in local.splitlines() if not line.lstrip().startswith('#'))
    if 'save_settings' in code:
        problems.append('覆盖脚本调用了 save_settings')
    if not os.path.isfile(ENGLISH_TABLE):
        problems.append('缺少 %s，请先运行 python scripts/build_preview_translation.py' % ENGLISH_TABLE)
    else:
        table = ot.OptimizedTranslation(open(ENGLISH_TABLE, 'rb').read())
        facts['english_locale'] = table.locale
        if table.locale != 'en_US':
            problems.append('%s 的 locale 是 %r，应为 en_US' % (ENGLISH_TABLE, table.locale))
    return problems, facts


def smoke_translation(archive):
    """中文冒烟表（locale=en）：只有两个 key 用真实译文，供 tr() 断言。"""
    base = ot.OptimizedTranslation(archive.read(el.EN_PATH))
    texts = [None] * len(base.entries)
    for key, text in (('TUTORIAL_BATTLE1_TITLE', ZH_TITLE), ('ID_LANG', ZH_LANG)):
        texts[base.lookup(key).index] = text
    data, _ = bt.build(base, texts, locale='en')
    return data


def check_script(mode):
    body = CHECK_BODY
    for key, value in (('__MODE__', mode), ('__UID__', UID), ('__ZH_TITLE__', ZH_TITLE), ('__ZH_LANG__', ZH_LANG),
                       ('__EN_TITLE__', EN_TITLE), ('__RU_TITLE__', RU_TITLE),
                       ('__KEYWORDS_ZH__', str(list(KEYWORDS_ZH)).replace("'", '"')),
                       ('__SPECIAL_ZH__', str(list(SPECIAL_ZH)).replace("'", '"'))):
        body = body.replace(key, value)
    return gr.check_script(body)


def run_layout(godot, name, archive, shared, mode, extra=(), stale=False):
    """按包内相对路径布置临时工程并运行一轮。extra 是该布局特有的 {(包内路径或本地绝对路径): 内容}。"""
    directory = os.path.join(PROJECT_DIR, name)
    shutil.rmtree(directory, ignore_errors=True)

    def place(path, data):
        target = os.path.join(directory, path.replace('/', os.sep))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, 'wb') as f:
            f.write(data)

    for path, data in list(shared.items()) + list(extra.items()):
        place(path, data)
    if stale:
        place(STALE_MARKER, b'en_US\n')
    gr.write_script(directory, 'check.gd', check_script(mode))
    return gr.run(godot, directory, 'check.gd')


def verify(pck_path, godot, keep=False):
    print('Godot     : %s（%s）' % (godot, gr.check_version(godot)))
    archive = pt.PckArchive.load(pck_path, verify_md5=False)
    problems, facts = python_checks(archive)
    print('uid_cache : %s -> res://%s' % (facts['uid'], SCRIPT_PATH))
    print('project.binary: %s = %r' % (AUTOLOAD, facts['autoload']))
    print('remap     : %s -> %s' % (REMAP_PATH, facts['remap']))
    print('字节码    : %s 是 GDSC v%d，包内没有明文 .gd；uid 文本编码通过 %d 条交叉验证' % (
        GDC_PATH, facts['bytecode'], facts['uid_crosscheck']))
    print('英文原表  : %s，locale=%s' % (os.path.relpath(ENGLISH_TABLE, ROOT), facts['english_locale']))
    print('函数对比  : %s' % ('%d 个 func 的签名与函数体与原版 .gdc 还原结果一致：%s' % (len(facts['functions']), '、'.join(facts['functions']))
                              if not problems else '见下方问题'))
    for problem in problems:
        print('  静态断言失败: %s' % problem)
    if problems:
        print('verify_script_override 失败')
        return 1
    print('确定方案  : 打包时删除 %s 与 %s，放入 overrides/%s（uid_cache.bin 不用改）' % (GDC_PATH, REMAP_PATH, SCRIPT_PATH))

    with open(LOCAL_SCRIPT, 'rb') as f:
        script = f.read()
    with open(ENGLISH_TABLE, 'rb') as f:
        english = f.read()
    original_gdc = archive.read(GDC_PATH)
    original_remap = archive.read(REMAP_PATH)
    shared = {
        'project.godot': PROJECT_FILE.replace('__UID__', UID).encode('utf-8'),
        UID_CACHE_PATH: archive.read(UID_CACHE_PATH),
        'translation/loc.en.translation': smoke_translation(archive),
        'translation/loc.ru.translation': archive.read('translation/loc.ru.translation'),
        'translation/loc.en_orig.translation': english,
        'fake_global.gd': FAKE_GLOBAL.encode('utf-8'),
        'fake_signals.gd': FAKE_SIGNALS.encode('utf-8'),
        'original/text_formatter.gdc': original_gdc,
    }
    layouts = (
        ('布局 A 明文 .gd（删 .gdc/.remap）', 'full', {SCRIPT_PATH: script}, False),
        ('残留 en_US 启动复位', 'stale', {SCRIPT_PATH: script}, True),
        ('布局 B .remap 改指 .gd', 'quick', {SCRIPT_PATH: script, REMAP_PATH: b'[remap]\n\npath="res://%s"\n' % SCRIPT_PATH.encode()}, False),
        ('布局 C 明文与原版 .remap 并存', 'control', {SCRIPT_PATH: script, REMAP_PATH: original_remap, GDC_PATH: original_gdc}, False),
    )
    shutil.rmtree(PROJECT_DIR, ignore_errors=True)
    passed = True
    try:
        for index, (label, mode, extra, stale) in enumerate(layouts):
            result = run_layout(godot, '%d_%s' % (index, mode), archive, shared, mode, extra, stale)
            passed = gr.report(label, result) and passed
    finally:
        if not keep:
            shutil.rmtree(PROJECT_DIR, ignore_errors=True)
    print('verify_script_override %s' % (
        '通过：uid://cmg8og8huhp86 加载明文覆盖，中文高亮与 Alt 英文预览全部断言成立，零 ERROR/WARNING' if passed else '失败'))
    return 0 if passed else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description='校验明文 GDScript 覆盖与 text_formatter.gd 的 Alt 英文预览')
    parser.add_argument('--pck', default=pt.DEFAULT_PCK, help='游戏包路径（默认：%(default)s）')
    parser.add_argument('--godot', default=gr.DEFAULT_GODOT, help='Godot 4.6 控制台可执行文件（默认：%(default)s）')
    parser.add_argument('--keep', action='store_true', help='结束后保留临时工程 %s' % os.path.relpath(PROJECT_DIR, ROOT))
    args = parser.parse_args(argv)
    try:
        if not os.path.isfile(args.godot):
            print('错误: 找不到 Godot：%s' % args.godot)
            return 1
        return verify(args.pck, args.godot, args.keep)
    except (pt.PckError, gt.GdcError, ot.FormatError, ValueError, OSError, RuntimeError) as e:
        print('错误: %s' % e)
        return 1


if __name__ == '__main__':
    sys.exit(main())
