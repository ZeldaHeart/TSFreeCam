# -*- coding: utf-8 -*-
"""cutcam.py —— 剧情过场自由相机（单对象直写，零代码钩子）

原理
    剧情过场渲染用的相机是 vt=0x1785b68 的相机节点对象（和野外相机 rig 同类）。
    游戏只在切镜头时把机位设置进去一次，平时每帧不覆盖它。
    所以直接写这一个对象的三个字段就能控制过场镜头，不需要任何钩子：
        +0x70  朝向四元数 (x, y, z, w)
        +0x80  位置       (x, y, z, w=0)
        +0x6c4 垂直 FOV   （弧度；过场默认 0.5236 = 30°）
    已验证：
        * 只把 +0x80 的 y 改 +2.5 → 画面里的机位真的升高 2.5 米，写回立即复原；
        * 只把 +0x6c4 改 0.5x / 1.8x → 画面立即变焦，写回立即复原；
        * 写进去的值不会被游戏覆盖（不是每帧从别处重算的只读缓存）。

动态定位（每帧现算，不写死堆地址）
    主链路（跨进程/跨场景稳定）：
    [base+rva_game_global]                → G
    [G + 0x368]                           → 系统容器（vt rva 0x145b370）
    [+ 0x6a0]                             → System::Field
    [+ 0x70] → [+ 0x350]                  → CEventManager
    [+ 0x150]                             → CameraManager（vt rva 0x147b678）
    [+ 0xd8]                              → 当前 CGameCamera（vt rva 0x149f828）
    [+ 0x10]                              → 当前生效的相机节点（vt 必须是 0x1785b68）
    兜底旧链路：G → FieldManager →+0x88 DigiWorld →+0x320→ [+0] →+0x48
"""
import struct, time, threading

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


RVA_EV_STATIC = _tbl_rva('rva_ev_static', 0x1ba0000)
RVA_CAMMGR_VT = _tbl_rva('rva_cammgr_vt', 0x147b678)
RVA_CGC_VT = _tbl_rva('rva_cgc_vt', 0x149f828)

_cam_cache = {'pid': None, 't': 0.0, 'list': []}
_scan_lock = threading.Lock()
_SCAN_TTL = 180.0


def clear_cache():
    """清空相机节点扫描缓存（换场景 / 重新识别场景 / 重试探测前调用，避免沿用旧节点表）。"""
    _cam_cache.update(pid=None, t=0.0, list=[])


def reset_session():
    """重置一次接管会话：扫描缓存 + 过场状态一起清掉（等价于重启工具后的初始状态）。"""
    clear_cache()
    _state.update(mode='direct', base=0, off=0, off_nat=None, key=None)
    _movie_reset()


def _scan_cam_nodes(g, force=False):
    """扫描进程内所有 vt==相机节点虚表 的对象地址（带缓存；仅扫私有堆 6GB 左右，~1-4 秒）。只读。
    force=True 忽略缓存重新扫描（新进过场分配了新的相机节点时，旧缓存里没有它）。"""
    now = time.time()
    if not force and _cam_cache['pid'] == g.pid and now - _cam_cache['t'] < _SCAN_TTL and _cam_cache['list']:
        return list(_cam_cache['list'])
    with _scan_lock:
        now = time.time()
        if not force and _cam_cache['pid'] == g.pid and now - _cam_cache['t'] < _SCAN_TTL and _cam_cache['list']:
            return list(_cam_cache['list'])
        return _scan_cam_nodes_nolock(g)


