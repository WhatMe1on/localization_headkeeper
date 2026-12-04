# -*- coding: utf-8 -*-
"""Godot 4 OptimizedTranslation（``.translation``，未压缩 RSRC 二进制）的解析与重建。

布局依据 Godot 4.6 源码（二进制资源格式版本 6）：

* ``core/string/optimized_translation.{h,cpp}``：完美哈希表 + SMAZ 压缩字符串。
* ``core/io/resource_format_binary.{h,cpp}``：RSRC 容器与 Variant 编码。
* ``thirdparty/misc/smaz.c``：SMAZ 解压码本。

数据模型
--------
``hash_table``  int[prime]，``hash_table[hash(0, key) % prime]`` 是桶在 ``bucket_table``
                中的下标，``0xFFFFFFFF`` 表示空槽。
``bucket_table`` 扁平的变长桶：``[n, func, (key, str_offset, comp_size, uncomp_size) * n]``，
                其中 ``key == hash(func, key_text)``，func 是该桶的完美哈希参数。
``strings``     所有译文连续存放；``comp_size == uncomp_size`` 即明文，否则为 SMAZ。
"""
import struct

FNV_PRIME = 0x01000193
FNV_BASIS = 0x01000193

# resource_format_binary.cpp 的 Variant 类型码（独立于 Variant::Type 编号）
VARIANT_NIL = 1
VARIANT_BOOL = 2
VARIANT_INT = 3
VARIANT_FLOAT = 4
VARIANT_STRING = 5
VARIANT_PACKED_BYTE_ARRAY = 31
VARIANT_PACKED_INT32_ARRAY = 32
VARIANT_INT64 = 40
VARIANT_DOUBLE = 41
VARIANT_STRING_NAME = 44

RSRC_MAGIC = b'RSRC'
RSRC_FORMAT_VERSION = 6
RSRC_RESERVED_FIELDS = 11
FLAG_HAS_SCRIPT_CLASS = 8

# Translation 类的默认 locale；等于默认值时保存器不写 locale 属性
DEFAULT_LOCALE = 'en'
EMPTY_SLOT = 0xFFFFFFFF

PROPERTY_HASH_TABLE = 'hash_table'
PROPERTY_BUCKET_TABLE = 'bucket_table'
PROPERTY_STRINGS = 'strings'
PROPERTY_LOCALE = 'locale'


def godot_hash(seed, text):
    """OptimizedTranslation::hash()：以 seed 为初值的 FNV-1a，按 C 字符串语义遇 NUL 终止。"""
    d = seed & 0xFFFFFFFF
    if d == 0:
        d = FNV_BASIS
    if isinstance(text, str):
        text = text.encode('utf-8')
    for b in text:
        if b == 0:
            break
        d = ((d * FNV_PRIME) ^ b) & 0xFFFFFFFF
    return d


