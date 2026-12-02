#!/usr/bin/env python3
"""Inspect a stopped server's AOF or create a checked recovery copy."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import struct
import tempfile
import zlib


def inspect(source):
    source.seek(0)
    if source.read(8) != b'MEMLOG01':
        raise ValueError('invalid AOF header')
    good_bytes, records, last_timestamp = 8, 0, 0
    while True:
        header = source.read(8)
        if not header:
            return {'records': records, 'valid_bytes': good_bytes, 'incomplete_tail': False}
        if len(header) != 8:
            break
        length, checksum = struct.unpack('<II', header)
        if not 12 <= length <= (32 << 20) + 8:
            raise ValueError(f'invalid record size at byte {good_bytes}')
        data = source.read(length)
        if len(data) != length:
            break
        if zlib.crc32(data) != checksum:
            raise ValueError(f'checksum mismatch at byte {good_bytes}')
        timestamp, count = struct.unpack_from('<QI', data)
        if not last_timestamp <= timestamp <= 2**63 - 1 or not 1 <= count <= 200000:
            raise ValueError('invalid timestamp or argument count')
        position, command = 12, None
        for index in range(count):
            if position + 4 > length:
                raise ValueError('truncated argument length')
            size, = struct.unpack_from('<I', data, position)
            position += 4
            if size > length - position:
                raise ValueError('truncated argument')
            if index == 0:
                command = data[position:position + size]
            position += size
        if position != length or command not in (b'set', b'del', b'zadd', b'zrem', b'pexpire', b'vset'):
            raise ValueError('invalid command record')
        records += 1
        last_timestamp = timestamp
        good_bytes += 8 + length
    return {'records': records, 'valid_bytes': good_bytes, 'incomplete_tail': True}


def recovery_copy(source, target, length):
    target = Path(target).resolve()
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.aof-copy-', delete=False) as output:
            temporary = Path(output.name)
            source.seek(0)
            remaining = length
            while remaining:
                chunk = source.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError('source changed during copy')
                output.write(chunk)
                remaining -= len(chunk)
            output.flush()
            os.fsync(output.fileno())
        # Publish atomically without replacing an existing path, including symlinks.
        os.link(temporary, target)
        temporary.unlink()
        temporary = None
        directory = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('--recover-to', metavar='NEW_FILE', help='copy the valid prefix into a new file')
    args = parser.parse_args()
    try:
        with open(args.source, 'rb') as source:
            fcntl.flock(source, fcntl.LOCK_SH | fcntl.LOCK_NB)
            report = inspect(source)
            if args.recover_to:
                recovery_copy(source, args.recover_to, report['valid_bytes'])
                report['recovery_copy'] = args.recover_to
        print(json.dumps(report, indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f'AOF inspection failed: {error}\n')


if __name__ == '__main__':
    main()
