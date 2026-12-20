"""Read 64-bit little-endian Mach-O load commands and verify embedded code hashes."""
import hashlib
import struct

THIN = bytes.fromhex("cffaedfe")
FAT = bytes.fromhex("cafebabe")
HASHES = {1: "sha1", 2: "sha256", 3: "sha256", 4: "sha384"}


def slices(data):
    if data[:4] == THIN:
        return [data]
    if data[:4] == FAT:
        count, = struct.unpack_from(">I", data, 4)
        result = []
        for i in range(count):
            _, _, offset, size, _ = struct.unpack_from(">5I", data, 8 + 20*i)
            result.append(data[offset:offset + size])
        return result
    return []


def inspect(data, special=None, adhoc_identifier=None):
    """Return metadata for each architecture. Reject absent or mismatched code pages."""
    images = []
    for part in slices(data):
        if part[:4] != THIN:
            raise ValueError("Unsupported Mach-O slice")
        cpu, _, _, count = struct.unpack_from("<4I", part, 4)
        cursor = 32
        dependencies, paths = [], []
        signature = None
        minimum = None
        for _ in range(count):
            cmd, size = struct.unpack_from("<II", part, cursor)
            if size < 8:
                raise ValueError("Invalid Mach-O load command")
            if cmd in (0xc, 0x80000018, 0x8000001f, 0x80000023, 0x20, 0x8000001c):
                start, = struct.unpack_from("<I", part, cursor + 8)
                value = part[cursor + start:cursor + size].split(b"\0", 1)[0].decode()
                (paths if cmd == 0x8000001c else dependencies).append(value)
            if cmd == 0x1d:
                off, length = struct.unpack_from("<II", part, cursor+8)
                signature = part[off:off+length]
            if cmd == 0x32:
                platform, minimum = struct.unpack_from("<II", part, cursor+8)
                if platform != 1:
                    raise ValueError(f"Expected macOS, got platform {platform}")
            if cmd == 0x24:
                minimum, = struct.unpack_from("<I", part, cursor+8)
            cursor += size
        if not signature:
            raise ValueError("Mach-O lacks a signature")
        magic, total, n = struct.unpack_from(">III", signature)
        if magic != 0xfade0cc0 or not 12+8*n <= total <= len(signature):
            raise ValueError("Missing embedded signature superblob")
        slots = {}
        for i in range(n):
            slot, offset = struct.unpack_from(">II", signature, 12+8*i)
            if slot in slots or not 12+8*n <= offset <= total-8:
                raise ValueError("Invalid signature slot")
            size, = struct.unpack_from(">I", signature, offset+4)
            if size < 8 or offset+size > total:
                raise ValueError("Invalid signature blob")
            slots[slot] = signature[offset:offset+size]
        expected = dict(special or {})
        if adhoc_identifier:
            # A local ad-hoc signature has an empty CMS wrapper. It authenticates
            # the app's bytes against this seal, never a Developer ID certificate.
            if 2 not in slots or slots[2][:4] != bytes.fromhex("fade0c01"):
                raise ValueError("Expected the embedded requirements slot")
            if slots.get(65536, b"") not in (b"", bytes.fromhex("fade0b0100000008")):
                raise ValueError("Unexpected CMS certificate in an ad-hoc build")
            if off+length != len(part) or any(signature[total:]):
                raise ValueError("Unexpected data after the host signature")
            expected[2] = slots[2]
        directories = []
        for cd in slots.values():
            if cd[:4] != bytes.fromhex("fade0c02"):
                continue
            flags, hash_off, name_off, n_special, n_pages, limit = struct.unpack_from(">6I", cd, 12)
            hash_size, hash_type, _, shift = struct.unpack_from("4B", cd, 36)
            if adhoc_identifier and (not flags & 2 or limit != off or hash_type != 2 or hash_size != 32 or
                                     cd[name_off:].split(b"\0",1)[0] != adhoc_identifier.encode("utf-8")):
                raise ValueError("Invalid host signing identity or signing bounds")
            algo = HASHES[hash_type]
            page = 1 << shift if shift else limit
            if not page or n_pages != (limit + page - 1)//page:
                raise ValueError("Invalid signed page count")
            for index in range(n_pages):
                actual = hashlib.new(algo, part[index*page:min((index+1)*page,limit)]).digest()[:hash_size]
                if actual != cd[hash_off+index*hash_size:hash_off+(index+1)*hash_size]:
                    raise ValueError(f"Signed code page {index} differs")
            for slot, content in expected.items():
                pos = hash_off-slot*hash_size
                if slot > n_special or cd[pos:pos+hash_size] != hashlib.new(algo,content).digest()[:hash_size]:
                    raise ValueError(f"Invalid special slot {slot}")
            directories.append((hash_type, hashlib.new(algo, cd).digest()[:20]))
        if not directories:
            raise ValueError("No valid CodeDirectory")
        images.append(dict(cpu=cpu, minimum=minimum, dependencies=dependencies,
                           paths=paths, hashes=directories))
    return images
