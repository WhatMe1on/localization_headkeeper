# -*- coding: utf-8 -*-
"""Godot 4 二进制资源（RSRC）及其压缩容器（RSCC）的读取辅助，用于逐属性校验字体资源。

RSRC 是小端的二进制资源；RSCC 是 FileAccessCompressed 的包装：开头的 ``RSRC`` 魔数换成 ``RSCC``，
其余内容按块压缩，文件尾再写一次魔数。head_keeper.pck 里的 ``.fontdata``、``main.theme`` 都是 RSCC。
布局依据 Godot 4.6 源码（core/io/resource_format_binary.cpp，格式版本 6；
core/io/file_access_compressed.cpp)::

    RSCC  u32 cmode  u32 block_size  u32 total  u32 csize × (total // block_size + 1)  数据块…  RSCC

    RSRC  u32 big_endian  u32 use_real64  u32 major  u32 minor  u32 format
          [u32 长度 + 字节] 资源类型名  u64 importmd_ofs  u32 flags  u64 uid
          [script_class]  保留字段 × 11
          u32 字符串表大小  字符串…  u32 外部资源数  {类型, 路径, uid}…  u32 内部资源数  {路径, u64 偏移}…
          内部资源 @偏移: [类型名] u32 属性数  {u32 属性名的字符串表下标, Variant}…  RSRC

内部资源的偏移相对"流起点"计算：RSRC 文件即文件开头，RSCC 则是解压流的起点（不含开头的魔数），
所以展开 RSCC 时内部偏移要整体加 4。

Variant 只定位不求值：``skip_variant()`` 返回属性值占用的字节范围，调用方按需解码。
遇到未登记的类型编号时抛 FormatError，而不是静默跳过。
"""
import collections
import struct

RSRC_MAGIC = b'RSRC'
RSCC_MAGIC = b'RSCC'
RSCC_MODE_ZSTD = 2
FORMAT_VERSION = 6
RESERVED_FIELDS = 11

FLAG_NAMED_SCENE_IDS = 1 << 0
FLAG_UIDS = 1 << 1
FLAG_REAL_T_IS_DOUBLE = 1 << 2
FLAG_HAS_SCRIPT_CLASS = 1 << 3

# resource_format_binary.cpp 的 VariantType 编号（独立于 Variant::Type）
NIL, BOOL, INT, FLOAT, STRING = 1, 2, 3, 4, 5
VECTOR2, RECT2, VECTOR3, PLANE, QUATERNION, AABB = 10, 11, 12, 13, 14, 15
BASIS, TRANSFORM3D, TRANSFORM2D = 16, 17, 18
COLOR = 20
NODE_PATH, RID, OBJECT, DICTIONARY = 22, 23, 24, 26
ARRAY = 30
PACKED_BYTE_ARRAY, PACKED_INT32_ARRAY, PACKED_FLOAT32_ARRAY, PACKED_STRING_ARRAY = 31, 32, 33, 34
PACKED_VECTOR3_ARRAY, PACKED_COLOR_ARRAY, PACKED_VECTOR2_ARRAY = 35, 36, 37
INT64, DOUBLE, CALLABLE, SIGNAL, STRING_NAME = 40, 41, 42, 43, 44
VECTOR2I, RECT2I, VECTOR3I, PACKED_INT64_ARRAY, PACKED_FLOAT64_ARRAY = 45, 46, 47, 48, 49
VECTOR4, VECTOR4I, PROJECTION, PACKED_VECTOR4_ARRAY = 50, 51, 52, 53

OBJECT_EMPTY, OBJECT_EXTERNAL_RESOURCE, OBJECT_INTERNAL_RESOURCE, OBJECT_EXTERNAL_RESOURCE_INDEX = 0, 1, 2, 3

