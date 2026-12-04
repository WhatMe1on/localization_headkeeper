# -*- coding: utf-8 -*-
"""Godot 4.3+ 导出的 .gdc（GDSC / 字节码版本 101）解析与还原。

.gdc 不含 AST，只存 tokenizer 的 token 流，因此可以逐 token 还原出语义等价的源码
（注释与原始空白除外）。文件布局（head_keeper.pck 实测）::

    "GDSC"  u32 版本(101)  u32 解压长度  zstd 帧

zstd 解压后的 token buffer::

    u32 标识符数 N   u32 常量数 C   u32 行记录数 L   u32 token 数 T
    标识符 ×N : u32 长度 + 每字符 u32 (码点 ^ 0xB6B6B6B6)
    常量 ×C   : encode_variant 格式（u32 类型 + 载荷）
    行记录 ×L : (u32 行首 token 索引, u32 行号)     从第 2 行起，第 1 行不记录
    列记录 ×L : (u32 行首 token 索引, u32 首列)     与行记录一一对应
    token ×T  : (u32 (操作数 << 8 | 类型), u32 行号)

token 流不含 NEWLINE / INDENT / DEDENT：换行与缩进由 token 自带的行号和列记录表达。
操作数对 IDENTIFIER / ANNOTATION 是标识符下标，对 CONSTANT 是常量下标，其余为 0。

类型编号用 Godot 4.6 自己导出的探针脚本对照得到（见 TOKENS）。同一字节码版本 101
在 4.6 与导出游戏的 4.7.1 之间通用；出现未登记的编号时解析器会报错而不是静默猜错。

用法::

    python scripts/gdc_tool.py dump <包内路径>            # 打印常量池与 token 流
    python scripts/gdc_tool.py source <包内路径> [--out 文件]
    python scripts/gdc_tool.py batch <输出目录>           # 还原包内全部 .gdc
"""
import argparse
import os
import re
import struct
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pck_tool as pt  # noqa: E402

BYTECODE_VERSION = 101
IDENTIFIER_XOR = 0xB6B6B6B6
ZSTD_MAGIC = b'\x28\xb5\x2f\xfd'
TAB_WIDTH = 4  # Godot tokenizer 把 tab 记作 4 列

# token 类型编号 -> GDScript 源码写法；None 表示该类型的写法取决于操作数。
TOKENS = {
    129: None,  # ANNOTATION -> 标识符表里的名字（自带 "@"）
    130: None,  # IDENTIFIER
    131: None,  # CONSTANT
    132: '<', 133: '<=', 134: '>', 135: '>=', 136: '==', 137: '!=',
    138: 'and', 139: 'or', 140: 'not', 141: '&&', 142: '||', 143: '!',
    144: '&', 145: '|', 146: '~', 147: '^', 148: '<<', 149: '>>',
    150: '+', 151: '-', 152: '*', 153: '**', 154: '/', 155: '%',
    156: '=', 157: '+=', 158: '-=', 159: '*=', 160: '**=', 161: '/=', 162: '%=',
    163: '<<=', 164: '>>=', 165: '&=', 166: '|=', 167: '^=',
    168: 'if', 169: 'elif', 170: 'else', 171: 'for', 172: 'while',
    173: 'break', 174: 'continue', 175: 'pass', 176: 'return', 177: 'match', 178: 'when',
    179: 'as', 180: 'assert', 181: 'await', 182: 'breakpoint', 183: 'class',
    184: 'class_name', 185: 'const', 186: 'enum', 187: 'extends', 188: 'func',
    189: 'in', 190: 'is', 192: 'preload', 193: 'self', 194: 'signal', 195: 'static',
    196: 'super', 198: 'var', 199: 'void',
    201: '[', 202: ']', 203: '{', 204: '}', 205: '(', 206: ')', 207: ',',
    208: ';', 209: '.', 210: '..', 211: '...', 212: ':', 213: '$', 214: '->',
    215: '_', 219: 'PI', 220: 'TAU', 221: 'INF', 222: 'NAN',
}
ANNOTATION, IDENTIFIER, CONSTANT = 129, 130, 131

