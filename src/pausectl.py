"""暂停 / 慢动作（基于帧间隔 dt 覆盖）

原理
----
引擎在 .data 里维护一个「本帧时间增量」float（RVA 0x442be0，实测
144Hz 时正好 0.006944 = 1/144）。整帧里各子系统都会读它，所以只要
让这个值长期保持在我们想要的大小，动作推进速度就跟着变：

    dt = 原值 * 比例     1.0 = 正常，0.25 = 四分之一速，0 = 冻结

为什么要在外部高频写，而不是改代码
--------------------------------
这个字段的写入点用静态 xref 找不到（代码是通过基址寄存器 + 偏移访问的），
调试器附加也被系统拒绝。实测发现它在一帧内被反复读取，因此必须让
「我们的值」几乎一直待在那儿：写 0 的占空比够高（实测 ~26 万次/秒）
时相机姿态变化为 0.00000，动作完全静止；而 2000 次/秒就完全没有效果。
代价是冻结期间约占用一个 CPU 核，拍照时短暂使用可以接受。

安全性
----
* 只写这一个 float，不动代码、不动指针
* 停止时立即写回进入时的原值
* 冻结用 0.0（实测安全）；慢动作只是按比例缩小，不改变量纲
"""
import ctypes, os, struct, sys, threading, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import addrs

# 帧间隔字段（RVA 来自地址表）。如果地址失效，find_dt 会退回运行时扫描。
RVA_DT = addrs.get('rva_dt')
RVA_DATA = addrs.get('rva_data')
SIZE_DATA = addrs.get('size_data')
DT_MIN, DT_MAX = 1e-4, 0.2        # 「像帧间隔」的宽范围（0.1ms ~ 200ms）
SCAN_MIN, SCAN_MAX = 0.002, 0.05  # 扫描时的窄范围（20 ~ 500 帧/秒），避免误中最小计数


def _looks_like_dt(g, addr):
    b = g.rd(addr, 4)
    if not b or len(b) != 4:
        return None
    v = struct.unpack('<f', b)[0]
    if DT_MIN < v < DT_MAX:
        return v
    return None


def find_dt(g):
    """返回 (地址, 当前值)。

    优先用地址表里的 RVA（正常情况一定命中）。只有它不像帧间隔时才退回扫描，
    扫描时不再「取最小的那个 float」——那个老办法会随便挑一个相邻字段，
    然后暂停就变成静默失效。改成：连续 3 次采样都在变、值落在 20~500fps
    对应区间、且离表里旧偏移最近的候选。
    """
    addr = g.base + RVA_DT
    v = _looks_like_dt(g, addr)
    if v:
        return addr, v

    # 退路：扫 .data
    RVA, SZ = RVA_DATA, SIZE_DATA
    snaps = []
    for _ in range(3):
        a = g.rd(g.base + RVA, SZ)
        if not a or len(a) != SZ:
            raise SystemExit('读 .data 失败，无法定位帧间隔')
        snaps.append(a)
        time.sleep(0.08)

    old_off = RVA_DT - RVA
    best = None
    best_d = None
    ncand = 0
    for off in range(0, SZ - 4, 4):
        t = snaps[0][off:off + 4]
        if t == snaps[1][off:off + 4] or t == snaps[2][off:off + 4]:
            continue                       # 没在连续变化，不是帧间隔
        vals = [struct.unpack('<f', s[off:off + 4])[0] for s in snaps]
        if not all(SCAN_MIN < x < SCAN_MAX for x in vals):
            continue
        ncand += 1
        d = abs(off - old_off)
        if best_d is None or d < best_d:
            best, best_d = (g.base + RVA + off, vals[-1]), d

    if not best:
        raise SystemExit(
            '找不到帧间隔字段（暂停/慢动作不可用）。\n'
            '游戏更新过的话运行一次：python rescan.py')
    if best[0] != addr:
        print('【注意】地址表里的 dt（0x%x）不像帧间隔，改用扫描结果 0x%x'
              '（%d 个候选，取最接近旧偏移者）。建议运行 python rescan.py 更新地址表。'
              % (addr, best[0], ncand), flush=True)
    return best


