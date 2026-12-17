# -*- coding: utf-8 -*-
"""uihide.py —— 隐藏 / 恢复游戏 UI（战斗界面、文字、剧情对话）

已实测（游戏 2026-07-09 版）：
  * AUIPartsBase (vt RVA 0x14A5368) 的 +0x784 是绘制开关：置 0 会隐藏
    所有图标/面板/血条/技能轮盘等图像元素；
  * CUIScriptText (vt RVA 0x14A68E0) 的 +0x38..+0x3C 是文字绘制标志：
    置 0 会隐藏所有文字（战斗数值、按键提示、过场对话字幕等）。

两层措施：
  1. 对象表：扫描现有对象并清零标志，后台每 0.2s 补零（兜底）；
  2. 入口拦截（关键）：动作期间动态新建的 UI（伤害/回复跳字、招式白线等）
     扫描来不及发现，所以隐藏期间直接在游戏代码里拦截：
       - 0xD88043：AUIPartsBase 构造函数里 +0x784 默认值 1 → 0
       - 0xD89BDB：可见性推送 mov [rcx+0x784], r8b → mov [rcx+0x784], 0
       - 0xD190A0：文本可见性设置函数（RCX=句柄, DL=visible）入口挂跳板
         强制 DL=0，所有文字（含新建跳字/其他控件自带的文字）都画不出来
     恢复时把原始字节全部写回，动态对象也会随游戏自己的逻辑重新显示。
"""
import ctypes, struct, threading, time
from ctypes import wintypes as w
import numpy as np

try:
    import addrs as _addrs
except Exception:
    _addrs = None


def _tbl_rva(key, default):
    """从 freecam_addrs.json 读 RVA（游戏更新后由 rescan.py 自动更新）；缺失时退回内置默认。"""
    if _addrs is not None:
        try:
            t = _addrs.table().get('addrs', {})
            if key in t:
                v = t[key]
                return int(v, 0) if isinstance(v, str) else int(v)
        except Exception:
            pass
    return default


VA_PART = _tbl_rva('rva_ui_part_vt', 0x14A5368)        # AUIPartsBase vtable RVA
VA_TEXT = _tbl_rva('rva_ui_text_vt', 0x14A68E0)        # CUIScriptText vtable RVA
OFF_PART_VIS = 0x784         # AUIPartsBase 绘制开关（1 字节）
OFF_TEXT_FLAGS = 0x38        # CUIScriptText 文字绘制标志（连续 5 字节）
TEXT_FLAG_LEN = 5
REAPPLY_INTERVAL = 0.20      # 文字补零间隔（秒）
PARTS_EVERY = 3              # 面板补零检查每 N 轮做一次（面板基本不会被游戏改写）
RESCAN_INTERVAL = 15.0       # 隐藏期间后台重新扫描间隔（秒）；新出现的 UI/文字对象会被补上

# ---- 代码入口拦截（隐藏期间才打补丁，恢复时写回原字节）----
RVA_PART_CTOR_VIS = _tbl_rva('rva_ui_part_ctor', 0xD88043)   # AUIPartsBase 构造: mov word [rdi+0x784],0x101 的立即数低字节
PART_CTOR_HID = b'\x00'        # 0x0101 -> 0x0100：新建部件默认不可见(+0x785 仍为 1)
PART_CTOR_ORIG = b'\x01'
RVA_PART_VIS_PUSH = _tbl_rva('rva_ui_part_vis', 0xD89BDB)    # 可见性推送: mov byte [rcx+0x784], r8b (7B)
PART_PUSH_HID = b'\xc6\x81\x84\x07\x00\x00\x00'   # mov byte [rcx+0x784], 0
PART_PUSH_ORIG = b'\x44\x88\x81\x84\x07\x00\x00'
RVA_TEXT_SETVIS = _tbl_rva('rva_ui_text_setvis', 0xD190A0)   # 文本可见性设置: (rcx=句柄, dl=visible)
TEXT_SETVIS_ORIG = b'\x48\x8b\x01\x48\x85\xc0'   # mov rax,[rcx]; test rax,rax
CODE_PATCHES = [
    (RVA_PART_CTOR_VIS, PART_CTOR_HID, PART_CTOR_ORIG),
    (RVA_PART_VIS_PUSH, PART_PUSH_HID, PART_PUSH_ORIG),
]