# 不含类型码本身的固定载荷字节数
_NO_PAYLOAD = (NIL, CALLABLE, SIGNAL)
_U32 = (BOOL, INT, RID)
_REAL = {VECTOR2: 2, RECT2: 4, VECTOR3: 3, PLANE: 4, QUATERNION: 4, AABB: 6, BASIS: 9,
         TRANSFORM3D: 12, TRANSFORM2D: 6, VECTOR4: 4, PROJECTION: 16}
_I32 = {VECTOR2I: 2, RECT2I: 4, VECTOR3I: 3, VECTOR4I: 4}
_REAL_ELEMENT = {PACKED_FLOAT32_ARRAY: 1, PACKED_VECTOR3_ARRAY: 3, PACKED_VECTOR2_ARRAY: 2, PACKED_VECTOR4_ARRAY: 4}


class FormatError(Exception):
    """输入不是预期的 RSRC / RSCC 数据。"""


def _u32(data, pos):
    if pos + 4 > len(data):
        raise FormatError('RSRC 数据在偏移 %d 处截断' % pos)
    return struct.unpack_from('<I', data, pos)[0]


def _string(data, pos):
    """[u32 长度 + 字节]（长度含结尾 NUL）。返回 (字节串含 NUL, 结束偏移)。"""
    length = _u32(data, pos)
    pos += 4
    if pos + length > len(data):
        raise FormatError('RSRC 字符串越界 @%#x' % pos)
    return data[pos:pos + length], pos + length


def _text(raw):
    return raw.split(b'\0', 1)[0].decode('utf-8')


def skip_variant(data, pos, real_is_double=False):
    """返回 (Variant 类型码, 值字段的结束偏移)。pos 指向类型码。"""
    vtype = _u32(data, pos)
    pos += 4
    real = 8 if real_is_double else 4
    if vtype in _NO_PAYLOAD:
        return vtype, pos
    if vtype in _U32:
        return vtype, pos + 4
    if vtype == FLOAT:
        return vtype, pos + real
    if vtype in (INT64, DOUBLE):
        return vtype, pos + 8
    if vtype in (STRING, STRING_NAME):
        return vtype, _string(data, pos)[1]
    if vtype in _REAL:
        return vtype, pos + real * _REAL[vtype]
    if vtype == COLOR:
        return vtype, pos + 16  # Color 始终单精度
    if vtype in _I32:
        return vtype, pos + 4 * _I32[vtype]
    if vtype == NODE_PATH:
        name_count, subname_count = struct.unpack_from('<HH', data, pos)
        pos += 4
        for _ in range(name_count + (subname_count & 0x7FFF)):
            pos = _string(data, pos)[1]
        return vtype, pos
    if vtype == OBJECT:
        kind = _u32(data, pos)
        pos += 4
        if kind == OBJECT_EMPTY:
            return vtype, pos
        if kind in (OBJECT_INTERNAL_RESOURCE, OBJECT_EXTERNAL_RESOURCE_INDEX):
            return vtype, pos + 4
        if kind == OBJECT_EXTERNAL_RESOURCE:  # 旧格式：内联类型与路径
            pos = _string(data, pos)[1]
            return vtype, _string(data, pos)[1]
        raise FormatError('OBJECT 的引用类型编号 %d 无效 @%#x' % (kind, pos - 4))
    if vtype == DICTIONARY:
        count = _u32(data, pos) & 0x7FFFFFFF
        pos += 4
        for _ in range(count * 2):
            pos = skip_variant(data, pos, real_is_double)[1]
        return vtype, pos
    if vtype == ARRAY:
        count = _u32(data, pos) & 0x7FFFFFFF
        pos += 4
        for _ in range(count):
            pos = skip_variant(data, pos, real_is_double)[1]
        return vtype, pos
    if vtype == PACKED_BYTE_ARRAY:
        length = _u32(data, pos)
        return vtype, pos + 4 + length + (-length % 4)
    if vtype == PACKED_STRING_ARRAY:
        length = _u32(data, pos)
        pos += 4
        for _ in range(length):
            pos = _string(data, pos)[1]
        return vtype, pos
    if vtype in _REAL_ELEMENT:
        return vtype, pos + 4 + _u32(data, pos) * real * _REAL_ELEMENT[vtype]
    if vtype == PACKED_COLOR_ARRAY:
        return vtype, pos + 4 + _u32(data, pos) * 16
    if vtype in (PACKED_INT32_ARRAY, PACKED_FLOAT32_ARRAY, PACKED_INT64_ARRAY, PACKED_FLOAT64_ARRAY):
        return vtype, pos + 4 + _u32(data, pos) * (8 if vtype in (PACKED_INT64_ARRAY, PACKED_FLOAT64_ARRAY) else 4)
    raise FormatError('未登记的 Variant 类型编号 %d @%#x' % (vtype, pos - 4))


