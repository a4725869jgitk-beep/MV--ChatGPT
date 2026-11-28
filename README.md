# WhiteDragon MV Studio

WhiteDragon MV Studio 是一套本機歌曲與 MV 編輯器，用來把音訊、字幕、圖片和影片編排成多軌作品，並離線輸出。

WhiteDragon MV Studio is a local music video editor with multitrack editing, lyric timing, MP4 storyboards, and offline rendering. It runs as a native Qt application.

## 功能與限制

### 素材庫與分鏡

- 匯入圖片、影片及音訊。可把素材加入素材庫後拖到相容軌道，也可直接匯入至時間軸。支援重新命名、刪除、查看素材檔案位置，以及定位到使用該素材的片段。匯入時建立專案素材副本，編輯作用在專案。
- 分鏡支援批次匯入 MP4、定位，以及更換指定鏡的影片。可用各鏡自己的動畫影片，並調整時間軸中的影片片段。
- 常用格式為 PNG／JPEG、MP4／MOV／WebM，以及 WAV／MP3／FLAC／M4A。實際相容性取決於編碼與連續解碼結果。圖片以靜態畫面使用。

### 時間軸、混音與音源分離

- 從時間軸移動或拉伸片段、在游標處分割、刪除。素材可插入、覆蓋、附加到末尾或加入新軌道。支援復原、重做、軌道鎖定、隱藏及靜音。
- 支援音訊、人聲 1、人聲 2、音訊 2 等軌道。可調整片段、音軌及主混音的音量，並記錄手動拍點。桌面監聽預備限 10 分鐘。
- 可選裝 Hybrid Demucs，在本機 CPU 分離人聲與伴奏，並切換原始音訊、分離音軌與專案混音試聽。首次安裝需連線。每次分離限 10 分鐘，結果可能有漏音、殘響或失真。同一份混音裡的個別演唱者需要各自的來源音軌。

### 歌詞、動畫與預覽

- 可在游標處加入歌詞，調整字幕與逐字時間，指定演唱者、字幕位置和樣式。可為位置、旋轉、縮放及透明度加入關鍵影格，並使用工作台提供的頻譜與音訊驅動特效。
- 字幕外觀依本機字型而異，缺字時需要安裝適用的字型。SRT 輸出保留每句的文字及時間。逐字高亮和樣式可透過影片輸出保留。支援的樣式與特效以工作台和渲染器可用項目為準。

### 專案與輸出

- 專案使用 `.wdmv`，支援自動儲存草稿與便攜專案 ZIP。移動專案時請將 `.wdmv` 和同一資料夾下的素材目錄一併移動。
- 影片以 CPU 逐影格離線渲染，可輸出 MP4（H.264／AAC）及 WebM（VP9／Opus）。另可輸出 PNG 畫格、WAV 混音與便攜專案。命令列也能選擇輸出區間及產生 SRT。
- 影片預設 1080p60。影片尺寸須為偶數，長邊最多 3840 像素，總像素最多 3840 × 2160。輸出速度取決於素材、特效和硬體。輸出前請選擇新的成品檔名。輸出進行中可使用「取消輸出」。便攜專案封裝請等候完成再關閉。

## 安裝與使用

### Windows x64 免安裝版

1. 從 GitHub 的 Releases 下載 Windows x64 ZIP，完整解壓縮。
2. 雙擊 `Start-Studio.cmd` 進入空白工作台，拖放素材或從「檔案」開啟專案。首次按下「儲存專案」時可選擇存放位置。
3. 如需本機人聲分離，執行同一資料夾內的 `Enable-Audio-Separation.cmd`。安裝好後重新開啟工作台。

工作台與 `WhiteDragonMVStudio.exe` 使用同一個白龍圖標。桌面捷徑可指向 `Start-Studio.cmd`，並選擇 EXE 作為圖標來源。若直接開 EXE 時視窗閃退，可從同一資料夾執行 `Start-Studio.cmd`。需要診斷時執行 `Start-Diagnostics.cmd`。在 PowerShell 中，用 `.\Start-Studio.cmd` 或 `.\Start-Diagnostics.cmd` 執行。

一般與簡化模式的啟動記錄分別為 `startup.log`、`startup-safe.log`，位於 `%LOCALAPPDATA%\WhiteDragonMVStudio\logs`。工作台將最近使用的專案與輸出資料夾寫入 `%APPDATA%\WhiteDragonMVStudio\settings.ini`，模型及選配套件則放在 `%LOCALAPPDATA%\WhiteDragonMVStudio` 下。

### 從原始碼執行

使用 Python 3.12 以上。請先安裝可在終端機執行的 `ffmpeg` 和 `ffprobe`。輸出 MP4、WebM 分別需具備 libx264 與 libvpx-vp9，WebM 另需 libopus。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install ".[desktop]"
.\.venv\Scripts\python.exe -m wdmv_studio studio
```

FFmpeg 搜尋順序為 `WDMV_TOOLS_DIR`、免安裝版內附工具、`PATH`，最後是 Windows 預設 WinGet 工具捷徑。從原始碼在 Linux 開啟需要相容的 Qt 顯示環境與 PortAudio。此倉庫的二進位發行以 Windows x64 為目標。

命令列可執行 `wdmv --help`。在免安裝版中使用 `.\wdmv.cmd --help`。例如便攜專案可以用 `wdmv unpack mv.zip mv` 解包後開啟 `mv/project.wdmv`。

### 自己打包

在 Windows x64 用具備 pip 的 Python 3.13 執行。打包程式從上游取得並核對嵌入版 Python、Zig、Windows wheels 和 Gyan FFmpeg；下載快取放在 `build/windows-inputs/`。

```powershell
python build_exe.py
```

產物為 `dist/WhiteDragon-MV-Studio-v<版本>-Windows-x64.zip`。可用 `--version v1.0.0` 指定檔名版本。GitHub Actions 會在 `main` 推送或手動執行後打包和驗證啟動。由維護者在 GitHub 網頁以 `v` 開頭的標籤發布 Release 時，工作流程會將驗證後的免安裝 ZIP 附上。此流程需要倉庫允許在 Release 發布後新增附件。發行前請完成 Windows 實機驗收，並依第三方授權說明提供對應原始碼。

## 快捷鍵

| 快捷鍵 | 操作 |
| --- | --- |
| `Ctrl+N`、`Ctrl+O`、`Ctrl+S` | 新增、開啟、儲存專案 |
| `Ctrl+Z`、`Ctrl+Y` | 復原、重做（Windows） |
| `` ` `` | 時間軸聚焦時，在游標處分割片段 |
| `Delete`、`Backspace` | 時間軸聚焦時刪除片段 |
| `Ctrl+Shift+I`、`Ctrl+Shift+O`、`Ctrl+Shift+E` | 素材庫聚焦時插入、覆蓋、附加到末尾 |
| `F2`、`Delete` | 素材庫聚焦時重新命名、刪除素材 |

## 授權

本專案原始碼以 MIT 授權發行。Copyright (c) 2026 shirasu_koyuki。第三方工具、動態函式庫與選配模型的來源和適用條款見 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