k32 = ctypes.WinDLL('kernel32', use_last_error=True)
k32.OpenProcess.restype = ctypes.c_void_p
k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
k32.ReadProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.ReadProcessMemory.restype = w.BOOL
k32.WriteProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.WriteProcessMemory.restype = w.BOOL
k32.VirtualQueryEx.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
k32.VirtualQueryEx.restype = ctypes.c_size_t
k32.VirtualProtectEx.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_size_t, w.DWORD,
                                 ctypes.POINTER(w.DWORD)]
k32.VirtualProtectEx.restype = w.BOOL
k32.VirtualAllocEx.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_size_t, w.DWORD, w.DWORD]
k32.VirtualAllocEx.restype = ctypes.c_void_p
k32.FlushInstructionCache.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_size_t]
k32.FlushInstructionCache.restype = w.BOOL

_lock = threading.Lock()
_thread = None
_rescan_thread = None
_state = {
    'pid': 0, 'hidden': False, 'h': None, 'base': 0,
    'parts': [], 'texts': [],
    'part_saved': {},   # addr -> 原始可见字节（只记被我们清零过的）
    'text_saved': {},   # addr -> 原始 5 字节
    'stop': False,
    'scanning': False,
    'next_scan': 0.0,
    'cave': 0,
    'code_orig': {},    # rva -> 打补丁前的原始字节（含 0xD190A0 的 6 字节）
}


class _MBI(ctypes.Structure):
    _fields_ = [('BaseAddress', ctypes.c_void_p), ('AllocationBase', ctypes.c_void_p),
                ('AllocationProtect', w.DWORD), ('Alignment1', w.DWORD),
                ('RegionSize', ctypes.c_size_t), ('State', w.DWORD),
                ('Protect', w.DWORD), ('Type', w.DWORD), ('Alignment2', w.DWORD)]


def _rd(h, addr, n):
    b = ctypes.create_string_buffer(n)
    got = ctypes.c_size_t(0)
    if not k32.ReadProcessMemory(h, ctypes.c_void_p(addr), b, n, ctypes.byref(got)):
        return None
    if got.value != n:
        return None
    return b.raw


def _wr(h, addr, data):
    got = ctypes.c_size_t(0)
    if not k32.WriteProcessMemory(h, ctypes.c_void_p(addr), data, len(data), ctypes.byref(got)):
        return False
    return got.value == len(data)


def _write_code(g, addr, data):
    """向游戏代码页写字节：临时改可写，写完恢复原保护并刷新指令缓存。"""
    old = w.DWORD(0)
    if not k32.VirtualProtectEx(g.h, ctypes.c_void_p(addr), len(data), 0x40, ctypes.byref(old)):
        return False
    ok = g.wr(addr, data)
    k32.VirtualProtectEx(g.h, ctypes.c_void_p(addr), len(data), old.value, ctypes.byref(old))
    if ok:
        try:
            k32.FlushInstructionCache(g.h, ctypes.c_void_p(addr), len(data))
        except Exception:
            pass
    return ok


def _ensure_cave(g):
    """在模块 +/-2GB 内分配一页可执行内存放文本可见性拦截跳板。"""
    cave = _state.get('cave') or 0
    if cave:
        return cave
    for step in range(0x2200000, 0x40000000, 0x10000):
        p = k32.VirtualAllocEx(g.h, ctypes.c_void_p(g.base + step), 0x1000, 0x3000, 0x40)
        if p:
            _state['cave'] = int(p)
            return int(p)
    return 0


def _hook_text_setvis(g):
    """拦截 0xD190A0（文本可见性设置）：入口强制 DL=0，所有文字都不可见。
    跳板：
        xor edx,edx ; mov rax,[rcx] ; test rax,rax ; jmp 0xD190A6
    覆盖原函数前 6 字节（mov rax,[rcx]; test rax,rax），恢复时写回。"""
    target = g.base + RVA_TEXT_SETVIS
    cave = _ensure_cave(g)
    if not cave:
        return False
    stub = bytearray(b'\x31\xd2\x48\x8b\x01\x48\x85\xc0')
    back = target + 6
    rel = back - (cave + len(stub) + 5)
    if not (-0x80000000 <= rel < 0x80000000):
        return False
    stub += b'\xe9' + struct.pack('<i', rel)
    if not _write_code(g, cave, bytes(stub)):
        return False
    cur = g.rd(target, 6)
    if cur != TEXT_SETVIS_ORIG:
        return False
    rel2 = cave - (target + 5)
    if not (-0x80000000 <= rel2 < 0x80000000):
        return False
    if not _write_code(g, target, b'\xe9' + struct.pack('<i', rel2) + b'\x90'):
        return False
    _state['code_orig'][RVA_TEXT_SETVIS] = TEXT_SETVIS_ORIG
    return True


