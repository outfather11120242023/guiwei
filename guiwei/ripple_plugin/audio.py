# -*- coding: utf-8 -*-
"""系统声音环回采集（WASAPI loopback，纯 ctypes）+ 音乐 / 节拍判定。

只计算音量，不录音、不落盘、不联网。单独运行可查看实时电平：
    runtime\\python\\python.exe ripple_plugin\\audio.py
"""
from __future__ import annotations

import ctypes
import math
import threading
import time
import uuid
from array import array
from collections import deque


class MusicDetector:
    """纯逻辑：持续出声 start_after 秒算“有音乐”，静音 stop_after 秒算停止。"""

    def __init__(self, threshold_db=-55.0, start_after=1.5, stop_after=2.5,
                 gap_tolerance=0.6, min_beat_interval=0.34):
        self.threshold = 10.0 ** (threshold_db / 20.0)
        self.start_after = start_after
        self.stop_after = stop_after
        self.gap_tolerance = gap_tolerance
        self.min_beat = min_beat_interval
        self.playing = False
        self._run_start = None
        self._last_sound = -1e9
        self._window = deque()      # (时间, 是否出声)，用于占空比
        self._bass = deque()        # (时间, 低频能量)
        self._last_beat = -1e9
        self._prev_bass = 0.0
        self._peak = 1e-4

    def feed(self, now, rms, bass_rms):
        """喂入一小段的音量；返回波纹强度 0..1，无节拍返回 None。"""
        sound = rms > self.threshold
        if sound:
            self._last_sound = now
            if self._run_start is None:
                self._run_start = now
        elif now - self._last_sound > self.gap_tolerance:
            self._run_start = None
        self._window.append((now, sound))
        while self._window and now - self._window[0][0] > self.start_after:
            self._window.popleft()

        if not self.playing:
            if self._run_start is not None and now - self._run_start >= self.start_after:
                duty = sum(s for _, s in self._window) / len(self._window)
                self.playing = duty >= 0.6      # 零星提示音达不到
        elif now - self._last_sound >= self.stop_after:
            self.playing = False

        energy = bass_rms * bass_rms
        while self._bass and now - self._bass[0][0] > 1.2:
            self._bass.popleft()
        average = sum(e for _, e in self._bass) / len(self._bass) if self._bass else 0.0
        self._bass.append((now, energy))
        rising, self._prev_bass = energy > self._prev_bass, energy
        self._peak = max(rms, self._peak * 0.999)

        if not self.playing or not sound or now - self._last_beat < self.min_beat:
            return None
        loud = min(1.0, rms / self._peak)
        if rising and energy > average * 1.35 and bass_rms > self.threshold:
            self._last_beat = now
            return 0.45 + 0.55 * loud
        if now - self._last_beat >= 1.0:        # 舒缓音乐没有鼓点时也保持律动
            self._last_beat = now
            return 0.30 + 0.30 * loud
        return None


# ---------------- WASAPI（按 COM 虚表序号调用） ----------------

def _guid(text):
    return (ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le)


_CLSID_Enumerator = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_Enumerator = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
_IID_AudioClient = _guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
_IID_CaptureClient = _guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317")
_P = ctypes.c_void_p
_U32 = ctypes.c_uint32


class _WaveFormat(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("tag", ctypes.c_uint16), ("channels", ctypes.c_uint16),
                ("rate", _U32), ("bytes_per_sec", _U32),
                ("block_align", ctypes.c_uint16), ("bits", ctypes.c_uint16),
                ("cb", ctypes.c_uint16)]


def _call(obj, index, argtypes, *args, restype=None):
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(_P)))[0]
    proto = ctypes.WINFUNCTYPE(restype or ctypes.HRESULT, _P, *argtypes)
    return proto(vtable[index])(obj, *args)     # HRESULT 失败时自动抛 OSError


def _release(obj):
    if obj:
        _call(obj, 2, (), restype=ctypes.c_ulong)


