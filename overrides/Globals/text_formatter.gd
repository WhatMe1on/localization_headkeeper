class_name GameTextFormatter
extends Node
## 骨牌游戏（HeadKeeper）文本高亮与翻译预览的汉化补丁版。
##
## 由原版 ``Globals/text_formatter.gdc`` 还原并改写。``format_description``、``highlight_number``、
## ``highlight_keywords``、``insert_colored_value`` 四个公开方法及 ``_replace_safely`` 与原版逐行一致，
## 只把关键词表扩成三套 locale，并加入「按住 Alt 临时查看原版英文」的功能。
##
## locale 约定：
##   ``"en"``    简体中文（汉化表 ``res://translation/loc.en.translation`` 替换原英文表）
##   ``"en_US"`` 原版英文（``res://translation/loc.en_orig.translation``，二进制内的 locale 是 en_US；
##               Godot 会丢弃 locale 的 variant 段，不能写成 en_orig，否则会与中文表同为 en）
##   ``"ru"``    俄语，原样保留
##
## 打包补丁时需删除 ``Globals/text_formatter.gdc`` 与 ``Globals/text_formatter.gd.remap``，再放入本文件：
## ``project.binary`` 的 autoload 以 ``*uid://cmg8og8huhp86`` 引用脚本，``.godot/uid_cache.bin`` 把它解析为
## ``res://Globals/text_formatter.gd``；没有 ``.gd.remap`` 时引擎直接加载这个路径上的明文脚本。

const KEYWORD_COLOR := "#FFAA00"

## 原版英文预览用的 locale（Alt 按住时临时切换过去）。
const ALT_PREVIEW_LOCALE := "en_US"
## 汉化所在的 locale；只有处于这个语言时 Alt 预览才生效。
const BASE_LOCALE := "en"
const ENGLISH_TABLE := "res://translation/loc.en_orig.translation"

## 按下 Alt 时临时切到原版英文，松开后切回。
var _alt_preview_active := false
## 原版英文表已注册时才响应 Alt。
var _english_ready := false

## 分类词，用各自的专属颜色（先于 KEYWORDS 处理，会替换所有不在 [img] 内的出现）。
const SPECIAL_COLORS := {
	"ru": {
		"Атаки": "#FF5555",
		"Защиты": "#5599FF",
		"Навыков": "#55FF55",
		"Талантов": "#AA55FF"
	},
	"en": {
		"攻击": "#FF5555",
		"防御": "#5599FF",
		"技能": "#55FF55",
		"能力": "#AA55FF"
	},
	"en_US": {
		"Attack": "#FF5555",
		"Defense": "#5599FF",
		"Skill": "#55FF55",
		"Power": "#AA55FF"
	}
}

## 通用关键词，统一用 KEYWORD_COLOR。每个 locale 内按词长降序排列：长词先被包进 [color]…[/color]，
## 之后短词在同一处匹配到时因为已在颜色标签内部而跳过，不会被拆开。阶段 2 定稿术语后同步更新 "en" 槽位。
const KEYWORDS := {
	"ru": [
		"Окаменение", "Закалка", "Костяная броня", "Ярость", "Ярости", "Слабость", "Слабости",
		"Шипы", "Шипов", "Скверна", "Скверны", "Уязвимость", "Уязвимости", "Регенерация", "Добор",
		"Крит", "Неистовство", "Неповоротливость", "Пасть", "Раны", "Улей", "Пчелы", "Пчела"
	],
	"en": [
		"石化", "淬炼", "骨甲", "狂怒", "虚弱", "荆棘", "腐化", "易伤", "再生", "抽牌",
		"暴击", "暴怒", "笨拙", "巨口", "创伤", "蜂巢", "蜜蜂"
	],
	"en_US": [
		"Petrification", "Tempering", "Bone Armor", "Fury", "Weak", "Thorns", "Corruption",
		"Vulnerable", "Regen", "Draw", "Crit", "Wrath", "Clumsiness", "Maw", "Wounds", "Hive",
		"Bees", "Bee"
	]
}


func _ready() -> void:
	# 退出游戏时 Global.save_settings() 会把当时的 locale 写进存档；若上次是按住 Alt 时关的游戏，
	# 存档里会留下 en_US，这里复位回中文。
	if TranslationServer.get_locale() == ALT_PREVIEW_LOCALE:
		TranslationServer.set_locale(BASE_LOCALE)
	if ResourceLoader.exists(ENGLISH_TABLE):
		var english: Translation = load(ENGLISH_TABLE)
		if english:
			TranslationServer.add_translation(english)
			_english_ready = true