def _apply_code_patches(g):
    """隐藏时安装入口拦截补丁（已装过的不重复写）。返回成功安装的数量。"""
    orig = _state['code_orig']
    n = 0
    for rva, hid, exp in CODE_PATCHES:
        if rva in orig:
            n += 1
            continue
        cur = g.rd(g.base + rva, len(hid))
        if cur == hid:
            n += 1
            continue
        if cur != exp:
            # 版本不同/已被改过：不冒险补丁，仅靠对象表兜底
            continue
        if _write_code(g, g.base + rva, hid):
            orig[rva] = cur
            n += 1
    if RVA_TEXT_SETVIS in orig:
        n += 1
    elif _hook_text_setvis(g):
        n += 1
    return n


def _remove_code_patches(g):
    """恢复所有代码补丁（写回原始字节）。"""
    orig = _state.get('code_orig') or {}
    for rva, b in list(orig.items()):
        try:
            _write_code(g, g.base + rva, b)
        except Exception:
            pass
    _state['code_orig'] = {}


def _scan(g, abort=None):
    """一次性扫描私有堆，找出所有 AUIPartsBase 与 CUIScriptText 对象地址。
    约 1-2 秒，只读；abort() 返回 True 时提前中止并返回 (None, None)。"""
    h = g.h
    parts, texts = [], []
    regs = []
    addr = 0
    mbi = _MBI()
    while addr < 0x7FFFFFFFFFFF:
        r = k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
        if not r or mbi.RegionSize == 0:
            break
        mb = mbi.BaseAddress or 0
        if (mbi.State == 0x1000 and mbi.Type == 0x20000
                and mbi.Protect in (0x04, 0x02, 0x08, 0x20, 0x40, 0x80)):
            regs.append((mb, mbi.RegionSize))
        addr = mb + mbi.RegionSize
    v_part = g.base + VA_PART
    v_text = g.base + VA_TEXT
    targets = np.array([v_part, v_text], dtype=np.uint64)
    CH = 8 << 20
    buf = np.empty(CH, dtype=np.uint8)
    for rb, rs in regs:
        off = 0
        while off < rs:
            if abort is not None and abort():
                return None, None
            n = min(CH, rs - off)
            got = ctypes.c_size_t(0)
            ok = k32.ReadProcessMemory(h, ctypes.c_void_p(rb + off), buf.ctypes.data, n, ctypes.byref(got))
            if ok and got.value >= 8:
                v = buf[:got.value // 8 * 8].view(np.uint64)
                m = np.isin(v, targets)
                if m.any():
                    for i in np.flatnonzero(m):
                        a = rb + off + int(i) * 8
                        if int(v[i]) == v_part:
                            parts.append(a)
                        else:
                            texts.append(a)
            off += got.value if got.value else n
    if abort is not None and abort():
        return None, None
    return parts, texts


def _drop_locked(kind, bad):
    st = _state
    bads = set(bad)
    if kind == 'part':
        st['parts'] = [a for a in st['parts'] if a not in bads]
        for a in bad:
            st['part_saved'].pop(a, None)
    else:
        st['texts'] = [a for a in st['texts'] if a not in bads]
        for a in bad:
            st['text_saved'].pop(a, None)


def _apply_locked():
    """补零：把隐藏期间重新出现的可见标志再次清掉。调用方需持锁。

    每次写之前都先核对对象开头的虚表：
    场景切换 / 进战斗时旧 UI 对象会被释放，内存可能马上被别的对象复用，
    盲写 +0x784 或 +0x38 会把新对象写坏导致游戏闪退。虚表不符就立即从
    跟踪表里剔除，以后不再碰这块内存。
    """
    st = _state
    if not st['hidden'] or not st['h']:
        return
    h = st['h']
    base = st['base']
    vp = struct.pack('<Q', base + VA_PART)
    vt = struct.pack('<Q', base + VA_TEXT)
    ps, ts = st['part_saved'], st['text_saved']

    # 文字：每轮检查（游戏会短时重写）
    bad = []
    for a in st['texts']:
        if _rd(h, a, 8) != vt:
            bad.append(a)
            continue
        b = _rd(h, a + OFF_TEXT_FLAGS, TEXT_FLAG_LEN)
        if b and any(b):
            if a not in ts:
                ts[a] = b
            _wr(h, a + OFF_TEXT_FLAGS, b'\x00' * TEXT_FLAG_LEN)
    if bad:
        _drop_locked('text', bad)

    # 面板：每 PARTS_EVERY 轮检查一次
    st['tick'] = st.get('tick', 0) + 1
    if st['tick'] % PARTS_EVERY == 0:
        bad = []
        for a in st['parts']:
            if _rd(h, a, 8) != vp:
                bad.append(a)
                continue
            b = _rd(h, a + OFF_PART_VIS, 1)
            if b and b[0]:
                if a not in ps:
                    ps[a] = b
                _wr(h, a + OFF_PART_VIS, b'\x00')
        if bad:
            _drop_locked('part', bad)


def _paused_frozen():
    """F2 冻结期间让出 CPU/GIL：暂停靠高频写 dt 实现，uihide 若还在不停
    读内存抢线程会把 dt 写入占空比压低，表现成「暂停后动作还在慢慢做」。
    游戏冻结时画面不推进，已清零的标志也不会被改写，可以直接歇着。"""
    try:
        import sys
        m = sys.modules.get('pausectl')
        inst = getattr(m, '_instance', None) if m is not None else None
        return inst is not None and inst.rate <= 0.0
    except Exception:
        return False


def _start_rescan_locked(g):
    """调用方需持锁。启动后台重扫线程（同一时间只允许一个）。"""
    global _rescan_thread
    if _state['scanning']:
        return
    _state['scanning'] = True
    _state['next_scan'] = time.time() + RESCAN_INTERVAL

    def _work():
        try:
            parts, texts = _scan(g, abort=_paused_frozen)
        except Exception:
            parts, texts = [], []
        try:
            if parts is None:
                # 扫描期间游戏进入 F2 冻结 → 中止，解冻后再补扫
                with _lock:
                    _state['next_scan'] = time.time() + 1.5
            else:
                _merge(g, parts, texts)
        finally:
            with _lock:
                _state['scanning'] = False
                if _state['hidden'] and parts is not None:
                    _state['next_scan'] = min(_state['next_scan'], time.time() + RESCAN_INTERVAL)

    _rescan_thread = threading.Thread(target=_work, daemon=True, name='uihide_rescan')
    _rescan_thread.start()


def _merge(g, parts, texts):
    """把重扫结果合并进当前对象表：剔除已失效对象，加入新出现的对象。"""
    with _lock:
        st = _state
        if not st['hidden'] or st['pid'] != g.pid or not st['h']:
            return
        h = st['h']
        vp = struct.pack('<Q', g.base + VA_PART)
        vt = struct.pack('<Q', g.base + VA_TEXT)
        old_p, old_t = set(st['parts']), set(st['texts'])
        new_parts = [a for a in st['parts'] if _rd(h, a, 8) == vp]
        new_texts = [a for a in st['texts'] if _rd(h, a, 8) == vt]
        keep_p, keep_t = set(new_parts), set(new_texts)
        for a, b in list(st['part_saved'].items()):
            if a not in keep_p:
                del st['part_saved'][a]
        for a, b in list(st['text_saved'].items()):
            if a not in keep_t:
                del st['text_saved'][a]
        for a in parts:
            if a not in old_p:
                new_parts.append(a)
        for a in texts:
            if a not in old_t:
                new_texts.append(a)
        st['parts'] = new_parts
        st['texts'] = new_texts


def rescan(g):
    """后台重新扫描一次（已隐藏时才做）。可安全重复调用。"""
    with _lock:
        if not _state['hidden'] or _state['pid'] != g.pid:
            return False
        if _state['scanning'] or _state['stop'] or _paused_frozen():
            return False
        _start_rescan_locked(g)
    return True


def _worker():
    while True:
        with _lock:
            if _state['stop']:
                return
            if _state['hidden']:
                if _paused_frozen():
                    # 暂停冻结期间完全不碰内存，把 CPU 全让给 dt 写入线程
                    pass
                else:
                    try:
                        _apply_locked()
                    except Exception:
                        pass
                    if (not _state['scanning'] and _state['h']
                            and time.time() >= _state['next_scan']):
                        try:
                            _start_rescan_locked(_StateGameProxy(_state))
                        except Exception:
                            pass
        time.sleep(REAPPLY_INTERVAL)


class _StateGameProxy:
    """给后台重扫/退出恢复线程用的轻量句柄（只带 pid/h/base 属性）。"""
    __slots__ = ('pid', 'h', 'base')

    def __init__(self, st):
        self.pid = st.get('pid', 0)
        self.h = st['h']
        self.base = st['base']

    def wr(self, addr, data):
        return _wr(self.h, addr, data)


def hidden():
    return bool(_state['hidden'])


def hide(g, verbose=False):
    """隐藏 UI。会同步扫描对象并写一次标志，之后后台线程自动维持。返回 True/False。"""
    global _thread
    with _lock:
        if _state['hidden'] and _state['pid'] == g.pid:
            return True
        # 先清掉上一次进程的残留状态
        _state.update(pid=g.pid, hidden=False, h=g.h, base=g.base)
        # 先装代码入口拦截（新建部件默认不可见、可见性推送强置 0、文本可见性强置 0），
        # 这样扫描期间/之后动态出现的新 UI（招式白线、伤害回复跳字）也会被一起挡住
        ncode = _apply_code_patches(g)
        try:
            parts, texts = _scan(g)
        except Exception:
            parts, texts = [], []
        if not parts and not texts:
            _remove_code_patches(g)
            return False
        ps = {}
        ts = {}
        for a in parts:
            b = _rd(g.h, a + OFF_PART_VIS, 1)
            if b and b[0]:
                ps[a] = b
        for a in texts:
            b = _rd(g.h, a + OFF_TEXT_FLAGS, TEXT_FLAG_LEN)
            if b and any(b):
                ts[a] = b
        _state.update(parts=parts, texts=texts, part_saved=ps, text_saved=ts,
                      hidden=True, stop=False, scanning=False, tick=PARTS_EVERY - 1,
                      next_scan=time.time() + RESCAN_INTERVAL)
        # 立即清零一次（不等后台线程）；同样先核对虚表，防止刚扫描完对象就被释放复用
        vp = struct.pack('<Q', g.base + VA_PART)
        vt = struct.pack('<Q', g.base + VA_TEXT)
        for a in list(ps):
            if _rd(g.h, a, 8) == vp:
                _wr(g.h, a + OFF_PART_VIS, b'\x00')
            else:
                ps.pop(a, None)
        for a in list(ts):
            if _rd(g.h, a, 8) == vt:
                _wr(g.h, a + OFF_TEXT_FLAGS, b'\x00' * TEXT_FLAG_LEN)
            else:
                ts.pop(a, None)
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_worker, daemon=True, name='uihide')
        _thread.start()
    if verbose:
        print('UI 已隐藏（面板 %d 个，文字 %d 个，入口拦截 %d 处；按 F1 恢复）'
              % (len(ps), len(ts), ncode), flush=True)
    return True