IDENTIFIER_PART = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_')
# 这些关键字后紧跟 "(" 时不留空格（当函数用）。
CALL_KEYWORDS = {192, 196, 180}  # preload、super、assert
# 括号外换行后，以这些 token 开头的仍是新语句 / 新子句，其余一律视为 "\" 续行。
STATEMENT_START = frozenset((IDENTIFIER, CONSTANT, ANNOTATION, 183, 184, 185, 186, 187, 188,
                             168, 169, 170, 171, 172, 173, 174, 175, 176, 177, 180, 181, 182,
                             194, 195, 198, 215, 213, 192, 209, 201, 203, 150, 151, 140, 146))
# 与一元同形的 + -：前面是这些 token 时按一元处理（不留空格）。
UNARY_CONTEXT = frozenset((150, 151, 152, 153, 154, 155, 156, 157, 158, 159, 160, 161, 162, 163,
                           164, 165, 166, 167, 132, 133, 134, 135, 136, 137, 138, 139, 140, 144,
                           145, 146, 147, 148, 149, 201, 203, 205, 207))
# 表达式开头：^ 在这些 token 之后是 NodePath 前缀而不是异或。
EXPRESSION_START = frozenset((150, 151, 156, 157, 158, 159, 160, 161, 162, 163, 164, 165, 166,
                              167, 132, 133, 134, 135, 136, 137, 138, 139, 140, 144, 145, 146,
                              147, 148, 149, 152, 153, 154, 155, 201, 203, 205, 207, 212, 214,
                              176, 180, 181, 189, 190, 211))
OPENERS = (201, 203, 205)
CLOSERS = (202, 204, 206)


class GdcError(Exception):
    """不是可识别的 .gdc，或数据损坏。"""


class Token(object):
    __slots__ = ('index', 'type', 'operand', 'line', 'column')

    def __init__(self, index, type_, operand, line, column):
        self.index = index
        self.type = type_
        self.operand = operand
        self.line = line
        self.column = column  # 仅行首 token 有意义，其余为 0

    def __repr__(self):
        return 'Token(#%d type=%d operand=%d line=%d)' % (self.index, self.type, self.operand, self.line)


class GdcScript(object):
    """一个 .gdc 的内容：标识符表、常量池、token 流。"""

    def __init__(self, identifiers, constants, tokens):
        self.identifiers = identifiers
        self.constants = constants
        self.tokens = tokens

    def source(self, keep_lines=False):
        """还原为 GDScript 源码。keep_lines 为真时用空行补齐原始行号（注释行变成空行）。"""
        return format_script(self, keep_lines)

    def strings(self):
        """脚本里出现的全部字符串字面量（去重，按出现顺序）。"""
        seen, out = set(), []
        for token in self.tokens:
            if token.type == CONSTANT:
                value = self.constants[token.operand]
                if isinstance(value, (str, StringName, NodePath)):
                    text = value if isinstance(value, str) else value.text
                    if text not in seen:
                        seen.add(text)
                        out.append(text)
        return out


class StringName(str):
    """&"..." 字面量。"""


class NodePath(object):
    """^"..." 字面量。"""

    def __init__(self, absolute, names, subnames):
        self.absolute = absolute
        self.names = names
        self.subnames = subnames

    @property
    def text(self):
        path = '/'.join(self.names)
        if self.absolute and not path.startswith('/'):
            path = '/' + path
        if self.subnames:
            path += ':' + ':'.join(self.subnames)
        return path

    def __eq__(self, other):
        return (isinstance(other, NodePath) and self.absolute == other.absolute
                and self.names == other.names and self.subnames == other.subnames)

    def __repr__(self):
        return 'NodePath(%r)' % self.text


def decompress(data):
    """GDSC 文件 -> token buffer。已经解压的（不含 zstd 帧）原样返回。"""
    if data[:4] != b'GDSC':
        raise GdcError('不是 GDSC 字节码（魔数 %s）' % data[:4].hex())
    version, size = struct.unpack_from('<II', data, 4)
    if version != BYTECODE_VERSION:
        raise GdcError('不支持的字节码版本 %d（仅支持 %d）' % (version, BYTECODE_VERSION))
    if data[12:16] != ZSTD_MAGIC:
        raise GdcError('偏移 12 处不是 zstd 帧')
    try:
        import zstandard
    except ImportError:
        raise GdcError('需要 zstandard 模块：pip install zstandard')
    try:
        buffer = zstandard.ZstdDecompressor().decompress(data[12:], max_output_size=max(size, 1) << 1)
    except zstandard.ZstdError as e:
        raise GdcError('zstd 解压失败：%s' % e)
    if len(buffer) != size:
        raise GdcError('解压长度 %d 与头部声明 %d 不符' % (len(buffer), size))
    return buffer