# SMAZ 解压码本（Godot thirdparty/misc/smaz.c 的 Smaz_rcb，254 项）。
#
# Copyright (c) 2006-2009, Salvatore Sanfilippo
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
#     * Redistributions of source code must retain the above copyright notice,
#       this list of conditions and the following disclaimer.
#     * Redistributions in binary form must reproduce the above copyright
#       notice, this list of conditions and the following disclaimer in the
#       documentation and/or other materials provided with the distribution.
#     * Neither the name of Smaz nor the names of its contributors may be used
#       to endorse or promote products derived from this software without
#       specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.
SMAZ_RCB = (
    b' ', b'the', b'e', b't', b'a', b'of',
    b'o', b'and', b'i', b'n', b's', b'e ',
    b'r', b' th', b' t', b'in', b'he', b'th',
    b'h', b'he ', b'to', b'\r\n', b'l', b's ',
    b'd', b' a', b'an', b'er', b'c', b' o',
    b'd ', b'on', b' of', b're', b'of ', b't ',
    b', ', b'is', b'u', b'at', b'   ', b'n ',
    b'or', b'which', b'f', b'm', b'as', b'it',
    b'that', b'\n', b'was', b'en', b'  ', b' w',
    b'es', b' an', b' i', b'\r', b'f ', b'g',
    b'p', b'nd', b' s', b'nd ', b'ed ', b'w',
    b'ed', b'http://', b'for', b'te', b'ing', b'y ',
    b'The', b' c', b'ti', b'r ', b'his', b'st',
    b' in', b'ar', b'nt', b',', b' to', b'y',
    b'ng', b' h', b'with', b'le', b'al', b'to ',
    b'b', b'ou', b'be', b'were', b' b', b'se',
    b'o ', b'ent', b'ha', b'ng ', b'their', b'"',
    b'hi', b'from', b' f', b'in ', b'de', b'ion',
    b'me', b'v', b'.', b've', b'all', b're ',
    b'ri', b'ro', b'is ', b'co', b'f t', b'are',
    b'ea', b'. ', b'her', b' m', b'er ', b' p',
    b'es ', b'by', b'they', b'di', b'ra', b'ic',
    b'not', b's, ', b'd t', b'at ', b'ce', b'la',
    b'h ', b'ne', b'as ', b'tio', b'on ', b'n t',
    b'io', b'we', b' a ', b'om', b', a', b's o',
    b'ur', b'li', b'll', b'ch', b'had', b'this',
    b'e t', b'g ', b'e\r\n', b' wh', b'ere', b' co',
    b'e o', b'a ', b'us', b' d', b'ss', b'\n\r\n',
    b'\r\n\r', b'="', b' be', b' e', b's a', b'ma',
    b'one', b't t', b'or ', b'but', b'el', b'so',
    b'l ', b'e s', b's,', b'no', b'ter', b' wa',
    b'iv', b'ho', b'e a', b' r', b'hat', b's t',
    b'ns', b'ch ', b'wh', b'tr', b'ut', b'/',
    b'have', b'ly ', b'ta', b' ha', b' on', b'tha',
    b'-', b' l', b'ati', b'en ', b'pe', b' re',
    b'there', b'ass', b'si', b' fo', b'wa', b'ec',
    b'our', b'who', b'its', b'z', b'fo', b'rs',
    b'>', b'ot', b'un', b'<', b'im', b'th ',
    b'nc', b'ate', b'><', b'ver', b'ad', b' we',
    b'ly', b'ee', b' n', b'id', b' cl', b'ac',
    b'il', b'</', b'rt', b' wi', b'div', b'e, ',
    b' it', b'whi', b' ma', b'ge', b'x', b'e c',
    b'men', b'.com',
)


class FormatError(Exception):
    """输入不是预期的 PCK / RSRC / OptimizedTranslation 数据。"""


def smaz_decompress(buf, outlen):
    """按 Godot 版 smaz_decompress 解压，返回 outlen 字节。"""
    out = bytearray()
    i = 0
    n = len(buf)
    while i < n and len(out) < outlen:
        c = buf[i]
        i += 1
        if c == 254:  # 单字节原样
            out.append(buf[i])
            i += 1
        elif c == 255:  # 原样串：1 字节 len-1，随后 len 字节
            runlen = buf[i] + 1
            i += 1
            out += buf[i:i + runlen]
            i += runlen
        else:
            out += SMAZ_RCB[c]
    if len(out) != outlen:
        raise FormatError('SMAZ 解压长度不符：期望 %d，得到 %d' % (outlen, len(out)))
    return bytes(out)


def _cstr(buf):
    """模拟 Godot String::utf8()：在首个 NUL 处截止。"""
    return buf.split(b'\0', 1)[0].decode('utf-8')


def _read_string(data, pos):
    (n,) = struct.unpack_from('<I', data, pos)
    pos += 4
    if pos + n > len(data):
        raise FormatError('RSRC 字符串越界 @%#x' % pos)
    return data[pos:pos + n], pos + n  # 含结尾 NUL


def _read_variant(data, pos):
    """返回 (类型码, payload 长度, 起始偏移)；payload 不含类型码本身。"""
    (vtype,) = struct.unpack_from('<I', data, pos)
    start = pos + 4
    if vtype == VARIANT_NIL:
        return vtype, 0, start
    if vtype in (VARIANT_BOOL, VARIANT_INT, VARIANT_FLOAT):
        return vtype, 4, start
    if vtype in (VARIANT_INT64, VARIANT_DOUBLE):
        return vtype, 8, start
    if vtype in (VARIANT_STRING, VARIANT_STRING_NAME):
        (n,) = struct.unpack_from('<I', data, start)
        return vtype, 4 + n, start
    if vtype == VARIANT_PACKED_BYTE_ARRAY:
        (n,) = struct.unpack_from('<I', data, start)
        return vtype, 4 + n + (-n) % 4, start  # 数据后补齐到 4 字节
    if vtype == VARIANT_PACKED_INT32_ARRAY:
        (n,) = struct.unpack_from('<I', data, start)
        return vtype, 4 + n * 4, start
    raise FormatError('不支持的 Variant 类型码 %d @%#x' % (vtype, pos))


