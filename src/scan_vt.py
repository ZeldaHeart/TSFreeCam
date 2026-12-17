"""按虚表指针找同类实例：战斗相机侦测。

只读，不改任何内存。
"""
import struct, math, ctypes
from ctypes import wintypes as w
import ts_freecam as m

g = m.Game()
k32 = ctypes.windll.kernel32
k32.VirtualQueryEx.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
k32.ReadProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                 ctypes.POINTER(ctypes.c_size_t)]
hp = ctypes.windll.kernel32.OpenProcess(0x0410, False, g.pid)


class MBI(ctypes.Structure):
    _fields_ = [('BaseAddress', ctypes.c_void_p), ('AllocationBase', ctypes.c_void_p),
                ('AllocationProtect', w.DWORD), ('PartitionId', w.WORD),
                ('__pad', w.WORD), ('RegionSize', ctypes.c_size_t),
                ('State', w.DWORD), ('Protect', w.DWORD), ('Type', w.DWORD)]


def regions():
    out = []
    addr = 0
    while addr < 0x7fffffffffff:
        mbi = MBI()
        if not k32.VirtualQueryEx(hp, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        base = mbi.BaseAddress or 0
        size = mbi.RegionSize
        if mbi.State == 0x1000 and not (mbi.Protect & 0x100) and mbi.Protect in (0x04, 0x02, 0x40, 0x20, 0x08, 0x80):
            out.append((base, size))
        addr = base + size
    return out


def read(addr, n):
    buf = ctypes.create_string_buffer(n)
    got = ctypes.c_size_t(0)
    if k32.ReadProcessMemory(hp, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)) and got.value:
        return buf.raw[:got.value]
    return b''


def scan_value(val, chunk=4 << 20):
    pat = struct.pack('<Q', val)
    hits = []
    for base, size in regions():
        off = 0
        while off < size:
            n = min(chunk, size - off)
            data = read(base + off, n)
            if data:
                i = data.find(pat)
                while i >= 0:
                    hits.append(base + off + i)
                    i = data.find(pat, i + 1)
            off += n
    return hits


VT = 0x7ff698225b68      # 仅自测用：base + 相机虚表 RVA（正式代码走 addrs 表）

if __name__ == '__main__':
    try:
        import addrs
        VT = g.base + addrs.get('rva_cam_vtbl')
    except Exception:
        pass
    print('pid %d base %#x' % (g.pid, g.base))
    regs = regions()
    print('可读区域 %d 个  合计 %.1f MB' % (len(regs), sum(s for _, s in regs) / 1048576))
    hits = scan_value(VT)
    print('虚表 %#x 实例 %d 个' % (VT, len(hits)))
    for h in hits:
        b = read(h, 0x700)
        if len(b) < 0x700:
            continue
        fov, asp, u, near, far = struct.unpack_from('<5f', b, 0x6c4)
        q = struct.unpack_from('<4f', b, 0x70)
        p = struct.unpack_from('<3f', b, 0x80)
        n = math.sqrt(sum(x * x for x in q))
        flag = ''
        if abs(n - 1) < 0.05 and 0.05 < fov < 3 and abs(near) < 10 and 100 < far < 1e6:
            flag = '  <== 相机参数合理'
        print('%#x  fov=%.4f asp=%.3f near=%.3f far=%.0f  q=%s p=%s%s' % (
            h, fov, asp, near, far, tuple(round(x, 3) for x in q),
            tuple(round(x, 2) for x in p), flag))
