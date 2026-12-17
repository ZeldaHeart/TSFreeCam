"""战斗场景自由相机

原理
----
游戏每帧调用 0x5018e0（apply camera request）：
    rcx = 包装对象，[rcx] = 真正的相机对象（rig）
    rdx = 请求结构 { +0x00 pos(vec4), +0x10 quat(vec4), +0x30 near, +0x34 far, +0x38 fov }

这里在函数入口做 7 字节 inline hook。代码洞里：
    * 只对「本场战斗的那台相机」生效（比对 [rcx]）
    * 先把游戏本帧请求抄到 nat 槽（归位用）
    * 开关打开时，把请求里的 pos/quat/fov 换成我们的
其余情况原样放行，游戏行为不变。

相机发现
--------
相机类虚表固定（RVA 0x1785b68）。遍历实例 → 参数过滤 → 姿态是否在变 →
最后用「接管后跳 150 米看画面是否翻天」做判决（这是唯一 100% 可靠的判据，
直接写内存会和游戏每帧的写入打架，只能靠 hook 才能赢）。
"""
import ctypes, struct, math, time, os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ts_freecam as m
import shot
import addrs

RVA_SET = addrs.get('rva_set')
ENTRY_LEN = addrs.get('set_len')
SITE_HEAD = addrs.sig('set')[:ENTRY_LEN]     # 原版 7 字节，用于校验与还原
RVA_RET = RVA_SET + ENTRY_LEN
RVA_VTBL = addrs.get('rva_cam_vtbl')

# rig 字段偏移与请求结构偏移都来自地址表
OFF_QUAT = addrs.get('off_rig_quat')
OFF_POS = addrs.get('off_rig_pos')
OFF_FOV = addrs.get('off_rig_fov')
OFF_REQ_POS = addrs.get('off_req_pos')
OFF_REQ_QUAT = addrs.get('off_req_quat')
OFF_REQ_FOV = addrs.get('off_req_fov')

CAVE_FLAG = 0x180
CAVE_LASTRIG = 0x188
CAVE_POS = 0x190
CAVE_QUAT = 0x1a0
CAVE_RIG = 0x1b0
CAVE_FOV = 0x1c0
CAVE_NATPOS = 0x1d0
CAVE_NATQUAT = 0x1e0
CAVE_MAGIC = 0x1f0
CAVE_FRAMES = 0x200          # 每帧 +1（线程冻结实验的帧标记）
CAVE_DIRECT = 0x210          # 1 字节：1=每帧直接强制相机节点位姿（过场兜底）
CAVE_DTARGET = 0x218         # qword：目标相机节点地址
CAVE_DPOS = 0x220            # vec4：强制位姿位置
CAVE_DQUAT = 0x230           # vec4：强制位姿朝向
CAVE_MAGIC_V = b'BC6\x00'

STATE_FILE = 'battle_state.txt'