class _Reader(object):
    def __init__(self, buffer):
        self.buffer = buffer
        self.pos = 0

    def u32(self):
        if self.pos + 4 > len(self.buffer):
            raise GdcError('token buffer 在偏移 %d 处截断' % self.pos)
        value, = struct.unpack_from('<I', self.buffer, self.pos)
        self.pos += 4
        return value

    def take(self, count):
        if count < 0 or self.pos + count > len(self.buffer):
            raise GdcError('token buffer 在偏移 %d 处越界（%d 字节）' % (self.pos, count))
        data = self.buffer[self.pos:self.pos + count]
        self.pos += count
        return data

    def text(self):
        length = self.u32()
        try:
            value = self.take(length).decode('utf-8')
        except UnicodeDecodeError:
            raise GdcError('偏移 %d 处的字符串不是合法 UTF-8' % (self.pos - length))
        self.take(-length % 4)  # 字符串按 4 字节对齐
        return value


def _read_variant(reader, depth=0):
    """decode_variant 的子集：常量表达式里能出现的字面量类型。"""
    if depth > 64:
        raise GdcError('常量嵌套过深')
    header = reader.u32()
    type_, flags = header & 0xFFFF, header >> 16
    if type_ == 0:  # NIL
        return None
    if type_ == 1:  # BOOL
        return bool(reader.u32())
    if type_ == 2:  # INT
        return struct.unpack('<q' if flags & 1 else '<i', reader.take(8 if flags & 1 else 4))[0]
    if type_ == 3:  # FLOAT
        return struct.unpack('<d' if flags & 1 else '<f', reader.take(8 if flags & 1 else 4))[0]
    if type_ == 4:  # STRING
        return reader.text()
    if type_ == 21:  # STRING_NAME
        return StringName(reader.text())
    if type_ == 22:  # NODE_PATH
        names = reader.u32() & 0x7FFFFFFF
        subnames = reader.u32()
        absolute = reader.u32()
        parts = [reader.text() for _ in range(names + subnames)]
        return NodePath(bool(absolute), parts[:names], parts[names:])
    if type_ == 28:  # ARRAY
        count = reader.u32()
        if flags:  # typed array: builtin 类型 + 类型信息
            builtin = reader.u32()
            info = reader.u32()
            if builtin == 24 and not info & 0x80000000:  # OBJECT：跟类名字符串
                reader.text()
        return [_read_variant(reader, depth + 1) for _ in range(count)]
    if type_ == 27:  # DICTIONARY
        count = reader.u32()
        if flags:  # typed dictionary: 键、值类型信息
            for _ in range(2):
                builtin = reader.u32()
                info = reader.u32()
                if builtin == 24 and not info & 0x80000000:
                    reader.text()
        result = {}
        for _ in range(count):
            key = _read_variant(reader, depth + 1)
            result[key] = _read_variant(reader, depth + 1)
        return result
    if type_ in (5, 6):  # VECTOR2 / VECTOR2I
        return struct.unpack('<2f' if type_ == 5 else '<2i', reader.take(8))
    if type_ in (9, 10):  # VECTOR3 / VECTOR3I
        return struct.unpack('<3f' if type_ == 9 else '<3i', reader.take(12))
    if type_ in (12, 13):  # VECTOR4 / VECTOR4I
        return struct.unpack('<4f' if type_ == 12 else '<4i', reader.take(16))
    if type_ == 20:  # COLOR
        return struct.unpack('<4f', reader.take(16))
    raise GdcError('常量池出现未支持的 Variant 类型 %d（偏移 %d）' % (type_, reader.pos - 4))