class LoopbackCapture:
    """后台线程采集默认播放设备；节拍强度放进 beats 队列，界面线程取用。"""

    def __init__(self, detector_args=None, log=lambda msg: None):
        self.detector_args = dict(detector_args or {})
        self.detector = MusicDetector(**self.detector_args)
        self.beats = deque(maxlen=8)
        self.level = 0.0
        self.log = log
        self._stop = threading.Event()
        self._thread = None

    @property
    def playing(self):
        return self.detector.playing

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop = threading.Event()
        self.detector = MusicDetector(**self.detector_args)
        self.beats.clear()
        self._thread = threading.Thread(target=self._run, args=(self._stop,),
                                        name="ripple-audio", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self, stop):
        ole = ctypes.WinDLL("ole32")
        ole.CoInitializeEx(None, 0)
        last_error = None
        try:
            while not stop.is_set():
                try:
                    self._session(ole, stop)
                    last_error = None
                except Exception as exc:        # 无声卡 / 设备被拔出：稍后重试
                    if str(exc) != last_error:
                        last_error = str(exc)
                        self.log(f"声音采集不可用，稍后重试：{exc}")
                    self.detector.playing = False
                    stop.wait(3.0)
        finally:
            ole.CoUninitialize()

    def _session(self, ole, stop):
        ole.CoCreateInstance.argtypes = [_P, _P, _U32, _P, ctypes.POINTER(_P)]
        ole.CoCreateInstance.restype = ctypes.HRESULT
        ole.CoTaskMemFree.argtypes = [_P]
        enum, device, client, capture, fmt_ptr = _P(), _P(), _P(), _P(), _P()

        def default_id(dev):
            raw = _P()
            _call(dev, 5, (ctypes.POINTER(_P),), ctypes.byref(raw))
            text = ctypes.wstring_at(raw)
            ole.CoTaskMemFree(raw)
            return text

        def default_device(out):
            _call(enum, 4, (ctypes.c_int, ctypes.c_int, ctypes.POINTER(_P)), 0, 0, ctypes.byref(out))

        try:
            ole.CoCreateInstance(_CLSID_Enumerator, None, 0x17, _IID_Enumerator, ctypes.byref(enum))
            default_device(device)
            device_id = default_id(device)
            _call(device, 3, (_P, _U32, _P, ctypes.POINTER(_P)),
                  _IID_AudioClient, 0x17, None, ctypes.byref(client))
            _call(client, 8, (ctypes.POINTER(_P),), ctypes.byref(fmt_ptr))
            fmt = _WaveFormat.from_address(fmt_ptr.value)
            tag = fmt.tag
            if tag == 0xFFFE:                    # EXTENSIBLE：子格式首 DWORD
                tag = _U32.from_address(fmt_ptr.value + 24).value
            code = {(3, 32): "f", (1, 16): "h", (1, 32): "i"}.get((tag, fmt.bits))
            if code is None:
                raise OSError(f"不支持的混音格式 tag={tag} bits={fmt.bits}")
            channels, rate, align = fmt.channels, fmt.rate, fmt.block_align
            _call(client, 3, (ctypes.c_int, _U32, ctypes.c_longlong, ctypes.c_longlong, _P, _P),
                  0, 0x00020000, 2_000_000, 0, fmt_ptr, None)          # SHARED + LOOPBACK
            _call(client, 14, (_P, ctypes.POINTER(_P)), _IID_CaptureClient, ctypes.byref(capture))
            _call(client, 10, ())
            self.log(f"声音采集已启动：{rate} Hz / {channels} 声道")

            step = max(1, rate // 12000)         # 抽取到约 12 kHz，足够看低频
            scale = {"f": 1.0, "h": 1 / 32768.0, "i": 1 / 2147483648.0}[code]
            alpha = 1.0 - math.exp(-2.0 * math.pi * 150.0 * step / rate)
            lp1 = lp2 = total = low = 0.0
            count = 0
            hop = max(64, rate // step // 50)    # 20 ms 分析一次
            last_data = last_check = time.monotonic()
            was_playing = False
            while not stop.wait(0.01):
                size, got = _U32(), False
                _call(capture, 5, (ctypes.POINTER(_U32),), ctypes.byref(size))
                while size.value:
                    data, frames, flags = _P(), _U32(), _U32()
                    _call(capture, 3, (ctypes.POINTER(_P), ctypes.POINTER(_U32), ctypes.POINTER(_U32), _P, _P),
                          ctypes.byref(data), ctypes.byref(frames), ctypes.byref(flags), None, None)
                    if flags.value & 2:          # AUDCLNT_BUFFERFLAGS_SILENT
                        mono = [0.0] * (frames.value // step)
                    else:
                        mono = array(code, ctypes.string_at(data, frames.value * align))[::channels * step]
                    _call(capture, 4, (_U32,), frames.value)
                    got = True
                    for sample in mono:
                        v = sample * scale
                        lp1 += alpha * (v - lp1)
                        lp2 += alpha * (lp1 - lp2)
                        total += v * v
                        low += lp2 * lp2
                        count += 1
                        if count >= hop:
                            self.level = math.sqrt(total / count)
                            beat = self.detector.feed(time.monotonic(), self.level, math.sqrt(low / count))
                            if beat is not None:
                                self.beats.append(beat)
                            total = low = 0.0
                            count = 0
                    _call(capture, 5, (ctypes.POINTER(_U32),), ctypes.byref(size))
                now = time.monotonic()
                if got:
                    last_data = now
                elif now - last_data > 0.1:      # 环回在完全无声时不给数据包
                    self.level = 0.0
                    self.detector.feed(now, 0.0, 0.0)
                if self.detector.playing != was_playing:
                    was_playing = self.detector.playing
                    self.log("检测到音乐" if was_playing else "音乐停止")
                if now - last_check > 2.0:       # 切换耳机 / 音箱后重新绑定
                    last_check = now
                    current = _P()
                    default_device(current)
                    changed = default_id(current) != device_id
                    _release(current)
                    if changed:
                        return
        finally:
            if client:
                try:
                    _call(client, 11, ())
                except OSError:
                    pass
            if fmt_ptr:
                ole.CoTaskMemFree(fmt_ptr)
            for obj in (capture, client, device, enum):
                _release(obj)


if __name__ == "__main__":
    cap = LoopbackCapture(log=print)
    cap.start()
    try:
        for _ in range(120):
            time.sleep(0.25)
            db = 20 * math.log10(max(cap.level, 1e-6))
            beats = len(cap.beats)
            cap.beats.clear()
            print(f"电平 {db:6.1f} dB  音乐={cap.playing}  节拍={beats}", flush=True)
    finally:
        cap.stop()