def _int_array(prop):
    """解析 PackedInt32Array 属性：payload = [u32 元素数][元素…]。"""
    if prop.vtype != VARIANT_PACKED_INT32_ARRAY:
        raise FormatError('属性 %s 应为 PackedInt32Array，实际类型码 %d' % (prop.name, prop.vtype))
    (count,) = struct.unpack_from('<I', prop.payload, 0)
    if len(prop.payload) != 4 + count * 4:
        raise FormatError('属性 %s 长度字段 %d 与实际字节数 %d 不符' % (prop.name, count, len(prop.payload)))
    return list(struct.unpack_from('<%dI' % count, prop.payload, 4))


class RsrcProperty:
    """资源的一个已序列化属性。payload 含类型码之后的全部字节（含补齐）。"""

    __slots__ = ('name_index', 'name', 'vtype', 'payload')

    def __init__(self, name_index, name, vtype, payload):
        self.name_index = name_index
        self.name = name
        self.vtype = vtype
        self.payload = payload

    def string_value(self):
        if self.vtype not in (VARIANT_STRING, VARIANT_STRING_NAME):
            raise FormatError('属性 %s 不是字符串' % self.name)
        return _cstr(self.payload[4:])

    def encode(self):
        """原样序列化：[属性名索引][类型码][payload]。"""
        return struct.pack('<II', self.name_index, self.vtype) + self.payload


def _string_prop(name_index, value):
    raw = value.encode('utf-8') + b'\0'
    return struct.pack('<III', name_index, VARIANT_STRING, len(raw)) + raw


class RsrcFile:
    """解析后的 RSRC 容器。只保留重建 OptimizedTranslation 所需的定位信息。"""

    def __init__(self, data):
        self.data = data
        if data[:4] != RSRC_MAGIC:
            raise FormatError('不是 RSRC 资源')
        big_endian, real64, major, minor, fmt = struct.unpack_from('<5I', data, 4)
        if big_endian or real64:
            raise FormatError('不支持大端 / real64 的 RSRC 资源')
        if fmt != RSRC_FORMAT_VERSION:
            raise FormatError('不支持的 RSRC 格式版本 %d（仅支持 %d）' % (fmt, RSRC_FORMAT_VERSION))
        self.engine_version = (major, minor)
        pos = 24
        self.resource_class, pos = _read_string(data, pos)
        self.importmd_offset = struct.unpack_from('<Q', data, pos)[0]
        pos += 8
        (flags,) = struct.unpack_from('<I', data, pos)
        pos += 4
        self.uid = struct.unpack_from('<q', data, pos)[0]
        pos += 8
        if flags & FLAG_HAS_SCRIPT_CLASS:
            _, pos = _read_string(data, pos)
        pos += RSRC_RESERVED_FIELDS * 4
        (count,) = struct.unpack_from('<I', data, pos)
        pos += 4
        self.string_table = []
        for _ in range(count):
            raw, pos = _read_string(data, pos)
            self.string_table.append(_cstr(raw))
        (ext_count,) = struct.unpack_from('<I', data, pos)
        pos += 4
        for _ in range(ext_count):
            _, pos = _read_string(data, pos)  # type
            _, pos = _read_string(data, pos)  # path
            if flags & 2:
                pos += 8  # uid
        (int_count,) = struct.unpack_from('<I', data, pos)
        pos += 4
        self.internal_offsets = []
        for _ in range(int_count):
            _, pos = _read_string(data, pos)  # path
            (offset,) = struct.unpack_from('<Q', data, pos)
            pos += 8
            self.internal_offsets.append(offset)

    def read_resource(self, index):
        """返回 (属性名计数字段的偏移, 属性列表)。"""
        pos = self.internal_offsets[index]
        _, pos = _read_string(self.data, pos)  # type
        count_offset = pos
        (count,) = struct.unpack_from('<I', self.data, pos)
        pos += 4
        props = []
        for _ in range(count):
            (name_index,) = struct.unpack_from('<I', self.data, pos)
            if name_index >= len(self.string_table):
                raise FormatError('属性名索引 %d 越界' % name_index)
            vtype, length, start = _read_variant(self.data, pos + 4)
            pos = start + length
            props.append(RsrcProperty(name_index, self.string_table[name_index], vtype,
                                      bytes(self.data[start:pos])))
        return count_offset, props, pos