def parse(buffer):
    """解析 token buffer，返回 GdcScript。要求恰好消耗完整个缓冲区。"""
    reader = _Reader(buffer)
    n_identifiers, n_constants, n_lines, n_tokens = (reader.u32() for _ in range(4))
    identifiers = []
    for _ in range(n_identifiers):
        length = reader.u32()
        try:
            identifiers.append(''.join(chr(reader.u32() ^ IDENTIFIER_XOR) for _ in range(length)))
        except ValueError:
            raise GdcError('偏移 %d 处的标识符不是合法码点' % reader.pos)
    constants = [_read_variant(reader) for _ in range(n_constants)]
    lines = [(reader.u32(), reader.u32()) for _ in range(n_lines)]
    columns = [(reader.u32(), reader.u32()) for _ in range(n_lines)]
    tokens = []
    column_of = dict(columns)
    for index in range(n_tokens):
        value, line = reader.u32(), reader.u32()
        token = Token(index, value & 0xFF, value >> 8, line, column_of.get(index, 1 if index == 0 else 0))
        if token.type not in TOKENS:
            raise GdcError('token #%d（第 %d 行）出现未登记的类型编号 %d' % (index, line, token.type))
        tokens.append(token)
    if [index for index, _ in lines] != [index for index, _ in columns]:
        raise GdcError('行记录与列记录的 token 索引不一致')
    if reader.pos != len(buffer):
        raise GdcError('token buffer 末尾多出 %d 字节' % (len(buffer) - reader.pos))
    return GdcScript(identifiers, constants, tokens)


def load_gdc(data):
    """GDSC 字节码 -> GdcScript。"""
    return parse(decompress(data))


def _quote(text):
    out = ['"']
    escapes = {'\\': '\\\\', '"': '\\"', '\n': '\\n', '\t': '\\t', '\r': '\\r', '\0': '\\0',
               '\a': '\\a', '\b': '\\b', '\v': '\\v', '\f': '\\f'}
    for char in text:
        if char in escapes:
            out.append(escapes[char])
        elif ord(char) < 32 or char == '\x7f':
            out.append('\\u%04x' % ord(char))
        else:
            out.append(char)
    out.append('"')
    return ''.join(out)


def _float_literal(value):
    """32/64 位浮点 -> 能往返的最短 GDScript 字面量。"""
    packed = struct.pack('<f', value)
    if struct.unpack('<f', packed)[0] == value:  # 32 位即可精确表示
        for digits in range(1, 10):
            text = '%.*g' % (digits, value)
            if struct.pack('<f', float(text)) == packed:
                break
        else:
            text = repr(value)
    else:
        text = repr(value)
    if 'e' in text:  # 1e+05 -> 1e5、1e-05 -> 1e-5
        text = text.replace('e+', 'e')
        text = re.sub(r'e(-?)0+(\d)', r'e\1\2', text)
    elif '.' not in text and 'inf' not in text and 'nan' not in text:
        text += '.0'
    return text


def literal(value):
    """常量 -> GDScript 源码字面量。"""
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _float_literal(value)
    if isinstance(value, StringName):
        return '&' + _quote(value)
    if isinstance(value, NodePath):
        return '^' + _quote(value.text)
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, list):
        return '[' + ', '.join(literal(item) for item in value) + ']'
    if isinstance(value, dict):
        return '{' + ', '.join('%s: %s' % (literal(key), literal(item)) for key, item in value.items()) + '}'
    if isinstance(value, tuple):
        return 'Vector%d(%s)' % (len(value), ', '.join(_float_literal(v) if isinstance(v, float) else str(v) for v in value))
    raise GdcError('无法把常量写成字面量：%r' % (value,))


def token_text(script, token):
    text = TOKENS[token.type]
    if token.type == ANNOTATION:  # 标识符表里存的就是 "@tool"、"@export" 这样的名字
        return script.identifiers[token.operand]
    if token.type == IDENTIFIER:
        return script.identifiers[token.operand]
    if token.type == CONSTANT:
        return literal(script.constants[token.operand])
    return text


def _opens_with_word(text):
    return bool(text) and (text[0] in IDENTIFIER_PART or text[0] == '@')


def _ends_with_word(text):
    return bool(text) and (text[-1] in IDENTIFIER_PART or text[-1] in '"\'')