class Pause:
    """一个常驻线程负责写 dt。rate: 1.0 正常 / 0.5 半速 / 0 冻结。"""

    def __init__(self, g, verbose=True):
        self.g = g
        self.addr, self.base = find_dt(g)
        self._rate = 1.0
        self._resume = 1.0        # 解除暂停后要回到的速率（暂停前是慢动作就回到慢动作）
        self._active = False
        self._stop = False
        self._lock = threading.Lock()
        self._writes = 0
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()
        if verbose:
            print('帧间隔字段 %#x = %.6f（%.0f 帧/秒量级）'
                  % (self.addr, self.base, 1.0 / self.base if self.base else 0), flush=True)

    # ---------------- 内部线程
    def _run(self):
        g = self.g
        addr = self.addr
        while not self._stop:
            if self._active:
                with self._lock:
                    val = self.base * self._rate
                packed = struct.pack('<f', val)
                # 紧循环写，占空比越高冻结越彻底
                for _ in range(4000):
                    if self._stop or not self._active:
                        break
                    g.wr(addr, packed)
                    self._writes += 1
            else:
                # 空闲时顺便把 base 校准成当前真实帧间隔（帧率变了也能对上比例）
                time.sleep(0.05)
                b = g.rd(addr, 4)
                if b and len(b) == 4:
                    v = struct.unpack('<f', b)[0]
                    if DT_MIN < v < DT_MAX:
                        self.base = v

    # ---------------- 对外
    def set_rate(self, rate):
        rate = float(rate)
        if rate >= 0.999:
            self._resume = 1.0
            self.restore()
            return 1.0
        # 冻结/慢动作时把 base 固定在当前值，避免自我校准漂移
        with self._lock:
            self.base = self.base or 0.006944
            rate = max(0.0, rate)
            if rate > 0:
                # 任何非冻结速率都记住，暂停恢复时回到这里
                self._resume = rate
            self._rate = rate
            self._active = True
        return self._rate

    # ---------------- 按键语义
    def toggle_pause(self):
        """F2：正常/慢动作 → 冻结；冻结 → 回到暂停前的那个速率（不是一律正常速）。"""
        cur = self.rate
        if cur > 0:
            if cur >= 0.999:
                self._resume = 1.0
            else:
                self._resume = cur          # 记住慢动作档位
            self.set_rate(0.0)
            return 0.0
        return self.set_rate(self._resume or 1.0)

    def cycle_slowmo(self):
        """F3：冻结 → 1/4 → 1/8 → 1/16 → 正常 → 冻结…"""
        cur = self.rate
        idx = 0
        for i, rr in enumerate(RATES):
            if abs(rr - cur) < 1e-6:
                idx = (i + 1) % len(RATES)
                break
        return self.set_rate(RATES[idx])

    @property
    def rate(self):
        return self._rate if self._active else 1.0

    def restore(self):
        with self._lock:
            self._active = False
            self._rate = 1.0
        # 立刻把原值写回（拿当前 base 当原值）
        try:
            self.g.wr(self.addr, struct.pack('<f', self.base))
        except Exception:
            pass

    def close(self):
        self.restore()
        self._stop = True
        time.sleep(0.02)


_instance = None


def get(g, verbose=True):
    """全局单例，跨场景切换（野外↔战斗）保留冻结状态。"""
    global _instance
    if _instance is None:
        _instance = Pause(g, verbose=verbose)
    return _instance


def close():
    global _instance
    if _instance is not None:
        _instance.close()
        _instance = None


# ---------------------------------------------------------------- 慢动作档位
RATES = [0.0, 0.25, 0.125, 0.0625, 1.0]     # 冻结 → 1/4 → 1/8 → 1/16 → 正常


def rate_label(rate):
    if rate <= 0:
        return '冻结'
    if rate >= 0.999:
        return '正常'
    return '1/%d 速' % round(1.0 / rate)