# ---------------------------------------------------------------- 代码洞
def build_cave(C, base):
    code = bytearray()
    labels = {}
    fixups = []
    jumps8 = []

    def emit(b):
        code.extend(b)

    def label(n):
        labels[n] = len(code)

    def disp32(n, extra=0):
        fixups.append((len(code), n, extra))
        code.extend(b'\x00\x00\x00\x00')

    def rel32(n):
        emit(b'\xe9')
        fixups.append((len(code), n, 0))
        code.extend(b'\x00\x00\x00\x00')

    def jcc(op, n):
        emit(op)
        jumps8.append((len(code), n))
        code.extend(b'\x00')

    emit(b'\x80\x3d'); disp32('direct', 1); emit(b'\x00')  # cmp byte [rip+direct],0
    jcc(b'\x74', 'no_direct')                    # je no_direct
    emit(b'\x48\x8b\x05'); disp32('dtarget')     # mov rax,[rip+dtarget]
    emit(b'\x48\x85\xc0')                        # test rax,rax
    jcc(b'\x74', 'no_direct')                    # je no_direct
    emit(b'\x0f\x10\x05'); disp32('dpos')        # movups xmm0,[rip+dpos]
    emit(b'\x0f\x11\x80\x80\x00\x00\x00')        # movups [rax+0x80],xmm0
    emit(b'\x0f\x10\x05'); disp32('dquat')       # movups xmm0,[rip+dquat]
    emit(b'\x0f\x11\x40\x70')                    # movups [rax+0x70],xmm0
    label('no_direct')
    emit(b'\x4c\x8b\x01')                       # mov    r8,[rcx]
    emit(b'\x4c\x89\x05'); disp32('lastrig')    # mov    [rip+lastrig],r8
    emit(b'\x48\xff\x05'); disp32('frames')      # inc    qword [rip+frames]
    emit(b'\x4c\x3b\x05'); disp32('rig')        # cmp    r8,[rip+rig]
    jcc(b'\x75', 'passthru')                    # jne    passthru
    emit(b'\x0f\x10' + m._rm_disp(1, OFF_REQ_POS, 2))       # movups xmm1,[rdx+pos]
    emit(b'\x0f\x11\x0d'); disp32('natpos')                 # movups [rip+natpos],xmm1
    emit(b'\x0f\x10' + m._rm_disp(1, OFF_REQ_QUAT, 2))      # movups xmm1,[rdx+quat]
    emit(b'\x0f\x11\x0d'); disp32('natquat')                # movups [rip+natquat],xmm1
    emit(b'\x80\x3d'); disp32('flag', 1); emit(b'\x00')
    jcc(b'\x74', 'passthru')                                # je     passthru
    emit(b'\x0f\x10\x05'); disp32('pos')                    # movups xmm0,[rip+pos]
    emit(b'\x0f\x11' + m._rm_disp(0, OFF_REQ_POS, 2))       # movups [rdx+pos],xmm0
    emit(b'\x0f\x10\x05'); disp32('quat')                   # movups xmm0,[rip+quat]
    emit(b'\x0f\x11' + m._rm_disp(0, OFF_REQ_QUAT, 2))      # movups [rdx+quat],xmm0
    emit(b'\xf3\x0f\x10\x05'); disp32('fov')                # movss  xmm0,[rip+fov]
    emit(b'\xf3\x0f\x59' + m._rm_disp(0, OFF_REQ_FOV, 2))   # mulss  xmm0,[rdx+fov]
    emit(b'\xf3\x0f\x11' + m._rm_disp(0, OFF_REQ_FOV, 2))   # movss  [rdx+fov],xmm0
    label('passthru')
    emit(b'\x48\x8b\xc4')                       # mov    rax,rsp
    emit(b'\x48\x89\x58\x10')                   # mov    [rax+0x10],rbx
    rel32('ret')

    assert len(code) <= CAVE_FLAG, 'code %#x 超出数据区' % len(code)
    code.extend(b'\x90' * (CAVE_FLAG - len(code)))
    labels['flag'] = CAVE_FLAG
    labels['lastrig'] = CAVE_LASTRIG
    labels['pos'] = CAVE_POS
    labels['quat'] = CAVE_QUAT
    labels['rig'] = CAVE_RIG
    labels['fov'] = CAVE_FOV
    labels['natpos'] = CAVE_NATPOS
    labels['natquat'] = CAVE_NATQUAT
    labels['frames'] = CAVE_FRAMES
    labels['direct'] = CAVE_DIRECT
    labels['dtarget'] = CAVE_DTARGET
    labels['dpos'] = CAVE_DPOS
    labels['dquat'] = CAVE_DQUAT
    labels['ret'] = (base + RVA_RET) - C

    for off, n, extra in fixups:
        t = labels[n]
        struct.pack_into('<i', code, off, t - (off + 4 + extra))
    for off, n in jumps8:
        d = labels[n] - (off + 1)
        assert -128 <= d < 128, 'jcc 越界'
        code[off] = d & 0xFF
    return bytes(code)


