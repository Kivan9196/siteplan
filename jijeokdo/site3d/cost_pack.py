"""Recompress only the last model.dat entry of a supported SketchUp container."""

import hashlib
from pathlib import Path
import shutil
import struct
import tempfile
import zipfile
import zlib


_CHUNK = 1024 * 1024
_ZIP32_LIMIT = 0xFFFFFFFF
_MAGIC = bytes.fromhex('fffeff0e') + 'SketchUp Model'.encode('utf-16le')
_PLACEHOLDER = bytes.fromhex('01001000') + bytes(16)
_END = struct.Struct('<4s4H2IH')
_CENTRAL = struct.Struct('<4s6H3I5H2I')
_LOCAL = struct.Struct('<4s5H3I2H')


class _Unsupported(ValueError):
    pass


def _require(check):
    if not check:
        raise _Unsupported


def _layout(source, archive, size):
    # Supported wrappers have a terminal, comment-free ZIP32 EOCD and no intervening records.
    source.seek(size - _END.size)
    eocd = bytearray(source.read(_END.size))
    sig, disk, cd_disk, count_on_disk, count, cd_size, cd_offset, comment = _END.unpack(eocd)
    _require(sig == bytes.fromhex('504b0506') and disk == cd_disk == comment == 0 and count_on_disk == count)
    _require(0 < count < 0xFFFF and cd_size != _ZIP32_LIMIT and cd_offset != _ZIP32_LIMIT)
    infos = archive.infolist()
    start = size - _END.size - cd_size
    prefix = start - cd_offset
    _require(prefix >= len(_MAGIC) and start == archive.start_dir and len(infos) == count)
    _require(not archive.comment and len({entry.orig_filename for entry in infos}) == count)
    source.seek(0)
    _require(source.read(len(_MAGIC)) == _MAGIC)
    source.seek(start)
    central = bytearray(source.read(cd_size))
    cursor = 0
    end_of_local = prefix
    for index, entry in enumerate(infos):
        fields = _CENTRAL.unpack_from(central, cursor)
        sig, _, _, flags, method, _, _, crc, compressed, size_raw, name_len, extra_len, comment_len, disk, _, _, offset = fields
        _require(sig == bytes.fromhex('504b0102') and disk == extra_len == comment_len == 0 and name_len > 0)
        _require(compressed != _ZIP32_LIMIT and size_raw != _ZIP32_LIMIT and offset != _ZIP32_LIMIT)
        _require(not flags & ~0x0806 and method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
        _require(entry.header_offset == prefix + offset == end_of_local and crc == entry.CRC)
        _require((compressed, size_raw, flags, method) == (entry.compress_size, entry.file_size, entry.flag_bits, entry.compress_type))
        name = bytes(central[cursor + _CENTRAL.size:cursor + _CENTRAL.size + name_len])
        _require(len(name) == name_len and bytes(1) not in name)
        source.seek(entry.header_offset)
        sig, _, local_flags, local_method, _, _, local_crc, local_size, local_raw, local_name_len, local_extra_len = _LOCAL.unpack(source.read(_LOCAL.size))
        _require(sig == bytes.fromhex('504b0304') and (flags, method, crc, compressed, size_raw) ==
                 (local_flags, local_method, local_crc, local_size, local_raw))
        _require(local_name_len == name_len and source.read(name_len) == name)
        # SketchUp reserves two all-zero 64-bit fields even when the entry is ordinary ZIP32.
        _require(local_extra_len in (0, len(_PLACEHOLDER)) and source.read(local_extra_len) in (b'', _PLACEHOLDER))
        data_pos = source.tell()
        end_of_local = data_pos + compressed
        if index == count - 1:
            _require(name == b'model.dat' and flags == 6 and method == zipfile.ZIP_DEFLATED and size_raw > 0)
            target = (entry, data_pos, cursor)
        cursor += _CENTRAL.size + name_len
    _require(cursor == cd_size and end_of_local == start)
    return target, central, eocd


def _entries(archive):
    """Hash the decoded bytes of every entry; ZipFile checks each CRC through EOF."""
    result = []
    for entry in archive.infolist():
        with archive.open(entry) as stream:
            result.append((entry.orig_filename, entry.CRC, entry.file_size,
                           hashlib.file_digest(stream, 'sha256').digest()))
    return result


def _copy_exact(source, destination, count):
    while count:
        part = source.read(min(count, _CHUNK))
        if not part:
            raise EOFError('Truncated SketchUp container')
        destination.write(part)
        count -= len(part)


def _recompress(source, entry, start, packed):
    source.seek(start)
    inflate = zlib.decompressobj(-15)
    deflate = zlib.compressobj(level=9, method=zlib.DEFLATED, wbits=-15, memLevel=8)
    remaining = entry.compress_size
    length = checksum = 0

    def emit(data):
        nonlocal length, checksum
        length += len(data)
        _require(length <= entry.file_size)
        checksum = zlib.crc32(data, checksum)
        packed.write(deflate.compress(data))

    while remaining:
        chunk = source.read(min(65536, remaining))
        _require(bool(chunk))
        remaining -= len(chunk)
        while chunk:
            emit(inflate.decompress(chunk, _CHUNK))
            _require(not inflate.unused_data and (not inflate.eof or remaining == 0))
            chunk = inflate.unconsumed_tail
    emit(inflate.flush())
    _require(inflate.eof and length == entry.file_size and checksum == entry.CRC)
    packed.write(deflate.flush())


def _write_candidate(source, archive, initial_size, directory):
    (entry, data_pos, entry_cursor), central, eocd = _layout(source, archive, initial_size)
    with tempfile.TemporaryFile(dir=directory) as packed:
        _recompress(source, entry, data_pos, packed)
        revised = packed.tell()
        saved = entry.compress_size - revised
        if saved <= 0:
            return None, 'no_saving'

        old_cd_offset = struct.unpack_from('<I', eocd, 16)[0]
        struct.pack_into('<I', eocd, 16, old_cd_offset - saved)
        struct.pack_into('<I', central, entry_cursor + 20, revised)
        current = None
        try:
            with tempfile.NamedTemporaryFile(dir=directory, suffix='.skp', delete=False) as output:
                current = Path(output.name)
                source.seek(0)
                # Preserve the wrapper, preceding entries and the target's complete raw header.
                _copy_exact(source, output, entry.header_offset + 18)
                output.write(struct.pack('<I', revised))
                source.seek(4, 1)
                _copy_exact(source, output, data_pos - source.tell())
                packed.seek(0)
                shutil.copyfileobj(packed, output, _CHUNK)
                output.write(central)
                output.write(eocd)
            _require(current.stat().st_size == initial_size - saved)
            with zipfile.ZipFile(current) as verification, current.open('rb') as retry:
                _layout(retry, verification, initial_size - saved)
                _require(_entries(archive) == _entries(verification))
            result, current = current, None
            return result, 'compacted'
        finally:
            if current is not None:
                current.unlink(missing_ok=True)


def _identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def compact(path):
    """Atomically replace an eligible temporary SKP if every decoded ZIP entry matches."""
    path = Path(path)
    size = 0
    candidate = None
    try:
        stat = path.stat()
        size = stat.st_size
        _require(not path.is_symlink() and path.is_file() and path.suffix.lower() == '.skp')
        _require(_END.size + len(_MAGIC) < size < _ZIP32_LIMIT)
        with path.open('rb') as source, zipfile.ZipFile(source) as archive:
            candidate, status = _write_candidate(source, archive, size, path.parent)
        if candidate is None:
            return dict(before=size, after=size, saved=0, status=status)
        _require(_identity(path.stat()) == _identity(stat) and not path.is_symlink())
        result_size = candidate.stat().st_size
        shutil.copystat(path, candidate)
        candidate.replace(path)
        return dict(before=size, after=result_size, saved=size - result_size, status='compacted')
    except _Unsupported:
        status = 'unsupported'
    except (OSError, ValueError, EOFError, struct.error, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error):
        status = 'invalid_or_unavailable'
    finally:
        if candidate is not None:
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass
    return dict(before=size, after=size, saved=0, status=status)
