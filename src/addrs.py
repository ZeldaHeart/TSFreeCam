# -*- coding: utf-8 -*-
"""addrs.py —— 地址表 + 版本指纹校验

写死在 mod 里的游戏地址全部集中到 freecam_addrs.json：
    * 读表顺序：程序同目录 → 脚本目录 → 内嵌默认（本文件 DEFAULTS）
    * 值支持 "0x..." 十六进制字符串或十进制整数

版本校验分两层：
    1. check_version(pid)  比对进程 exe 的「大小 + SHA256」，
       游戏更新后据此拒绝注入（防止把暂停/钩子写到错位的地址上）
    2. sig('hook') / sig('set')  注入前再核对一遍原版机器码（钩子代码里自己做）

只有调试才需要绕过指纹：命令行加 --force，或环境变量 TSFREECAM_FORCE=1。
"""
import ctypes
import hashlib
import json
import os
import sys
from ctypes import wintypes as w

HERE = os.path.dirname(os.path.abspath(__file__))

# 内置兜底：与 freecam_addrs.json 保持一致（exe 更新后由 rescan.py 改写外部 json）
DEFAULTS = {
    'game': {
        'exe': 'Digimon Story Time Stranger.exe',
        'size': 30453760,
        'sha256': 'ff9de825a543bf874cfb7e73ed951256d3ce4e8702957afa3b26ca6487a81688',
        'build_time': '2026-07-09 15:08:59',
    },
    'addrs': {
        'rva_hook': '0xc86e9d',
        'hook_len': 22,
        'rva_ret': '0xc86eb3',
        'rva_ret_skip': '0xc86ebb',
        'rva_set': '0x5018e0',
        'set_len': 7,
        'rva_cam_vtbl': '0x1785b68',
        'rva_cut_site': '0x2ea320',
        'cut_site_len': 5,
        'rva_cut_vt': '0x1785f40',
        'rva_dt': '0x1edcbe0',
        'rva_data': '0x1a9a000',
        'size_data': 5075280,
        'rva_game_global': '0x1ede9c0',
        'off_fieldmgr': '0xd28',
        'off_camview': '0x280',
        'off_rig_ptr': '0x58',
        'off_rig_quat': '0x70',
        'off_rig_pos': '0x80',
        'off_rig_fov': '0x6c4',
        'off_rig_near': '0x6d0',
        'off_rig_far': '0x6d4',
        'off_nat_pos': '0x160',
        'off_req_pos': '0x00',
        'off_req_quat': '0x10',
        'off_req_fov': '0x38',
        # UI 隐藏（uihide.py）与过场相机（cutcam.py）原先写死在源码里的 RVA，由 rescan.py 自动更新
        'rva_ui_part_vt': '0x14a5368',
        'rva_ui_text_vt': '0x14a68e0',
        'rva_ui_part_ctor': '0xd88043',
        'rva_ui_part_vis': '0xd89bdb',
        'rva_ui_text_setvis': '0xd190a0',
        'rva_ev_static': '0x1ba0000',
        'rva_cammgr_vt': '0x147b678',
        'rva_cgc_vt': '0x149f828',
    },
    'sigs': {
        'hook': '498b5f580f1183800000000f2885c00000000f114370',
        'set': '488bc448895810574881eca00000000f2970e80f2978d8440f2940c8',
        'cut_site': '48895c2408574883ec2065488b042558000000488bf9488b08b8f4020000',
        'ui_part_ctor': '01010f57c90f118f900700000f118fa0070000',
        'ui_part_vis': '44888184070000c3cccccccccccccccc',
        'ui_text_setvis': '488b014885c074153890bb010000740dc680c801000001',
        'vtbl_fn_heads': [
            '48895c2408574883ec208bda488bf9e8',
            '48895c24205556574154415541564157',
            '488b4148c3cccccccccccccccccccccc',
            '488b4150c3cccccccccccccccccccccc',
            '32c0c3cccccccccccccccccccccccccc',
            'b001c3cccccccccccccccccccccccccc',
            '4584c00f84d50000000fb682c0060000',
            '48895c2408574883ec2065488b042558',
            '40534881ec60010000488b0560e37501',
            '405741574883ec480fb641184c8bfa48',
            '8b02ffc08902498b88200100000fb751',
        ],
    },
}

