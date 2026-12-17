"""
ts_freecam.py —— 数码宝贝物语 时空异客 · 外部自由相机（无需 DLL / 无需编译器 / 无需 CE）

原理
    游戏的野外相机每帧在 sub_c86260 里把「眼睛坐标 + 朝向四元数」写进相机装置（rig）：
        0xc86e9d  mov rbx,[r15+0x58]          ; rig
        0xc86ea1  movups [rbx+0x80],xmm0      ; 眼睛坐标 vec4   <- xmm0 = [rbp+0x40] 游戏本帧算好的机位
        0xc86ea8  movaps xmm0,[rbp+0xc0]
        0xc86eaf  movups [rbx+0x70],xmm0      ; 朝向四元数 (x,y,z,w)
    共 22 字节。本工具把这 22 字节改成 jmp -> 模块附近的代码洞：
        开关关闭时执行原三条指令（行为与原版完全一致）
        开关打开时先把手里的「游戏本帧机位」抄一份存到洞里，再写入我们自己的坐标/朝向
    抄下来的那份就是 Home 归位的目标，永远是游戏自己刚算出来的真机位，
    不受我们覆盖 rig 的污染（实测：飞远后 Home 能准确落回角色背后）。

相机指针链
    [全局 0x1ede9c0] -> +0xd28(fieldMgr) -> +0x280(camView) -> +0x58(rig)

用法 / Usage / 使い方
    python ts_freecam.py  |  TSFreeCam.exe            启动（自动装钩子，进入实时控制）
                                                      Start (auto-hooks, live control)
                                                      起動（フックを自動で設置し、リアルタイム操作）
    python ts_freecam.py status                      查看相机状态 / show status / 状態表示
    python ts_freecam.py stop                        关闭自由相机（交还游戏）/ hand back to game / ゲームに返す
    python ts_freecam.py uninstall                   彻底还原那 22 字节 / restore original bytes
    python ts_freecam.py --help                      打印这份说明 / print this help / この説明を表示

游戏更新后
    所有游戏内地址都放在 freecam_addrs.json，启动时会用 exe 指纹校验；
    版本不符会拒绝写入（防止崩游戏）。此时运行一次：
        python rescan.py
    自动重新定位地址、更新指纹，然后照常用 TSFreeCam.exe 即可。

按键 / Keys / キー操作
    ── 中文 ──
      小键盘 8/2/4/6  前后左右          方向键 ←→  左右转
      小键盘 9/3      上升 / 下降       方向键 ↑↓  上下转
      按住鼠标右键    鼠标环视          Shift 加速×4 / Ctrl 减速×0.25 / Alt 爬行×0.1
      [ / ]           调基础速度（0.5 ~ 200 米/秒）
      - / = 或 小键盘 -/+   FOV 缩小 / 放大（0.08x ~ 2.0x）
      F11 或 小键盘 0       FOV 一键复位到原视角
      Home / End       一键归位到角色背后（同时把 FOV 一起复位）
      F5 开关自由相机   F7/F8 存/读视角   F9 打印坐标   F10 键位诊断   F6 退出
    ── English ──
      Numpad 8/2/4/6  forward / back / strafe      Arrows ←→  turn, ↑↓  pitch
      Numpad 9/3      up / down                    Hold RMB   mouse look
      Shift = fast x4 / Ctrl = slow x0.25 / Alt = crawl x0.1
      [ / ]           base speed (0.5 - 200 m/s)
      - / = or Numpad -/+   FOV zoom in / out (0.08x - 2.0x)
      F11 or Numpad 0       reset FOV to default framing
      Home / End      snap back behind the character (also resets FOV)
      F5 toggle free cam   F7/F8 save/load view   F9 print position   F10 key diagnostic   F6 quit
    ── 日本語 ──
      テンキー 8/2/4/6  前後左右      矢印 ←→  旋回      テンキー 9/3  上昇 / 下降
      矢印 ↑↓  上下                右クリック長押し  マウス視点
      Shift 加速×4 / Ctrl 減速×0.25 / Alt 超低速×0.1
      [ / ]  基本速度（0.5 ～ 200 m/s）
      - / = または テンキー -/+   FOV ズーム（0.08x ～ 2.0x）
      F11 または テンキー 0      FOV を初期値に戻す
      Home / End  主人公の背後へ復帰（FOV も同時にリセット）
      F5 フリーカメラ切替   F7/F8 視点保存・読込   F9 座標表示   F10 キー診断   F6 終了
"""
import ctypes, struct, math, time, sys, os, json, atexit, threading
from ctypes import wintypes as w

import addrs   # 地址表 + 版本指纹校验（freecam_addrs.json）

if getattr(sys, 'frozen', False):
    # 打包成 exe 后把工作目录固定到 exe 所在文件夹，
    # 这样 freecam_state.txt / freecam_config.json 跟着 exe 走，换目录也不会读错
    try:
        os.chdir(os.path.dirname(os.path.abspath(sys.executable)))
    except OSError:
        pass

# 控制台代码页切到 UTF-8：Windows 默认 GBK(936) 打不出日文假名，
# 会直接抛 UnicodeEncodeError 把程序打断。顺带 errors='replace' 兜底，绝不崩。
try:
    _k = ctypes.WinDLL('kernel32')
    _k.SetConsoleOutputCP(65001)
    _k.SetConsoleCP(65001)
except Exception:
    pass
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

EXE_NAME = 'digimon story time stranger.exe'

# 所有游戏内地址都来自 freecam_addrs.json（addrs.py）；换版本只改表，不动代码
RVA_HOOK      = addrs.get('rva_hook')        # 每帧提交相机的位置
HOOK_LEN      = addrs.get('hook_len')
RVA_RET       = addrs.get('rva_ret')
RVA_RET_SKIP  = addrs.get('rva_ret_skip')    # 跳过游戏写 rig fov/near 的那两条（我们自己写，好加 fov 倍率）
SITE_HEAD     = addrs.sig('hook')[:4]        # 原版头 4 字节，用来校验游戏版本

RVA_GAME_GLOBAL = addrs.get('rva_game_global')
OFF_FIELDMGR    = addrs.get('off_fieldmgr')
OFF_CAMVIEW     = addrs.get('off_camview')
OFF_RIG_PTR     = addrs.get('off_rig_ptr')
OFF_QUAT        = addrs.get('off_rig_quat')
OFF_POS         = addrs.get('off_rig_pos')
OFF_FOV         = addrs.get('off_rig_fov')
OFF_NEAR        = addrs.get('off_rig_near')

OFF_NAT_POS = addrs.get('off_nat_pos')   # camView 内：相机请求槽（备用归位来源）

# 代码洞布局：0x00~0x8f 是机器码，0x90 之后是数据
CAVE_FLAG      = 0x90   # 1 字节：1=自由相机生效
CAVE_POS       = 0xa0   # vec4：我们自己的机位
CAVE_QUAT      = 0xb0   # vec4：我们自己的朝向
CAVE_NAT_POS   = 0xc0   # vec4：抄下来的游戏本帧机位
CAVE_NAT_QUAT  = 0xd0   # vec4：抄下来的游戏本帧朝向
CAVE_FOV_MUL   = 0xe0   # float：FOV 倍率（1.0 = 原版）
CAVE_MAGIC     = 0xf0   # 版本标记，用来区分旧版代码洞
CAVE_MAGIC_V   = b'FC4\x00'   # v4：加入 fov 倍率劫持

FOV_BASE_RAD   = 0.750445     # 游戏默认垂直 FOV（弧度，≈43.0°），用于把倍率换算成角度
RVA_CAM_VTBL   = addrs.get('rva_cam_vtbl')    # 相机类虚表（战斗相机检测也用它）

STATE_FILE = 'freecam_state.txt'
ORIG_FILE  = 'freecam_orig.bin'
VIEW_FILE  = 'freecam_view.json'
CFG_FILE   = 'freecam_config.json'

DEFAULT_CFG = {
    'speed': 12.0,        # 基础速度 米/秒
    'fast_mul': 4.0,
    'slow_mul': 0.25,
    'crawl_mul': 0.10,   # 按住 Alt 的爬行档，构图微调用
    'mouse_sens': 0.0024, # 鼠标环视灵敏度 弧度/像素
    'invert_y': False,
    'pitch_limit': 88.0,  # 俯仰限制（度）
    'key_yaw_rate': 1.2,  # 方向键转向速度 弧度/秒
    'key_pitch_rate': 0.9,
    # --- 长焦补偿
    'fov_scale_view': True,   # 鼠标/方向键转速随 FOV 倍率等比缩放，全焦段手感恒定
    'fov_scale_move': False,  # 位移是否也跟着缩放（默认关，保持现有速度手感）
    'fov_scale_power': 1.0,   # 1.0=完全抵消；0.5=只抵消一半，长焦下仍略快
}

k32 = ctypes.WinDLL('kernel32', use_last_error=True)
u32 = ctypes.WinDLL('user32', use_last_error=True)

k32.OpenProcess.restype = w.HANDLE
k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
k32.ReadProcessMemory.restype = w.BOOL
k32.ReadProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.WriteProcessMemory.restype = w.BOOL
k32.WriteProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.VirtualAllocEx.restype = ctypes.c_void_p
k32.VirtualAllocEx.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_size_t, w.DWORD, w.DWORD]
k32.VirtualFreeEx.restype = w.BOOL
k32.VirtualFreeEx.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_size_t, w.DWORD]
k32.VirtualProtectEx.restype = w.BOOL
k32.VirtualProtectEx.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_size_t, w.DWORD, ctypes.POINTER(w.DWORD)]
k32.CreateToolhelp32Snapshot.restype = w.HANDLE
k32.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
k32.CloseHandle.argtypes = [w.HANDLE]
k32.Process32First.argtypes = [w.HANDLE, ctypes.c_void_p]
k32.Process32Next.argtypes = [w.HANDLE, ctypes.c_void_p]
k32.Module32First.argtypes = [w.HANDLE, ctypes.c_void_p]
k32.Module32Next.argtypes = [w.HANDLE, ctypes.c_void_p]

u32.GetAsyncKeyState.restype = ctypes.c_short
u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
u32.GetCursorPos.argtypes = [ctypes.POINTER(w.POINT)]
u32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
u32.ClipCursor.argtypes = [ctypes.POINTER(w.RECT)]
u32.GetForegroundWindow.restype = w.HWND
u32.GetClientRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
u32.ClientToScreen.argtypes = [w.HWND, ctypes.POINTER(w.POINT)]


# ---------------------------------------------------------------- 进程 / 内存