def _scan_cam_nodes_nolock(g):
    import ctypes, re
    from ctypes import wintypes as w
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)

    class MBI(ctypes.Structure):
        _fields_ = [('BaseAddress', ctypes.c_void_p), ('AllocationBase', ctypes.c_void_p),
                    ('AllocationProtect', w.DWORD), ('Alignment1', w.DWORD),
                    ('RegionSize', ctypes.c_size_t), ('State', w.DWORD),
                    ('Protect', w.DWORD), ('Type', w.DWORD), ('Alignment2', w.DWORD)]

    k32.VirtualQueryEx.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
    k32.VirtualQueryEx.restype = ctypes.c_size_t
    k32.ReadProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    regs = []; addr = 0; mbi = MBI()
    while addr < 0x7FFFFFFFFFFF:
        r = k32.VirtualQueryEx(g.h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
        if not r or mbi.RegionSize == 0: break
        mb = mbi.BaseAddress or 0
        if (mbi.State == 0x1000 and mbi.Type == 0x20000 and mbi.Protect in (0x04, 0x02, 0x08, 0x20, 0x40, 0x80)):
            regs.append((mb, mbi.RegionSize))
        addr = mb + mbi.RegionSize
    pat = struct.pack('<Q', g.base + RVA_CAM_VTBL)
    hits = []
    try:
        import numpy as np
    except Exception:
        np = None
    CH = 8 << 20
    if np is not None:
        buf = np.empty(CH, dtype=np.uint8)
        val = np.uint64(g.base + RVA_CAM_VTBL)
        for rb, rs in regs:
            off = 0
            while off < rs:
                n = min(CH, rs - off)
                got = ctypes.c_size_t(0)
                ok = k32.ReadProcessMemory(g.h, ctypes.c_void_p(rb + off), buf.ctypes.data, n, ctypes.byref(got))
                if ok and got.value >= 8:
                    v = buf[:got.value // 8 * 8].view(np.uint64)
                    for i in np.nonzero(v == val)[0]:
                        hits.append(rb + off + int(i) * 8)
                off += got.value if got.value else n
    else:
        rx = re.compile(re.escape(pat))
        buf = (ctypes.c_char * CH)()
        for rb, rs in regs:
            off = 0
            while off < rs:
                n = min(CH, rs - off)
                got = ctypes.c_size_t(0)
                ok = k32.ReadProcessMemory(g.h, ctypes.c_void_p(rb + off), buf, n, ctypes.byref(got))
                if ok and got.value >= 8:
                    data = ctypes.string_at(buf, got.value)
                    for m in rx.finditer(data):
                        if m.start() % 8 == 0:
                            hits.append(rb + off + m.start())
                off += got.value if got.value else n
    _cam_cache.update(pid=g.pid, t=time.time(), list=hits)
    return list(hits)


def prewarm(g, force=False):
    """后台预扫描相机节点列表，等真正需要时秒出结果。"""
    import threading
    now = time.time()
    if (not force and _cam_cache['pid'] == g.pid and _cam_cache['list']
            and now - _cam_cache['t'] < _SCAN_TTL):
        return
    def _run():
        try: _scan_cam_nodes(g, force=force)
        except Exception: pass
    threading.Thread(target=_run, daemon=True).start()


def probe_direct(g, base_cam, delta=0.04, wait=0.085):
    """检测「当前」世界相机节点是否可直接写入（写入后不被引擎/动画每帧覆盖）。
    写一个极小 y 位移等待 wait 秒读回：保持=可直写(True)，被改回=每帧被重写(False)。
    无论结果都会把原始位姿写回，不留残留。只用于判断，不改变模式状态。"""
    if not _sane_ptr(base_cam): return False
    r = g.rd(base_cam + OFF_QUAT, 0x20)
    if not r or len(r) < 0x20: return False
    v = struct.unpack('<8f', r)
    q = v[:4]; p = v[4:8]
    if any(abs(x) > 1e5 for x in v): return False
    tp = (p[0], p[1] + delta, p[2])
    test = struct.pack('<4f', *q) + struct.pack('<4f', tp[0], tp[1], tp[2], p[3])
    g.wr(base_cam + OFF_QUAT, test)
    time.sleep(wait)
    cur = _raw_pose(g, base_cam)
    ok = False
    if cur:
        dp = max(abs(cur['pos'][k] - tp[k]) for k in range(3))
        dq = abs(sum(cur['quat'][k] * q[k] for k in range(4)))
        ok = (dp < 0.004 and dq > 0.9999)
    g.wr(base_cam + OFF_QUAT, r)
    if ok:
        time.sleep(0.015)
    return ok


def _discover_offset(g, base_cam, probe_delta=0.02, identity_only=False):
    """自动找电影式过场的局部偏移节点 L：对每个相机节点候选写一个极小位移(2cm)，
    校验世界相机(base_cam)是否恰好变成「A ∘ L测试」预测位姿；命中即恢复原值并返回候选地址。
    identity_only=True 时只看自然位姿为单位/近单位的候选（暂停后重试，L 未被我们写脏）。"""
    # 等引擎把世界相机刷新回自然姿态（此前 mod 直写 B 的值可能还残留，会让预测基准出错）
    time.sleep(0.09)
    b0 = _raw_pose(g, base_cam)
    if not b0: return 0
    b0q = b0['quat']; b0p = (b0['pos'][0], b0['pos'][1], b0['pos'][2])
    # 强制重新扫描：过场/镜头切换后常常会新分配相机节点，旧缓存列表里没有它
    # （之前重启工具才好，就是因为缓存一直沿用启动时的节点表）
    cands = [a for a in _scan_cam_nodes(g, force=True)
             if a != base_cam and _sane_ptr(a) and g.q(a) == g.base + RVA_CAM_VTBL]

    def _prio(a):
        pp = _raw_pose(g, a)
        return 0 if (pp and _is_identity_local(pp)) else 1
    if identity_only:
        cands = [a for a in cands if _prio(a) == 0]
    else:
        cands.sort(key=_prio)
    for a in cands:
        r = g.rd(a + OFF_QUAT, 0x20)
        if not r or len(r) < 0x20: continue
        v = struct.unpack('<8f', r)
        if any(abs(x) > 1e4 for x in v): continue
        q = v[:4]; p = v[4:8]
        if abs(p[0]) + abs(p[1]) + abs(p[2]) > 1e5: continue
        # 预测：若该候选就是 L，则世界相机应变成 B0 ∘ L自然^-1 ∘ (L自然 + y偏移)
        A = _comp(b0q, b0p, *_inv(tuple(q), (p[0], p[1], p[2])))
        Dq, Dp = _comp(A[0], A[1], tuple(q), (p[0], p[1] + probe_delta, p[2]))
        test = struct.pack('<4f', *q) + struct.pack('<4f', p[0], p[1] + probe_delta, p[2], p[3])
        g.wr(a + OFF_QUAT, test)
        hit = False
        t0 = time.time()
        while time.time() - t0 < 0.07:
            cur = _raw_pose(g, base_cam)
            if cur:
                dp = max(abs(cur['pos'][k] - Dp[k]) for k in range(3))
                dq = abs(sum(cur['quat'][k] * Dq[k] for k in range(4)))
                if dp < 0.006 and dq > 0.9999:
                    hit = True
                    break
            time.sleep(0.004)
        g.wr(a + OFF_QUAT, r)
        if hit:
            # 多次复验：运镜动画偶尔会恰好匹配一次预测（假阳性）；真正可写的 L 每次都命中
            good = True
            for _v in range(2):
                time.sleep(0.06)
                r2 = g.rd(a + OFF_QUAT, 0x20)
                b2 = _raw_pose(g, base_cam)
                if not r2 or len(r2) < 0x20 or not b2 or r2[:16] != r[:16]:
                    good = False
                    break
                bq = b2['quat']; bp = (b2['pos'][0], b2['pos'][1], b2['pos'][2])
                A2 = _comp(bq, bp, *_inv(tuple(q), (p[0], p[1], p[2])))
                Dq2, Dp2 = _comp(A2[0], A2[1], tuple(q), (p[0], p[1] + probe_delta, p[2]))
                g.wr(a + OFF_QUAT, test)
                hit2 = False
                t0 = time.time()
                while time.time() - t0 < 0.07:
                    cur = _raw_pose(g, base_cam)
                    if cur:
                        dp = max(abs(cur['pos'][k] - Dp2[k]) for k in range(3))
                        dq = abs(sum(cur['quat'][k] * Dq2[k] for k in range(4)))
                        if dp < 0.006 and dq > 0.9999:
                            hit2 = True
                            break
                    time.sleep(0.004)
                g.wr(a + OFF_QUAT, r2)
                if not hit2:
                    good = False
                    break
            if good:
                time.sleep(0.05)
                return a
        time.sleep(0.004)
    return 0


def adopt_movie(g, base_cam, off):
    loc = _raw_pose(g, off)
    if not loc: return False
    _state.update(mode='movie', base=base_cam, off=off, off_nat=loc, key=('m', off, base_cam))
    _movie_reset()
    return True


def base_of(g):
    return _state.get('base', 0)


def local_natural(g, off):
    """当前局部偏移节点的自然位姿（转成 read() 同格式，fov 取世界相机的）。"""
    if not _sane_ptr(off): return None
    p = _raw_pose(g, off)
    if not p: return None
    fb = g.rd(_state.get('base', 0) + OFF_FOV, 4) if _state.get('base') else None
    fov = struct.unpack('<f', fb)[0] if fb and len(fb) == 4 else 0.5236
    return {'pos': (p['pos'][0], p['pos'][1], p['pos'][2], 1.0), 'quat': p['quat'], 'fov': fov}


def rediscover(g, identity_only=False):
    """偏移节点失效/换镜头后重新探测并接管；返回新的 L 或 0。
    探测失败时把状态重置为 direct，避免旧/误判的偏移节点在 detect 兜底里一直粘着不放。"""
    base_cam = _state.get('base', 0)
    if not _sane_ptr(base_cam):
        return 0
    off = _discover_offset(g, base_cam, identity_only=identity_only)
    if off:
        adopt_movie(g, base_cam, off)
        return off
    _state.update(mode='direct', off=0, off_nat=None, key=('d', base_cam))
    _movie_reset()
    return 0

OFF_QUAT = 0x70
OFF_POS = 0x80
OFF_FOV = 0x6C4
OFF_SLOT_TAG = -8          # slots 里每个槽位：tag(8B) + ptr(8B)

OFF_FIELDMGR = None        # 由调用方注入（addrs 里的 off_fieldmgr）
RVA_GAME_GLOBAL = None
RVA_CAM_VTBL = None


def init(rva_game_global, off_fieldmgr, rva_cam_vtbl):
    global OFF_FIELDMGR, RVA_GAME_GLOBAL, RVA_CAM_VTBL
    RVA_GAME_GLOBAL = rva_game_global
    OFF_FIELDMGR = off_fieldmgr
    RVA_CAM_VTBL = rva_cam_vtbl



# ---- 电影式动作过场（宽屏演出）：真实渲染相机是「动画基座相机 B」∘「偏移节点 L」
#   B: [base+0x1ba0000] -> CEventManager -> +0x150 -> CameraManager(vt 0x147b678)
#      -> +0xd8 -> CGameCamera(vt 0x149f828) -> +0x10 -> 相机节点（每帧被动画重写位姿）
#   L: G -> +0x8 -> +0x8 -> +0x38 -> LocatorPart -> +0x5b8 -> 局部偏移相机节点
#      （+0x70/+0x80 默认单位位置/姿态，写入不会被游戏覆盖）
#   合成：World = B ∘ L （位置 pW=Rb*pL+pb，旋转 RW=Rb*Rl）
# RVA_EV_STATIC / RVA_CAMMGR_VT / RVA_CGC_VT 在文件开头从地址表读取
OFF_EV_TO_CAMMGR = 0x150
OFF_CAMMGR_TO_CGC = 0xd8
OFF_CGC_TO_CAM = 0x10
OFF_G_LOCROOT = 0x8
OFF_LOCROOT_NODE = 0x8
OFF_NODE_LOCPART = 0x38
OFF_LOCPART_CAM = 0x5b8
# 第二套偏移节点链（过场进入下一段/换镜头后旧 LocatorPart 链被释放时使用）：
#   G -> +0x8 (hub) -> +0x268 -> +0x2c0 -> +0x308 -> +0x68 -> L
OFF_HUB_NEW_A = 0x268
OFF_NEW_A_B = 0x2c0
OFF_NEW_B_C = 0x308
OFF_NEW_C_CAM = 0x68
# 第三套（主，跨镜头段稳定）：CEventManager +0x150 -> CameraManager
#   -> +0xe0 -> 另一个 CGameCamera（vt 0x149f828）-> +0x5d0 -> holder -> +0x358 -> L
OFF_CAMMGR_TO_EVCGC = 0xe0
OFF_EVCGC_TO_HOLDER = 0x5d0
OFF_HOLDER_TO_L = 0x358

_state = {'mode': 'direct', 'base': 0, 'off': 0, 'off_nat': None, 'key': None,
          'mw_A': None, 'mw_Bseen': None, 'mw_hist': []}


def _movie_reset():
    _state.update(mw_A=None, mw_Bseen=None, mw_hist=[])


# ---- 位姿合成/求逆：T = (q, p)，作用 p' = R(q)*p + p ----
def _comp(q1, p1, q2, p2):
    R1 = _qmat(q1)
    R = [[sum(R1[i][k] * _qmat(q2)[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    p = [sum(R1[i][k] * p2[k] for k in range(3)) + p1[i] for i in range(3)]
    return _matq(R), p


def _inv(q, p):
    R = _qmat(q)
    Rt = [[R[j][i] for j in range(3)] for i in range(3)]
    pi = [-sum(Rt[i][k] * p[k] for k in range(3)) for i in range(3)]
    return _matq(Rt), pi


def _tdist(q1, p1, q2, p2):
    dot = abs(sum(x * y for x, y in zip(q1, q2)))
    rot = 1.0 - min(1.0, dot)          # 0 = 同向；≈角度差^2/8
    dp = sum((p1[i] - p2[i]) ** 2 for i in range(3))
    return rot * 4.0 + dp



def _resolve_mgr_base(g):
    try:
        ev = g.q(g.base + RVA_EV_STATIC)
        if not _sane_ptr(ev): return 0
        mgr = g.q(ev + OFF_EV_TO_CAMMGR)
        if not _sane_ptr(mgr) or g.q(mgr) != g.base + RVA_CAMMGR_VT: return 0
        cgc = g.q(mgr + OFF_CAMMGR_TO_CGC)
        if not _sane_ptr(cgc) or g.q(cgc) != g.base + RVA_CGC_VT: return 0
        cam = g.q(cgc + OFF_CGC_TO_CAM)
        if not _sane_ptr(cam) or g.q(cam) != g.base + RVA_CAM_VTBL: return 0
        return cam
    except Exception:
        return 0


def _movie_offset(g):
    try:
        # 链 3（主）：CEventManager +0x150 -> CameraManager -> +0xe0 CGameCamera
        #            -> +0x5d0 -> holder -> +0x358 -> L（当前镜头段的局部偏移相机节点）
        ev = g.q(g.base + RVA_EV_STATIC)
        if _sane_ptr(ev):
            mgr = g.q(ev + OFF_EV_TO_CAMMGR)
            if _sane_ptr(mgr) and g.q(mgr) == g.base + RVA_CAMMGR_VT:
                cgc = g.q(mgr + OFF_CAMMGR_TO_EVCGC)
                if _sane_ptr(cgc) and g.q(cgc) == g.base + RVA_CGC_VT:
                    holder = g.q(cgc + OFF_EVCGC_TO_HOLDER)
                    if _sane_ptr(holder):
                        cam = g.q(holder + OFF_HOLDER_TO_L)
                        if _sane_ptr(cam) and g.q(cam) == g.base + RVA_CAM_VTBL:
                            return cam
        G = g.q(g.base + RVA_GAME_GLOBAL)
        if not _sane_ptr(G): return 0
        # 链 1（原）：G -> +0x8 -> +0x8 -> +0x38 LocatorPart -> +0x5b8 -> L
        a = g.q(G + OFF_G_LOCROOT)
        if _sane_ptr(a):
            a1 = g.q(a + OFF_LOCROOT_NODE)
            if _sane_ptr(a1):
                a2 = g.q(a1 + OFF_NODE_LOCPART)
                if _sane_ptr(a2):
                    cam = g.q(a2 + OFF_LOCPART_CAM)
                    if _sane_ptr(cam) and g.q(cam) == g.base + RVA_CAM_VTBL:
                        return cam
        # 链 2：G -> +0x8 hub -> +0x268 -> +0x2c0 -> +0x308 -> +0x68 -> L
        if _sane_ptr(a):
            b = g.q(a + OFF_HUB_NEW_A)
            if _sane_ptr(b):
                b = g.q(b + OFF_NEW_A_B)
                if _sane_ptr(b):
                    b = g.q(b + OFF_NEW_B_C)
                    if _sane_ptr(b):
                        cam = g.q(b + OFF_NEW_C_CAM)
                        if _sane_ptr(cam) and g.q(cam) == g.base + RVA_CAM_VTBL:
                            return cam
        return 0
    except Exception:
        return 0


def _raw_pose(g, a):
    b = g.rd(a + OFF_QUAT, 0x20)
    if not b or len(b) < 0x20: return None
    q = struct.unpack_from('<4f', b, 0)
    p = struct.unpack_from('<4f', b, OFF_POS - OFF_QUAT)
    return {'pos': p, 'quat': q}


def _is_identity_local(pose, eps=2e-3):
    p = pose['pos']; q = pose['quat']
    if abs(q[0]) + abs(q[1]) + abs(q[2]) + abs(abs(q[3]) - 1.0) > eps * 5: return False
    return abs(p[0]) + abs(p[1]) + abs(p[2]) < 0.02


def _qmat(q):
    x, y, z, w = q
    return ((1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)),
            (2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)),
            (2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)))


def _matq(R):
    import math
    t = R[0][0] + R[1][1] + R[2][2]
    if t > 0:
        s = math.sqrt(t + 1.0) * 2.0
        w = s / 4.0
        x = (R[2][1] - R[1][2]) / s
        y = (R[0][2] - R[2][0]) / s
        z = (R[1][0] - R[0][1]) / s
    elif R[0][0] > R[1][1] and R[0][0] > R[2][2]:
        s = math.sqrt(1.0 + R[0][0] - R[1][1] - R[2][2]) * 2.0
        w = (R[2][1] - R[1][2]) / s; x = s / 4.0
        y = (R[0][1] + R[1][0]) / s; z = (R[0][2] + R[2][0]) / s
    elif R[1][1] > R[2][2]:
        s = math.sqrt(1.0 + R[1][1] - R[0][0] - R[2][2]) * 2.0
        w = (R[0][2] - R[2][0]) / s; x = (R[0][1] + R[1][0]) / s
        y = s / 4.0; z = (R[1][2] + R[2][1]) / s
    else:
        s = math.sqrt(1.0 + R[2][2] - R[0][0] - R[1][1]) * 2.0
        w = (R[1][0] - R[0][1]) / s; x = (R[0][2] + R[2][0]) / s
        y = (R[1][2] + R[2][1]) / s; z = s / 4.0
    n = math.sqrt(x*x + y*y + z*z + w*w) or 1.0
    return (x / n, y / n, z / n, w / n)


def detect(g):
    """识别当前过场相机（直控 或 电影式偏移）。返回 {'mode','cam','base','key'} 或 None。只读。"""
    base = _resolve_mgr_base(g)
    if not base:
        base = _resolve_v2(g) or _resolve_v1(g)
        if base:
            _state.update(mode='direct', base=base, off=0, off_nat=None, key=('d', base))
            return {'mode': 'direct', 'cam': base, 'base': 0, 'key': ('d', base)}
        _state.update(mode='direct', base=0, off=0, off_nat=None, key=None)
        return None
    off = _movie_offset(g)
    if off and off != base:
        keep = (_state['mode'] == 'movie' and _state['off'] == off)
        if keep:
            _state.update(base=base, key=('m', off, base))
            return {'mode': 'movie', 'cam': off, 'base': base, 'key': ('m', off, base)}
        loc = _raw_pose(g, off)
        if loc and _is_identity_local(loc):
            _state.update(mode='movie', base=base, off=off, off_nat=loc, key=('m', off, base))
            _movie_reset()
            return {'mode': 'movie', 'cam': off, 'base': base, 'key': ('m', off, base)}
    # 兜底：链全部失效但此前已自动探测到该镜头段的偏移节点 → 继续沿用
    if _state.get('mode') == 'movie':
        off = _state.get('off') or 0
        if (off and off != base and _state.get('base') == base
                and _sane_ptr(off) and g.q(off) == g.base + RVA_CAM_VTBL):
            _state['key'] = ('m', off, base)
            return {'mode': 'movie', 'cam': off, 'base': base, 'key': ('m', off, base)}
    _state.update(mode='direct', base=base, off=0, off_nat=None, key=('d', base))
    _movie_reset()
    return {'mode': 'direct', 'cam': base, 'base': 0, 'key': ('d', base)}


def _read_B(g):
    base = _state['base']
    b = g.rd(base + OFF_QUAT, 0x20)
    if not b or len(b) < 0x20: return None
    q = struct.unpack_from('<4f', b, 0)
    p = struct.unpack_from('<4f', b, 0x10)
    return q, (p[0], p[1], p[2])


def _movie_read(g, cam):
    """电影式过场：B 节点(0x291d42d7000)每帧由引擎写成「动画基准 ∘ 偏移节点 L」= 实际渲染相机，
    所以直接读 B 即可（L 写入后 B 最多滞后一帧生效）。"""
    bb = _read_B(g)
    if not bb: return None
    qb, pb = bb
    fb = g.rd(_state['base'] + OFF_FOV, 4)
    fov = struct.unpack('<f', fb)[0] if fb and len(fb) == 4 else 0.5236
    return {'pos': (pb[0], pb[1], pb[2], 1.0), 'quat': qb, 'fov': fov}


def _movie_natural(g, cam):
    """当前动画镜头下、L 处于自然位（off_nat）时的世界相机位姿。"""
    nat = _state.get('off_nat')
    fovb = g.rd(_state['base'] + OFF_FOV, 4)
    fov = struct.unpack('<f', fovb)[0] if fovb and len(fovb) == 4 else 0.5236
    A = _state.get('mw_A')
    if A is not None and nat:
        nq = nat['quat']; np_ = nat['pos']
        qw, pw = _comp(A[0], A[1], nq, (np_[0], np_[1], np_[2]))
        return {'pos': (pw[0], pw[1], pw[2], 1.0), 'quat': qw, 'fov': fov}
    bb = _read_B(g)
    if not bb: return None
    qb, pb = bb
    return {'pos': (pb[0], pb[1], pb[2], 1.0), 'quat': qb, 'fov': fov}


def _movie_write_pose(g, cam, pos, quat, pos_w=0.0):
    """把目标世界位姿 D 写进偏移节点 L：先由 B 节点反解动画基准 A = B ∘ L_written^-1，
    再算 L = A^-1 ∘ D。B 比 L 滞后一帧，所以用自己写过的 L 历史匹配最接近的 A。"""
    base = _state['base']
    bb = _read_B(g)
    if not bb: return False
    qb, pb = bb
    lr = g.rd(cam + OFF_QUAT, 0x20)
    if not lr or len(lr) < 0x20: return False
    qlm = struct.unpack_from('<4f', lr, 0)
    plm = struct.unpack_from('<4f', lr, 0x10)
    A = _state.get('mw_A')
    hist = _state['mw_hist']
    if A is None:
        # 初始：L 处于自然位，A = B ∘ L^-1
        A = _comp(qb, pb, *_inv(qlm, (plm[0], plm[1], plm[2])))
        hist[:] = [(qlm, (plm[0], plm[1], plm[2]))]
    elif _state.get('mw_Bseen') != (qb, pb):
        # B 更新了：它等于 A ∘ L_used，L_used 必在我们最近写过的若干值里 → 选与 A 最接近的
        cands = hist[-12:] if hist else [(qlm, (plm[0], plm[1], plm[2]))]
        best = None; bd = None
        for lq, lp in cands:
            aq, ap = _comp(qb, pb, *_inv(lq, lp))
            d = _tdist(aq, ap, A[0], A[1])
            if bd is None or d < bd:
                bd, best = d, (aq, ap)
        # A 在同一镜头内应基本不变：离群过大的候选视为噪声，保持旧 A 防止漂移
        if best is not None and bd is not None and bd < 0.25:
            A = best
    _state['mw_A'] = A
    _state['mw_Bseen'] = (qb, pb)
    dp = (pos[0], pos[1], pos[2])
    L = _comp(*_inv(A[0], A[1]), quat, dp)
    lq, lp = L
    ok1 = g.wr(cam + OFF_POS, struct.pack('<4f', lp[0], lp[1], lp[2], pos_w))
    ok2 = g.wr(cam + OFF_QUAT, struct.pack('<4f', lq[0], lq[1], lq[2], lq[3]))
    hist.append((lq, lp))
    if len(hist) > 24: del hist[:-24]
    return bool(ok1 and ok2)


def _movie_restore(g, cam):
    nat = _state.get('off_nat')
    if not nat or not _sane_ptr(cam): return False
    p = nat['pos']; q = nat['quat']
    ok1 = g.wr(cam + OFF_POS, struct.pack('<4f', p[0], p[1], p[2], p[3] if len(p) > 3 else 0.0))
    ok2 = g.wr(cam + OFF_QUAT, struct.pack('<4f', q[0], q[1], q[2], q[3]))
    # 恢复自然位姿后等引擎刷新世界相机 B，用它直接重校准动画基准 A（避免 F5 关/开、归位后旧跟踪漂移）
    time.sleep(0.05)
    bb = _read_B(g) if _state.get('base') else None
    if bb:
        qb, pb = bb
        _state['mw_A'] = _comp(qb, pb, *_inv(tuple(q), (p[0], p[1], p[2])))
        _state['mw_Bseen'] = (qb, pb)
        _state['mw_hist'] = [(tuple(q), (p[0], p[1], p[2]))]
    else:
        _movie_reset()
    return bool(ok1 and ok2)


def _sane_ptr(v):
    return v is not None and 0x10000 <= v < 0x7FFFFFFFFFFF


# 新主链路：从 game_global 派生，跨进程/跨场景稳定（已按各对象虚表核对）
#   G +0x368 -> (系统容器) +0x6a0 -> System::Field +0x70 -> +0x350 -> CEventManager
#   -> +0x150 -> CameraManager -> +0xd8 -> CGameCamera -> +0x10 -> 当前相机节点
OFF_G_TO_SYS = 0x368
OFF_SYS_TO_FIELD = 0x6a0
OFF_FIELD_TO_EV = 0x70
OFF_EV_TO_EVMGR = 0x350
OFF_EVMGR_TO_CAMMGR = 0x150
OFF_CAMMGR_TO_CGC = 0xd8
OFF_CGC_TO_CAM = 0x10


def _resolve_v2(g):
    G = g.q(g.base + RVA_GAME_GLOBAL)
    if not _sane_ptr(G): return 0
    a = g.q(G + OFF_G_TO_SYS)
    if not _sane_ptr(a): return 0
    a = g.q(a + OFF_SYS_TO_FIELD)
    if not _sane_ptr(a): return 0
    a = g.q(a + OFF_FIELD_TO_EV)
    if not _sane_ptr(a): return 0
    a = g.q(a + OFF_EV_TO_EVMGR)
    if not _sane_ptr(a): return 0
    mgr = g.q(a + OFF_EVMGR_TO_CAMMGR)
    if not _sane_ptr(mgr): return 0
    if g.q(mgr) != g.base + RVA_CAMMGR_VT: return 0
    cgc = g.q(mgr + OFF_CAMMGR_TO_CGC)
    if not _sane_ptr(cgc): return 0
    if g.q(cgc) != g.base + RVA_CGC_VT: return 0
    cam = g.q(cgc + OFF_CGC_TO_CAM)
    if not _sane_ptr(cam): return 0
    if g.q(cam) != g.base + RVA_CAM_VTBL: return 0
    return cam


def _resolve_v1(g):
    """旧链路（部分场景/进程下可用，作为兜底）"""
    G = g.q(g.base + RVA_GAME_GLOBAL)
    if not _sane_ptr(G): return 0
    fm = g.q(G + OFF_FIELDMGR)
    if not _sane_ptr(fm): return 0
    dw = g.q(fm + 0x88)
    if not _sane_ptr(dw): return 0
    holder = g.q(dw + 0x320)
    if not _sane_ptr(holder): return 0
    slots = g.q(holder)
    if not _sane_ptr(slots): return 0
    cam = g.q(slots + 0x48)
    if not _sane_ptr(cam): return 0
    if g.q(cam) != g.base + RVA_CAM_VTBL: return 0
    return cam


def resolve(g):
    """返回当前生效的过场相机对象地址；链路不通/校验失败返回 0。只读。"""
    try:
        cam = _resolve_mgr_base(g)
        if cam: return cam
        cam = _resolve_v2(g)
        if cam: return cam
        return _resolve_v1(g)
    except Exception:
        return 0


def read(g, cam):
    """读相机姿态：{'pos': (x,y,z,w), 'quat': (x,y,z,w), 'fov': float}；失败返回 None。
    电影式过场时返回合成后的世界位姿。"""
    if not _sane_ptr(cam): return None
    if _state.get('mode') == 'movie' and cam == _state.get('off'):
        return _movie_read(g, cam)
    b = g.rd(cam + OFF_QUAT, 0x20)
    if not b or len(b) < 0x20: return None
    q = struct.unpack_from('<4f', b, 0)
    p = struct.unpack_from('<4f', b, OFF_POS - OFF_QUAT)
    fb = g.rd(cam + OFF_FOV, 4)
    if not fb or len(fb) < 4: return None
    fov = struct.unpack('<f', fb)[0]
    if not all(abs(x) < 1e5 for x in p) or not all(abs(x) < 1e3 for x in q):
        return None
    n = sum(x * x for x in q) ** 0.5
    if not (0.5 < n < 1.5):
        return None
    return {'pos': p, 'quat': q, 'fov': fov}


def write_pose(g, cam, pos, quat, pos_w=0.0):
    if not _sane_ptr(cam): return False
    if _state.get('mode') == 'movie' and cam == _state.get('off'):
        return _movie_write_pose(g, cam, pos, quat, pos_w=pos_w)
    ok1 = g.wr(cam + OFF_POS, struct.pack('<4f', pos[0], pos[1], pos[2], pos_w))
    ok2 = g.wr(cam + OFF_QUAT, struct.pack('<4f', quat[0], quat[1], quat[2], quat[3]))
    return bool(ok1 and ok2)


def write_fov(g, cam, fov):
    if not _sane_ptr(cam): return False
    if _state.get('mode') == 'movie' and cam == _state.get('off'):
        return True     # 电影式过场：FOV 由动画每帧重写，暂不支持改写
    return bool(g.wr(cam + OFF_FOV, struct.pack('<f', fov)))


def natural_pose(g, cam):
    """当前过场镜头的自然位姿（不经我们偏移的原始机位）；非电影式模式等同 read。"""
    if _state.get('mode') == 'movie' and cam == _state.get('off'):
        return _movie_natural(g, cam)
    return read(g, cam)


def restore(g, cam, nat):
    """把相机恢复到给定的自然姿态（进入自由相机前的原值）。"""
    if not nat or not _sane_ptr(cam): return False
    if _state.get('mode') == 'movie' and cam == _state.get('off'):
        return _movie_restore(g, cam)
    ok = write_pose(g, cam, nat['pos'], nat['quat'], nat['pos'][3] if len(nat['pos']) > 3 else 0.0)
    ok = write_fov(g, cam, nat['fov']) and ok
    return bool(ok)


def same_pose(a, b, eps=1e-3):
    if not a or not b: return False
    if max(abs(x - y) for x, y in zip(a['pos'][:3], b['pos'][:3])) > eps: return False
    if abs(a['fov'] - b['fov']) > 1e-4: return False
    if abs(abs(sum(x * y for x, y in zip(a['quat'], b['quat']))) - 1.0) > 2e-3: return False
    return True


def is_cutscene(g, cam=None):
    """当前是否处「过场相机」状态：链路解析出相机对象（vt 正确），且它不同于野外 rig。只读。"""
    if cam is None:
        cam = resolve(g)
    if not cam: return False
    rig = g.rig()
    return bool(rig) and cam != rig