_FORCE = False
_CACHE = None
_K32 = None


def force(on=True):
    """忽略版本指纹（调试用）"""
    global _FORCE
    _FORCE = bool(on)


def is_forced():
    return _FORCE


def _paths():
    out = []
    if getattr(sys, 'frozen', False):
        out.append(os.path.join(os.path.dirname(sys.executable), 'freecam_addrs.json'))
        mp = getattr(sys, '_MEIPASS', '')
        if mp:
            out.append(os.path.join(mp, 'freecam_addrs.json'))
    else:
        # 源码在 FreeCam\src\ 里，地址表在上一级（FreeCam\）；先找上一级再找脚本目录
        out.append(os.path.join(os.path.dirname(HERE), 'freecam_addrs.json'))
        out.append(os.path.join(HERE, 'freecam_addrs.json'))
    return out


def table():
    """合并后配置（外部 json 覆盖内置默认）"""
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    t = json.loads(json.dumps(DEFAULTS))
    for p in _paths():
        if not os.path.isfile(p):
            continue
        try:
            with open(p, encoding='utf-8') as f:
                ext = json.load(f)
        except Exception as e:
            print('地址表读取失败 %s：%s（改用内置默认值）' % (p, e))
            break
        for sec in ('game', 'addrs', 'sigs'):
            if isinstance(ext.get(sec), dict):
                t.setdefault(sec, {}).update(ext[sec])
        break
    _CACHE = t
    return _CACHE


def reload():
    """清缓存（rescan 写完表后重新加载）"""
    global _CACHE
    _CACHE = None


def _int(v):
    return int(v, 0) if isinstance(v, str) else int(v)


def get(key):
    return _int(table()['addrs'][key])


def sig(key):
    return bytes.fromhex(table()['sigs'][key].replace(' ', ''))


def _kernel32():
    global _K32
    if _K32 is None:
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenProcess.restype = w.HANDLE
        k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR,
                                                 ctypes.POINTER(w.DWORD)]
        k.QueryFullProcessImageNameW.restype = w.BOOL
        k.CloseHandle.argtypes = [w.HANDLE]
        k.CloseHandle.restype = w.BOOL
        _K32 = k
    return _K32


def exe_path_of(pid):
    """进程的 exe 完整路径；拿不到返回 None"""
    k = _kernel32()
    h = k.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = w.DWORD(1024)
        if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value
        return None
    finally:
        k.CloseHandle(h)


def fingerprint(path):
    """返回 (size, sha256hex)"""
    st = os.stat(path)
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return st.st_size, h.hexdigest()


def check_version(pid=None, path=None):
    """比对游戏 exe 与地址表里的指纹。返回 (ok, msg)，msg 仅 ok=False 时非空。"""
    if path is None and pid is not None:
        path = exe_path_of(pid)
    if not path or not os.path.isfile(path):
        return True, ''
    g = table().get('game', {})
    try:
        size, sha = fingerprint(path)
    except OSError:
        return True, ''
    if g.get('size') and size == g['size'] and g.get('sha256') == sha:
        return True, ''
    return False, (
        '游戏 exe 版本与地址表不匹配，已停止写入（这是保护，不是故障）：\n'
        '  文件   %s\n'
        '  实际   %s 字节  sha256 %s...\n'
        '  地址表 %s 字节  sha256 %s...\n'
        '游戏更新后旧地址会错位，硬写可能让游戏崩溃或弄坏存档。\n'
        '\n'
        '怎么办：\n'
        '  1) 运行  python rescan.py  重新定位地址表（推荐，通常几分钟）\n'
        '  2) 或换回备份的旧版 exe：dev\\backup\\Digimon Story Time Stranger.exe\n'
        '  3) 确认地址表依然正确时，可加 --force 强行继续\n'
        % (path, size, (sha or '')[:16],
           g.get('size'), (g.get('sha256') or '')[:16])
    )
