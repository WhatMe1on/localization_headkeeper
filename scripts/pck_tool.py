# -*- coding: utf-8 -*-
"""Godot 4 PCK v4 工具：读取原包、提取单文件、应用覆盖/删除后重建，以及安装与还原。

PCK v4 布局（head_keeper.pck 实测）::

    0   "GDPC"        magic
    4   u32           格式版本（4）
    8   u32 u32 u32   引擎 major / minor / patch
    20  u32           flags：bit0 目录加密，bit1 PACK_REL_FILEBASE（偏移相对 file_base）
    24  u64           file_base（112）
    32  u64           dir_base（目录表的绝对偏移，写出后回填）
    40  ...           保留，填充 0 至 file_base
    file_base         文件数据，每个文件起始位置按 16 字节对齐
    dir_base          u32 文件数，随后每条：
                        u32 路径长度（已按 4 字节对齐，含 NUL 填充）+ 路径字节
                        u64 偏移 + u64 大小 + 16 字节 MD5 + u32 条目 flags

重建时保持头部前 file_base 字节与原包一致，只回填 dir_base。
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

MAGIC = b'GDPC'
FORMAT_VERSION = 4
FLAG_PACK_DIR_ENCRYPTED = 1 << 0
FLAG_PACK_REL_FILEBASE = 1 << 1
FLAG_FILE_ENCRYPTED = 1 << 0
HEADER_SIZE = 112
DATA_ALIGNMENT = 16
PATH_ALIGNMENT = 4

GAME_DIR_CANDIDATES = ('HeadKeeper Playtest', 'HeadKeeper')
GAME_PCK_NAME = 'head_keeper.pck'


def _steam_library_roots():
    """返回本机所有可能的 Steam 库根目录（通过注册表 + libraryfolders.vdf 探测）。"""
    roots = []
    seen = set()

    def add(p):
        if not p:
            return
        norm = os.path.normpath(p.strip().strip('"'))
        key = norm.lower()
        if key not in seen and os.path.isdir(norm):
            seen.add(key)
            roots.append(norm)

    steam_roots = []
    if sys.platform == 'win32':
        try:
            import winreg
            for hive, subkey, valname in (
                (winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam', 'SteamPath'),
                (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath'),
                (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Valve\Steam', 'InstallPath'),
            ):
                try:
                    with winreg.OpenKey(hive, subkey) as k:
                        val, _ = winreg.QueryValueEx(k, valname)
                        if val:
                            steam_roots.append(val)
                            add(val)
                except OSError:
                    pass
        except ImportError:
            pass
    else:
        for cand in (
            os.path.expanduser('~/.local/share/Steam'),
            os.path.expanduser('~/.steam/steam'),
            os.path.expanduser('~/Library/Application Support/Steam'),
        ):
            if os.path.isdir(cand):
                steam_roots.append(cand)
                add(cand)

    # 解析每个 Steam 安装目录下的 steamapps/libraryfolders.vdf
    for sr in steam_roots:
        vdf = os.path.join(sr, 'steamapps', 'libraryfolders.vdf')
        if os.path.isfile(vdf):
            try:
                text = open(vdf, 'r', encoding='utf-8', errors='replace').read()
                for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                    add(m.group(1).replace('\\\\', '\\'))
            except OSError:
                pass

    # 常见默认目录兜底
    if sys.platform == 'win32':
        for drive in ('C', 'D', 'E', 'F', 'G'):
            add(f'{drive}:\\Program Files (x86)\\Steam')
            add(f'{drive}:\\Steam')
            add(f'{drive}:\\SteamLibrary')
    return roots


def find_game_pck():
    """自动探测 HeadKeeper 的 head_keeper.pck 路径；未找到时返回空字符串。"""
    env_pck = os.environ.get('HEADKEEPER_PCK', '').strip().strip('"')
    if env_pck:
        if os.path.isdir(env_pck):
            env_pck = os.path.join(env_pck, GAME_PCK_NAME)
        return env_pck

    for lib in _steam_library_roots():
        for game_dir in GAME_DIR_CANDIDATES:
            cand = os.path.join(lib, 'steamapps', 'common', game_dir, GAME_PCK_NAME)
            if os.path.isfile(cand) or os.path.isfile(cand + '.bak'):
                return cand
    return ''


DEFAULT_PCK = find_game_pck()
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DIST = os.path.join(ROOT, 'dist', 'head_keeper.pck')


class PckError(Exception):
    """PCK 数据损坏或操作不合法。"""


def normalize_pck_path(path):
    """去掉 res:// 前缀并统一斜杠，得到 PCK 目录中的路径写法。"""
    path = path.replace('\\', '/')
    if path.startswith('res://'):
        path = path[6:]
    return path


