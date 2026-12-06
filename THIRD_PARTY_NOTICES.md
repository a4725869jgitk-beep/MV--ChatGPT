# 第三方元件與授權

本專案的 MIT 授權適用於 WhiteDragon MV Studio 的原始碼。Windows 安裝版和免安裝版保留第三方元件的個別授權與通知。實際應用程式輸入版本與 SHA-256 由 `build_exe.py` 鎖定，成品中的 `Build-Info.json` 會記錄同一份資料。

## Windows 發行包

| 元件 | 版本與授權 | 原始碼或上游通知 |
| --- | --- | --- |
| CPython | 3.13.12 x64 embeddable，PSF License 及隨附授權 | [Python 發行與原始碼](https://www.python.org/downloads/release/python-31312/)，完整通知在 `runtime/LICENSE.txt` |
| Qt、PySide6-Essentials、Shiboken6 | 6.8.3，適用版本的 LGPLv3 選項及隨附第三方通知 | [Qt 6.8.3 原始碼](https://download.qt.io/archive/qt/6.8/6.8.3/single/qt-everywhere-src-6.8.3.tar.xz)、[Qt for Python 6.8.3 原始碼](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.8.3-src/pyside-setup-everywhere-src-6.8.3.tar.xz)、[Qt for Python 授權](https://doc.qt.io/qtforpython-6/licenses.html) |
| NumPy | 2.3.5，BSD-3-Clause 及 wheel 隨附的第三方通知 | [v2.3.5](https://github.com/numpy/numpy/tree/v2.3.5) |
| Pillow | 12.0.0，MIT-CMU 及 wheel 隨附的第三方通知 | [12.0.0](https://github.com/python-pillow/Pillow/tree/12.0.0) |
| python-sounddevice、PortAudio | 0.5.3 wheel，MIT。PortAudio 依該 wheel 的隨附通知，免安裝包使用一般 Windows DLL | [python-sounddevice 0.5.3](https://pypi.org/project/sounddevice/0.5.3/)、[PortAudio](https://www.portaudio.com/)，wheel 通知在 `runtime/Lib/site-packages/_sounddevice_data` |
| CFFI | 2.0.0，MIT | [2.0.0](https://pypi.org/project/cffi/2.0.0/) |
| pycparser | 2.23，BSD-3-Clause | [2.23](https://pypi.org/project/pycparser/2.23/) |
| pip | 26.0.1，MIT 及內附套件的個別授權 | [26.0.1](https://pypi.org/project/pip/26.0.1/) |
| FFmpeg、ffprobe | Gyan 9.0.2 essentials、Windows x64，整個組建採 GPLv3 | [Gyan 發行](https://github.com/GyanD/codexffmpeg/releases/tag/9.0.2)、[該發行所指的 FFmpeg 原始碼提交](https://github.com/FFmpeg/FFmpeg/commit/946fcce07b) |

Qt 動態函式庫和 Python 套件分開存放於 `runtime/Lib/site-packages`。使用者可替換成相容的修改版本，並依 LGPL 條款為除錯這類修改進行逆向工程。GPLv3 與 LGPLv3 的完整授權文字在 `licenses/`。Windows C 執行階段檔案隨上游 wheel 或嵌入版 Python 原樣取得，適用條款見各自上游發行通知。

### FFmpeg 組建

- 檔名為 `ffmpeg-9.0.2-essentials_build.zip`，SHA-256 為 `60f467265b1e312373dbcd92200c2618a74850f98d3d078e94296bb3fa2047ba`。
- 組建含 libx264、libx265 等 GPL 選項。各個函式庫保留自己的適用授權，例如 libass 的 [ISC 授權](https://github.com/libass/libass/blob/master/COPYING)。原版 `ffmpeg.exe`、`ffprobe.exe` 以獨立程序執行。原發行的授權與建置說明收錄在 `licenses/FFmpeg/LICENSE.txt` 和 `licenses/FFmpeg/BUILD_README.txt`。
- 發行安裝版或免安裝 ZIP 時，請在同一 Release 提供能取得該組建完整對應原始碼的方式，涵蓋適用的連結函式庫、修改與建置腳本。上表的提交定位 FFmpeg 主程式。完整對應原始碼與下載方式需依該組建的實際內容核對。詳見 [GPLv3 第 1、6 節](https://www.gnu.org/licenses/gpl-3.0.html)。

### 人聲分離

- Windows 封包在 `app/stem-runtime/cpu` 內附 Audio Separator 0.49.1、audioread 3.1.0、ONNX Runtime 1.23.2、PyTorch 2.9.1+cpu 和 TorchVision 0.24.1+cpu。各依賴在 `packaging/windows/stem-requirements*.txt` 鎖定版本及 SHA-256，授權通知隨 wheel 保留。NVIDIA CUDA 元件由 `Enable-Audio-Separation.cmd --gpu` 選配安裝。[Audio Separator](https://pypi.org/project/audio-separator/0.49.1/) · [audioread](https://pypi.org/project/audioread/3.1.0/) · [ONNX Runtime](https://github.com/microsoft/onnxruntime/tree/v1.23.2) · [PyTorch](https://github.com/pytorch/pytorch/tree/v2.9.1) · [TorchVision](https://github.com/pytorch/vision/tree/v0.24.1)
- 內附的 UVR-MDX-NET Voc FT 權重與參數由 Ultimate Vocal Remover（UVR）及其開發者提供。依 UVR 的 MIT 授權說明保留 Anjok07、Aufr33 的署名與 `licenses/UVR-MIT.txt`。模型檔名及 SHA-256 記於 `Build-Info.json`。[UVR 模型使用說明](https://github.com/Anjok07/ultimatevocalremovergui#credits) · [權重](https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/UVR-MDX-NET-Voc_FT.onnx) · [模型參數](https://github.com/TRvlvr/application_data/tree/main/mdx_model_data)
- SoundFile 0.14.0 內附 LGPL-2.1-or-later 的 libsndfile 1.2.2。動態函式庫位於 `app/stem-runtime/cpu/_soundfile_data`，可單獨換成相容版本並依 LGPL 條款為除錯這類修改進行逆向工程。完整授權隨同 DLL 收錄在 `_soundfile_data/COPYING`，連結的第三方元件與來源見 wheel 的 `licensing/license_notes.md`。[SoundFile](https://github.com/bastibe/python-soundfile/tree/0.14.0) · [libsndfile](https://github.com/libsndfile/libsndfile/tree/1.2.2)
- samplerate 0.1.0 wheel 內附 libsamplerate 0.1.9，Python 套件的 MIT 授權及動態函式庫的 BSD-2-Clause 授權收錄在 `licenses/Samplerate.txt`。[samplerate](https://pypi.org/project/samplerate/0.1.0/) · [libsamplerate](https://github.com/libsndfile/libsamplerate/tree/0.1.9)

## 建置工具

- `build_exe.py` 使用 [Zig 0.14.1](https://ziglang.org/download/#release-0.14.1) 編譯 Windows 啟動器。Zig 是建置工具，編譯器本體不進入發行 ZIP。Python 原始碼安裝使用 setuptools，套件的宣告列於 `pyproject.toml`。
- Windows 安裝檔使用 [Inno Setup 6](https://jrsoftware.org/isinfo.php) 及其標準安裝引擎。授權與對應版本的原始碼見 [上游原始碼倉庫](https://github.com/jrsoftware/issrc)。