class ME(ctypes.Structure):
    _fields_ = [("dwSize", w.DWORD), ("th32ModuleID", w.DWORD), ("th32ProcessID", w.DWORD),
                ("GlblcntUsage", w.DWORD), ("ProccntUsage", w.DWORD), ("modBaseAddr", ctypes.c_void_p),
                ("modBaseSize", w.DWORD), ("hModule", w.HANDLE), ("szModule", w.CHAR * 256),
                ("szExePath", ctypes.c_char * 260)]


def find_proc(name):
    class PE(ctypes.Structure):
        _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", w.DWORD),
                    ("cntThreads", w.DWORD), ("th32ParentProcessID", w.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", w.DWORD),
                    ("szExeFile", ctypes.c_char * 260)]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    pe = PE(); pe.dwSize = ctypes.sizeof(PE)
    pid = None
    if k32.Process32First(snap, ctypes.byref(pe)):
        while True:
            if pe.szExeFile.decode('latin1', 'ignore').lower() == name.lower():
                pid = pe.th32ProcessID
                break
            if not k32.Process32Next(snap, ctypes.byref(pe)):
                break
    k32.CloseHandle(snap)
    return pid


def module_base(pid, hint='digimon'):
    snap = k32.CreateToolhelp32Snapshot(0x8 | 0x10, pid)
    me = ME(); me.dwSize = ctypes.sizeof(ME)
    out = None
    if k32.Module32First(snap, ctypes.byref(me)):
        while True:
            if hint in me.szModule.decode('latin1', 'ignore').lower():
                out = me.modBaseAddr
                break
            if not k32.Module32Next(snap, ctypes.byref(me)):
                break
    k32.CloseHandle(snap)
    return out


class Game:
    def __init__(self, verify=True):
        self.pid = find_proc(EXE_NAME)
        if not self.pid:
            raise SystemExit('没找到游戏进程，先把游戏开起来。')
        # 0x0438 = QUERY_INFORMATION|VM_OPERATION|VM_READ|VM_WRITE
        self.h = k32.OpenProcess(0x0438, False, self.pid)
        if not self.h:
            raise SystemExit('OpenProcess 失败 (err=%d)。用管理员权限再试一次。' % ctypes.get_last_error())
        self.base = module_base(self.pid)
        if not self.base:
            raise SystemExit('拿不到游戏模块基址。')
        # 版本指纹校验：exe 变了就拒绝写入，防止把钩子/暂停写到错位的地址上
        self.version_ok, self.version_msg = addrs.check_version(pid=self.pid)
        if verify and not self.version_ok:
            if addrs.is_forced():
                print('【警告】按 --force 忽略版本不匹配，继续写入。')
            else:
                raise SystemExit(self.version_msg)

    def rd(self, addr, n):
        buf = ctypes.create_string_buffer(n); got = ctypes.c_size_t(0)
        if not k32.ReadProcessMemory(self.h, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)):
            return None
        return buf.raw[:got.value]

    def wr(self, addr, data):
        got = ctypes.c_size_t(0)
        ok = k32.WriteProcessMemory(self.h, ctypes.c_void_p(addr), data, len(data), ctypes.byref(got))
        return bool(ok) and got.value == len(data)

    def q(self, addr):
        b = self.rd(addr, 8)
        return struct.unpack('<Q', b)[0] if b and len(b) == 8 else 0

    def rig(self):
        g = self.q(self.base + RVA_GAME_GLOBAL)
        if not g:
            return 0
        fm = self.q((g + OFF_FIELDMGR) & 0xFFFFFFFFFFFFFFFF)
        if not fm:
            return 0
        return self.q((fm + OFF_CAMVIEW + OFF_RIG_PTR) & 0xFFFFFFFFFFFFFFFF)

    def natural_pos(self):
        """camView+0x160 的相机请求槽（备用来源）"""
        g = self.q(self.base + RVA_GAME_GLOBAL)
        if not g:
            return None
        fm = self.q(g + OFF_FIELDMGR)
        if not fm:
            return None
        b = self.rd(fm + OFF_CAMVIEW + OFF_NAT_POS, 16)
        if not b or len(b) < 16:
            return None
        v = struct.unpack('<4f', b)
        if all(abs(x) < 1e5 for x in v) and abs(v[1]) > 0.05:
            return v
        return None

    def cave_natural(self, cave):
        """代码洞抄下来的「游戏本帧机位 / 朝向」——覆盖 rig 之前抓的，不会被污染"""
        b = self.rd(cave + CAVE_NAT_POS, 32)
        if not b or len(b) < 32:
            return None
        p = struct.unpack_from('<4f', b, 0)
        q = struct.unpack_from('<4f', b, 16)
        # 安装时清零过，w!=0 且坐标不全为 0 才算抓到过
        if p[3] == 0.0 or (abs(p[0]) + abs(p[1]) + abs(p[2])) < 0.01:
            return None
        if not all(abs(x) < 1e5 for x in p):
            return None
        nq = math.sqrt(sum(c * c for c in q))
        return p, (q if nq > 0.5 else None)

    def cam_state(self):
        r = self.rig()
        if not r:
            return None
        p, q = self.rd(r + OFF_POS, 16), self.rd(r + OFF_QUAT, 16)
        if not p or not q or len(p) < 16 or len(q) < 16:
            return None
        return struct.unpack('<4f', p), struct.unpack('<4f', q)

    def cave_near(self, size=0x1000):
        """在模块 +/-2GB 内找一块空地给代码洞（rel32 必须够得着）"""
        for step in range(0x2200000, 0x40000000, 0x10000):
            p = k32.VirtualAllocEx(self.h, ctypes.c_void_p(self.base + step), size, 0x3000, 0x40)
            if p:
                return p
        return None


# ---------------------------------------------------------------- 代码洞

def _rm_disp(reg, off, rm=3):
    """生成 [base+off] 的 ModRM(+disp)：rm 3=rbx 2=rdx；自动选 disp8/disp32（与 MSVC 编码一致）"""
    if off == 0:
        return bytes([(reg << 3) | rm])
    if -128 <= off <= 127:
        return bytes([0x40 | (reg << 3) | rm, off & 0xFF])
    return bytes([0x80 | (reg << 3) | rm]) + struct.pack('<i', off)


def build_cave(C, base):
    """代码洞 v2（标签式生成，不手算偏移）

    flag=1：
        nat_pos  <- xmm0          （游戏本帧机位，覆盖前先抄）
        nat_quat <- [rbp+0xc0]    （游戏本帧朝向）
        rig+0x80 <- [pos]   rig+0x70 <- [quat]
    flag=0：原三条指令照抄，顺手把游戏机位记进 nat 槽。
    """
    code = bytearray()
    labels = {}
    fixups = []        # (disp 起始偏移, 标签名)
    jumps8 = []        # (disp8 偏移, 标签名)

    def emit(b):
        code.extend(b)

    def label(name):
        labels[name] = len(code)

    def disp32(name, extra=0):
        # extra = disp32 之后还跟着的立即数字节数（cmp 的 imm8 就是 1）
        fixups.append((len(code), name, extra))
        code.extend(b'\x00\x00\x00\x00')

    def rel32(name):
        emit(b'\xe9')
        fixups.append((len(code), name, 0))
        code.extend(b'\x00\x00\x00\x00')

    emit(b'\x49\x8b\x5f\x58')                       # mov  rbx,[r15+0x58]
    emit(b'\x80\x3d'); disp32('flag', 1); emit(b'\x00')  # cmp byte [rip+flag],0
    emit(b'\x74'); off8 = len(code); code.extend(b'\x00'); jumps8.append(off8)   # je flag0

    # ---- 自由相机路径
    emit(b'\x0f\x11\x05'); disp32('npos')           # movups [rip+npos],xmm0
    emit(b'\x0f\x28\x85\xc0\x00\x00\x00')           # movaps xmm0,[rbp+0xc0]
    emit(b'\x0f\x11\x05'); disp32('nquat')          # movups [rip+nquat],xmm0
    emit(b'\x0f\x10\x05'); disp32('pos')            # movups xmm0,[rip+pos]
    emit(b'\x0f\x11' + _rm_disp(0, OFF_POS))        # movups [rbx+pos],xmm0
    emit(b'\x0f\x10\x05'); disp32('quat')           # movups xmm0,[rip+quat]
    emit(b'\x0f\x11' + _rm_disp(0, OFF_QUAT))       # movups [rbx+quat],xmm0
    # 原本游戏在 0xc86eb3 会把 xmm2/xmm3 写进 rig fov / near（相机参数）。
    # 我们跳过那两条，自己写一遍，顺便乘上 fov 倍率（倍率 1.0 时结果与游戏一模一样）。
    emit(b'\xf3\x0f\x10\xc2')                       # movss  xmm0,xmm2
    emit(b'\xf3\x0f\x59\x05'); disp32('fovmul')     # mulss  xmm0,[rip+fovmul]
    emit(b'\xf3\x0f\x11' + _rm_disp(0, OFF_FOV))    # movss  [rbx+fov],xmm0
    emit(b'\xf3\x0f\x11' + _rm_disp(3, OFF_NEAR))   # movss  [rbx+near],xmm3
    rel32('ret_skip')

    # ---- 原始路径
    label('flag0')
    emit(b'\x0f\x11' + _rm_disp(0, OFF_POS))        # movups [rbx+pos],xmm0
    emit(b'\x0f\x11\x05'); disp32('npos')           # movups [rip+npos],xmm0
    emit(b'\x0f\x28\x85\xc0\x00\x00\x00')           # movaps xmm0,[rbp+0xc0]
    emit(b'\x0f\x11' + _rm_disp(0, OFF_QUAT))       # movups [rbx+quat],xmm0
    emit(b'\x0f\x11\x05'); disp32('nquat')          # movups [rip+nquat],xmm0
    rel32('ret')

    assert len(code) <= CAVE_FLAG, 'code %#x 超出数据区起点 %#x' % (len(code), CAVE_FLAG)
    code.extend(b'\x90' * (CAVE_FLAG - len(code)))  # 填充一律用 NOP，绝不能用 0xCC

    labels['flag'] = CAVE_FLAG
    labels['pos'] = CAVE_POS
    labels['quat'] = CAVE_QUAT
    labels['npos'] = CAVE_NAT_POS
    labels['nquat'] = CAVE_NAT_QUAT
    labels['fovmul'] = CAVE_FOV_MUL
    labels['ret'] = (base + RVA_RET) - C            # 绝对目标，统一换成相对 C 的形式
    labels['ret_skip'] = (base + RVA_RET_SKIP) - C

    for off, name, extra in fixups:
        tgt = labels[name]
        struct.pack_into('<i', code, off, tgt - (off + 4 + extra))
    for off in jumps8:
        d = labels['flag0'] - (off + 1)
        assert -128 <= d < 128, 'je 距离超范围 %d' % d
        code[off] = d & 0xFF

    return bytes(code)