def _load_cave():
    try:
        for line in open(STATE_FILE).read().splitlines():
            if line.startswith('cave='):
                return int(line.split('=')[1])
    except FileNotFoundError:
        pass
    return None


def ensure_hook(g, verbose=True):
    site = g.base + RVA_SET
    head = g.rd(site, ENTRY_LEN) or b''
    k32 = ctypes.windll.kernel32
    old = ctypes.c_ulong(0)

    if head[:1] == b'\xe9':
        tgt = site + 5 + struct.unpack_from('<i', head, 1)[0]
        if g.rd(tgt + CAVE_MAGIC, 4) == CAVE_MAGIC_V:
            g.wr(tgt + CAVE_FLAG, b'\x00')
            g.wr(tgt + CAVE_DIRECT, b'\x00')
            g.wr(tgt + CAVE_DTARGET, struct.pack('<Q', 0))
            open(STATE_FILE, 'w').write('pid=%d\ncave=%d\n' % (g.pid, tgt))
            return tgt
        if verbose:
            print('发现旧版战斗洞，先还原再重装…')
        k32.VirtualProtectEx(g.h, ctypes.c_void_p(site), ENTRY_LEN, 0x40, ctypes.byref(old))
        if not g.wr(site, SITE_HEAD):
            raise SystemExit('还原旧跳板失败')
        head = g.rd(site, ENTRY_LEN) or b''

    if head != SITE_HEAD:
        raise SystemExit('钩点字节不匹配: %s（游戏版本变了？）' % head.hex())
    cave = g.cave_near(0x1000)
    if not cave:
        raise SystemExit('找不到代码洞')
    g.wr(cave, build_cave(cave, g.base))
    g.wr(cave + CAVE_FLAG, b'\x00')
    g.wr(cave + CAVE_DIRECT, b'\x00')
    g.wr(cave + CAVE_DTARGET, struct.pack('<Q', 0))
    g.wr(cave + CAVE_DPOS, struct.pack('<4f', 0, 0, 0, 1))
    g.wr(cave + CAVE_DQUAT, struct.pack('<4f', 0, 0, 0, 1))
    g.wr(cave + CAVE_NATPOS, struct.pack('<4f', 0, 0, 0, 0))
    g.wr(cave + CAVE_NATQUAT, struct.pack('<4f', 0, 0, 0, 0))
    g.wr(cave + CAVE_MAGIC, CAVE_MAGIC_V)
    k32.VirtualProtectEx(g.h, ctypes.c_void_p(cave), 0x1000, 0x40, ctypes.byref(old))
    k32.VirtualProtectEx(g.h, ctypes.c_void_p(site), ENTRY_LEN, 0x40, ctypes.byref(old))
    if not g.wr(site, b'\xe9' + struct.pack('<i', cave - (site + 5)) + b'\x90\x90'):
        raise SystemExit('写钩子失败')
    open(STATE_FILE, 'w').write('pid=%d\ncave=%d\n' % (g.pid, cave))
    if verbose:
        print('钩子已装  代码洞 %#x' % cave)
    return cave


def uninstall(g):
    cave = _load_cave()
    site = g.base + RVA_SET
    k32 = ctypes.windll.kernel32
    old = ctypes.c_ulong(0)
    k32.VirtualProtectEx(g.h, ctypes.c_void_p(site), ENTRY_LEN, 0x40, ctypes.byref(old))
    g.wr(site, SITE_HEAD)
    if cave:
        g.wr(cave + CAVE_MAGIC, b'\x00\x00\x00\x00')
    try:
        os.remove(STATE_FILE)
    except FileNotFoundError:
        pass
    print('已还原原版机器码')


# ---------------------------------------------------------------- 相机发现
def grid(d, ww, hh, gx=32, gy=18):
    out = []
    for j in range(gy):
        for i in range(gx):
            x = int((i + 0.5) * ww / gx)
            y = int((j + 0.5) * hh / gy)
            o = (y * ww + x) * 4
            out.append(d[o:o + 3])
    return out