class Entry:
    """桶中的一个条目；index 是按 ``hash_table → bucket`` 遍历顺序的全局序号。"""

    __slots__ = ('index', 'slot', 'bucket_index', 'elem_index', 'func', 'key',
                 'str_offset', 'comp_size', 'uncomp_size')

    def __init__(self, **fields):
        for name, value in fields.items():
            setattr(self, name, value)


class OptimizedTranslation:
    """可解析、可重建的 OptimizedTranslation 二进制。"""

    def __init__(self, data):
        rsrc = RsrcFile(data)
        if len(rsrc.internal_offsets) != 1:
            raise FormatError('预期 1 个内部资源，实际 %d 个' % len(rsrc.internal_offsets))
        if rsrc.resource_class != b'OptimizedTranslation\0':
            raise FormatError('资源类型不是 OptimizedTranslation')
        self.data = bytes(data)
        self.rsrc = rsrc
        self.prop_count_offset, self.props, end = rsrc.read_resource(0)
        self.tail = self.data[end:]  # 文件末尾魔数 "RSRC"
        if self.tail != RSRC_MAGIC:
            raise FormatError('资源尾部不是 RSRC 魔数：%r' % self.tail[:16])
        by_name = {}
        for prop in self.props:
            if prop.name in by_name:
                raise FormatError('属性 %s 重复' % prop.name)
            by_name[prop.name] = prop
        for name in (PROPERTY_HASH_TABLE, PROPERTY_BUCKET_TABLE, PROPERTY_STRINGS):
            if name not in by_name:
                raise FormatError('缺少属性 %s' % name)
        self.hash_table = _int_array(by_name[PROPERTY_HASH_TABLE])
        self.bucket_table = _int_array(by_name[PROPERTY_BUCKET_TABLE])
        strings_prop = by_name[PROPERTY_STRINGS]
        if strings_prop.vtype != VARIANT_PACKED_BYTE_ARRAY:
            raise FormatError('属性 strings 应为 PackedByteArray')
        (n,) = struct.unpack_from('<I', strings_prop.payload, 0)
        self.strings = strings_prop.payload[4:4 + n]
        self.locale = by_name[PROPERTY_LOCALE].string_value() if PROPERTY_LOCALE in by_name else DEFAULT_LOCALE
        self.entries = self._walk()
        self._by_bucket_key = {(entry.bucket_index, entry.key): entry for entry in self.entries}

    def _walk(self):
        """展开全部桶并校验它们连续覆盖整个 bucket_table。"""
        entries = []
        cursor = 0
        for slot, head in enumerate(self.hash_table):
            if head == EMPTY_SLOT:
                continue
            if head != cursor:
                raise FormatError('hash_table[%d] 指向 %d，预期紧接上一桶的 %d' % (slot, head, cursor))
            if head + 2 > len(self.bucket_table):
                raise FormatError('bucket_table 越界 @%d' % head)
            size = self.bucket_table[head]
            func = self.bucket_table[head + 1]
            for j in range(size):
                elem_index = head + 2 + j * 4
                if len(self.bucket_table) < elem_index + 4:
                    raise FormatError('bucket_table 越界 @%d' % elem_index)
                key, str_offset, comp_size, uncomp_size = self.bucket_table[elem_index:elem_index + 4]
                if str_offset + comp_size > len(self.strings):
                    raise FormatError('strings 越界：ofs=%d comp=%d len=%d' % (str_offset, comp_size, len(self.strings)))
                entries.append(Entry(index=len(entries), slot=slot, bucket_index=head, elem_index=elem_index,
                                     func=func, key=key, str_offset=str_offset,
                                     comp_size=comp_size, uncomp_size=uncomp_size))
            cursor = head + 2 + size * 4
        if cursor != len(self.bucket_table):
            raise FormatError('桶未覆盖整个 bucket_table：%d / %d' % (cursor, len(self.bucket_table)))
        return entries

    def text(self, entry):
        """按 get_message() 的语义解码一个条目的译文。"""
        stored = self.strings[entry.str_offset:entry.str_offset + entry.comp_size]
        if entry.comp_size == entry.uncomp_size:
            return _cstr(stored[:entry.uncomp_size])
        return _cstr(smaz_decompress(stored, entry.uncomp_size))

    def lookup(self, key_text):
        """返回 key_text 对应的条目；不存在返回 None。"""
        head = self.hash_table[godot_hash(0, key_text) % len(self.hash_table)]
        if head == EMPTY_SLOT:
            return None
        wanted = godot_hash(self.bucket_table[head + 1], key_text)
        return self._by_bucket_key.get((head, wanted))

    def rebuild(self, texts, locale=None):
        """用新译文重建二进制。

        texts 与 entries 等长；元素为 str 时该条目改写为明文（末尾加 NUL，comp_size == uncomp_size），
        为 None 时原样保留。locale 为 None 表示沿用当前 locale。
        """
        if len(texts) != len(self.entries):
            raise ValueError('译文数量 %d 与条目数 %d 不符' % (len(texts), len(self.entries)))
        target_locale = self.locale if locale is None else locale
        items = []
        for entry, text in zip(self.entries, texts):
            if text is None:
                stored = self.strings[entry.str_offset:entry.str_offset + entry.comp_size]
                comp_size, uncomp_size = entry.comp_size, entry.uncomp_size
            else:
                if '\0' in text:
                    raise ValueError('第 %d 条译文含 NUL 字符' % entry.index)
                stored = text.encode('utf-8') + b'\0'
                comp_size = uncomp_size = len(stored)
            items.append((entry, stored, comp_size, uncomp_size))

        # strings 块沿用原物理顺序，因此全为 None 时空操作重建逐字节复原。
        out_strings = bytearray()
        bucket_table = list(self.bucket_table)
        for entry, stored, comp_size, uncomp_size in sorted(items, key=lambda item: item[0].str_offset):
            bucket_table[entry.elem_index + 1:entry.elem_index + 4] = [len(out_strings), comp_size, uncomp_size]
            out_strings += stored

        parts = []
        for prop in self.props:
            if prop.name == PROPERTY_BUCKET_TABLE:
                parts.append(struct.pack('<III', prop.name_index, VARIANT_PACKED_INT32_ARRAY, len(bucket_table)))
                parts.append(struct.pack('<%dI' % len(bucket_table), *bucket_table))
            elif prop.name == PROPERTY_STRINGS:
                parts.append(struct.pack('<III', prop.name_index, VARIANT_PACKED_BYTE_ARRAY, len(out_strings)))
                parts.append(bytes(out_strings))
                parts.append(b'\0' * (-len(out_strings) % 4))
            elif prop.name == PROPERTY_LOCALE:
                if target_locale != self.locale:
                    parts.append(_string_prop(prop.name_index, target_locale))
                else:
                    parts.append(prop.encode())
            else:
                parts.append(prop.encode())
        prop_count = len(self.props)

        has_locale = any(prop.name == PROPERTY_LOCALE for prop in self.props)
        if not has_locale and target_locale != DEFAULT_LOCALE:
            # 原表无 locale 属性（等于类默认值）；改为其他 locale 时需补写，位置与官方导入器一致（最前）。
            parts.insert(0, _string_prop(self.rsrc.string_table.index(PROPERTY_LOCALE), target_locale))
            prop_count += 1

        head = bytearray(self.data[:self.prop_count_offset + 4])
        struct.pack_into('<I', head, self.prop_count_offset, prop_count)
        return bytes(head) + b''.join(parts) + self.tail


def same_layout(a, b):
    """两张表的 hash_table 与全部桶的 (size, func, key) 序列是否完全一致。"""
    if a.hash_table != b.hash_table or len(a.entries) != len(b.entries):
        return False
    for x, y in zip(a.entries, b.entries):
        if (x.slot, x.bucket_index, x.func, x.key) != (y.slot, y.bucket_index, y.func, y.key):
            return False
    return True
