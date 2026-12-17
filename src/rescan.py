# -*- coding: utf-8 -*-
"""rescan.py —— 游戏更新后重新定位地址表

用法
    python rescan.py                 扫描游戏 exe，更新 freecam_addrs.json
    python rescan.py --check         只检查「地址表 vs 当前 exe」，不写文件
    python rescan.py --exe PATH      指定游戏 exe
    python rescan.py --no-live       不读游戏进程（默认游戏在跑就顺带定位 dt）

能自动找回的
    注入点（野外每帧提交相机）   原版 22 字节机器码签名
    战斗提交函数                 原版 28 字节机器码签名 + 函数体特征消歧
    相机虚表                     11 个槽指向的函数首字节指纹
    UI 隐藏 / 过场相机虚表       RTTI 类名 → 类型描述符 → COL → 虚表指针
    UI 隐藏 3 处入口补丁          原版字节签名（唯一命中才写表）
    .data 段范围                  PE 节表
    dt 与全局指针                静态在文件里是零填充，找不到；
                                 游戏运行时用内存扫描定位（pausectl 也会自己兜底）
    过场事件静态指针             同上，运行时沿 game_global 链定位 CEventManager 后扫 .data

任何一项找不到/有歧义都只会「沿用旧值」并打印说明，不会写错地址；
uihide 打补丁前还会逐字节校验原版机器码，地址不对时自动退回对象表方案。

思路是「用原版机器码当路标」：代码搬了家，但字节还在。
"""
import ctypes
import json
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import addrs

IMAGE_BASE = 0x140000000
DEFAULT_EXE = (r'C:\Program Files (x86)\Steam\steamapps\common'
               r'\Digimon Story Time Stranger\Digimon Story Time Stranger.exe')
# 源码在 FreeCam\src\，地址表在上一级 FreeCam\；如果在别处（扁平布局）就写到同目录
_TABLE_DIR = os.path.dirname(HERE) if os.path.basename(HERE).lower() == 'src' else HERE
TABLE_FILE = os.path.join(_TABLE_DIR, 'freecam_addrs.json')


# ---------------------------------------------------------------- PE
class PE:
    def __init__(self, data):
        self.d = data
        e = struct.unpack_from('<I', data, 0x3c)[0]
        nsec = struct.unpack_from('<H', data, e + 6)[0]
        optsz = struct.unpack_from('<H', data, e + 20)[0]
        off = e + 24 + optsz
        self.secs = []
        for _ in range(nsec):
            nm = data[off:off + 8].rstrip(b'\x00').decode('latin1')
            vsz, va, rsz, ro = struct.unpack_from('<IIII', data, off + 8)
            self.secs.append((nm, va, vsz, ro, rsz))
            off += 40

    def sec(self, name):
        for s in self.secs:
            if s[0] == name:
                return s
        return None

    def rva_span(self, name):
        s = self.sec(name)
        if not s:
            return None
        return s[1], s[1] + max(s[2], s[4])

    def off_of(self, rva):
        for nm, va, vsz, ro, rsz in self.secs:
            if va <= rva < va + max(vsz, rsz):
                o = ro + (rva - va)
                return o if 0 <= o < ro + rsz else None
        return None

    def rva_of_off(self, off):
        for nm, va, vsz, ro, rsz in self.secs:
            if ro <= off < ro + rsz:
                return va + (off - ro)
        return None


# ---------------------------------------------------------------- 工具
def find_all(d, sig):
    out = []
    p = d.find(sig)
    while p != -1:
        out.append(p)
        p = d.find(sig, p + 1)
    return out


def rm_disp(reg, off, rm):
    """[base+off] 的 ModRM(+disp)：rm 3=rbx 2=rdx 0=rax"""
    if off == 0:
        return bytes([(reg << 3) | rm])
    if -128 <= off <= 127:
        return bytes([0x40 | (reg << 3) | rm, off & 0xFF])
    return bytes([0x80 | (reg << 3) | rm]) + struct.pack('<i', off)


def _int(v):
    return int(v, 0) if isinstance(v, str) else int(v)


