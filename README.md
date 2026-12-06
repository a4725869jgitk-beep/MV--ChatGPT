# WhiteDragon MV Studio

WhiteDragon MV Studio（白龍 MV 工作台）是一套本機歌曲與 MV 編輯器。把歌曲、圖片、MP4 分鏡和歌詞放進多軌時間軸，就能製作逐字卡拉 OK、角色主題曲或直式短片，再離線輸出成影片。針對混合音檔，也可選裝人聲與伴奏分離。

WhiteDragon MV Studio is a native Qt music video editor with multitrack editing, karaoke timing, MP4 storyboards, optional local vocal separation, and offline rendering.

- [Windows 安裝版與免安裝版（Releases）](https://github.com/a4725869jgitk-beep/MV--ChatGPT/releases)
- [功能操作手冊與套用時機](docs/feature-guide.md)

## 功能與限制

### 素材庫與分鏡

- 匯入圖片、影片及音訊。可把素材加入素材庫後拖到相容軌道，也可直接匯入至時間軸。支援重新命名、刪除、查看素材檔案位置，以及定位到使用該素材的片段。匯入時建立專案素材副本，編輯作用在專案。
- 分鏡支援批次匯入 MP4、定位，以及更換指定鏡的影片。可用各鏡自己的動畫影片，並調整時間軸中的影片片段。
- 常用格式為 PNG／JPEG、MP4／MOV／WebM，以及 WAV／MP3／FLAC／M4A。實際相容性取決於編碼與連續解碼結果。圖片以靜態畫面使用。

### 時間軸、混音與音源分離

- 從時間軸移動或拉伸片段、在游標處分割、刪除。素材可插入、覆蓋、附加到末尾或加入新軌道。可復原、重做及靜音音軌，開啟既有專案時可讀取軌道鎖定與隱藏設定。
- 支援音訊、人聲 1、人聲 2、音訊 2 等軌道。可調整片段、音軌及主混音的音量，並記錄手動拍點。桌面監聽預備限 10 分鐘。
- Windows x64 封包內建 Audio Separator 與 UVR-MDX-NET Voc FT 模型。選取時間軸上的音訊片段，按「分離人聲／伴奏」即可離線處理。完成後會切到伴奏試聽，也可切換原始音訊、人聲、兩軌合聽及專案混音。預設用 CPU，可選 NVIDIA CUDA。每次分離限 10 分鐘，效果依來源而異。

### 歌詞、動畫與預覽

- 可在游標處加入歌詞，調整字幕與逐字時間、位置和樣式。可為位置、旋轉、縮放及透明度加入關鍵影格，並使用工作台提供的頻譜。演唱者與自訂音訊驅動設定可從既有專案載入。
- 字幕外觀依本機字型而異，缺字時需要安裝適用的字型。SRT 輸出保留每句的文字及時間。逐字高亮和樣式可透過影片輸出保留。支援的樣式與特效以工作台和渲染器可用項目為準。

### 特效、樣式與模板

- **特效**。先在時間軸選取畫面片段，再選擇特效並調整強度。可套用、調整或移除特效。頻譜會隨播放的專案音訊變化。
- **樣式**。選擇字幕預設後，可設為專案預設，或套用到一段已選取的字幕。專案預設會用於尚未指定樣式的字幕。
- **模板**。可直接用七種模板建立新專案。模板預設畫布尺寸及字幕樣式，部分附可編輯的特效片段。開始編輯後可匯入自己的素材。

### 專案與輸出

- 專案使用 `.wdmv`，支援自動儲存草稿與便攜專案 ZIP。移動專案時請將 `.wdmv` 和同一資料夾下的素材目錄一併移動。
- 影片以 CPU 逐影格離線渲染，可輸出 MP4（H.264／AAC）及 WebM（VP9／Opus）。另可輸出 PNG 畫格、WAV 混音與便攜專案。命令列也能選擇輸出區間及產生 SRT。
- 影片預設 1080p60。影片尺寸須為偶數，長邊最多 3840 像素，總像素最多 3840 × 2160。輸出速度取決於素材、特效和硬體。輸出前請選擇新的成品檔名。輸出進行中可使用「取消輸出」。便攜專案封裝請等候完成再關閉。

## 安裝與使用

### Windows x64

到 [Releases](https://github.com/a4725869jgitk-beep/MV--ChatGPT/releases) 下載，選擇其中一種。

- **安裝版** `WhiteDragon-MV-Studio-v<版本>-Windows-x64-Setup.exe`。安裝到使用者自己的資料夾，可從開始選單開啟，並可選擇建立桌面捷徑。可在 Windows 的「已安裝的應用程式」解除安裝。
- **免安裝版** `WhiteDragon-MV-Studio-v<版本>-Windows-x64.zip`。完整解壓縮後雙擊 `Start-Studio.cmd`。

覆蓋更新前請先關閉舊版工作台，安裝完成後可從開始選單重新開啟。

進入工作台後可匯入素材、將素材庫的項目拖到時間軸，或從「檔案」開啟專案。首次儲存專案時可選擇存放位置。

人聲分離可直接使用封包內建的 CPU 引擎和模型。已有相容 NVIDIA CUDA 環境時，可從 PowerShell 執行 `.\Enable-Audio-Separation.cmd --gpu`，連線安裝 GPU 元件。重跑無參數的指令可切回內建的 CPU 引擎。

工作台與 `WhiteDragonMVStudio.exe` 使用同一個白龍圖標。桌面捷徑可指向 `Start-Studio.cmd`，並選擇 EXE 作為圖標來源。若直接開 EXE 時視窗閃退，可從同一資料夾執行 `Start-Studio.cmd`。需要診斷時執行 `Start-Diagnostics.cmd`。在 PowerShell 中，用 `.\Start-Studio.cmd` 或 `.\Start-Diagnostics.cmd` 執行。

一般與簡化模式的啟動記錄分別為 `startup.log`、`startup-safe.log`，位於 `%LOCALAPPDATA%\WhiteDragonMVStudio\logs`。工作台將最近使用的專案與輸出資料夾寫入 `%APPDATA%\WhiteDragonMVStudio\settings.ini`，選配的 GPU 元件放在 `%LOCALAPPDATA%\WhiteDragonMVStudio` 下。

### 從原始碼執行

使用 Python 3.12 以上。請先安裝可在終端機執行的 `ffmpeg` 和 `ffprobe`。輸出 MP4、WebM 分別需具備 libx264 與 libvpx-vp9，WebM 另需 libopus。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install ".[desktop]"
.\.venv\Scripts\python.exe -m wdmv_studio studio
```

FFmpeg 搜尋順序為 `WDMV_TOOLS_DIR`、Windows 發行包內附工具、`PATH`，最後是 Windows 預設 WinGet 工具捷徑。從原始碼在 Linux 開啟需要相容的 Qt 顯示環境與 PortAudio。此倉庫的二進位發行以 Windows x64 為目標。

從原始碼使用分離功能可執行 `python -m pip install ".[stems]"`，包含 `audio-separator[cpu]` 和 `audioread`。有相容 NVIDIA CUDA 的虛擬環境可改裝 `".[stems-gpu]"`。首次請下載指定的 ONNX 權重，在工作台選取該檔，或在 `wdmv stems` 指定 `--weights`。 [UVR-MDX-NET Voc FT 模型](https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/UVR-MDX-NET-Voc_FT.onnx)

命令列可執行 `wdmv --help`。在免安裝版中使用 `.\wdmv.cmd --help`。例如便攜專案可以用 `wdmv unpack mv.zip mv` 解包後開啟 `mv/project.wdmv`。

### 自己打包

在 Windows x64 用具備 pip 的 Python 3.13 執行。打包程式從上游取得並核對嵌入版 Python、Zig、Windows wheels、Gyan FFmpeg 和分離模型。下載快取放在 `build/windows-inputs/`。

```powershell
python build_exe.py
```

產物位於 `dist/`。裝有 Inno Setup 6 時，使用 `python build_exe.py --installer` 同時產生安裝版和免安裝版。兩種封包使用同一份程式目錄。可加上 `--version v1.0.0` 指定版本。

GitHub Actions 會在推送 `main`、開立合併至 `main` 的 PR 或手動執行時打包兩種驗收包。正式發布時，維護者可從 [新增 Release](https://github.com/a4725869jgitk-beep/MV--ChatGPT/releases/new) 選擇 `main` 並建立以 `v` 開頭的版本標籤。按下 Publish release 後，工作流程會把驗證過的 Setup.exe 和 ZIP 附到同一筆 Release。此流程需要倉庫允許在 Release 發布後新增附件。發布前請完成 Windows 實機驗收，並依第三方授權說明提供對應原始碼。

## 快捷鍵

| 快捷鍵 | 操作 |
| --- | --- |
| `Ctrl+N`、`Ctrl+O`、`Ctrl+S` | 新增、開啟、儲存專案 |
| `Ctrl+Z`、`Ctrl+Y` | 復原、重做（Windows） |
| `` ` `` | 時間軸聚焦時，在游標處分割片段 |
| `Delete`、`Backspace` | 時間軸聚焦時刪除片段 |
| `Ctrl+Shift+I`、`Ctrl+Shift+O`、`Ctrl+Shift+E` | 對素材庫所選項目執行插入、覆蓋、附加到末尾 |
| `F2`、`Delete` | 素材庫聚焦時重新命名、刪除素材 |

## 授權

本專案原始碼以 MIT 授權發行。Copyright (c) 2026 shirasu_koyuki。第三方工具、動態函式庫與模型的來源和適用條款見 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
