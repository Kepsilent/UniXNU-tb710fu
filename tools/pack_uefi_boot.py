#!/usr/bin/env python3
"""Pack the built SILICIUM UEFI FD into an Android v4 boot image.

BootShim source and mkbootimg live in the pinned uefi-sheng checkout. The
result is gzip(shim + FD), no ramdisk and no appended device tree; the stock
TB710FU boot images carry neither a ramdisk nor an FDT, so the vendor ABL
keeps supplying its own device tree.
"""

import argparse
import gzip
import json
import struct
import subprocess
import zlib
from pathlib import Path

FD_BASE = 0xA7100000
FD_SIZE = 0x300000


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fd', type=Path, required=True)
    parser.add_argument('--uefi', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()

    fd = args.fd.read_bytes()
    if len(fd) != FD_SIZE:
        raise SystemExit(f'FD is {len(fd)} bytes, expected {FD_SIZE:#x}')
    shim_src = args.uefi / 'BootShim/BootShim.S'
    mkbootimg = args.uefi / 'Resources/Scripts/mkbootimg.py'
    if not shim_src.is_file() or not mkbootimg.is_file():
        raise SystemExit('uefi-sheng checkout missing BootShim.S or mkbootimg.py')

    scratch = args.out.parent
    scratch.mkdir(parents=True, exist_ok=True)
    obj, shim_bin = scratch / 'shim.o', scratch / 'shim.bin'
    subprocess.run([
        'clang', '--target=aarch64-none-elf', '-c',
        f'-DFD_BASE={FD_BASE:#x}', f'-DFD_SIZE={FD_SIZE:#x}',
        '-DREQUIRES_KERNEL_HEADER=1', str(shim_src), '-o', str(obj),
    ], check=True)
    subprocess.run(['llvm-objcopy', '-O', 'binary', str(obj), str(shim_bin)], check=True)
    shim = shim_bin.read_bytes()
    if shim[56:60] != b'ARM\x64':
        raise SystemExit(f'shim ARM64 magic missing at 56: {shim[56:60]!r}')
    if struct.unpack_from('<QQ', shim, 8) != (FD_BASE, len(shim) + FD_SIZE):
        raise SystemExit('shim header does not describe shim+FD')

    combined = shim + fd
    kernel = gzip.compress(combined, mtime=0)
    kernel_path = scratch / 'Image.gz'
    ramdisk_path = scratch / 'ramdisk'
    kernel_path.write_bytes(kernel)
    ramdisk_path.write_bytes(b'')

    command = [
        'python3', str(mkbootimg), '--kernel', str(kernel_path),
        '--ramdisk', str(ramdisk_path), '--header_version', '4',
        '--pagesize', '4096', '-o', str(args.out),
    ]
    subprocess.run(command, check=True)

    data = args.out.read_bytes()
    if data[:8] != b'ANDROID!' or struct.unpack_from('<I', data, 40)[0] != 4:
        raise SystemExit('not an Android v4 boot image')
    kernel_size, ramdisk_size = struct.unpack_from('<II', data, 8)
    unpacker = zlib.decompressobj(16 + zlib.MAX_WBITS)
    if unpacker.decompress(data[4096:4096 + kernel_size]) != combined or not unpacker.eof:
        raise SystemExit('gzip(shim+FD) did not round-trip')
    if ramdisk_size:
        raise SystemExit('ramdisk must stay empty')

    report = {
        'image': str(args.out), 'bytes': len(data),
        'kernel_size': kernel_size, 'shim_bytes': len(shim),
        'fd_sha256': __import__('hashlib').sha256(fd).hexdigest(),
        'shim_sha256': __import__('hashlib').sha256(shim).hexdigest(),
        'image_sha256': __import__('hashlib').sha256(data).hexdigest(),
        'header_version': 4, 'ramdisk_bytes': 0, 'append_dtb': False,
        'readback': 'PASS',
    }
    (scratch / 'boot.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