def gdist(a, b):
    s = 0
    for x, y in zip(a, b):
        s += abs(x[0] - y[0]) + abs(x[1] - y[1]) + abs(x[2] - y[2])
    return s / (len(a) * 3 * 255)


def _vt_instances(g):
    try:
        import scan_vt as sv
        return sv.scan_value(g.base + RVA_VTBL)
    except Exception as e:
        print('虚表扫描失败: %s' % e)
        return []


def candidates(g):
    out = []
    for a in _vt_instances(g):
        b = g.rd(a, 0x700)
        if not b or len(b) < 0x700:
            continue
        fov, _asp, _u, near, far = struct.unpack_from('<5f', b, OFF_FOV)
        q = struct.unpack_from('<4f', b, OFF_QUAT)
        p = struct.unpack_from('<4f', b, OFF_POS)
        n = math.sqrt(sum(x * x for x in q))
        if not (0.25 < fov < 1.6 and 0.001 < near < 2 and 100 < far < 20000):
            continue
        if abs(n - 1) > 0.05:
            continue
        if abs(p[0]) + abs(p[1]) + abs(p[2]) < 0.5:
            continue
        out.append(a)
    return out


def sane_cam(g, a):
    return _sane_cam(g, a)


def lastrig(g, cave):
    b = g.rd(cave + CAVE_LASTRIG, 8)
    if not b or len(b) != 8:
        return 0
    return struct.unpack('<Q', b)[0]


def set_rig(g, cave, rig):
    return g.wr(cave + CAVE_RIG, struct.pack('<Q', rig))


def set_on(g, cave, on):
    return g.wr(cave + CAVE_FLAG, b'\x01' if on else b'\x00')


# ---------------------------------------------------------------- 过场兜底：入口直接强制相机节点
# 有些过场（如裁边电影演出）相机节点每帧被引擎根据动画重写，
# 但 0x5018e0 在每帧写入之后仍会被调用。把强制写位姿的动作放进同一个代码洞，
# 就是让 0x5018e0 每次被调用时重写目标相机节点 → 最后一笔一定是我们的，画面稳定不闪。
def hook_alive(g, cave, wait=0.02):
    f1 = read_frames(g, cave)
    time.sleep(wait)
    return read_frames(g, cave) > f1


def set_direct(g, cave, cam, pos, quat):
    ok = g.wr(cave + CAVE_DTARGET, struct.pack('<Q', cam))
    ok &= g.wr(cave + CAVE_DPOS, struct.pack('<4f', *pos))
    ok &= g.wr(cave + CAVE_DQUAT, struct.pack('<4f', *quat))
    ok &= g.wr(cave + CAVE_DIRECT, b'\x01')
    return ok


def update_direct(g, cave, pos, quat):
    ok = g.wr(cave + CAVE_DPOS, struct.pack('<4f', *pos))
    ok &= g.wr(cave + CAVE_DQUAT, struct.pack('<4f', *quat))
    return ok


def clear_direct(g, cave):
    g.wr(cave + CAVE_DIRECT, b'\x00')
    g.wr(cave + CAVE_DTARGET, struct.pack('<Q', 0))


def release_direct(g, cave, nat_pos=None, nat_quat=None, hold=0.045):
    if nat_pos is not None:
        g.wr(cave + CAVE_DPOS, struct.pack('<4f', *nat_pos))
    if nat_quat is not None:
        g.wr(cave + CAVE_DQUAT, struct.pack('<4f', *nat_quat))
    if nat_pos is not None or nat_quat is not None:
        time.sleep(hold)     # 让钩子至少再写回 1~2 次自然位姿，再解除
    clear_direct(g, cave)


def _sane_cam(g, a):
    if not a or a % 8 or not (0x100000000 < a < 0x7fffffffffff):
        return False
    if g.q(a) != g.base + RVA_VTBL:
        return False
    b = g.rd(a + OFF_FOV, 0x20)
    if not b or len(b) < 0x20:
        return False
    fov, _asp, _u, near, far = struct.unpack_from('<5f', b, 0)
    return 0.25 < fov < 1.6 and 0.001 < near < 2 and 100 < far < 20000