def show(g, verbose=False):
    """恢复 UI：把保存的原始标志写回并停止后台补零。"""
    with _lock:
        if not _state['hidden'] or _state['pid'] != g.pid:
            _state['hidden'] = False
            return True
        _state['hidden'] = False
        _state['parts'] = []
        _state['texts'] = []
        # 先撤掉代码拦截，再还原对象标志让游戏自己的逻辑立即生效
        _remove_code_patches(g)
        h = g.h
        vp = struct.pack('<Q', g.base + VA_PART)
        vt = struct.pack('<Q', g.base + VA_TEXT)
        n = 0
        # 恢复前同样核对虚表：期间若对象已释放/被复用，绝不能往里面写旧值
        for a, b in _state['part_saved'].items():
            if _rd(h, a, 8) == vp and _wr(h, a + OFF_PART_VIS, b):
                n += 1
        for a, b in _state['text_saved'].items():
            if _rd(h, a, 8) == vt and _wr(h, a + OFF_TEXT_FLAGS, b):
                n += 1
        _state['part_saved'] = {}
        _state['text_saved'] = {}
    if verbose:
        print('UI 已恢复（%d 项；按 F1 可再次隐藏）' % n, flush=True)
    return True


def cleanup():
    """退出程序时兜底恢复（atexit 调用）。"""
    with _lock:
        _state['stop'] = True
        base = _state['base'] or 0
        if base and _state.get('code_orig'):
            try:
                _remove_code_patches(_StateGameProxy({
                    'pid': _state.get('pid', 0), 'h': _state['h'], 'base': base}))
            except Exception:
                pass
        if _state['hidden'] and _state['h']:
            h = _state['h']
            vp = struct.pack('<Q', base + VA_PART)
            vt = struct.pack('<Q', base + VA_TEXT)
            for a, b in _state['part_saved'].items():
                try:
                    if _rd(h, a, 8) == vp:
                        _wr(h, a + OFF_PART_VIS, b)
                except Exception: pass
            for a, b in _state['text_saved'].items():
                try:
                    if _rd(h, a, 8) == vt:
                        _wr(h, a + OFF_TEXT_FLAGS, b)
                except Exception: pass
            _state['hidden'] = False
            _state['part_saved'] = {}
            _state['text_saved'] = {}
