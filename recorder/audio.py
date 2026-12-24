"""音を取る部分。どの音源も 16kHz・モノラル・float32 の塊にして渡す。

- LiveSource: マイク（自分）と、既定の出力装置のループバック（相手。Windows 全体の音）。
  アプリ単位で音を取る部品は未試作なので、Windows 全体の音を使う。
- FileSource: 試し用。wav を実時間で流す。
Mac では、LiveSource と default_output_id を audio_mac.py の物に替える（このファイルの終わり）。
ループバックは、何も鳴っていない間は塊が来ないので、受け取る側（meeting.StreamWorker）が時計に合わせて無音を詰める。
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from typing import Callable

import numpy as np

SR = 16000
Chunk = Callable[[np.ndarray, float], None]  # (16kHz の音, 受け取った時刻 time.time())


class Resampler:
    """塊をまたいで位置をつなぐ、簡単な間引き（平均で低域を通してから線形補間）。"""

    def __init__(self, src_rate: int):
        self.src = src_rate
        self.step = src_rate / SR
        self.pos = 0.0  # 次に取り出す位置（tail の先頭から数えた位置）
        self.tail = np.zeros(0, dtype=np.float32)
        k = max(1, int(round(self.step)))
        self.kernel = np.ones(k, dtype=np.float32) / k if k > 1 else None
        self.raw_hist = np.zeros(max(0, k - 1), dtype=np.float32)

    def __call__(self, x: np.ndarray) -> np.ndarray:
        x = x.astype(np.float32)
        if self.src == SR:
            return x
        if self.kernel is not None:
            xr = np.concatenate([self.raw_hist, x])
            self.raw_hist = xr[len(xr) - len(self.raw_hist):]
            x = np.convolve(xr, self.kernel, mode="valid").astype(np.float32)
        buf = np.concatenate([self.tail, x])
        last = len(buf) - 1
        if last < 1 or self.pos > last:
            self.tail = buf
            return np.zeros(0, dtype=np.float32)
        n_out = int((last - self.pos) // self.step) + 1
        idx = self.pos + np.arange(n_out) * self.step
        out = np.interp(idx, np.arange(len(buf)), buf).astype(np.float32)
        nxt = self.pos + n_out * self.step  # かならず last より先
        self.tail = buf[last:]
        self.pos = nxt - last
        return out


def default_output_id() -> str:
    """いまの Windows の既定の出力装置の ID。出力装置が 1 つも無ければ空。

    PortAudio（pyaudiowpatch）は、初めに読んだ装置の一覧を持ち続けるので、会議の途中で既定が変わっても分からない。
    そのため Windows に直接聞く（Core Audio の IMMDeviceEnumerator.GetDefaultAudioEndpoint）。
    """
    ole32 = ctypes.OleDLL("ole32")  # 失敗の戻り値を OSError にする

    def guid(s: str):
        g = (ctypes.c_byte * 16)()
        ole32.CLSIDFromString(ctypes.c_wchar_p(s), ctypes.byref(g))
        return g

    def method(obj, index: int, *types):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[index])

    try:
        ole32.CoInitializeEx(None, 0)
        inited = True
    except OSError:  # このスレッドが別の形で初期化済み。そのまま使える
        inited = False
    enum, dev, text = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    try:
        ole32.CoCreateInstance(
            ctypes.byref(guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")), None, 23,
            ctypes.byref(guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")), ctypes.byref(enum),
        )
        # 0 = 出力（eRender）、1 = eMultimedia（PortAudio が既定として読むのと同じ役割）
        hr = method(enum, 4, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(enum, 0, 1, ctypes.byref(dev))
        if hr < 0 or not dev.value:
            return ""  # 出力装置が無い
        hr = method(dev, 5, ctypes.POINTER(ctypes.c_void_p))(dev, ctypes.byref(text))
        return ctypes.wstring_at(text.value) if hr >= 0 and text.value else ""
    finally:
        if text.value:
            ctypes.windll.ole32.CoTaskMemFree(text)
        for obj in (dev, enum):
            if obj.value:
                method(obj, 2)(obj)  # Release
        if inited:
            ctypes.windll.ole32.CoUninitialize()


class LiveSource:
    def __init__(self, kind: str, on_chunk: Chunk, device: str = ""):
        assert kind in ("mic", "loopback")
        self.kind = kind
        self.want = device
        self.on_chunk = on_chunk
        self.pa = None
        self.stream = None
        self.device_name = ""

    def start(self) -> None:
        import pyaudiowpatch as pa

        self.pa = pa.PyAudio()
        wasapi = self.pa.get_host_api_info_by_type(pa.paWASAPI)
        if self.kind == "mic":
            dev = self.pa.get_device_info_by_index(wasapi["defaultInputDevice"])
            if self.want:
                for i in range(self.pa.get_device_count()):
                    d = self.pa.get_device_info_by_index(i)
                    if d["hostApi"] == wasapi["index"] and d["maxInputChannels"] > 0 and not d.get("isLoopbackDevice") and self.want in d["name"]:
                        dev = d
                        break
        else:
            want = self.want or self.pa.get_device_info_by_index(wasapi["defaultOutputDevice"])["name"]
            dev = None
            for lb in self.pa.get_loopback_device_info_generator():
                if want in lb["name"]:
                    dev = lb
                    break
            if dev is None:
                raise RuntimeError(f"ループバックの装置が見つからない: {want}")
        self.device_name = dev["name"]
        rate = int(dev["defaultSampleRate"])
        ch = max(1, int(dev["maxInputChannels"]))
        rs = Resampler(rate)

        def cb(in_data, frame_count, time_info, status):
            now = time.time()
            x = np.frombuffer(in_data, dtype=np.int16).astype(np.float32) / 32768.0
            if ch > 1:
                x = x.reshape(-1, ch).mean(axis=1)
            y = rs(x)
            if y.size:
                self.on_chunk(y, now)
            return (None, pa.paContinue)

        self.stream = self.pa.open(
            format=pa.paInt16,
            channels=ch,
            rate=rate,
            input=True,
            input_device_index=dev["index"],
            frames_per_buffer=int(rate * 0.1),
            stream_callback=cb,
        )
        self.stream.start_stream()

    def stop(self) -> None:
        # 抜かれた装置では stop_stream が失敗することがある。それでも close と terminate までは必ず進める
        # （terminate しないと、PortAudio が装置の一覧を読み直さない）
        stream, pa, self.stream, self.pa = self.stream, self.pa, None, None
        try:
            if stream is not None:
                try:
                    stream.stop_stream()
                finally:
                    stream.close()
        finally:
            if pa is not None:
                pa.terminate()


class FileSource:
    """試し用: wav（16kHz・モノラル）を 0.1 秒ずつ実時間で流す。"""

    def __init__(self, path, on_chunk: Chunk, speed: float = 1.0):
        self.path = path
        self.on_chunk = on_chunk
        self.speed = speed
        self.device_name = f"file:{path}"
        self._stop = threading.Event()
        self._th = None

    def start(self) -> None:
        import soundfile as sf

        data, sr = sf.read(str(self.path), dtype="float32", always_2d=True)
        x = data.mean(axis=1)
        if sr != SR:
            x = Resampler(sr)(x)

        def run():
            n = int(SR * 0.1)
            t0 = time.time()
            for i in range(0, len(x), n):
                if self._stop.is_set():
                    return
                due = t0 + (i / SR) / self.speed
                d = due - time.time()
                if d > 0:
                    time.sleep(d)
                self.on_chunk(x[i : i + n], time.time())

        self._th = threading.Thread(target=run, daemon=True)
        self._th.start()

    def stop(self) -> None:
        self._stop.set()


if sys.platform == "darwin":
    from .audio_mac import LiveSource, default_output_id  # noqa: E402,F811