func _input(event: InputEvent) -> void:
	if not _english_ready or not event is InputEventKey:
		return
	if event.keycode != KEY_ALT or event.echo:
		return
	if event.pressed:
		_begin_alt_preview()
	else:
		_end_alt_preview()


func _notification(what: int) -> void:
	# Alt+Tab 等切窗时收不到 Alt 的松开事件，失焦时还原，避免停在英文。
	if what == NOTIFICATION_APPLICATION_FOCUS_OUT:
		_end_alt_preview()


func _process(_delta: float) -> void:
	# 兜底：按 OS 层的按键状态再核对一次。
	if _alt_preview_active and not Input.is_key_pressed(KEY_ALT):
		_end_alt_preview()


func _begin_alt_preview() -> void:
	if _alt_preview_active or TranslationServer.get_locale() != BASE_LOCALE:
		return
	_alt_preview_active = true
	TranslationServer.set_locale(ALT_PREVIEW_LOCALE)
	_emit_locale_changed()


func _end_alt_preview() -> void:
	if not _alt_preview_active:
		return
	_alt_preview_active = false
	# 预览期间玩家若在设置里改过语言，locale 已不是预览用的那个，这时不要覆盖玩家的选择。
	if TranslationServer.get_locale() == ALT_PREVIEW_LOCALE:
		TranslationServer.set_locale(BASE_LOCALE)
		_emit_locale_changed()


func _emit_locale_changed() -> void:
	# 与 Global.set_locale() 相同的通知方式，让已打开的界面重新取译文；
	# 不走 Global.save_settings()，玩家存档里的语言设置不受预览影响。
	var sig: Variant = get_node_or_null("/root/Signals")
	if sig and sig.has_signal("locale_changed"):
		sig.locale_changed.emit()


func format_description(raw_text: String, value: int = -1, base: int = -1) -> String:
	var text := raw_text
	if raw_text.contains("%s") and value >= 0 and base >= 0:
		text = raw_text % [highlight_number(value, base)]
	text = highlight_keywords(text)
	return "[center]%s[/center]" % text


func highlight_number(value: int, base: int) -> String:
	if value > base:
		return "[color=green]%s[/color]" % str(value)
	elif value < base:
		return "[color=red]%s[/color]" % str(value)
	else:
		return str(value)


func highlight_keywords(text: String) -> String:
	var locale: String = TranslationServer.get_locale()

	var specials: Dictionary = SPECIAL_COLORS.get(locale, {})
	var commons = KEYWORDS.get(locale, [])

	for word in specials.keys():
		var color = specials[word]
		text = _replace_safely(text, word, "[color=%s]%s[/color]" % [color, word])

	for word in commons:
		var pos := text.find(word)
		while pos != -1:
			var before := text.substr(0, pos)
			var last_img_open := before.rfind("[img")
			var last_img_close := before.rfind("[/img]")

			if last_img_open != -1 and (last_img_close == -1 or last_img_close < last_img_open):
				pos = text.find(word, pos + word.length())
				continue

			var last_open := before.rfind("[color=")
			var last_close := before.rfind("[/color]")

			if last_open == -1 or last_close > last_open:
				var replacement := "[color=%s]%s[/color]" % [KEYWORD_COLOR, word]
				text = text.substr(0, pos) + replacement + text.substr(pos + word.length())
				pos = text.find(word, pos + replacement.length())
			else:
				pos = text.find(word, pos + word.length())

	return text


func _replace_safely(text: String, word: String, replacement: String) -> String:
	var result := text
	var pos := result.find(word)

	while pos != -1:
		var before := result.substr(0, pos)
		var last_img_open := before.rfind("[img")
		var last_img_close := before.rfind("[/img]")

		if last_img_open != -1 and (last_img_close == -1 or last_img_close < last_img_open):
			pos = result.find(word, pos + word.length())
			continue

		result = result.substr(0, pos) + replacement + result.substr(pos + word.length())
		pos = result.find(word, pos + replacement.length())

	return result


func insert_colored_value(text: String, value: int, base: int) -> String:
	var colored_value := ""
	if value > base:
		colored_value = "[color=green]%s[/color]" % str(value)
	elif value < base:
		colored_value = "[color=red]%s[/color]" % str(value)
	else:
		colored_value = str(value)

	text = text % [colored_value]

	return highlight_keywords(text)