def _is_number(script, token):
    return token.type == CONSTANT and isinstance(script.constants[token.operand], (int, float))


ASSIGN = frozenset(range(156, 168))
# 其后紧跟、不留空格的 token。
TIGHT_AFTER = frozenset((ANNOTATION, 209, 213, 146, 143, 210, 211, 201, 203, 205))


def _is_unary_sign(script, token):
    """一元 + - !：位于行首，或前面是运算符 / 括号 / 逗号 / 赋值。"""
    if token.index == 0 or script.tokens[token.index - 1].line != token.line:
        return True
    return script.tokens[token.index - 1].type in UNARY_CONTEXT | ASSIGN


def _unary_tight(script, token):
    """一元 + - ! ~：前面是运算符 / 括号 / 逗号时不留空格（a * -1、(-x)、and !ok）。"""
    if token.index == 0 or script.tokens[token.index - 1].line != token.line:
        return True
    return script.tokens[token.index - 1].type in UNARY_CONTEXT - ASSIGN


def need_space(script, previous, current, path_context):
    """同一行内相邻两个 token 的文本之间是否要有空格。

    path_context 表示当前位于 $Node/Sub、^Node/Path:prop 这类 NodePath 表达式内部，
    其中 / 与 : 两侧都不留空格。
    """
    prev, cur = token_text(script, previous), token_text(script, current)
    if _ends_with_word(prev) and _opens_with_word(cur):
        return True
    t, p = current.type, previous.type
    if path_context and t in (IDENTIFIER, 154, 212):
        return False
    if t == 209 and _is_number(script, previous):
        return True  # 1.foo 会被读成浮点字面量
    if p == 147:  # ^ 在表达式开头且后跟标识符时是 NodePath 前缀，否则是异或
        before = script.tokens[previous.index - 1].type if previous.index else None
        return not (t == IDENTIFIER and (before is None or before in EXPRESSION_START))
    if p in TIGHT_AFTER:
        return False
    if p in (150, 151) and _is_unary_sign(script, previous):
        return False
    if p == 143 and not _unary_tight(script, previous):
        return True  # = !x、return !x
    if t in CLOSERS + (207, 208, 210, 209):  # ) ] } , ; .. .
        return False
    if t == 212 and _is_type_colon(script, current):
        return False
    if t in (201, 205) and p in {IDENTIFIER, ANNOTATION, 206, 202} | CALL_KEYWORDS:
        return False  # 调用、下标：foo(、arr[、@icon(、f()(
    if t in (150, 151) and _unary_tight(script, current):
        return False  # 一元正负号：a * -1、(-x)
    return True


def _is_type_colon(script, token):
    """这个 ":" 是类型标注 / 字典键之后的冒号，而不是类型推断赋值 ":=" 的前半。"""
    following = script.tokens[token.index + 1] if token.index + 1 < len(script.tokens) else None
    return following is None or following.type != 156 or following.line != token.line