def save_state(pid, cave):
    with open(STATE_FILE, 'w') as f:
        f.write('pid=%d\ncave=%d\n' % (pid, cave))


def load_state():
    try:
        d = dict(l.split('=', 1) for l in open(STATE_FILE).read().strip().splitlines())
        return int(d['pid']), int(d['cave'])
    except Exception:
        return None, None


def _orig_bytes():
    try:
        b = open(ORIG_FILE, 'rb').read()
        if len(b) == HOOK_LEN:
            return b
    except FileNotFoundError:
        pass
    return bytes.fromhex('498b5f58' '0f118380000000' '0f2885c0000000' '0f114370')


def _patch_site(g, data):
    site = g.base + RVA_HOOK
    old = w.DWORD(0)
    k32.VirtualProtectEx(g.h, ctypes.c_void_p(site), HOOK_LEN, 0x40, ctypes.byref(old))
    ok = g.wr(site, data)
    k32.VirtualProtectEx(g.h, ctypes.c_void_p(site), HOOK_LEN, old.value, ctypes.byref(old))
    return ok


def ensure_hook(g, verbose=True):
    """确保 22 字节已被替换成跳板；返回 (cave, 本次是否新装)"""
    site = g.base + RVA_HOOK
    cur = g.rd(site, HOOK_LEN)
    if cur is None:
        raise SystemExit('读不到钩子位置的内存。')

    if cur[0] == 0xE9:
        tgt = site + 5 + struct.unpack_from('<i', cur, 1)[0]
        head = g.rd(tgt, 4)
        magic = g.rd(tgt + CAVE_MAGIC, len(CAVE_MAGIC_V))
        if head == SITE_HEAD and magic == CAVE_MAGIC_V:
            if verbose:
                print('钩子已存在（v2），复用代码洞 %#x' % tgt)
            save_state(g.pid, tgt)
            return tgt, False
        if head == SITE_HEAD:
            # 旧版代码洞：布局不一样，先还原再重装，免得数据槽错位
            if verbose:
                print('发现旧版代码洞，先还原原字节再重装…')
            if not _patch_site(g, _orig_bytes()):
                raise SystemExit('还原旧跳板失败。')
            cur = g.rd(site, HOOK_LEN)
        else:
            raise SystemExit(
                '钩子位置已被别的东西占了（jmp 到 %#x，但那里不是我们的代码洞）。\n'
                '可能是别的 mod 装了钩子，先关掉它再试。' % tgt)

    # 版本校验：只有原版字节对得上才敢打补丁
    if cur[:4] != SITE_HEAD:
        raise SystemExit(
            '钩子位置的机器码和预期不符：\n  %s\n'
            '要么游戏更新过（布局变了，先别打补丁，把游戏版本号告诉我），\n'
            '要么上回留下了异常残留（这时可以先跑 python ts_freecam.py uninstall 还原）。'
            % cur.hex(' '))

    cave = g.cave_near()
    if not cave:
        raise SystemExit('模块附近找不到可用的空内存给代码洞。')

    if not g.wr(cave, build_cave(cave, g.base)):
        raise SystemExit('写代码洞失败。')
    g.wr(cave + CAVE_FLAG, b'\x00')
    # 数据槽直接填成当前相机状态，万一开关被误开也不会把相机丢到原点
    st = g.cam_state()
    if st:
        g.wr(cave + CAVE_POS, struct.pack('<4f', *st[0]))
        g.wr(cave + CAVE_QUAT, struct.pack('<4f', *st[1]))
    else:
        g.wr(cave + CAVE_POS, struct.pack('<4f', 0, 0, 0, 1))
        g.wr(cave + CAVE_QUAT, struct.pack('<4f', 0, 0, 0, 1))
    g.wr(cave + CAVE_NAT_POS, struct.pack('<4f', 0, 0, 0, 0))
    g.wr(cave + CAVE_NAT_QUAT, struct.pack('<4f', 0, 0, 0, 0))
    g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', 1.0))
    g.wr(cave + CAVE_MAGIC, CAVE_MAGIC_V)

    patch = b'\xe9' + struct.pack('<i', cave - (site + 5)) + b'\x90' * (HOOK_LEN - 5)
    if not _patch_site(g, patch):
        raise SystemExit('打补丁失败。')

    with open(ORIG_FILE, 'wb') as f:
        f.write(cur)
    save_state(g.pid, cave)
    if verbose:
        print('钩子已安装（v2）：site %#x -> cave %#x' % (site, cave))
    return cave, True


def set_flag(g, cave, on):
    return g.wr(cave + CAVE_FLAG, b'\x01' if on else b'\x00')


def uninstall(g):
    site = g.base + RVA_HOOK
    cur = g.rd(site, HOOK_LEN)
    if not cur or cur[0] != 0xE9:
        print('当前没有安装跳板，无需还原。')
        return
    cave = site + 5 + struct.unpack_from('<i', cur, 1)[0]
    if cave:
        g.wr(cave + CAVE_FLAG, b'\x00')
    orig = _orig_bytes()
    old = w.DWORD(0)
    k32.VirtualProtectEx(g.h, ctypes.c_void_p(site), HOOK_LEN, 0x40, ctypes.byref(old))
    ok = g.wr(site, orig)
    k32.VirtualProtectEx(g.h, ctypes.c_void_p(site), HOOK_LEN, old.value, ctypes.byref(old))
    print('原字节已还原:', ok, '当前:', g.rd(site, HOOK_LEN).hex(' '))


# ---------------------------------------------------------------- 数学

def qnorm(q):
    n = math.sqrt(sum(c * c for c in q)) or 1.0
    return tuple(c / n for c in q)


def qrot(q, v):
    x, y, z, w = q
    vx, vy, vz = v
    tx = 2 * (y * vz - z * vy)
    ty = 2 * (z * vx - x * vz)
    tz = 2 * (x * vy - y * vx)
    return (vx + w * tx + y * tz - z * ty,
            vy + w * ty + z * tx - x * tz,
            vz + w * tz + x * ty - y * tx)


def quat_from_yaw_pitch(yaw, pitch):
    cy, sy = math.cos(yaw * 0.5), math.sin(yaw * 0.5)
    cp, sp = math.cos(pitch * 0.5), math.sin(pitch * 0.5)
    # q = qyaw * qpitch
    return qnorm((cy * sp, sy * cp, -sy * sp, cy * cp))


def yaw_pitch_from_quat(q):
    f = qrot(qnorm(q), (0.0, 0.0, -1.0))
    yaw = math.atan2(-f[0], -f[2])
    pitch = math.asin(max(-1.0, min(1.0, f[1])))
    return yaw, pitch


# ---------------------------------------------------------------- 按键

VK = {
    'fwd': 0x68, 'back': 0x62, 'left': 0x64, 'right': 0x66,
    'up': 0x69, 'down': 0x63,
    'yaw_l': 0x25, 'yaw_r': 0x27, 'pitch_u': 0x26, 'pitch_d': 0x28,
    'shift': 0x10, 'ctrl': 0x11, 'alt': 0x12,
    'toggle': 0x74, 'quit': 0x75, 'saveview': 0x76, 'loadview': 0x77, 'printpos': 0x78,
    'home': 0x24, 'home2': 0x23, 'spd_dn': 0xDB, 'spd_up': 0xDD,
    'fov_dn': 0xBD, 'fov_up': 0xBB,          # - 和 =
    'fov_dn2': 0x6D, 'fov_up2': 0x6B,        # 小键盘 - 和 +
    'fov_rst': 0x7A, 'fov_rst2': 0x60,       # F11 或 小键盘 0：FOV 一键复位到原视角
    'freeze': 0x71,                          # F2 暂停 / 继续
    'slowmo': 0x72,                          # F3 慢动作档位
    'diag': 0x79,                            # F10 键位诊断
    'redetect': 0x73,                        # F4 重新识别场景（野外 / 战斗）
    'uihide': 0x70,                          # F1 隐藏 / 恢复游戏 UI（战斗界面、文字、过场对话）
    'mouse': 0x02,
}
_prev = {}


def down(k):
    return (u32.GetAsyncKeyState(VK[k]) & 0x8000) != 0


def pressed(k):
    """本次轮询是否为「刚按下」（边缘状态会被消费，绝不要在同一轮里调两次）"""
    cur = down(k)
    was = _prev.get(k, False)
    _prev[k] = cur
    return cur and not was


def poll_edges():
    """一次轮询，把**所有**按键的「刚按下」算成一份快照。

    为什么必须这样：pressed() 内部会写 _prev，第二次对同一个键调用时
    was 已经是 True，于是返回 False。之前 FOV 那块写成
        if pressed('fov_dn') or pressed('fov_up'):
            if pressed('fov_dn'): ...   # ← 这里永远是 False
    结果按 `-` 不但不会缩小，反而走了「放大」分支；两个键都只能放大，
    表现就是「调 FOV 时好时不好 / 方向反了」。
    现在改成每轮只取一次快照，所有判断都读同一份，物理上不可能再错。
    """
    cur = {k: (u32.GetAsyncKeyState(v) & 0x8000) != 0 for k, v in VK.items()}
    edge = {k: cur[k] and not _prev.get(k, False) for k in cur}
    _prev.clear()
    _prev.update(cur)
    return edge


# ---------------------------------------------------------------- 鼠标环视