def seen_rigs(g, cave, seconds=1.2):
    """代码洞每帧都会把 [rcx] 记进 LASTRIG 槽，这里把它轮询出来。
    比全内存扫虚表快两个数量级（30 秒 → 1 秒）。"""
    out = {}
    t_end = time.time() + seconds
    while time.time() < t_end:
        b = g.rd(cave + CAVE_LASTRIG, 8)
        if b and len(b) == 8:
            a = struct.unpack('<Q', b)[0]
            out[a] = out.get(a, 0) + 1
        time.sleep(0.002)
    return [a for a in out if _sane_cam(g, a)]


def find_rig(g, cave, quiet=False, skip=None, allow_scan=True):
    """返回 (rig, 得分)。得分 = 接管并跳 150 米后的画面变化。

    skip:       不要测这台（野外相机自己会被 Hook 驱动，测它就是浪费 + 画面乱跳）
    allow_scan: 采样不到相机时要不要退化成全内存扫描（约 30 秒，只在战斗里才允许）
    """
    area, hwnd, ww, hh = shot.find_window(g.pid)

    def grab():
        return grid(shot.grab(hwnd, ww, hh, use_printwindow=True), ww, hh)

    pool = [a for a in seen_rigs(g, cave) if a != skip]
    if not quiet:
        print('本帧经过相机设置函数的相机：%d 台 %s'
              % (len(pool), ' '.join('%#x' % a for a in pool[:8])))
    if not pool and allow_scan:
        # 兜底：全内存扫相机类虚表（慢，但总能找到）
        if not quiet:
            print('没有采样到相机，改用全内存扫描（约 30 秒）…')
        pool = [a for a in candidates(g) if a != skip]
        if not quiet:
            print('相机候选 %d 个' % len(pool))
    if not pool:
        return 0, 0.0

    base = grab()
    best, score = 0, 0.0
    for a in pool:
        p = struct.unpack('<4f', g.rd(a + OFF_POS, 16))
        q = struct.unpack('<4f', g.rd(a + OFF_QUAT, 16))
        g.wr(cave + CAVE_RIG, struct.pack('<Q', a))
        g.wr(cave + CAVE_POS, struct.pack('<4f', p[0], p[1] + 150.0, p[2], 1.0))
        g.wr(cave + CAVE_QUAT, struct.pack('<4f', *q))
        g.wr(cave + CAVE_FOV, struct.pack('<f', 1.0))
        g.wr(cave + CAVE_FLAG, b'\x01')
        time.sleep(0.28)
        d = gdist(base, grab())
        g.wr(cave + CAVE_FLAG, b'\x00')
        if not quiet:
            print('  %#x 跳空后画面变化 %.3f' % (a, d))
        if d > score:
            best, score = a, d
        time.sleep(0.06)
    return best, score