class Property:
    """一个已序列化的属性：名称、类型码与值字段（不含类型码）的 (起始, 结束) 偏移。"""

    __slots__ = ('name', 'vtype', 'start', 'end')

    def __init__(self, name, vtype, start, end):
        self.name = name
        self.vtype = vtype
        self.start = start
        self.end = end

    def raw(self, data):
        return data[self.start:self.end]


class BinaryResource:
    """解析后的 RSRC。导入产物只有一个内部资源（主资源）；保存前渲染过字形的字体还会带子资源。

    offset_base 是存储的内部资源偏移与 data 下标之间的差：RSRC 文件为 0，RSCC 展开后为 4。
    """

    def __init__(self, data, offset_base=0):
        self.data = bytes(data)
        self.offset_base = offset_base
        if self.data[:4] != RSRC_MAGIC or self.data[-4:] != RSRC_MAGIC:
            raise FormatError('不是 RSRC 资源（首尾魔数不符）')
        big_endian, use_real64, major, minor, fmt = struct.unpack_from('<5I', self.data, 4)
        if big_endian:
            raise FormatError('不支持大端的 RSRC 资源')
        if fmt != FORMAT_VERSION:
            raise FormatError('不支持的 RSRC 格式版本 %d（仅支持 %d）' % (fmt, FORMAT_VERSION))
        self.engine_version = (major, minor)
        self.real_is_double = bool(use_real64)
        pos = 24
        raw, pos = _string(self.data, pos)
        self.type = _text(raw)
        self.importmd_offset = struct.unpack_from('<q', self.data, pos)[0]
        pos += 8
        self.flags = _u32(self.data, pos)
        pos += 4
        self.uid = struct.unpack_from('<q', self.data, pos)[0]
        pos += 8
        if self.flags & FLAG_HAS_SCRIPT_CLASS:
            _, pos = _string(self.data, pos)
        pos += RESERVED_FIELDS * 4
        self.string_table = []
        count = _u32(self.data, pos)
        pos += 4
        for _ in range(count):
            raw, pos = _string(self.data, pos)
            self.string_table.append(_text(raw))
        self.external = []
        count = _u32(self.data, pos)
        pos += 4
        for _ in range(count):
            external_type, pos = _string(self.data, pos)
            path, pos = _string(self.data, pos)
            uid = None
            if self.flags & FLAG_UIDS:
                uid = struct.unpack_from('<q', self.data, pos)[0]
                pos += 8
            self.external.append((_text(external_type), _text(path), uid))
        offsets = []
        count = _u32(self.data, pos)
        pos += 4
        for _ in range(count):
            path, pos = _string(self.data, pos)
            offsets.append((_text(path), struct.unpack_from('<Q', self.data, pos)[0]))
            pos += 8
        self.subresources = []  # 子资源先于主资源写入
        end = None
        for path, offset in offsets:
            klass, properties, end = self._read_properties(offset + self.offset_base)
            self.subresources.append((path, klass, properties))
        if not self.subresources:
            raise FormatError('RSRC 中没有内部资源')
        self.internal_path, self.resource_class, self.properties = self.subresources.pop()
        if end != len(self.data) - 4:
            raise FormatError('主资源之后到文件尾魔数之间多出 %d 字节' % (len(self.data) - 4 - end))

    def _read_properties(self, pos):
        """pos 指向 [类型名][u32 属性数]…；返回 (类名, 属性列表, 结束偏移)。"""
        raw, pos = _string(self.data, pos)
        properties = []
        count = _u32(self.data, pos)
        pos += 4
        for _ in range(count):
            name = self.string_table[_u32(self.data, pos)]
            pos += 4
            vtype, end = skip_variant(self.data, pos, self.real_is_double)
            properties.append(Property(name, vtype, pos + 4, end))
            pos = end
        return _text(raw), properties, pos

    def get(self, name):
        for prop in self.properties:
            if prop.name == name:
                return prop
        return None

    def value(self, prop):
        """解码常用类型；其余类型原样返回字节。"""
        raw = prop.raw(self.data)
        if prop.vtype == NIL or prop.vtype in (CALLABLE, SIGNAL):
            return None
        if prop.vtype == BOOL:
            return bool(struct.unpack_from('<I', raw)[0])
        if prop.vtype == INT:
            return struct.unpack_from('<i', raw)[0]
        if prop.vtype == INT64:
            return struct.unpack_from('<q', raw)[0]
        if prop.vtype == FLOAT:
            return struct.unpack_from('<d' if self.real_is_double else '<f', raw)[0]
        if prop.vtype == DOUBLE:
            return struct.unpack_from('<d', raw)[0]
        if prop.vtype in (STRING, STRING_NAME):
            return _text(raw[4:])
        return raw