def _md5(data):
    return hashlib.md5(data).digest()


class PckEntry:
    """目录中的一个文件。offset 是相对 file_base 的偏移。"""

    __slots__ = ('path', 'data', 'offset', 'md5', 'flags')

    def __init__(self, path, data, offset, md5, flags):
        self.path = path
        self.data = data
        self.offset = offset
        self.md5 = md5
        self.flags = flags

    def __repr__(self):
        return 'PckEntry(%r, %d bytes)' % (self.path, len(self.data))


class PckArchive:
    def __init__(self, header, entries):
        self.header = bytes(header)
        self.entries = entries  # 目录顺序
        self.engine_version = struct.unpack_from('<3I', self.header, 8)
        self.flags = struct.unpack_from('<I', self.header, 20)[0]
        self.file_base = struct.unpack_from('<Q', self.header, 24)[0]
        self.dir_base = struct.unpack_from('<Q', self.header, 32)[0]
        self._by_path = None

    @classmethod
    def load(cls, path, verify_md5=True):
        """读取 PCK v4。verify_md5 为真时校验每个文件与目录记录的 MD5 一致。"""
        with open(path, 'rb') as f:
            data = f.read()
        return cls.parse(data, path, verify_md5)

    @classmethod
    def parse(cls, data, name='<memory>', verify_md5=True):
        if len(data) < HEADER_SIZE or data[:4] != MAGIC:
            raise PckError('%s：不是 GDPC 包' % name)
        version, = struct.unpack_from('<I', data, 4)
        if version != FORMAT_VERSION:
            raise PckError('%s：不支持的 PCK 格式版本 %d（仅支持 %d）' % (name, version, FORMAT_VERSION))
        flags, file_base, dir_base = struct.unpack_from('<IQQ', data, 20)
        if flags & FLAG_PACK_DIR_ENCRYPTED:
            raise PckError('%s：目录已加密，不支持' % name)
        if not HEADER_SIZE <= file_base <= dir_base <= len(data):
            raise PckError('%s：头部偏移越界（file_base=%d dir_base=%d size=%d）'
                           % (name, file_base, dir_base, len(data)))
        relative = bool(flags & FLAG_PACK_REL_FILEBASE)
        entries = []
        pos = dir_base
        count, = struct.unpack_from('<I', data, pos)
        pos += 4
        for _ in range(count):
            if pos + 4 + 36 > len(data):  # 路径长度字段 + 偏移/大小/MD5/flags
                raise PckError('%s：目录表越界 @%d' % (name, pos))
            path_len, = struct.unpack_from('<I', data, pos)
            pos += 4
            if pos + path_len + 36 > len(data):
                raise PckError('%s：目录项越界 @%d' % (name, pos))
            path = data[pos:pos + path_len].split(b'\0', 1)[0].decode('utf-8')
            pos += path_len
            stored_offset, size = struct.unpack_from('<QQ', data, pos)
            pos += 16
            md5 = data[pos:pos + 16]
            pos += 16
            entry_flags, = struct.unpack_from('<I', data, pos)
            pos += 4
            if entry_flags & FLAG_FILE_ENCRYPTED:
                raise PckError('%s：文件已加密，不支持：%s' % (name, path))
            start = stored_offset if relative else stored_offset - file_base
            if start + size > dir_base - file_base:
                raise PckError('%s：文件数据越界：%s' % (name, path))
            content = data[file_base + start:file_base + start + size]
            if verify_md5 and _md5(content) != md5:
                raise PckError('%s：MD5 不符：%s' % (name, path))
            entries.append(PckEntry(path, content, start, md5, entry_flags))
        if pos != len(data):
            raise PckError('%s：目录表之后有 %d 字节多余数据' % (name, len(data) - pos))
        return cls(data[:file_base], entries)

    def has(self, path):
        return normalize_pck_path(path) in self._index()

    def read(self, path):
        """提取单个文件的内容；不存在时抛 KeyError。"""
        return self._index()[normalize_pck_path(path)].data

    def _index(self):
        if self._by_path is None:
            self._by_path = {entry.path: entry for entry in self.entries}
        return self._by_path

    def rebuild(self, overrides=None, deletes=None):
        """应用覆盖（新增或替换）与删除，返回重建后的 PCK 字节。

        保留原包的文件物理顺序与目录顺序（按路径字节序），因此空操作重建与原包逐字节一致。
        不修改归档自身，同一归档可以反复以不同的覆盖/删除参数重建。
        """
        overrides = {normalize_pck_path(k): v for k, v in (overrides or {}).items()}
        deletes = {normalize_pck_path(p) for p in (deletes or [])}
        index = self._index()
        clash = sorted(deletes & set(overrides))
        if clash:
            raise PckError('同一路径既覆盖又删除：%s' % ', '.join(clash))
        missing = sorted(deletes - set(index))
        if missing:
            raise PckError('要删除的路径不在包内：%s' % ', '.join(missing))
        for path, content in overrides.items():
            if not isinstance(content, (bytes, bytearray)):
                raise PckError('覆盖内容必须是 bytes：%s' % path)

        # 物理顺序：原文件保持相对位置（被替换的占原位），新增文件追加在数据区末尾。
        physical = []
        for entry in sorted(self.entries, key=lambda e: e.offset):
            if entry.path in deletes:
                continue
            if entry.path in overrides:
                content = bytes(overrides.pop(entry.path))
                physical.append(PckEntry(entry.path, content, 0, _md5(content), entry.flags))
            else:
                physical.append(PckEntry(entry.path, entry.data, 0, entry.md5, entry.flags))
        for path in sorted(overrides):  # 新增文件
            physical.append(PckEntry(path, bytes(overrides[path]), 0, _md5(overrides[path]), 0))

        out = bytearray(self.header)
        for entry in physical:
            out += b'\0' * (-len(out) % DATA_ALIGNMENT)
            entry.offset = len(out) - self.file_base
            out += entry.data
        out += b'\0' * (-len(out) % DATA_ALIGNMENT)
        dir_base = len(out)
        out += struct.pack('<I', len(physical))
        for entry in sorted(physical, key=lambda e: e.path.encode('utf-8')):
            raw = entry.path.encode('utf-8')
            raw += b'\0' * (-len(raw) % PATH_ALIGNMENT)
            offset = entry.offset if self.flags & FLAG_PACK_REL_FILEBASE else entry.offset + self.file_base
            out += struct.pack('<I', len(raw)) + raw
            out += struct.pack('<QQ16sI', offset, len(entry.data), entry.md5, entry.flags)
        struct.pack_into('<Q', out, 32, dir_base)
        return bytes(out)

    def save(self, path, overrides=None, deletes=None):
        """重建并写出到 path；成功后返回新包的 PckArchive。"""
        data = self.rebuild(overrides, deletes)
        tmp_path = path + '.tmp'
        with open(tmp_path, 'wb') as f:
            f.write(data)
        os.replace(tmp_path, path)
        return PckArchive.parse(data, path)