# ---------------------------------------------------------------- 后端
class BattleCam:
    """给 ts_freecam.run() 用的适配层"""

    def __init__(self, g, cave, rig):
        self.g, self.cave, self.rig = g, cave, rig
        self.base_fov = self.read_fov() or 0.8009

    # --- 基础
    def rd(self, addr, n):
        return self.g.rd(addr, n)

    def read_fov(self):
        b = self.g.rd(self.rig + OFF_FOV, 4)
        return struct.unpack('<f', b)[0] if b and len(b) == 4 else None

    def valid(self):
        if not self.rig:
            return False
        vt = self.g.q(self.rig)
        return vt == self.g.base + RVA_VTBL

    def state(self):
        """当前画面上的机位（开关打开时就是我们的）"""
        p = self.g.rd(self.rig + OFF_POS, 16)
        q = self.g.rd(self.rig + OFF_QUAT, 16)
        if not p or not q or len(p) < 16 or len(q) < 16:
            return None
        return struct.unpack('<4f', p), struct.unpack('<4f', q)

    def nat(self):
        """游戏本帧想摆的机位（归位目标）"""
        p = self.g.rd(self.cave + CAVE_NATPOS, 16)
        q = self.g.rd(self.cave + CAVE_NATQUAT, 16)
        if not p or not q or len(p) < 16 or len(q) < 16:
            return None
        pv = struct.unpack('<4f', p)
        qv = struct.unpack('<4f', q)
        if pv[3] == 0.0 or abs(pv[0]) + abs(pv[1]) + abs(pv[2]) < 0.01:
            return None
        if math.sqrt(sum(c * c for c in qv)) < 0.5:
            return None
        return pv, qv

    def set_pose(self, pos, quat, fov_mul=None):
        ok = self.g.wr(self.cave + CAVE_POS, struct.pack('<4f', *pos))
        ok &= self.g.wr(self.cave + CAVE_QUAT, struct.pack('<4f', *quat))
        if fov_mul is not None:
            ok &= self.g.wr(self.cave + CAVE_FOV, struct.pack('<f', fov_mul))
        return bool(ok)

    def set_on(self, on):
        return self.g.wr(self.cave + CAVE_FLAG, b'\x01' if on else b'\x00')


def main():
    g = m.Game()
    run_battle(g)


def field_ok(g):
    """野外相机链是否还成立（战斗中 camView 会变成无效值）"""
    r = g.rig()
    return bool(r) and g.q(r) == g.base + RVA_VTBL


_found = {}


def read_frames(g, cave):
    """钩点累计执行次数（非阻塞）。两次读数有增长 = 钩点在被调用。"""
    b = g.rd(cave + CAVE_FRAMES, 8)
    return struct.unpack('<Q', b)[0] if b else 0


def probe_frames(g, cave, dur=0.45):
    """代码洞每执行一次就把帧计数 +1。野外的相机提交走的是另一条路，
    这个函数一次都不跑 —— 所以「帧计数有没有增长」就是场景判据，零画面扰动。"""
    def fr():
        b = g.rd(cave + CAVE_FRAMES, 8)
        return struct.unpack('<Q', b)[0] if b else 0
    a = fr()
    time.sleep(dur)
    return fr() - a


def quick_probe(g, verbose=False):
    """零扰动的场景判定。

    野外：钩点 0 次执行（帧计数恒 0）。
    战斗：钩点每帧执行（144 次/秒）。
    所以只看帧计数，不用去找相机、不用接管画面，0.5 秒出结果。
    """
    if not m.field_ok(g):
        if verbose:
            print('野外相机链断开 → 战斗')
        return True
    cave = ensure_hook(g, verbose=verbose)
    g.wr(cave + CAVE_FLAG, b'\x00')       # 纯直通，绝不改画面
    set_rig(g, cave, 0)                    # 清掉旧相机指针，免得误开开关时踩到已释放对象
    n = probe_frames(g, cave)
    if verbose:
        print('钩点 0.45 秒执行 %d 帧 → %s' % (n, '战斗' if n else '野外'))
    if n > 0:
        return True
    return False