def format_script(script, keep_lines=False):
    """把 token 流还原成源码文本。keep_lines 为真时用空行补齐原始行号。"""
    out = []
    unit = _indent_unit(script)
    paren = 0  # 括号深度：括号内的换行是续行，不受缩进规则约束
    path_context = False
    previous = None
    for token in script.tokens:
        width = token.column - 1
        indent = unit * (width // TAB_WIDTH) if unit == '\t' else ' ' * width
        if previous is not None and previous.type == 212 and not _is_type_colon(script, previous):
            previous = token  # 这个 "=" 已随上一个 ":" 输出成 ":="
            continue
        text = token_text(script, token)
        if previous is None:
            out.append(indent)
        elif token.line != previous.line:
            if paren == 0:
                if token.type not in STATEMENT_START:
                    out.append(' \\')
                out.append('\n' + '\n' * (token.line - previous.line - 1 if keep_lines else 0))
            else:
                out.append('\n' + '\n' * (token.line - previous.line - 1 if keep_lines else 0))
            out.append(indent)
        elif token.type == 212 and not _is_type_colon(script, token):
            text = ':='  # 类型推断赋值在 token 流里是 ":" + "="，前面只能是变量名
            out.append(' ')
        elif need_space(script, previous, token, path_context):
            out.append(' ')
        out.append(text)
        if token.type in OPENERS:
            paren += 1
        elif token.type in CLOSERS:
            paren = max(0, paren - 1)
        if token.type == 213 or token.type == 147 and (
                previous is None or previous.type in EXPRESSION_START):
            path_context = True
        elif token.type not in (IDENTIFIER, 154, 212):
            path_context = False
        previous = token
    return ''.join(out) + '\n'


def _indent_unit(script):
    """顶层行首缩进都是 TAB_WIDTH 的整数倍时用 tab，否则用空格精确重现列号。"""
    opens = 0
    for i, token in enumerate(script.tokens):
        if i and token.line == script.tokens[i - 1].line:
            continue
        if opens == 0 and (token.column - 1) % TAB_WIDTH:
            return ' '
        if token.type in (201, 203, 205):
            opens += 1
        elif token.type in (202, 204, 206):
            opens = max(0, opens - 1)
    return '\t'


def read_from_pck(archive, path):
    path = pt.normalize_pck_path(path)
    if not archive.has(path):
        raise GdcError('包内不存在：%s' % path)
    return load_gdc(archive.read(path))


def cmd_dump(args):
    archive = pt.PckArchive.load(args.pck, verify_md5=False)
    script = read_from_pck(archive, args.path)
    for index, name in enumerate(script.identifiers):
        print('i%03d %s' % (index, name))
    for index, value in enumerate(script.constants):
        print('c%03d %r' % (index, value))
    line = None
    for token in script.tokens:
        if token.line != line:
            line = token.line
            print()
            print('L%03d ' % line, end='')
        print('[%d:%s]' % (token.type, token_text(script, token)), end=' ')
    print()
    return 0


def cmd_source(args):
    archive = pt.PckArchive.load(args.pck, verify_md5=False)
    script = read_from_pck(archive, args.path)
    source = script.source(args.keep_lines)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
            f.write(source)
        print('已还原 %s -> %s（%d 行，%d token）' % (args.path, args.out, source.count('\n'), len(script.tokens)))
    else:
        print(source, end='')
    return 0


def cmd_batch(args):
    """还原包内全部 .gdc 到目录；报告无法解析的文件，便于发现格式差异。"""
    archive = pt.PckArchive.load(args.pck, verify_md5=False)
    ok, failed = 0, []
    types = {}
    for entry in archive.entries:
        if not entry.path.endswith('.gdc'):
            continue
        try:
            script = load_gdc(entry.data)
        except GdcError as e:
            failed.append((entry.path, str(e)))
            continue
        for token in script.tokens:
            types[token.type] = types.get(token.type, 0) + 1
        ok += 1
        if args.out:
            target = os.path.join(args.out, entry.path[:-4] + '.gd')
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, 'w', encoding='utf-8', newline='\n') as f:
                f.write(script.source())
    print('解析成功 %d 个，失败 %d 个' % (ok, len(failed)))
    for path, reason in failed:
        print('  失败: %s：%s' % (path, reason))
    known = {t: n for t, n in sorted(types.items())}
    print('token 类型出现情况: %s' % ', '.join('%d×%d' % (t, n) for t, n in known.items()))
    return 0 if not failed else 1


def build_parser():
    parser = argparse.ArgumentParser(description='Godot 4 .gdc 解析与还原')
    sub = parser.add_subparsers(dest='command', required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--pck', default=pt.DEFAULT_PCK, help='游戏包路径（默认：%(default)s）')
    dump = sub.add_parser('dump', parents=[common], help='打印常量池与 token 流')
    dump.add_argument('path')
    dump.set_defaults(func=cmd_dump)
    source = sub.add_parser('source', parents=[common], help='还原为 GDScript 源码')
    source.add_argument('path')
    source.add_argument('--out')
    source.add_argument('--keep-lines', action='store_true')
    source.set_defaults(func=cmd_source)
    batch = sub.add_parser('batch', parents=[common], help='还原包内全部 .gdc')
    batch.add_argument('--out')
    batch.set_defaults(func=cmd_batch)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (GdcError, pt.PckError, OSError) as e:
        print('错误: %s' % e)
        return 1


if __name__ == '__main__':
    sys.exit(main())