def base_archive_path(pck_path):
    """重建的基准包：优先取原始备份 *.pck.bak，避免在已打补丁的包上叠加。"""
    backup = pck_path + '.bak'
    return backup if os.path.exists(backup) else pck_path


def backup_original(pck_path):
    """确保存在 *.pck.bak；已有备份时绝不覆盖。返回 (备份路径, 是否新建)。"""
    backup = pck_path + '.bak'
    if os.path.exists(backup):
        return backup, False
    with open(pck_path, 'rb') as f:
        data = f.read()
    tmp_path = backup + '.tmp'
    with open(tmp_path, 'wb') as f:
        f.write(data)
    os.replace(tmp_path, backup)
    return backup, True


def install_pck(patch_path, pck_path):
    """用 patch_path 替换 pck_path。替换前强制备份为 *.pck.bak（已有则不覆盖）。"""
    if os.path.abspath(patch_path) == os.path.abspath(pck_path):
        raise PckError('补丁包不能与目标包是同一个文件')
    patch = PckArchive.load(patch_path)  # 安装前确认补丁包完好
    backup, created = backup_original(pck_path)
    tmp_path = pck_path + '.new'
    with open(patch_path, 'rb') as src, open(tmp_path, 'wb') as dst:
        dst.write(src.read())
    os.replace(tmp_path, pck_path)
    return backup, created, patch


