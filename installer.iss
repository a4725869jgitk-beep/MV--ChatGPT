; UTF-8 with BOM. build_exe.py supplies the version and the packaged app directory.
#define AppName "WhiteDragon MV Studio"
#define AppExe "WhiteDragonMVStudio.exe"

[Setup]
AppId={{7F62149D-36BB-488A-A845-D862978A4E2C}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=shirasu_koyuki
VersionInfoVersion={#AppVersionNumber}
DefaultDirName={localappdata}\Programs\WhiteDragonMVStudio
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
LicenseFile=LICENSE
SetupIconFile=src\wdmv_studio\WhiteDragon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "建立桌面捷徑"; Flags: unchecked

[Files]
Source: "{#SrcDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{cmd}"; Parameters: "/d /c .\Start-Studio.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\app\wdmv_studio\WhiteDragon.ico"
Name: "{group}\解除安裝 {#AppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{cmd}"; Parameters: "/d /c .\Start-Studio.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\app\wdmv_studio\WhiteDragon.ico"; Tasks: desktopicon

[Run]
Filename: "{cmd}"; Parameters: "/d /c .\Start-Studio.cmd"; WorkingDir: "{app}"; Description: "啟動 {#AppName}"; Flags: nowait postinstall skipifsilent