def run_battle(g=None):
    if g is None:
        g = m.Game()
    print('pid %d  base %#x' % (g.pid, g.base))
    cave = ensure_hook(g)
    g.wr(cave + CAVE_FLAG, b'\x00')
    if _found.get('cave') == cave and _found.get('rig'):
        rig, score = _found['rig'], _found['score']
        print('复用刚探测到的战斗相机 %#x' % rig)
    else:
        rig, score = find_rig(g, cave)
    if not rig or score < 0.10:
        print('没找到战斗相机（最高分 %.3f）。确认已经进入战斗再运行。' % score)
        return 'fail'
    print('战斗相机 %#x（判据 %.3f）' % (rig, score))
    cam = BattleCam(g, cave, rig)

    cfg = m.load_cfg()
    speed = float(cfg['speed'])
    sens = float(cfg['mouse_sens'])
    invert = bool(cfg['invert_y'])
    plim = math.radians(float(cfg['pitch_limit']))
    k_yaw, k_pitch = float(cfg['key_yaw_rate']), float(cfg['key_pitch_rate'])
    fov_mul = 1.0

    st = cam.state()
    pos = list(st[0])
    yaw, pitch = m.yaw_pitch_from_quat(st[1])
    cam.set_pose(pos, m.quat_from_yaw_pitch(yaw, pitch), fov_mul)
    cam.set_on(True)
    enabled = True
    print('自由相机已开启。' + m.KEYS_HELP)
    print('战斗相机基准 FOV %.1f°' % math.degrees(cam.base_fov))

    _mouse = m.MouseLook()
    t_prev = time.perf_counter()
    frames = 0
    try:
        while True:
            now = time.perf_counter()
            dt = max(1e-4, min(0.05, now - t_prev))
            t_prev = now
            frames += 1
            P = m.poll_edges()
            if P.get('uihide'):
                m._toggle_uihide(g)
            if P['quit']:
                break
            if P.get('redetect'):
                print('重新识别场景…', flush=True)
                cam.set_on(False)
                _mouse.end()
                return 'switch'
            if P['toggle']:
                enabled = not enabled
                if enabled:
                    st = cam.state()
                    if st:
                        pos = list(st[0])
                        yaw, pitch = m.yaw_pitch_from_quat(st[1])
                    cam.set_pose(pos, m.quat_from_yaw_pitch(yaw, pitch), fov_mul)
                else:
                    n = cam.nat()
                    if n:
                        pos = list(n[0])
                        yaw, pitch = m.yaw_pitch_from_quat(n[1])
                    fov_mul = 1.0
                    _mouse.end()
                cam.set_on(enabled)
                print('自由相机 ' + ('开' if enabled else '关（已交还游戏）'), flush=True)
            if P['home'] or P['home2']:
                n = cam.nat()
                if n:
                    pos = list(n[0])
                    yaw, pitch = m.yaw_pitch_from_quat(n[1])
                    fov_mul = 1.0
                    cam.set_pose(pos, m.quat_from_yaw_pitch(yaw, pitch), fov_mul)
                    cam.set_on(True)
                    enabled = True
                    print('已归位到游戏机位 (%0.2f, %0.2f, %0.2f)' % tuple(pos[:3]), flush=True)
                else:
                    print('还没抓到游戏机位，稍等一下再按。', flush=True)
            if P['freeze'] or P['slowmo']:
                try:
                    import pausectl
                    pc = pausectl.get(g, verbose=False)
                    # F2：正常/慢动作 → 冻结；再按回到暂停前那个速率（不会一律变回正常速）
                    # F3：冻结 → 1/4 → 1/8 → 1/16 → 正常，循环
                    new = pc.toggle_pause() if P['freeze'] else pc.cycle_slowmo()
                    if new >= 0.999:
                        print('时间恢复正常', flush=True)
                    elif new <= 0:
                        print('【暂停】动作已冻结（画面仍在刷新，相机可以继续飞）', flush=True)
                    else:
                        print('慢动作 %s' % pausectl.rate_label(new), flush=True)
                except Exception as _e:
                    print('暂停模块不可用: %s' % _e, flush=True)

            if P['printpos']:
                print('坐标 (%.2f, %.2f, %.2f) 朝向 %.1f°/%.1f° FOV %.2fx'
                      % (pos[0], pos[1], pos[2], math.degrees(yaw), math.degrees(pitch), fov_mul),
                      flush=True)
            if P['saveview']:
                json.dump({'pos': pos[:3], 'yaw': yaw, 'pitch': pitch, 'fov_mul': fov_mul},
                          open(m.VIEW_FILE, 'w'))
                print('视角已保存。', flush=True)
            if P['loadview']:
                try:
                    v = json.load(open(m.VIEW_FILE))
                    pos = list(v['pos']) + [1.0]
                    yaw, pitch = v['yaw'], v['pitch']
                    if 'fov_mul' in v:
                        fov_mul = float(v['fov_mul'])
                    cam.set_pose(pos, m.quat_from_yaw_pitch(yaw, pitch), fov_mul)
                    print('视角已载入。', flush=True)
                except Exception:
                    print('还没有保存过视角。', flush=True)
            if P['spd_dn'] or P['spd_up']:
                stp = 1.6 if m.down('shift') else 1.25
                speed = max(0.5, speed / stp) if P['spd_dn'] else min(200.0, speed * stp)
                print('速度 %.2f 米/秒' % speed, flush=True)
            fk_dn = P['fov_dn'] or P['fov_dn2']
            fk_up = P['fov_up'] or P['fov_up2']
            if fk_dn or fk_up:
                fst = 1.18 if m.down('shift') else 1.06
                fov_mul = max(0.08, fov_mul / fst) if fk_dn else min(2.0, fov_mul * fst)
                print('FOV %.3fx (%.1f°)' % (fov_mul, math.degrees(cam.base_fov * fov_mul)), flush=True)
            if P['fov_rst'] or P['fov_rst2']:
                fov_mul = 1.0
                print('FOV 已复位', flush=True)

            if frames % 150 == 0 and enabled:
                st2 = cam.state()
                if st2 and math.dist(st2[0][:3], pos[:3]) > 3.0:
                    print('（相机没跟过来，可能换了相机对象：按 F4 重新识别）', flush=True)
            if not cam.valid():
                print('战斗相机对象没了（战斗结束？），切回野外模式。', flush=True)
                cam.set_on(False)
                _mouse.end()
                return 'switch'
            if not enabled:
                time.sleep(0.01)
                continue

            view_k, move_k = m.zoom_factors(fov_mul, cfg)
            if m.down('mouse'):
                if not _mouse.active and _mouse.begin():
                    pass
                else:
                    dx, dy = _mouse.delta()
                    if dx or dy:
                        yaw -= dx * sens * view_k
                        pitch += (dy * sens * view_k if invert else -dy * sens * view_k)
            elif _mouse.active:
                _mouse.end()
            pitch = max(-plim, min(plim, pitch))
            if m.down('yaw_l'): yaw += k_yaw * view_k * dt
            if m.down('yaw_r'): yaw -= k_yaw * view_k * dt
            if m.down('pitch_u'): pitch += k_pitch * view_k * dt
            if m.down('pitch_d'): pitch -= k_pitch * view_k * dt
            pitch = max(-plim, min(plim, pitch))

            cy, sy = math.cos(yaw), math.sin(yaw)
            cp, sp = math.cos(pitch), math.sin(pitch)
            fwd = (-sy * cp, sp, -cy * cp)
            right = (cy, 0.0, -sy)
            if m.down('shift'):
                mul = cfg['fast_mul']
            elif m.down('alt'):
                mul = cfg['crawl_mul']
            elif m.down('ctrl'):
                mul = cfg['slow_mul']
            else:
                mul = 1.0
            d = [0.0, 0.0, 0.0]
            if m.down('fwd'): d = [d[i] + fwd[i] for i in range(3)]
            if m.down('back'): d = [d[i] - fwd[i] for i in range(3)]
            if m.down('right'): d = [d[i] + right[i] for i in range(3)]
            if m.down('left'): d = [d[i] - right[i] for i in range(3)]
            if m.down('up'): d[1] += 1.0
            if m.down('down'): d[1] -= 1.0
            n = math.sqrt(d[0] ** 2 + d[1] ** 2 + d[2] ** 2)
            if n > 1e-6:
                step = speed * float(mul) * dt / n * move_k
                for i in range(3):
                    pos[i] += d[i] * step
            pos[3] = 1.0
            cam.set_pose(pos, m.quat_from_yaw_pitch(yaw, pitch), fov_mul)
            time.sleep(0.004)
    finally:
        _mouse.end()
        cam.set_on(False)
        print('已退出，相机交还游戏（钩子保留，原版行为不变）。')


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'uninstall':
        gg = m.Game()
        uninstall(gg)
    else:
        main()