def restore_pck(pck_path):
    """从 *.pck.bak 还原。"""
    backup = pck_path + '.bak'
    if not os.path.exists(backup):
        raise PckError('找不到备份，无法还原：%s' % backup)
    PckArchive.load(backup)  # 还原前确认备份完好
    tmp_path = pck_path + '.restore'
    with open(backup, 'rb') as src, open(tmp_path, 'wb') as dst:
        dst.write(src.read())
    os.replace(tmp_path, pck_path)
    return backup


def _collect_changes(args):
    overrides, deletes = {}, []
    if args.manifest:
        with open(args.manifest, 'r', encoding='utf-8') as f:
            manifest = json.load(f)
        base_dir = os.path.dirname(os.path.abspath(args.manifest))
        for pck_path, local in manifest.get('overrides', {}).items():
            local_path = local if os.path.isabs(local) else os.path.join(base_dir, local)
            with open(local_path, 'rb') as f:
                overrides[normalize_pck_path(pck_path)] = f.read()
        deletes += [normalize_pck_path(p) for p in manifest.get('deletes', [])]
    for item in args.set or []:
        pck_path, sep, local = item.partition('=')
        if not sep:
            raise PckError('--set 格式应为 PCK路径=本地文件：%s' % item)
        with open(local, 'rb') as f:
            overrides[normalize_pck_path(pck_path)] = f.read()
    deletes += [normalize_pck_path(p) for p in args.delete or []]
    return overrides, deletes


def cmd_list(args):
    archive = PckArchive.load(args.pck, verify_md5=False)
    for entry in archive.entries:
        print('%10d  %s  %s' % (len(entry.data), entry.md5.hex(), entry.path))
    return 0


def cmd_extract(args):
    archive = PckArchive.load(args.pck, verify_md5=False)
    path = normalize_pck_path(args.path)
    if not archive.has(path):
        raise PckError('包内不存在：%s' % path)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, 'wb') as f:
        f.write(archive.read(path))
    print('已提取 %s（%d 字节）-> %s' % (path, os.path.getsize(args.out), args.out))
    return 0


def cmd_test_roundtrip(args):
    """往返打包：空操作重建后重新加载，校验文件数、逐文件 MD5 与整包字节。"""
    archive = PckArchive.load(args.pck)
    rebuilt = archive.rebuild()
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, 'wb') as f:
        f.write(rebuilt)
    try:
        reloaded = PckArchive.load(args.out)  # 重新加载时逐文件校验目录记录的 MD5
    finally:
        if not args.keep:
            os.remove(args.out)

    expected = {entry.path: entry.md5 for entry in archive.entries}
    mismatched = []
    for entry in reloaded.entries:
        if entry.path not in expected:
            mismatched.append(entry.path + '（多出）')
        elif expected.pop(entry.path) != entry.md5:
            mismatched.append(entry.path)
    missing = sorted(expected)
    with open(args.pck, 'rb') as f:
        byte_identical = hashlib.md5(f.read()).digest() == hashlib.md5(rebuilt).digest()
    header_kept = reloaded.header[:32] == archive.header[:32] and reloaded.header[40:] == archive.header[40:]
    passed = len(reloaded.entries) == len(archive.entries) and not mismatched and not missing \
        and header_kept and byte_identical

    print('原包      : %s' % args.pck)
    print('包信息    : 引擎 %s，格式版本 %d，flags 0x%x，file_base %d，dir_base %d' % (
        '.'.join(map(str, archive.engine_version)), FORMAT_VERSION, archive.flags, archive.file_base, archive.dir_base))
    print('文件数    : %d' % len(reloaded.entries))
    print('逐文件 MD5: %d / %d 一致' % (len(reloaded.entries) - len(mismatched), len(archive.entries)))
    print('头部      : %s' % ('与原包一致（仅回填 dir_base）' if header_kept else '与原包不一致'))
    print('整包字节  : %s' % ('与原包完全一致' if byte_identical else '与原包不一致'))
    print('临时文件  : %s（%s）' % (args.out, '已保留' if args.keep else '已清理'))
    for path in mismatched:
        print('  MD5 不一致: %s' % path)
    for path in missing:
        print('  丢失: %s' % path)
    print('test-roundtrip %s' % ('通过' if passed else '失败'))
    return 0 if passed else 1


