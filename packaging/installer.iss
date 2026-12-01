; Dikompilasi oleh build.py:  ISCC /DMyAppVersion=1.0.0 packaging\installer.iss
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#define MyAppName "Label Printer System"
#define MyAppExe "LabelCartoning.exe"

[Setup]
; AppId JANGAN PERNAH diubah: inilah yang membuat versi baru menimpa versi lama (upgrade), bukan terpasang ganda.
AppId={{CC520B19-DFE4-4209-A016-201425D1BCCC}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=PT Anda
DefaultDirName={autopf}\LabelCartoning
DefaultGroupName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExe}
OutputDir=..\release
OutputBaseFilename=LabelCartoning-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Dirs]
; Folder data (database, log, cadangan) di luar folder program, boleh ditulis semua pengguna.
; TIDAK ada di [UninstallDelete] dan tidak disentuh upgrade -> data aman.
Name: "{commonappdata}\LabelCartoning"; Permissions: users-modify

[Files]
Source: "..\dist\LabelCartoning\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Tasks]
Name: "desktopicon"; Description: "Buat pintasan di desktop"; GroupDescription: "Pintasan:"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "Jalankan {#MyAppName}"; Flags: nowait postinstall skipifsilent