# ---------------------------------------------------------------- 定位
def locate_hook(pe, d, sig):
    hits = find_all(d, sig)
    rvas = [pe.rva_of_off(h) for h in hits]
    return (rvas[0] if len(rvas) == 1 else None), rvas


def locate_set(pe, d, sig, off_pos, off_quat):
    """多候选用「函数体里写了 pos/quat 字段」消歧（apply camera request 的特征）"""
    cands = []
    for h in find_all(d, sig):
        body = d[h:h + 0x180]
        has_pos = b'\x0f\x11' + rm_disp(0, off_pos, 0) in body
        has_quat = b'\x0f\x11' + rm_disp(0, off_quat, 0) in body
        cands.append((pe.rva_of_off(h), has_pos and has_quat))
    good = [r for r, ok in cands if ok]
    return (good[0] if len(good) == 1 else None), [r for r, _ in cands], len(good)


def locate_cut_vtbl(pe, d, rva_site, field_vt):
    """过场相机虚表：vtable+0x38 槽指向「应用相机」函数（与野外相机是同一个函数）。
    在 .rdata/.data 里找所有指向该函数的指针，vtable 基址 = 指针位置 - 0x38；
    排除野外相机虚表，剩下那个还要满足前几个槽的函数首字节特征。"""
    try:
        import numpy as np
    except ImportError:
        return None, ''
    span = pe.rva_span('.text')
    if not span:
        return None, '没有 .text 段'
    t0, t1 = IMAGE_BASE + span[0], IMAGE_BASE + span[1]
    target = IMAGE_BASE + rva_site
    cands = []
    for name in ('.rdata', '.data'):
        s = pe.sec(name)
        if not s:
            continue
        raw = d[s[3]:s[3] + s[4]]
        q = np.frombuffer(raw[:len(raw) // 8 * 8], dtype='<u8')
        for i in np.flatnonzero(q == np.uint64(target)):
            vt = s[1] + int(i) * 8 - 0x38
            if vt == field_vt:
                continue
            # 校验槽 0/1/2/3 的函数首字节
            ok = True
            for slot, head in ((0, '48895c2408574883ec20'),
                               (1, '48895c24205556574154'),
                               (2, '488b4148c3cccccccccc'),
                               (3, '488b4150c3cccccccccc')):
                o = pe.off_of(vt + slot * 8)
                if o is None:
                    ok = False
                    break
                fn = int.from_bytes(d[o:o + 8], 'little')
                if not (t0 <= fn < t1):
                    ok = False
                    break
                fo = pe.off_of(fn - IMAGE_BASE)
                if fo is None or d[fo:fo + len(head) // 2].hex() != head:
                    ok = False
                    break
            if ok:
                cands.append(vt)
    if len(cands) == 1:
        return cands[0], ''
    return None, ('找到 %d 个候选' % len(cands)) if cands else '未找到'


# 原先写死在 uihide.py / cutcam.py 里的虚表：按 RTTI 类名定位（类名比函数字节稳定得多）
# (地址表键, RTTI 类型描述符名, 报告标签)
RTTI_VTBLS = (
    ('rva_ui_part_vt', '.?AVAUIPartsBase@@', 'UI 部件虚表'),
    ('rva_ui_text_vt', '.?AVCUIScriptText@@', 'UI 文字虚表'),
    ('rva_cammgr_vt', '.?AVEventVista@@', '过场相机管理器虚表'),
    ('rva_cgc_vt', '.?AVCGameCamera@@', '过场游戏相机虚表'),
)


def locate_vtbl_by_rtti(pe, d, name):
    """通过 RTTI 类名定位虚表：
        ".?AVFoo@@" 字符串 → 类型描述符（字符串地址 - 16）
        → .rdata 里的 COL（sig=1，+12=td_rva，+20=自身 RVA）
        → .rdata/.data 里指向 COL 的 8 字节指针（位置 + 8 即虚表基址）
    返回 (rva, 说明)；0 个或多个候选都返回 (None, 说明)。"""
    try:
        import numpy as np
    except ImportError:
        return None, '缺少 numpy，跳过 RTTI 虚表定位（pip install numpy）'
    rd = pe.sec('.rdata')
    if not rd:
        return None, '没有 .rdata 段'
    raw = d[rd[3]:rd[3] + rd[4]]
    pat = b'\x00' + name.encode('latin1') + b'\x00'
    cands = set()
    col_hit = False
    p = d.find(pat)
    while p != -1:
        name_rva = pe.rva_of_off(p + 1)
        if name_rva is not None and name_rva >= 16:
            td_rva = name_rva - 16
            pat_td = struct.pack('<I', td_rva)
            q = raw.find(pat_td)
            while q != -1:
                off = q - 12
                if off >= 0 and off % 4 == 0 and off + 24 <= len(raw):
                    sig, a, b = struct.unpack_from('<III', raw, off)
                    td, _chd, selfr = struct.unpack_from('<III', raw, off + 12)
                    col_rva = rd[1] + off
                    if sig == 1 and a == 0 and b == 0 and td == td_rva and selfr == col_rva:
                        col_hit = True
                        for sn in ('.rdata', '.data'):
                            s = pe.sec(sn)
                            if not s:
                                continue
                            rr = d[s[3]:s[3] + s[4]]
                            n = len(rr) // 8
                            if n <= 0:
                                continue
                            arr = np.frombuffer(rr[:n * 8], dtype='<u8')
                            for i in np.flatnonzero(arr == np.uint64(IMAGE_BASE + col_rva)):
                                cands.add(s[1] + int(i) * 8 + 8)
                q = raw.find(pat_td, q + 1)
        p = d.find(pat, p + 1)
    if len(cands) == 1:
        return next(iter(cands)), 'RTTI 类名唯一'
    if cands:
        return None, 'RTTI 命中 %d 个候选' % len(cands)
    return None, ('COL 未找到引用' if col_hit else '未找到 RTTI 类名')


def locate_vtbl(pe, d, heads):
    """在 .rdata/.data 里找「连续 N 个指针都指向 .text，且函数首字节对得上」的表"""
    try:
        import numpy as np
    except ImportError:
        return None, 0, 0, '缺少 numpy，跳过虚表定位（pip install numpy）'
    span = pe.rva_span('.text')
    if not span:
        return None, 0, 0, '没有 .text 段'
    t0, t1 = IMAGE_BASE + span[0], IMAGE_BASE + span[1]
    k = len(heads)
    best = []
    for name in ('.rdata', '.data'):
        s = pe.sec(name)
        if not s:
            continue
        raw = d[s[3]:s[3] + s[4]]
        n = len(raw) // 8
        if n <= k:
            continue
        q = np.frombuffer(raw[:n * 8], dtype='<u8')
        m = (q >= t0) & (q < t1)
        if not m.any():
            continue
        run = np.convolve(m.astype(np.int16), np.ones(k, np.int16), 'valid') == k
        for i in np.flatnonzero(run):
            score = 0
            for j, h in enumerate(heads):
                fo = pe.off_of(int(q[i + j]) - IMAGE_BASE)
                if fo is not None and d[fo:fo + len(h) // 2].hex() == h:
                    score += 1
            best.append((score, s[1] + int(i) * 8))
    if not best:
        return None, 0, 0, ''
    best.sort(reverse=True)
    (score, rva) = best[0]
    return rva, score, k, ''


# ---------------------------------------------------------------- 运行时（可选）
def live_dt(rva_data, size_data, old_dt=None):
    """游戏在跑时扫 .data，找「连续采样都在变、值像帧间隔」的 float。
    多个候选时取「离地址表旧偏移最近」的那个（比取最小值可靠得多）。
    返回 (rva, value, 候选数) 或 (None, None, 0)。"""
    try:
        import numpy as np
    except ImportError:
        return None, None, 0
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    k32.ReadProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_size_t,
                                      ctypes.POINTER(ctypes.c_size_t)]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]

    import ts_freecam as m
    pid = m.find_proc(m.EXE_NAME)
    if not pid:
        return None, None, 0
    h = k32.OpenProcess(0x410, False, pid)      # QUERY_INFORMATION|VM_READ
    if not h:
        return None, None, 0
    base = m.module_base(pid)
    if not base:
        k32.CloseHandle(h)
        return None, None, 0

    def rd(a, n):
        buf = ctypes.create_string_buffer(n)
        got = ctypes.c_size_t(0)
        if not k32.ReadProcessMemory(h, ctypes.c_void_p(a), buf, n, ctypes.byref(got)):
            return None
        return buf.raw[:got.value]

    try:
        snaps = []
        for _ in range(3):
            snaps.append(rd(base + rva_data, size_data))
            time.sleep(0.08)
    finally:
        k32.CloseHandle(h)
    if any(not s or len(s) != size_data for s in snaps):
        return None, None, 0
    fa = [np.frombuffer(s, dtype='<f4') for s in snaps]
    n = min(len(x) for x in fa)
    fa = [x[:n] for x in fa]
    # 连续三次都在变、且值在 20~500 帧/秒 对应区间
    mask = ((fa[0] != fa[1]) & (fa[1] != fa[2]) &
            (fa[2] > 0.002) & (fa[2] < 0.05))
    idx = np.flatnonzero(mask)
    if not len(idx):
        return None, None, 0
    if old_dt is not None:
        old_idx = (old_dt - rva_data) // 4          # 换算成 float 下标
        pos = int(np.argmin(np.abs(idx.astype('int64') - old_idx)))
    else:
        pos = int(np.argmin(fa[2][idx]))    # 没有参照就取最小的（仍可能误判，仅兜底）
    j = int(idx[pos])
    return rva_data + j * 4, float(fa[2][j]), int(len(idx))


def live_ev_static(rva_game_global, rva_data, size_data, old_rva,
                   rva_cammgr_vt, rva_cgc_vt):
    """游戏在跑时定位「CEventManager 静态指针」在 .data 里的偏移。
    该变量在文件里是零填充，静态找不到，只能运行时：
      1) 从 game_global 沿 系统容器→Field→EventManager 链拿到 CEventManager；
      2) 扫 .data 里所有等于该指针的槽位；
      3) 多个候选取离旧偏移最近者。
    返回 (rva, 候选数) 或 (None, 0)。"""
    try:
        import numpy as np
    except ImportError:
        return None, 0
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    k32.ReadProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_size_t,
                                      ctypes.POINTER(ctypes.c_size_t)]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]

    import ts_freecam as m
    pid = m.find_proc(m.EXE_NAME)
    if not pid:
        return None, 0
    h = k32.OpenProcess(0x410, False, pid)      # QUERY_INFORMATION|VM_READ
    if not h:
        return None, 0
    base = m.module_base(pid)
    if not base:
        k32.CloseHandle(h)
        return None, 0

    def rd(a, n):
        buf = ctypes.create_string_buffer(n)
        got = ctypes.c_size_t(0)
        if not k32.ReadProcessMemory(h, ctypes.c_void_p(a), buf, n, ctypes.byref(got)):
            return None
        return buf.raw[:got.value]

    def q(a):
        b = rd(a, 8)
        return struct.unpack('<Q', b)[0] if b and len(b) == 8 else 0

    def sane(v):
        return 0x10000 <= v < 0x7FFFFFFFFFFF

    try:
        a = q(base + rva_game_global)
        if not sane(a):
            return None, 0
        a = q(a + 0x368)
        if not sane(a):
            return None, 0
        a = q(a + 0x6a0)
        if not sane(a):
            return None, 0
        a = q(a + 0x70)
        if not sane(a):
            return None, 0
        ev = q(a + 0x350)
        if not sane(ev):
            return None, 0
        mgr = q(ev + 0x150)
        if not sane(mgr) or q(mgr) != base + rva_cammgr_vt:
            return None, 0
        cgc = q(mgr + 0xe0)
        if not sane(cgc) or q(cgc) != base + rva_cgc_vt:
            return None, 0
        raw = rd(base + rva_data, size_data)
        if not raw or len(raw) != size_data:
            return None, 0
        arr = np.frombuffer(raw[:len(raw) // 8 * 8], dtype='<u8')
        idx = np.flatnonzero(arr == np.uint64(ev))
        if not len(idx):
            return None, 0
        old_idx = (old_rva - rva_data) // 8
        pos = int(np.argmin(np.abs(idx.astype('int64') - old_idx)))
        return rva_data + int(idx[pos]) * 8, int(len(idx))
    except Exception:
        return None, 0
    finally:
        k32.CloseHandle(h)


# ---------------------------------------------------------------- 打印
def fmt_rva(v):
    return '-' if v is None else '0x%x' % v


def report(rows):
    w = max(len(r[0]) for r in rows)
    for name, old, new, note in rows:
        print('  %-*s  %-12s %-12s %s' % (w, name, old, new, note))


# ---------------------------------------------------------------- 主流程
def main():
    args = sys.argv[1:]
    check_only = '--check' in args
    no_live = '--no-live' in args
    exe = None
    for i, a in enumerate(args):
        if a == '--exe' and i + 1 < len(args):
            exe = args[i + 1]
        elif a.startswith('--exe='):
            exe = a.split('=', 1)[1]

    if not exe:
        for cand in (addrs.table().get('game', {}).get('exe_path'), DEFAULT_EXE):
            if cand and os.path.isfile(cand):
                exe = cand
                break
    if not exe or not os.path.isfile(exe):
        print('找不到游戏 exe。用 --exe 指定路径，例如：')
        print('  python rescan.py --exe "D:\\Steam\\...\\Digimon Story Time Stranger.exe"')
        return 2

    st = os.stat(exe)
    size, sha = addrs.fingerprint(exe)
    print('游戏 exe  %s' % exe)
    print('  大小 %d    sha256 %s...' % (size, sha[:16]))
    print('  编译时间 %s' % time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime)))
    print()

    d = open(exe, 'rb').read()
    pe = PE(d)
    old = addrs.table()
    oa, osig, og = old['addrs'], old['sigs'], old.get('game', {})

    new = {}
    rows = []

    # 注入点
    rva, hits = locate_hook(pe, d, addrs.sig('hook'))
    new['rva_hook'] = rva
    rows.append(('相机注入点', fmt_rva(_int(oa['rva_hook'])), fmt_rva(rva),
                 '字节签名唯一' if rva is not None else
                 ('命中 %d 处，无法确定' % len(hits) if hits else '签名未找到（代码变了）')))

    # 战斗提交函数
    rva, cands, ngood = locate_set(pe, d, addrs.sig('set'),
                                   _int(oa['off_rig_pos']), _int(oa['off_rig_quat']))
    new['rva_set'] = rva
    rows.append(('战斗提交函数', fmt_rva(_int(oa['rva_set'])), fmt_rva(rva),
                 '签名 + 函数体特征唯一' if rva is not None else
                 ('候选 %d 个，特征符合 %d 个' % (len(cands), ngood))))

    # 相机虚表
    heads = [h.replace(' ', '') for h in osig.get('vtbl_fn_heads', [])]
    rva, score, k, err = locate_vtbl(pe, d, heads)
    new['rva_cam_vtbl'] = rva
    rows.append(('相机虚表', fmt_rva(_int(oa['rva_cam_vtbl'])), fmt_rva(rva),
                 ('%d/%d 个槽函数头匹配' % (score, k)) if rva is not None else (err or '未找到')))

    # 过场相机钩点（应用相机函数，虚表+0x38 槽）
    rva, hits = locate_hook(pe, d, addrs.sig('cut_site'))
    new['rva_cut_site'] = rva
    rows.append(('过场相机钩点', fmt_rva(_int(oa['rva_cut_site'])), fmt_rva(rva),
                 '字节签名唯一' if rva is not None else
                 ('命中 %d 处，无法确定' % len(hits) if hits else '签名未找到（代码变了）')))

    # 过场相机虚表：+0x38 槽指向过场钩点，且不是野外相机虚表
    field_vt_for_cut = new.get('rva_cam_vtbl') or _int(oa['rva_cam_vtbl'])
    cut_site_rva = new.get('rva_cut_site') or _int(oa['rva_cut_site'])
    cut_vt, cut_err = locate_cut_vtbl(pe, d, cut_site_rva, field_vt_for_cut)
    if cut_vt is not None:
        new['rva_cut_vt'] = cut_vt
    rows.append(('过场相机虚表', fmt_rva(_int(oa['rva_cut_vt'])), fmt_rva(cut_vt),
                 'vtable+0x38 = 过场钩点（与野外虚表区分）' if cut_vt is not None
                 else (cut_err or '未找到（沿用旧值）')))

    # UI 隐藏 / 过场相机虚表（按 RTTI 类名）
    for key, cls, label in RTTI_VTBLS:
        vt, err = locate_vtbl_by_rtti(pe, d, cls)
        if vt is not None:
            new[key] = vt
        rows.append((label, fmt_rva(_int(oa.get(key, 0))), fmt_rva(vt),
                     (err + '（%s）' % cls) if vt is not None
                     else (err + '（沿用旧值）')))

    # UI 隐藏 3 处入口补丁（原版字节签名，唯一命中才更新）
    for sig_key, addr_key, label in (('ui_part_ctor', 'rva_ui_part_ctor', 'UI补丁·构造默认可见'),
                                     ('ui_part_vis', 'rva_ui_part_vis', 'UI补丁·可见性推送'),
                                     ('ui_text_setvis', 'rva_ui_text_setvis', 'UI补丁·文本可见性入口')):
        rva, hits = locate_hook(pe, d, addrs.sig(sig_key))
        if rva is not None:
            new[addr_key] = rva
        rows.append((label, fmt_rva(_int(oa.get(addr_key, 0))), fmt_rva(rva),
                     '字节签名唯一' if rva is not None else
                     ('命中 %d 处，无法确定（沿用旧值）' % len(hits) if hits
                      else '签名未找到（沿用旧值）')))

    # .data 段（注意：未初始化尾部只在 VirtualSize 里，SizeOfRawData 会偏小）
    ds = pe.sec('.data')
    if ds:
        new['rva_data'] = ds[1]
        new['size_data'] = max(ds[2], ds[4])
    rows.append(('.data 段', '0x%x/%d' % (_int(oa['rva_data']), _int(oa['size_data'])),
                 ('0x%x/%d' % (ds[1], max(ds[2], ds[4]))) if ds else '-',
                 'PE 节表 VirtualSize' if ds else '没有 .data 段'))

    rows.append(('帧间隔 dt', fmt_rva(_int(oa['rva_dt'])), '-', '静态不可见（.data 零填充）'))
    rows.append(('全局指针', fmt_rva(_int(oa['rva_game_global'])), '-', '静态不可见（.data 零填充）'))
    rows.append(('过场事件静态指针', fmt_rva(_int(oa['rva_ev_static'])), '-', '静态不可见（.data 零填充）'))

    report(rows)
    print()

    # 运行时补 dt
    dt_rva = None
    if not no_live:
        rva_data = new.get('rva_data', _int(oa['rva_data']))
        size_data = new.get('size_data', _int(oa['size_data']))
        dt_rva, val, ncand = live_dt(rva_data, size_data, _int(oa['rva_dt']))
        if dt_rva:
            print('运行时扫描：帧间隔候选 %d 个，取离旧偏移最近者 0x%x = %.6f（约 %.0f 帧/秒）'
                  % (ncand, dt_rva, val, 1.0 / val if val else 0))
            old_dt = _int(oa['rva_dt'])
            print('            旧表 0x%x  %s' % (old_dt, '一致' if dt_rva == old_dt else '需要更新'))
            new['rva_dt'] = dt_rva
        elif not no_live:
            print('运行时扫描：游戏没在运行，dt 沿用旧值（pausectl 运行时也会自己兜底）')
        # 过场事件静态指针（同样只能运行时定位）
        ev_rva, ev_n = live_ev_static(_int(oa['rva_game_global']), rva_data, size_data,
                                      _int(oa['rva_ev_static']),
                                      new.get('rva_cammgr_vt') or _int(oa['rva_cammgr_vt']),
                                      new.get('rva_cgc_vt') or _int(oa['rva_cgc_vt']))
        if ev_rva:
            old_ev = _int(oa['rva_ev_static'])
            print('运行时扫描：事件管理器静态指针候选 %d 个，取离旧偏移最近者 0x%x（旧表 0x%x %s）'
                  % (ev_n, ev_rva, old_ev, '一致' if ev_rva == old_ev else '需要更新'))
            new['rva_ev_static'] = ev_rva
        else:
            print('运行时扫描：事件管理器静态指针未定位（沿用旧值）')
    print()

    # 结论
    changed = {k: v for k, v in new.items() if v is not None and v != _int(oa.get(k, -1))}
    same_fp = size == og.get('size') and sha == og.get('sha256')
    # 外部 json 缺少新增字段（例如后来加入地址表的 UI 隐藏 / 过场相机 RVA）时也重写一次
    try:
        with open(TABLE_FILE, encoding='utf-8') as f:
            _raw = json.load(f)
    except Exception:
        _raw = {}
    _file_addrs = set((_raw.get('addrs') or {}).keys())
    _file_sigs = set((_raw.get('sigs') or {}).keys())
    _missing = ([k for k in addrs.DEFAULTS['addrs'] if k not in _file_addrs] +
                [k for k in addrs.DEFAULTS['sigs'] if k not in _file_sigs])
    fatal = any(oa.get(k) and new.get(k) is None
                for k in ('rva_hook', 'rva_set', 'rva_cam_vtbl', 'rva_data', 'rva_cut_site'))

    if not changed and same_fp and not _missing:
        print('地址表与当前 exe 完全一致，不需要更新。')
        return 0
    if _missing:
        print('地址表缺少 %d 个字段（%s），将补全。' % (len(_missing), ', '.join(_missing)))
    if fatal:
        print('有项目定位失败，没有写文件。可以：')
        print('  * 确认没有装别的 mod 改过 exe（Steam「验证文件完整性」可还原）')
        print('  * 或手工填 freecam_addrs.json，再用 --check 验证')
        return 1

    if check_only:
        print('差异 %d 项（--check 模式，未写文件）：' % len(changed))
        for k, v in changed.items():
            print('  %-16s 0x%x -> 0x%x' % (k, _int(oa.get(k, 0)), v))
        if _missing:
            print('  另有 %d 个字段缺失待补全：%s' % (len(_missing), ', '.join(_missing)))
        return 0

    # 写回
    tbl = {
        'schema': 1,
        'note': ('TSFreeCam 地址表。游戏 exe 更新后运行 python rescan.py 自动更新；'
                 '也可手动修改（值支持 "0x..." 十六进制或十进制整数）。'),
        'game': {
            'exe': os.path.basename(exe),
            'exe_path': exe,
            'size': size,
            'sha256': sha,
            'build_time': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime)),
        },
        'addrs': {},
        'sigs': {
            'hook': addrs.sig('hook').hex(),
            'set': addrs.sig('set').hex(),
            'cut_site': addrs.sig('cut_site').hex(),
            'ui_part_ctor': addrs.sig('ui_part_ctor').hex(),
            'ui_part_vis': addrs.sig('ui_part_vis').hex(),
            'ui_text_setvis': addrs.sig('ui_text_setvis').hex(),
            'vtbl_fn_heads': heads,
        },
    }
    merged = dict(oa)
    merged.update(new)
    for k, v in merged.items():
        v = _int(v)
        if k.endswith('_len') or k.startswith('size'):
            tbl['addrs'][k] = v
        else:
            tbl['addrs'][k] = '0x%x' % v

    with open(TABLE_FILE, 'w', encoding='utf-8') as f:
        json.dump(tbl, f, ensure_ascii=False, indent=2)
        f.write('\n')
    addrs.reload()
    print('已写入 %s' % TABLE_FILE)
    if not same_fp:
        print('顺带更新了 exe 指纹（%d 字节 / %s...）' % (size, sha[:16]))
    print('现在可以直接运行 TSFreeCam.exe 了。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