def cmd_build(args):
    overrides, deletes = _collect_changes(args)
    base_path = args.base or base_archive_path(args.pck)
    archive = PckArchive.load(base_path)
    added = sorted(set(overrides) - set(archive._index()))
    result = archive.save(args.out, overrides, deletes)
    print('基准包    : %s' % base_path)
    print('覆盖/新增 : %d（其中新增 %d），删除 %d' % (len(overrides), len(added), len(deletes)))
    print('输出      : %s（%d 个文件，%d 字节）' % (args.out, len(result.entries), os.path.getsize(args.out)))
    return 0


def cmd_install(args):
    patch_path = args.patch
    if patch_path is None:
        patch_path = DEFAULT_DIST
        base = base_archive_path(args.pck)
        if os.path.getmtime(patch_path) < os.path.getmtime(base):
            raise PckError('补丁包比基准包旧，请先重新 build：%s' % patch_path)
    backup, created, patch = install_pck(patch_path, args.pck)
    print('备份      : %s（%s）' % (backup, '新建' if created else '已存在，未覆盖'))
    print('已安装    : %s -> %s（%d 个文件）' % (patch_path, args.pck, len(patch.entries)))
    return 0


def cmd_restore(args):
    backup = restore_pck(args.pck)
    print('已还原    : %s -> %s' % (backup, args.pck))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description='Godot 4 PCK v4 工具（HeadKeeper 汉化）')
    sub = parser.add_subparsers(dest='command', required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--pck', default=DEFAULT_PCK, help='游戏包路径（默认：%(default)s）')

    listing = sub.add_parser('list', parents=[common], help='列出包内文件')
    listing.set_defaults(func=cmd_list)

    extract = sub.add_parser('extract', parents=[common], help='提取单个文件')
    extract.add_argument('path', help='包内路径，可带 res:// 前缀')
    extract.add_argument('--out', required=True)
    extract.set_defaults(func=cmd_extract)

    roundtrip = sub.add_parser('test-roundtrip', parents=[common], help='往返打包并校验完整性')
    roundtrip.add_argument('--out', default=os.path.join(ROOT, 'tmp', 'test_roundtrip.pck'))
    roundtrip.add_argument('--keep', action='store_true', help='校验后保留临时包')
    roundtrip.set_defaults(func=cmd_test_roundtrip)

    build = sub.add_parser('build', parents=[common], help='应用覆盖/删除并输出新包')
    build.add_argument('--base', help='基准包（默认：*.pck.bak，不存在则用原包）')
    build.add_argument('--out', default=DEFAULT_DIST)
    build.add_argument('--set', action='append', metavar='PCK_PATH=FILE', help='新增或替换文件，可重复')
    build.add_argument('--del', dest='delete', action='append', metavar='PCK_PATH', help='删除条目，可重复')
    build.add_argument('--manifest', help='JSON 清单：{"overrides": {"res://…": "本地文件"}, "deletes": […]}')
    build.set_defaults(func=cmd_build)

    install = sub.add_parser('install', parents=[common], help='备份原包后安装补丁包')
    install.add_argument('--patch', help='要安装的包（默认：dist/head_keeper.pck）')
    install.set_defaults(func=cmd_install)

    restore = sub.add_parser('restore', parents=[common], help='从 *.pck.bak 还原')
    restore.set_defaults(func=cmd_restore)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (PckError, OSError, KeyError) as e:
        print('错误: %s' % e)
        return 1


if __name__ == '__main__':
    sys.exit(main())