class MouseLook:
    def __init__(self):
        self.active = False
        self.center = (0, 0)
        self.saved = (0, 0)

    def begin(self):
        hwnd = u32.GetForegroundWindow()
        rc = w.RECT()
        if not u32.GetClientRect(hwnd, ctypes.byref(rc)):
            return False
        ww, hh = rc.right - rc.left, rc.bottom - rc.top
        if ww <= 0 or hh <= 0:
            return False
        pt = w.POINT(ww // 2, hh // 2)
        u32.ClientToScreen(hwnd, ctypes.byref(pt))
        self.center = (pt.x, pt.y)
        cur = w.POINT()
        u32.GetCursorPos(ctypes.byref(cur))
        self.saved = (cur.x, cur.y)
        r = w.RECT(pt.x - 2, pt.y - 2, pt.x + 2, pt.y + 2)
        u32.ClipCursor(ctypes.byref(r))
        u32.SetCursorPos(pt.x, pt.y)
        self.active = True
        return True

    def delta(self):
        cur = w.POINT()
        u32.GetCursorPos(ctypes.byref(cur))
        dx, dy = cur.x - self.center[0], cur.y - self.center[1]
        if dx or dy:
            u32.SetCursorPos(*self.center)
        return dx, dy

    def end(self):
        if not self.active:
            return
        u32.ClipCursor(None)
        u32.SetCursorPos(*self.saved)
        self.active = False


_mouse = MouseLook()


def _release_mouse():
    try:
        _mouse.end()
    except Exception:
        pass


atexit.register(_release_mouse)


_uihide_busy = [False]


def _toggle_uihide(g):
    """F1：切换 UI 隐藏/恢复。首次隐藏需要扫描内存（约 1-2 秒），放到后台线程避免卡住相机。"""
    if _uihide_busy[0]:
        print('UI 隐藏正在处理中，请稍候…', flush=True)
        return
    _uihide_busy[0] = True

    def _work():
        try:
            import uihide
            if uihide.hidden():
                uihide.show(g, verbose=True)
            else:
                if not uihide.hide(g, verbose=True):
                    print('没有找到 UI 对象（确认游戏还在运行）。', flush=True)
        except Exception as e:
            print('UI 隐藏失败: %s' % e, flush=True)
        finally:
            _uihide_busy[0] = False

    threading.Thread(target=_work, daemon=True, name='uihide_toggle').start()


def _uihide_rescan(g):
    """场景切换后（若 UI 仍隐藏）重扫一次，把新场景的 UI/文字对象也纳入隐藏。"""
    try:
        import uihide
        if uihide.hidden():
            uihide.rescan(g)
    except Exception:
        pass


def _uihide_cleanup():
    try:
        import uihide
        uihide.cleanup()
    except Exception:
        pass


atexit.register(_uihide_cleanup)


# ---------------------------------------------------------------- 实时控制

def load_cfg():
    cfg = dict(DEFAULT_CFG)
    if os.path.exists(CFG_FILE):
        try:
            cfg.update(json.load(open(CFG_FILE, encoding='utf-8')))
        except Exception:
            print('配置文件读不了，用默认值。')
    return cfg


KEYS_HELP = """
──── 操作 / Controls / 操作方法 ────
  小键盘 8/2/4/6 前后左右   方向键 ←→ 左右转   小键盘 9/3 升降   方向键 ↑↓ 上下转
  右键环视   Shift 加速 / Ctrl 减速 / Alt 爬行
  [ / ] 基础速度   - / = 或 小键盘-/+  FOV 缩放   F11 / 小键盘0  FOV 复位
  Home / End 归位(含FOV复位)   F5 开关   F7/F8 存读视角   F9 坐标   F10 诊断   F6 退出
  ★ F2 暂停(动作定格，相机照样能飞)   F3 慢动作(冻结→1/4→1/8→1/16→正常)
  F4 重新识别场景（野外 ↔ 战斗，进出战斗后按一下）
  F1 隐藏 / 恢复游戏 UI（战斗界面、文字、对话字幕）

  EN: Numpad 8/2/4/6 move · Arrows turn/pitch · RMB look · Shift fast / Ctrl slow / Alt crawl
      [ / ] speed · - / = or Num -/+ FOV zoom · F11 or Num0 reset FOV
      Home/End recenter(+FOV) · F5 toggle · F7/F8 save/load · F9 pos · F10 diag · F6 quit
      F2 PAUSE the action (camera still flies) · F3 slow-mo (freeze→1/4→1/8→1/16→normal)
      F4 re-detect scene (field <-> battle)

  JP: テンキー 8/2/4/6 移動 · 矢印 旋回/上下 · 右クリック 視点 · Shift 加速 / Ctrl 減速 / Alt 超低速
      [ / ] 速度 · - / = または テンキー-/+ FOVズーム · F11 または テンキー0 FOVリセット
      Home/End 復帰(FOVも) · F5 切替 · F7/F8 保存/読込 · F9 座標 · F10 診断 · F6 終了
      F2 一時停止(動作を止めたままカメラは動かせる) · F3 スロー(停止→1/4→1/8→1/16→通常)
      F4 シーン再認識（フィールド ↔ バトル）

  ★ 长焦时鼠标/方向键转速自动按倍率降低（0.35x 慢 2.9 倍），不会一碰就甩飞
    EN: look speed auto-scales with FOV   JP: 視点速度はFOVに自動追従
"""


def zoom_factors(fov_mul, cfg):
    """长焦补偿系数。

    屏幕上每弧度对应的像素数 = 屏宽 / 水平 FOV，所以视野越窄，同样的相机转角
    在画面上划过的幅度越大。3.4° 时约为 43° 时的 12.5 倍，鼠标轻碰一下就会甩出画面。
    按倍率做线性抵消后，各焦段的屏幕位移感一致（基础灵敏度 × 倍率）。

    返回 (view_k, move_k)：view_k 乘到鼠标灵敏度与方向键转速上，move_k 乘到位移上。
    """
    if cfg.get('fov_scale_view', True):
        view_k = fov_mul ** float(cfg.get('fov_scale_power', 1.0))
    else:
        view_k = 1.0
    move_k = view_k if cfg.get('fov_scale_move', False) else 1.0
    return view_k, move_k


def home_target(g, cave, entry, flash=True):
    """归位目标，四路兜底（越靠前越可信）

       1. 代码洞里抄下来的「游戏本帧机位」—— 覆盖 rig 之前抓的，飞多远都不会被污染。
          而且**不需要交还控制权**，所以不会出现 FOV 闪一下再变回来的现象。
       2. 闪一下开关：把控制权真交回游戏，等它自己把 rig 写一遍，抓它写出来的值。
          这一步会让画面短暂走游戏原版路径（FOV 会跳回原值），只在前一路失败时用。
       3. camView+0x160 的相机请求槽
       4. 开启自由视角那一刻的机位

    返回 (pos[4], yaw, pitch, 来源说明)
    """
    hit = g.cave_natural(cave)
    if hit:
        p, q = hit
        pos = [p[0], p[1], p[2], 1.0]
        if q:
            yaw, pitch = yaw_pitch_from_quat(q)
            return pos, yaw, pitch, '游戏本帧机位'
        return pos, entry[1], entry[2], '游戏本帧机位（朝向沿用当前）'

    # 闪一下：交给游戏，等它写一次 rig（会让 FOV 短暂回到原值，所以放在后面）
    if flash:
        before = g.cam_state()
        set_flag(g, cave, False)
        t_end = time.perf_counter() + 0.5
        moved = None
        while time.perf_counter() < t_end:
            time.sleep(0.008)
            now = g.cam_state()
            if not now:
                continue
            if not before or math.dist(now[0][:3], before[0][:3]) > 0.05:
                moved = now
                break
        set_flag(g, cave, True)
        if moved:
            yaw, pitch = yaw_pitch_from_quat(moved[1])
            return ([moved[0][0], moved[0][1], moved[0][2], 1.0], yaw, pitch,
                    '游戏自己写回的机位')

    np = g.natural_pos()
    if np:
        return [np[0], np[1], np[2], 1.0], entry[1], entry[2], '相机请求槽'

    return list(entry[0]), entry[1], entry[2], '开启自由视角时的机位'


def field_ok(g):
    """野外相机链是否成立：rig 指针有效且虚表是相机类"""
    r = g.rig()
    return bool(r) and g.q(r) == g.base + RVA_CAM_VTBL


def cutscene_active(g):
    """只读探测：当前是否有「剧情过场相机」在渲染（过场相机 ≠ 野外 rig）。

    裁边/电影过场同样会每帧执行战斗钩点（0x5018e0 是通用相机提交路径），
    所以启动/F4 时必须先判过场，否则会把过场误判成战斗模式。
    """
    try:
        if not field_ok(g):
            return None
        import cutcam as _c
        _c.init(RVA_GAME_GLOBAL, OFF_FIELDMGR, RVA_CAM_VTBL)
        det = _c.detect(g)
        cam = det.get('cam') if det else 0
        if cam and cam != g.rig():
            return det
    except Exception:
        pass
    return None


def probe_battle(g):
    """现在能不能接管战斗相机？这是唯一 100% 可靠的模式判据：
    野外相机和战斗相机是同一个类，只能靠“接管后画面会不会翻天”来分辨。
    """
    try:
        import battle_cam
        return battle_cam.quick_probe(g)
    except Exception as e:
        print('（战斗探测失败：%s）' % e)
        return False


def run(mode=None):
    g = Game()
    try:
        _run_loop(g, mode)
    finally:
        try:
            import pausectl
            pausectl.close()
        except Exception:
            pass
        _uihide_cleanup()


def _run_loop(g, mode):
    for _ in range(8):
        if mode is None:
            det = cutscene_active(g)
            if det is not None:
                mode = 'field'
                print('场景识别：剧情过场模式', flush=True)
            else:
                mode = 'battle' if probe_battle(g) else 'field'
                print('场景识别：%s模式' % ('战斗' if mode == 'battle' else '野外'), flush=True)
        if mode == 'field':
            cave, _fresh = ensure_hook(g)
            _uihide_rescan(g)
            nxt = run_field(g, cave)
        else:
            import battle_cam
            _uihide_rescan(g)
            nxt = battle_cam.run_battle(g)
            if nxt == 'fail':
                # 没找到战斗相机：若其实是过场/野外（例如裁边过场被误判），切回野外+过场模式，别直接退出
                if cutscene_active(g) is not None:
                    print('未找到战斗相机，但检测到剧情过场相机，切回过场模式。', flush=True)
                    mode = 'field'
                    time.sleep(0.3)
                    continue
                return
        if nxt != 'switch':
            return
        time.sleep(0.8)
        if find_proc(EXE_NAME) != g.pid:
            print('游戏已退出。')
            return
        mode = None
    print('场景切换太频繁，先退出了。需要时重新运行即可。')


def run_field(g, cave):
    set_flag(g, cave, False)

    cfg = load_cfg()
    speed = float(cfg['speed'])
    sens = float(cfg['mouse_sens'])
    invert = bool(cfg['invert_y'])
    plim = math.radians(float(cfg['pitch_limit']))
    k_yaw, k_pitch = float(cfg['key_yaw_rate']), float(cfg['key_pitch_rate'])
    fov_mul = float(cfg.get('fov_mul', 1.0))
    g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', fov_mul))

    st = g.cam_state()
    waited = 0.0
    while not st:
        print('等待相机出现（进一张野外地图）...', flush=True)
        time.sleep(1.0)
        waited += 1.0
        st = g.cam_state()
        if not st and waited >= 6.0:
            print('还是没等到野外相机。人在战斗里的话，按 F4 重新识别场景。', flush=True)
            waited = 0.0

    pos = list(st[0])
    yaw, pitch = yaw_pitch_from_quat(st[1])
    entry_pos, entry_yaw, entry_pitch = list(pos), yaw, pitch
    g.wr(cave + CAVE_POS, struct.pack('<4f', *pos))
    g.wr(cave + CAVE_QUAT, struct.pack('<4f', *quat_from_yaw_pitch(yaw, pitch)))
    enabled = True
    set_flag(g, cave, True)

    print('自由相机已开启。' + KEYS_HELP, flush=True)
    print('基础速度 %.0f 米/秒 · 长焦补偿：转速随 FOV 等比降低%s'
          % (speed, '，位移也同步降低' if cfg.get('fov_scale_move', False) else ''), flush=True)

    # 野外模式里也把战斗钩子装上（纯直通，不改任何行为），
    # 只为了读它记下的「引擎这一帧把哪台相机交给设置函数」——这样进战斗能自动发现
    b_cave = 0
    try:
        import battle_cam as _bc
        b_cave = _bc.ensure_hook(g, verbose=False)
        _bc.set_rig(g, b_cave, 0)
        _bc.set_on(g, b_cave, False)
    except BaseException:
        # 钩子装不上只影响"自动发现战斗"，野外本身必须照常工作
        b_cave = 0

    b_prev_f = None          # 上一次读到的战斗钩点帧计数（用于零阻塞判断钩点是否在跑）
    # 过场相机钩子（实验版已停用：0x2ea320 是场景节点通用方法，不是过场相机专属）
    c_cave = 0
    _cc = None
    c_cnt_prev = 0
    c_cnt_t = time.perf_counter() - 1.0
    c_mode = False
    c_rest_until = 0.0
    t_prev = time.perf_counter()
    frames = 0
    diag_until = 0.0
    _diag_prev = {}
    # 过场相机（新方案：直写单个相机对象，零钩子）
    try:
        import cutcam as _cut
        _cut.init(RVA_GAME_GLOBAL, OFF_FIELDMGR, RVA_CAM_VTBL)
        # 每次进入本函数（首次启动 / F4 重新识别 / 场景切换）都重置过场会话并丢弃旧节点扫描缓存，
        # 效果等同重启工具：否则会沿用之前场景缓存的相机节点表，新过场里新分配的偏移节点找不到
        try:
            _cut.reset_session()
            _cut.prewarm(g, force=True)     # 后台按当前场景重新预扫描相机节点列表
        except Exception:
            pass
    except Exception:
        _cut = None
    cut_cam = 0             # 当前过场相机对象地址
    cut_on = False          # 是否检测到剧情过场相机
    cut_nat = None          # 过场相机自然位姿（进入时/换镜头时更新的游戏原值）
    cut_wrote = None        # 上一帧我们写进过场相机的值（用来发现游戏更新了机位）
    cut_wrote_prev = None   # 再上一帧的目标位姿（电影式 B 滞后一帧时用于校验）
    cut_bad_n = 0           # 连续失效计数（去抖：切镜头瞬间链路可能短暂为空）
    cut_pend_cam = 0        # 待确认的新相机对象
    cut_pend_n = 0          # 待确认连续出现次数
    cut_key = None          # 当前过场镜头标识 (mode, cam, base)
    cut_pend_key = None
    cut_movie = False       # 电影式动作过场（动画基座相机 + 可写局部偏移节点）
    cut_block_n = 0         # 直写后被游戏每帧覆盖的累计计数（EMA 判定）
    cut_block_rate = 0.0    # 被覆盖比例（指数滑动平均，0..1）
    cut_blocked = False     # 该直写镜头被引擎每帧重写 → 停止写入避免闪烁
    cut_hook = False        # 过场相机通过 0x5018e0 代码洞每帧强制写位姿（引擎每帧重写时的兜底）
    cut_hook_bad = 0        # 兜底覆盖校验连续失败计数
    cut_retry_t = 0.0       # 暂停接管后下一次重试直写的时间戳（镜头静止/换镜头后自动恢复）

    def _cut_hook_off(sync_nat=False):
        """关闭过场入口覆盖；sync_nat=True 时先把自然位姿写回相机几帧再解除。"""
        nonlocal cut_hook, cut_wrote, cut_wrote_prev
        if cut_hook and b_cave:
            try:
                if sync_nat and cut_nat:
                    _bc.release_direct(g, b_cave,
                                       (cut_nat['pos'][0], cut_nat['pos'][1],
                                        cut_nat['pos'][2], 1.0),
                                       tuple(cut_nat['quat']))
                else:
                    _bc.clear_direct(g, b_cave)
            except Exception:
                pass
        cut_hook = False
        cut_wrote = None
        cut_wrote_prev = None

    def _cut_sync_to(st):
        """把自由相机同步到某个过场自然位姿（位置/朝向/FOV 倍率 + 缓存槽），不写相机。"""
        nonlocal pos, yaw, pitch, fov_mul, q
        if st is None:
            return False
        pos = [st['pos'][0], st['pos'][1], st['pos'][2], 1.0]
        yaw, pitch = yaw_pitch_from_quat(st['quat'])
        pitch = max(-plim, min(plim, pitch))
        fov_mul = 1.0
        q = quat_from_yaw_pitch(yaw, pitch)
        g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', fov_mul))
        g.wr(cave + CAVE_POS, struct.pack('<4f', *pos))
        g.wr(cave + CAVE_QUAT, struct.pack('<4f', *q))
        return True

    while True:
        now = time.perf_counter()
        dt = max(1e-4, min(0.05, now - t_prev)); t_prev = now
        frames += 1
        P = poll_edges()          # 本轮所有按键的边缘状态，全循环共用这一份

        if P.get('uihide'):
            _toggle_uihide(g)

        # ---- 过场暂停接管后重试：镜头自然运镜结束/换镜头稳定后，世界相机可能重新变得可直写
        if (cut_on and cut_blocked and enabled and _cut is not None
                and time.time() - cut_retry_t >= 1.2):
            cut_retry_t = time.time()
            _b0 = _cut._resolve_mgr_base(g)
            if not _b0:
                continue
            if _cut.probe_direct(g, _b0):
                _st = _cut.read(g, _b0)
                if _st is not None:
                    cut_movie = False
                    cut_cam = _b0
                    cut_key = ('d', _b0)
                    cut_nat = _st
                    cut_blocked = False
                    cut_block_n = 0
                    cut_block_rate = 0.0
                    cut_hook_bad = 0
                    cut_wrote = None
                    cut_wrote_prev = None
                    _cut_sync_to(_st)
                    print('过场镜头已稳定（世界相机可直写），自由相机自动恢复接管', flush=True)
            else:
                # 入口覆盖：拍摄过程中 0x5018e0 重新开始被调用时也能自动恢复
                if (b_cave and not cut_movie and cut_cam == _b0
                        and _bc.hook_alive(g, b_cave)
                        and _bc.set_direct(g, b_cave, _b0,
                                           (pos[0], pos[1], pos[2], 1.0), tuple(q))):
                    cut_hook = True
                    cut_hook_bad = 0
                    cut_blocked = False
                    cut_block_n = 0
                    cut_block_rate = 0.0
                    cut_wrote = None
                    cut_wrote_prev = None
                    print('过场镜头已稳定（入口覆盖可用），自由相机自动恢复接管', flush=True)

        # ---- 剧情过场相机检测（纯读指针链，每 2 帧一次；不装任何钩子）
        if _cut is not None and frames % 2 == 0:
            det = _cut.detect(g)
            c_new = det['cam'] if det else 0
            key_new = det['key'] if det else None
            st_new = _cut.read(g, c_new) if c_new else None
            c_ok = bool(c_new) and st_new is not None and c_new != g.rig()
            if c_ok:
                cut_bad_n = 0
                if cut_on and key_new != cut_key:
                    # 换镜头：要求新对象连续出现 3 次（≈0.1 秒）才确认
                    if key_new == cut_pend_key:
                        cut_pend_n += 1
                    else:
                        cut_pend_key, cut_pend_n = key_new, 1
                    if cut_pend_n >= 3:
                        _cut_hook_off(False)
                        cut_key = key_new
                        cut_cam = c_new
                        cut_movie = (det['mode'] == 'movie')
                        cut_nat = st_new
                        cut_wrote = None
                        cut_pend_n = 0
                        cut_block_n = 0
                        cut_block_rate = 0.0
                        cut_blocked = False
                        cut_hook_bad = 0
                        print('过场切换镜头（相机对象 %#x%s）' % (cut_cam, '，电影式' if cut_movie else ''), flush=True)
                        _uihide_rescan(g)
                elif not cut_on:
                    _cut_hook_off(False)
                    cut_on = True
                    cut_key = key_new
                    cut_cam = c_new
                    cut_movie = (det['mode'] == 'movie')
                    cut_nat = st_new
                    cut_wrote = None
                    cut_block_n = 0
                    cut_block_rate = 0.0
                    cut_blocked = False
                    cut_hook_bad = 0
                    print('检测到剧情过场相机：' + ('自由相机已接管（操作同野外）' if enabled else '自由相机当前关闭，按 F5 开启') +
                          ('（电影式动作过场：位置/视角可控制，FOV 由动画驱动）' if cut_movie else ''), flush=True)
                    _uihide_rescan(g)
                    if enabled:
                        pos = [st_new['pos'][0], st_new['pos'][1], st_new['pos'][2], 1.0]
                        yaw, pitch = yaw_pitch_from_quat(st_new['quat'])
                        fov_mul = 1.0
                        g.wr(cave + CAVE_POS, struct.pack('<4f', *pos))
                        g.wr(cave + CAVE_QUAT, struct.pack('<4f', *quat_from_yaw_pitch(yaw, pitch)))
                        g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', fov_mul))
            elif cut_on:
                cut_bad_n += 1
                if cut_bad_n >= 15:      # 连续 0.5 秒解析不到 → 认为过场结束
                    if cut_hook:
                        _cut_hook_off(False)
                    elif cut_wrote is not None and cut_cam and cut_nat:
                        _cut.restore(g, cut_cam, cut_nat)
                    cut_on = False
                    cut_cam = 0
                    cut_key = None
                    cut_movie = False
                    cut_wrote = None
                    cut_bad_n = 0
                    cut_block_n = 0
                    cut_block_rate = 0.0
                    cut_blocked = False
                    cut_hook_bad = 0
                    if enabled:
                        pos2, yaw2, pitch2, _src = home_target(g, cave, (entry_pos, entry_yaw, entry_pitch), flash=False)
                        pos = list(pos2); yaw, pitch = yaw2, pitch2
                        g.wr(cave + CAVE_POS, struct.pack('<4f', *pos))
                        g.wr(cave + CAVE_QUAT, struct.pack('<4f', *quat_from_yaw_pitch(yaw, pitch)))
                    print('过场结束，相机交还游戏。', flush=True)
                    _uihide_rescan(g)

        if frames % 60 == 0 and not field_ok(g):
            # 野外相机链断了（多半是进战斗了）→ 交给战斗后端
            print('野外相机链断开，切换到战斗相机…', flush=True)
            set_flag(g, cave, False)
            if _cc and c_cave:
                _cc.release(g, c_cave, restore=True)
            if cut_on and cut_hook:
                _cut_hook_off(False)
            elif cut_on and _cut is not None and cut_wrote is not None and cut_cam and cut_nat:
                _cut.restore(g, cut_cam, cut_nat)
            _mouse.end()
            return 'switch'

        # ---- 过场相机检测与接管
        # 过场相机的「应用相机」函数（0x2ea320）每帧被调用很多次（CNT 疯涨）；
        # 所以「CNT 在最近 0.6 秒内涨过」= 此刻正有过场相机在渲染。
        # 野外/战斗里没有过场相机经过这里，CNT 不动。
        if _cc and c_cave:
            c_now = _cc.read_cnt(g, c_cave)
            if c_now != c_cnt_prev:
                c_cnt_prev = c_now
                c_cnt_t = now
            cut_live = (now - c_cnt_t) < 0.6
            if c_rest_until and now >= c_rest_until:
                _cc.set_flag(g, c_cave, 0)
                c_rest_until = 0.0
            if cut_live and not c_mode:
                c_mode = True
                if enabled:
                    np_ = _cc.natural(g, c_cave)
                    if np_:
                        pos = [np_[0][0], np_[0][1], np_[0][2], 1.0]
                        yaw, pitch = yaw_pitch_from_quat(np_[1])
                        g.wr(c_cave + _cc.CAVE_POS, struct.pack('<4f', *pos))
                        g.wr(c_cave + _cc.CAVE_QUAT, struct.pack('<4f', *quat_from_yaw_pitch(yaw, pitch)))
                        _cc.set_flag(g, c_cave, 1)
                print('检测到剧情过场相机：' +
                      ('自由相机已接管（操作同野外）' if enabled else '自由相机当前关闭，按 F5 开启'),
                      flush=True)
            elif not cut_live and c_mode:
                c_mode = False
                _cc.release(g, c_cave, restore=True)
                c_rest_until = 0.0
                if enabled:
                    # 过场结束：把自由相机落回游戏野外机位（玩家当前位置），避免停在过场场景里
                    pos, yaw, pitch, _src = home_target(g, cave, (entry_pos, entry_yaw, entry_pitch), flash=False)
                    g.wr(cave + CAVE_POS, struct.pack('<4f', *pos))
                    g.wr(cave + CAVE_QUAT, struct.pack('<4f', *quat_from_yaw_pitch(yaw, pitch)))
                print('过场结束，相机交还游戏。', flush=True)

        if b_cave and frames % 120 == 0 and not cut_on:
            # 关键：先确认「相机提交函数这一段真的在被调用」，
            # 否则 LASTRIG 里可能只是上一场战斗遗留的旧指针（野外会误判成战斗）。
            # 用帧计数差值判断，零阻塞，不会让相机移动顿一下。
            # 注意：剧情/电影过场同样会每帧走 0x5018e0（帧计数同样增长），
            # 所以过场接管期间必须跳过，否则会把过场误判成战斗而反复切换。
            fcur = _bc.read_frames(g, b_cave)
            if b_prev_f is not None and fcur > b_prev_f:
                a = _bc.lastrig(g, b_cave)
                if a and a != g.rig() and _bc.sane_cam(g, a):
                    print('检测到战斗相机 %#x，自动切换…' % a, flush=True)
                    set_flag(g, cave, False)
                    if _cc and c_cave:
                        _cc.release(g, c_cave, restore=True)
                    if cut_on and _cut is not None and cut_wrote is not None and cut_cam and cut_nat:
                        _cut.restore(g, cut_cam, cut_nat)
                    _mouse.end()
                    return 'switch'
            b_prev_f = fcur

        if frames % 200 == 0 and find_proc(EXE_NAME) != g.pid:
            print('游戏已退出，收工。', flush=True)
            break

        if P['quit']:
            break

        if P['redetect']:
            print('重新识别场景…', flush=True)
            set_flag(g, cave, False)
            if _cc and c_cave:
                _cc.release(g, c_cave, restore=True)
            if cut_on and cut_hook:
                _cut_hook_off(False)
            elif cut_on and _cut is not None and cut_wrote is not None and cut_cam and cut_nat:
                _cut.restore(g, cut_cam, cut_nat)
            if _cut is not None:
                try: _cut.reset_session()   # F4 重新识别前清掉过场状态与节点扫描缓存
                except Exception: pass
            _mouse.end()
            return 'switch'

        if P['toggle']:
            enabled = not enabled
            if enabled:
                cut_blocked = False      # 重新开启时允许再次尝试自动识别偏移节点
                cut_block_n = 0
                cut_block_rate = 0.0
                cut_hook_bad = 0
                if c_mode and c_cave:
                    # 过场里同步到过场镜头的原机位（不是野外 rig 的冻结值）
                    np_ = _cc.natural(g, c_cave)
                    if np_:
                        pos = [np_[0][0], np_[0][1], np_[0][2], 1.0]
                        yaw, pitch = yaw_pitch_from_quat(np_[1])
                elif cut_on and _cut is not None:
                    # 过场里：同步到过场相机此刻的原机位
                    cur = (_cut.natural_pose(g, cut_cam) if cut_movie else _cut.read(g, cut_cam)) if cut_cam else None
                    if cur is not None:
                        cut_nat = cur
                        pos = [cur['pos'][0], cur['pos'][1], cur['pos'][2], 1.0]
                        yaw, pitch = yaw_pitch_from_quat(cur['quat'])
                        fov_mul = 1.0
                        g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', fov_mul))
                else:
                    st = g.cam_state()
                    if st:
                        pos = list(st[0]); yaw, pitch = yaw_pitch_from_quat(st[1])
            else:
                if c_mode and c_cave:
                    # 过场里交还：把游戏原机位写回相机对象（flag=2 保持 0.25 秒后再松开）
                    _cc.set_flag(g, c_cave, 2)
                    c_rest_until = time.perf_counter() + 0.25
                elif cut_on and _cut is not None and cut_cam and cut_nat:
                    if cut_hook and b_cave:
                        # 过场里交还：先把原机位写回相机节点几帧，再解除入口覆盖
                        _bc.release_direct(g, b_cave,
                                           (cut_nat['pos'][0], cut_nat['pos'][1],
                                            cut_nat['pos'][2], 1.0),
                                           tuple(cut_nat['quat']))
                        cut_hook = False
                        cut_wrote = None
                        cut_wrote_prev = None
                    else:
                        # 过场里交还：把过场相机恢复成自然位姿
                        _cut.restore(g, cut_cam, cut_nat)
                        cut_wrote = None
                else:
                    # 交还前先落回游戏自己的机位，避免把相机留在半空
                    pos, yaw, pitch, _src = home_target(g, cave, (entry_pos, entry_yaw, entry_pitch), flash=False)
                    g.wr(cave + CAVE_POS, struct.pack('<4f', *pos))
                    g.wr(cave + CAVE_QUAT, struct.pack('<4f', *quat_from_yaw_pitch(yaw, pitch)))
                # 关键：关掉时必须把鼠标从锁定状态放出来，否则光标被 ClipCursor 困在中心，
                # 游戏自己的视角控制就是死的（这是之前"关掉后视角失效"的真正原因）
                _mouse.end()
                time.sleep(0.06)
            set_flag(g, cave, enabled)
            if c_mode and c_cave and enabled:
                g.wr(c_cave + _cc.CAVE_POS, struct.pack('<4f', *pos))
                g.wr(c_cave + _cc.CAVE_QUAT, struct.pack('<4f', *quat_from_yaw_pitch(yaw, pitch)))
                _cc.set_flag(g, c_cave, 1)
                c_rest_until = 0.0
            if cut_on and _cut is not None and enabled and cut_cam and not cut_blocked:
                q_now = quat_from_yaw_pitch(yaw, pitch)
                if cut_hook and b_cave:
                    _bc.update_direct(g, b_cave, (pos[0], pos[1], pos[2], 1.0), tuple(q_now))
                    cut_wrote = None
                else:
                    nfov = (cut_nat['fov'] if cut_nat else FOV_BASE_RAD) * fov_mul
                    _cut.write_pose(g, cut_cam, (pos[0], pos[1], pos[2]), q_now, pos_w=0.0)
                    _cut.write_fov(g, cut_cam, nfov)
                    cut_wrote = {'pos': (pos[0], pos[1], pos[2], 0.0), 'quat': tuple(q_now), 'fov': nfov}
            print('自由相机 ' + ('开' if enabled else '关（相机已交还游戏）'), flush=True)

        hk = P['home'] or P['home2']
        if hk and cut_on and _cut is not None and cut_cam and cut_nat:
            if cut_hook:
                # 入口覆盖模式：把自由相机落回过场自然机位，下一帧起继续由钩子覆盖
                pos = [cut_nat['pos'][0], cut_nat['pos'][1], cut_nat['pos'][2], 1.0]
                yaw, pitch = yaw_pitch_from_quat(cut_nat['quat'])
                pitch = max(-plim, min(plim, pitch))
                fov_mul = 1.0
                g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', fov_mul))
                g.wr(cave + CAVE_POS, struct.pack('<4f', *pos))
                qn = quat_from_yaw_pitch(yaw, pitch)
                g.wr(cave + CAVE_QUAT, struct.pack('<4f', *qn))
                if enabled and b_cave:
                    _bc.update_direct(g, b_cave, (pos[0], pos[1], pos[2], 1.0), tuple(qn))
                cut_wrote = None
                print('已归位到过场镜头原机位: (%.2f, %.2f, %.2f)' % (pos[0], pos[1], pos[2]), flush=True)
            elif cut_movie:
                # 电影式过场：把偏移节点 L 归零 = 回到当前动画镜头的原机位
                _cut.restore(g, cut_cam, cut_nat)
                cur = _cut.natural_pose(g, cut_cam)
                if cur is not None:
                    cut_nat = cur
                    pos = [cur['pos'][0], cur['pos'][1], cur['pos'][2], 1.0]
                    yaw, pitch = yaw_pitch_from_quat(cur['quat'])
                pitch = max(-plim, min(plim, pitch))
                fov_mul = 1.0
                g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', fov_mul))
                g.wr(cave + CAVE_POS, struct.pack('<4f', *pos))
                qn = quat_from_yaw_pitch(yaw, pitch)
                g.wr(cave + CAVE_QUAT, struct.pack('<4f', *qn))
                cut_wrote = None
            else:
                # 过场里归位：回到当前镜头的原机位（FOV 一起复位）
                pos = [cut_nat['pos'][0], cut_nat['pos'][1], cut_nat['pos'][2], 1.0]
                yaw, pitch = yaw_pitch_from_quat(cut_nat['quat'])
                pitch = max(-plim, min(plim, pitch))
                fov_mul = 1.0
                g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', fov_mul))
                g.wr(cave + CAVE_POS, struct.pack('<4f', *pos))
                qn = quat_from_yaw_pitch(yaw, pitch)
                g.wr(cave + CAVE_QUAT, struct.pack('<4f', *qn))
                if enabled:
                    _cut.write_pose(g, cut_cam, (pos[0], pos[1], pos[2]), qn, pos_w=0.0)
                    _cut.write_fov(g, cut_cam, cut_nat['fov'])
                    cut_wrote = {'pos': (pos[0], pos[1], pos[2], 0.0), 'quat': tuple(qn), 'fov': cut_nat['fov']}
            print('已归位到过场镜头原机位: (%0.2f, %0.2f, %0.2f)' % (pos[0], pos[1], pos[2]), flush=True)
        elif hk and c_mode and c_cave:
            np_ = _cc.natural(g, c_cave)
            if np_:
                pos = [np_[0][0], np_[0][1], np_[0][2], 1.0]
                yaw, pitch = yaw_pitch_from_quat(np_[1])
                pitch = max(-plim, min(plim, pitch))
                g.wr(c_cave + _cc.CAVE_POS, struct.pack('<4f', *pos))
                g.wr(c_cave + _cc.CAVE_QUAT, struct.pack('<4f', *quat_from_yaw_pitch(yaw, pitch)))
                if enabled and not c_rest_until:
                    _cc.set_flag(g, c_cave, 1)
                print('已归位到过场镜头原机位: (%0.2f, %0.2f, %0.2f)' % (pos[0], pos[1], pos[2]), flush=True)
            else:
                print('过场镜头原机位还没抄到，稍后再试。', flush=True)
        elif hk:
            if not enabled:
                # 本来就没开自由相机，当前 rig 就是游戏自己的机位，同步一下即可
                st = g.cam_state()
                if st:
                    pos = list(st[0]); yaw, pitch = yaw_pitch_from_quat(st[1])
                enabled = True
                g.wr(cave + CAVE_POS, struct.pack('<4f', *pos))
                g.wr(cave + CAVE_QUAT, struct.pack('<4f', *quat_from_yaw_pitch(yaw, pitch)))
                set_flag(g, cave, True)
                print('自由相机已开启，机位同步到游戏当前视角。', flush=True)
            else:
                pos, yaw, pitch, src = home_target(g, cave, (entry_pos, entry_yaw, entry_pitch))
                pitch = max(-plim, min(plim, pitch))
                g.wr(cave + CAVE_POS, struct.pack('<4f', *pos))
                g.wr(cave + CAVE_QUAT, struct.pack('<4f', *quat_from_yaw_pitch(yaw, pitch)))
                # 归位顺带把 FOV 复位（否则会带着长焦/广角落到角色背后，构图全歪）
                fov_mul = 1.0
                g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', fov_mul))
                set_flag(g, cave, True)
                print('已归位（%s）: (%0.2f, %0.2f, %0.2f)  朝向 %.1f° / %.1f°  FOV 已复位 1.00x'
                      % (src, pos[0], pos[1], pos[2], math.degrees(yaw), math.degrees(pitch)),
                      flush=True)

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
            print('坐标 (%.2f, %.2f, %.2f)  朝向 %.1f° / %.1f°  FOV %.2fx'
                  % (pos[0], pos[1], pos[2], math.degrees(yaw), math.degrees(pitch), fov_mul),
                  flush=True)

        if P['saveview']:
            json.dump({'pos': pos[:3], 'yaw': yaw, 'pitch': pitch, 'fov_mul': fov_mul},
                      open(VIEW_FILE, 'w'))
            print('视角已保存。', flush=True)
        if P['loadview']:
            try:
                v = json.load(open(VIEW_FILE))
                pos = list(v['pos']) + [1.0]; yaw, pitch = v['yaw'], v['pitch']
                if 'fov_mul' in v:
                    fov_mul = float(v['fov_mul'])
                    g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', fov_mul))
                print('视角已载入。', flush=True)
            except Exception:
                print('还没有保存过视角。', flush=True)

        if P['spd_dn'] or P['spd_up']:
            stp = 1.6 if down('shift') else 1.25
            if P['spd_dn']:
                speed = max(0.5, speed / stp)
            else:
                speed = min(200.0, speed * stp)
            print('速度 %.2f 米/秒（按住 Alt 再降 10 倍）' % speed, flush=True)

        fk_dn = P['fov_dn'] or P['fov_dn2']      # - 或 小键盘 -
        fk_up = P['fov_up'] or P['fov_up2']      # = 或 小键盘 +
        if fk_dn or fk_up:
            fst = 1.18 if down('shift') else 1.06
            fov_mul = max(0.08, fov_mul / fst) if fk_dn else min(2.0, fov_mul * fst)
            g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', fov_mul))
            deg = math.degrees(FOV_BASE_RAD * fov_mul)
            tele = 1.0 / fov_mul
            if tele > 1.02:
                tag = '长焦 %.1fx' % tele
            elif tele < 0.98:
                tag = '广角 1/%.1fx' % (1.0 / tele)
            else:
                tag = '原视角'
            vk, _mk = zoom_factors(fov_mul, cfg)
            print('FOV %.3fx  %.1f°   %s   转速×%.2f' % (fov_mul, deg, tag, vk), flush=True)

        if P['fov_rst'] or P['fov_rst2']:
            fov_mul = 1.0
            g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', fov_mul))
            print('FOV 已复位 1.00x（%.1f° 原视角）  转速恢复正常' % math.degrees(FOV_BASE_RAD), flush=True)

        # 自检：fov 倍率槽被任何东西踩了都立刻纠正（防止"FOV 自己乱跑"）
        if frames % 30 == 0:
            raw = g.rd(cave + CAVE_FOV_MUL, 4)
            if raw and len(raw) == 4:
                cur_fov = struct.unpack('<f', raw)[0]
                if abs(cur_fov - fov_mul) > 1e-4:
                    g.wr(cave + CAVE_FOV_MUL, struct.pack('<f', fov_mul))
                    print('（检测到 FOV 槽被改写 %.3f -> 已纠正回 %.3f）' % (cur_fov, fov_mul), flush=True)

        # F10 键位诊断：10 秒内打印所有按下的 VK 码，用来确认键盘到底发了什么
        if P['diag']:
            diag_until = time.perf_counter() + 10.0
            print('【键位诊断】10 秒内按下的任何键都会打印 VK 码。'
                  '请依次按 小键盘8、小键盘2、-、=、[、]', flush=True)
        if diag_until and time.perf_counter() < diag_until and frames % 3 == 0:
            for code in range(0x08, 0xFF):
                if u32.GetAsyncKeyState(code) & 0x8000:
                    if not _diag_prev.get(code):
                        _diag_prev[code] = True
                        nm = [k for k, v in VK.items() if v == code]
                        print('  VK %#04x (%d)  %s'
                              % (code, code, nm[0] if nm else '未绑定'), flush=True)
                else:
                    _diag_prev[code] = False
        elif diag_until and time.perf_counter() >= diag_until:
            diag_until = 0.0
            print('【键位诊断】结束。', flush=True)

        if not enabled and _mouse.active:
            _mouse.end()          # 保险：任何情况下关掉自由相机都要放开光标锁

        if enabled:
            # 长焦补偿：视野越窄，同样的转角在屏幕上划过越多，按倍率等比压低转速
            view_k, move_k = zoom_factors(fov_mul, cfg)

            # --- 鼠标环视
            if down('mouse'):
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

            # --- 键盘转向
            yaw_rate, pitch_rate = k_yaw * view_k, k_pitch * view_k
            if down('yaw_l'): yaw += yaw_rate * dt
            if down('yaw_r'): yaw -= yaw_rate * dt
            if down('pitch_u'): pitch += pitch_rate * dt
            if down('pitch_d'): pitch -= pitch_rate * dt
            pitch = max(-plim, min(plim, pitch))

            q = quat_from_yaw_pitch(yaw, pitch)
            cy, sy = math.cos(yaw), math.sin(yaw)
            cp, sp = math.cos(pitch), math.sin(pitch)
            fwd = (-sy * cp, sp, -cy * cp)
            right = (cy, 0.0, -sy)

            if down('shift'):
                mul = cfg['fast_mul']
            elif down('alt'):
                mul = cfg['crawl_mul']          # 爬行档：构图微调
            elif down('ctrl'):
                mul = cfg['slow_mul']
            else:
                mul = 1.0
            d = [0.0, 0.0, 0.0]
            if down('fwd'):   d = [d[i] + fwd[i] for i in range(3)]
            if down('back'):  d = [d[i] - fwd[i] for i in range(3)]
            if down('right'): d = [d[i] + right[i] for i in range(3)]
            if down('left'):  d = [d[i] - right[i] for i in range(3)]
            if down('up'):    d[1] += 1.0
            if down('down'):  d[1] -= 1.0

            n = math.sqrt(d[0] ** 2 + d[1] ** 2 + d[2] ** 2)
            if n > 1e-6:
                step = speed * float(mul) * dt / n * move_k
                pos[0] += d[0] * step
                pos[1] += d[1] * step
                pos[2] += d[2] * step
            pos[3] = 1.0

            ok1 = g.wr(cave + CAVE_POS, struct.pack('<4f', *pos))
            ok2 = g.wr(cave + CAVE_QUAT, struct.pack('<4f', *q))
            if not (ok1 and ok2):
                print('写内存失败（游戏可能已关闭），收工。', flush=True)
                break
            if c_mode and c_cave:
                # 过场相机接管：同一份机位也写进过场洞
                g.wr(c_cave + _cc.CAVE_POS, struct.pack('<4f', *pos))
                g.wr(c_cave + _cc.CAVE_QUAT, struct.pack('<4f', *q))
                if frames % 30 == 0 and not c_rest_until and _cc.get_flag(g, c_cave) != 1:
                    _cc.set_flag(g, c_cave, 1)
            if cut_on and _cut is not None and cut_cam and cut_nat:
                if cut_hook and b_cave:
                    # 入口覆盖模式：每帧把目标位姿写进代码洞，由 0x5018e0 钩子在本帧最后重写相机节点
                    if not cut_blocked:
                        _bc.update_direct(g, b_cave, (pos[0], pos[1], pos[2], 1.0), tuple(q))
                        if frames % 20 == 0:
                            cur = _cut.read(g, cut_cam)
                            okp = (cur is not None
                                   and max(abs(cur['pos'][k] - pos[k]) for k in range(3)) <= 0.15
                                   and abs(sum(cur['quat'][k] * q[k] for k in range(4))) > 0.995)
                            if okp:
                                cut_hook_bad = 0
                            else:
                                cut_hook_bad += 1
                                if cut_hook_bad >= 2:
                                    # 覆盖没生效（钩子停止/镜头对象换了）→ 退回常规流程重新识别
                                    _cut_hook_off(False)
                                    cut_blocked = False
                                    cut_block_n = 0
                                    cut_block_rate = 0.0
                                    cut_hook_bad = 0
                                    print('过场入口覆盖失效，重新尝试接管…', flush=True)
                    cut_wrote = None
                # 过场相机接管：直接写这一个相机对象（无钩子）
                # 电影式过场：世界 = 动画基座 B ∘ 偏移节点 L，每帧由 cutcam 反算 L，保证世界位姿 = 我们的 pos/q
                elif cut_movie:
                    # 校验世界相机 B 是否跟着我们写入的 L 变化：持续不跟 → 换镜头/偏移节点变了 → 重新自动探测 L
                    cur = _cut.read(g, cut_cam)
                    if cur is not None and cut_wrote is not None:
                        def _mok(t):
                            return (t is not None
                                    and max(abs(cur['pos'][k] - t['pos'][k]) for k in range(3)) <= 0.12
                                    and abs(sum(cur['quat'][k] * t['quat'][k] for k in range(4))) > 0.997)
                        if _mok(cut_wrote) or _mok(cut_wrote_prev):
                            cut_block_n = 0
                        else:
                            cut_block_n += 1
                            if cut_block_n >= 12 and not cut_blocked:
                                newL = _cut.rediscover(g)
                                cut_block_n = 0
                                if newL and newL != cut_cam:
                                    cut_cam = newL
                                    cut_key = ('m', newL, _cut.base_of(g))
                                    cut_nat = _cut.local_natural(g, newL)
                                    cut_wrote = None
                                    cut_wrote_prev = None
                                    print('过场切换镜头（自动识别偏移节点 %#x）' % newL, flush=True)
                                elif newL == cut_cam:
                                    pass
                                else:
                                    # rediscover 失败：当前镜头可能根本不是 A∘L 结构（静态/可直接写的镜头）→ 测一下 B 是否可直写
                                    _b0 = _cut.base_of(g) or _cut._resolve_mgr_base(g)
                                    if _b0 and _cut.probe_direct(g, _b0):
                                        _st = _cut.read(g, _b0)
                                        if _st is not None:
                                            cut_movie = False
                                            cut_cam = _b0
                                            cut_key = ('d', _b0)
                                            cut_nat = _st
                                            cut_block_n = 0
                                            cut_block_rate = 0.0
                                            cut_wrote = None
                                            cut_wrote_prev = None
                                            _cut_sync_to(_st)
                                            print('当前过场镜头世界相机可直接写入：已切换回直写模式接管', flush=True)
                                    if cut_movie:
                                        cut_blocked = True
                                        cut_retry_t = time.time()
                                        print('【提示】过场镜头更换，暂未找到可写偏移节点；已暂停写入（镜头静止/切换后会自动重试恢复）。', flush=True)
                else:
                    cur = _cut.read(g, cut_cam)
                    if cur is not None and cut_wrote is not None:
                        bad = not _cut.same_pose(cur, cut_wrote, eps=2e-3)
                        if bad:
                            cut_nat = cur    # 游戏改了机位（换镜头/运镜）→ 记为新的自然位姿
                        # EMA：单次换镜头（bad 一帧）不会触发；持续被引擎改写（bad 占比高）才判「被覆盖」
                        cut_block_rate = cut_block_rate * 0.85 + (0.15 if bad else 0.0)
                        if cut_block_rate > 0.2:
                            cut_block_n += 1
                        else:
                            cut_block_n = 0
                        if cut_block_n >= 20 and not cut_blocked:
                            cut_block_n = 0
                            cut_block_rate = 0.0
                            if _cut.probe_direct(g, cut_cam):
                                # 当前世界相机可直接写：之前只是镜头切换/短暂运镜造成的不一致，继续直写接管
                                _st = _cut.read(g, cut_cam)
                                if _st is not None:
                                    cut_nat = _st
                                    cut_wrote = None
                                    _cut_sync_to(_st)
                                print('过场镜头短暂变化后已稳定，继续直写接管', flush=True)
                            elif b_cave and _bc.hook_alive(g, b_cave) and _bc.set_direct(
                                    g, b_cave, cut_cam,
                                    (pos[0], pos[1], pos[2], 1.0), tuple(q)):
                                # 相机节点每帧被引擎重写 → 交给 0x5018e0 入口钩子每帧强制写位姿
                                cut_hook = True
                                cut_hook_bad = 0
                                cut_movie = False
                                cut_wrote = None
                                cut_wrote_prev = None
                                print('检测到过场相机被游戏每帧重写：切换为入口覆盖模式（相机位姿由 0x5018e0 钩子每帧强制写入）', flush=True)
                            else:
                                # 直写被引擎每帧覆盖 → 这是「动画基座 ∘ 偏移节点」结构：自动探测可写偏移节点并接管
                                newL = _cut.rediscover(g)
                                if newL and newL != cut_cam:
                                    cut_movie = True
                                    cut_cam = newL
                                    cut_key = ('m', newL, _cut.base_of(g))
                                    cut_nat = _cut.local_natural(g, newL)
                                    cut_wrote = None
                                    cut_wrote_prev = None
                                    print('检测到电影式动作过场（自动识别偏移节点 %#x）：自由相机已接管（位置/视角可控制，FOV 由动画驱动）' % newL, flush=True)
                                else:
                                    # rediscover 耗时数秒，期间镜头可能已运镜结束/换镜头 → 再测一次世界相机是否已可直写
                                    if _cut.probe_direct(g, cut_cam):
                                        _st = _cut.read(g, cut_cam)
                                        if _st is not None:
                                            cut_nat = _st
                                            cut_wrote = None
                                            _cut_sync_to(_st)
                                        print('过场镜头已稳定（世界相机可直写），继续直写接管', flush=True)
                                    else:
                                        cut_blocked = True
                                        cut_retry_t = time.time()
                                        print('【提示】当前过场镜头正在运镜或被游戏每帧写入，暂未找到可写偏移节点；已暂停写入（镜头静止/切换后会自动重试恢复）。', flush=True)
                if not cut_blocked and not cut_hook:
                    nfov = cut_nat['fov'] * fov_mul
                    _cut.write_pose(g, cut_cam, (pos[0], pos[1], pos[2]), q, pos_w=0.0)
                    _cut.write_fov(g, cut_cam, nfov)
                    cut_wrote_prev = cut_wrote
                    cut_wrote = {'pos': (pos[0], pos[1], pos[2], 0.0), 'quat': tuple(q), 'fov': nfov}

        time.sleep(0.005)

    _mouse.end()
    set_flag(g, cave, False)
    if _cc and c_cave:
        _cc.release(g, c_cave, restore=True)
    if cut_on and cut_hook:
        _cut_hook_off(True)
    elif cut_on and _cut is not None and cut_wrote is not None and cut_cam and cut_nat:
        _cut.restore(g, cut_cam, cut_nat)
    print('已退出，自由相机关闭（钩子保留，游戏行为与原版一致）。')
    print('要彻底还原机器码：python ts_freecam.py uninstall')


def cmd_status():
    g = Game(verify=False)
    if not g.version_ok:
        print('【注意】' + g.version_msg.splitlines()[0])
        print('        （只看状态，未做任何写入）')
    print('pid %d  base %#x' % (g.pid, g.base))
    pid, cave = load_state()
    if pid == g.pid and cave:
        print('钩子: 已安装 cave=%#x 开关=%s'
              % (cave, g.rd(cave + CAVE_FLAG, 1).hex()))
    else:
        print('钩子: 未安装（或来自上一个游戏进程）')
    st = g.cam_state()
    if st:
        yaw, pitch = yaw_pitch_from_quat(st[1])
        print('相机坐标 (%.2f, %.2f, %.2f)' % st[0][:3])
        print('朝向 yaw %.1f°  pitch %.1f°' % (math.degrees(yaw), math.degrees(pitch)))
    else:
        print('相机指针链暂时取不到（标题画面 / 战斗 / 加载中）')
    if pid == g.pid and cave:
        hit = g.cave_natural(cave)
        if hit:
            p, q = hit
            extra = ''
            if q:
                y2, p2 = yaw_pitch_from_quat(q)
                extra = '  朝向 %.1f° / %.1f°' % (math.degrees(y2), math.degrees(p2))
            print('游戏本帧机位 (%.2f, %.2f, %.2f)%s' % (p[0], p[1], p[2], extra))
        else:
            print('游戏本帧机位: 还没抄到（钩子刚装 / 相机没刷新过）')

    # 暂停 / 慢动作用的帧间隔字段。只读不写，用来一眼确认那块功能是否还活着。
    try:
        import pausectl
        addr = g.base + pausectl.RVA_DT
        b = g.rd(addr, 4)
        v = struct.unpack('<f', b)[0] if b and len(b) == 4 else None
        if v is None:
            print('帧间隔 dt  读取失败')
        elif pausectl.DT_MIN < v < pausectl.DT_MAX:
            print('帧间隔 dt  %#x = %.6f（约 %.0f 帧/秒）→ 暂停/慢动作可用'
                  % (addr, v, 1.0 / v if v else 0))
        else:
            print('帧间隔 dt  %#x = %.6f → 异常！暂停会失效，'
                  '请关掉工具后运行 fix_addresses.bat' % (addr, v))
    except Exception as e:
        print('帧间隔 dt  检查跳过：%s' % e)


def cmd_stop():
    g = Game()
    pid, cave = load_state()
    if pid == g.pid and cave:
        set_flag(g, cave, False)
        print('自由相机关闭。')
    else:
        print('没有找到本进程的钩子。')


def main():
    argv = [a for a in sys.argv[1:] if a != '--force']
    if '--force' in sys.argv[1:] or os.environ.get('TSFREECAM_FORCE'):
        addrs.force()
    cmd = argv[0] if argv else 'run'
    if cmd in ('-h', '--help', 'help'):
        print(__doc__)
        return
    if cmd == 'run':
        run()
    elif cmd == 'field':
        run('field')
    elif cmd == 'battle':
        run('battle')
    elif cmd == 'status':
        cmd_status()
    elif cmd == 'stop':
        cmd_stop()
    elif cmd == 'uninstall':
        uninstall(Game(verify=False))
    else:
        print(__doc__)


if __name__ == '__main__':
    _bad = False
    try:
        main()
    except KeyboardInterrupt:
        pass
    except SystemExit as e:
        if str(e):
            print(e)
            _bad = True
    except Exception:
        import traceback
        traceback.print_exc()
        _bad = True
    # 双击 exe 运行时不要报错一闪而过（命令行带参数调用则不打扰）
    if getattr(sys, 'frozen', False) and (len(sys.argv) == 1 or _bad):
        try:
            input('\n按回车关闭窗口 / Press Enter to close / Enter で閉じる')
        except Exception:
            pass