class Unpacked:
    """RSCC 展开的结果。offset_base 是把存储的内部资源偏移换算成 rsrc 下标时要加的数。"""

    __slots__ = ('rsrc', 'cmode', 'block_size', 'offset_base')

    def __init__(self, rsrc, cmode, block_size, offset_base):
        self.rsrc = rsrc
        self.cmode = cmode
        self.block_size = block_size
        self.offset_base = offset_base


def rscc_unpack(data):
    """RSCC -> 补回开头魔数的 RSRC 字节，返回 Unpacked。"""
    if data[:4] != RSCC_MAGIC or data[-4:] != RSCC_MAGIC:
        raise FormatError('不是 RSCC 容器（首尾魔数不符：%r / %r）' % (data[:4], data[-4:]))
    cmode, block_size, total = struct.unpack_from('<3I', data, 4)
    if block_size == 0:
        raise FormatError('RSCC 的块大小为 0')
    if cmode != RSCC_MODE_ZSTD:
        raise FormatError('不支持的 RSCC 压缩模式 %d（仅支持 ZSTD）' % cmode)
    try:
        import zstandard
    except ImportError:
        raise FormatError('需要 zstandard 模块：pip install zstandard')
    count = total // block_size + 1
    sizes = struct.unpack_from('<%dI' % count, data, 16)
    pos = 16 + 4 * count
    out = bytearray()
    decompressor = zstandard.ZstdDecompressor()
    for index, size in enumerate(sizes):
        if index == count - 1 and total % block_size == 0:
            break  # 总长恰为块大小整数倍时，末块长度为 0
        if pos + size > len(data) - 4:
            raise FormatError('RSCC 数据块越界（第 %d 块）' % index)
        out += decompressor.decompress(data[pos:pos + size], max_output_size=block_size)
        pos += size
    if len(out) != total or pos != len(data) - 4:
        raise FormatError('RSCC 解压长度 %d 与头部声明 %d 不符，或数据块未恰好占满文件' % (len(out), total))
    return Unpacked(RSRC_MAGIC + bytes(out), cmode, block_size, 4)


def load_binary_resource(data):
    """接受 RSRC 或 RSCC 字节，返回 BinaryResource。"""
    if data[:4] == RSRC_MAGIC:
        return BinaryResource(data)
    unpacked = rscc_unpack(data)
    return BinaryResource(unpacked.rsrc, unpacked.offset_base)
