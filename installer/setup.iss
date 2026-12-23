; Makes JARVIS-Setup-<version>.exe from dist\JARVIS. It installs for one Windows account, so no administrator rights are needed.
; Settings and memories are in %APPDATA%\JARVIS. Nothing here touches them, not even uninstalling.
#ifndef AppVersion
  #define AppVersion Trim(FileRead(FileOpen(AddBackslash(SourcePath) + "..\version.txt")))
#endif
#ifndef AppFiles
  #define AppFiles "..\dist\JARVIS"
#endif
#define Kept "{localappdata}\JARVIS\installers"

[Setup]
AppId={{6E1F6B52-7C0B-4B0E-9C53-3B5B7D1A7E70}
AppName=JARVIS
AppVersion={#AppVersion}
AppVerName=JARVIS {#AppVersion}
AppPublisher=Grigtig
AppPublisherURL=https://github.com/Grigtig/jarvis-downloads
VersionInfoVersion={#AppVersion}
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\JARVIS
DisableDirPage=yes
DisableProgramGroupPage=yes
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; jarvis_single.py holds this while JARVIS runs
AppMutex=JARVIS-Desktop-Assistant
CloseApplications=force
RestartApplications=no
SetupIconFile=..\Jarvis.ico
UninstallDisplayIcon={app}\Jarvis.exe
WizardStyle=modern
OutputDir=..\dist
OutputBaseFilename=JARVIS-Setup-{#AppVersion}
#ifdef Quick
Compression=zip/1
#else
Compression=lzma2/max
SolidCompression=yes
#endif

[Tasks]
Name: desktop; Description: "Add JARVIS to the desktop"

[InstallDelete]
; files that a newer version no longer has
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#AppFiles}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
; jarvis_update.py goes back to this copy if the next version won't open
Source: "{srcexe}"; DestDir: "{#Kept}"; DestName: "JARVIS-Setup-{#AppVersion}.exe"; Flags: external ignoreversion; Check: NotTheKeptCopy

[Icons]
Name: "{userprograms}\JARVIS"; Filename: "{app}\Jarvis.exe"
Name: "{userdesktop}\JARVIS"; Filename: "{app}\Jarvis.exe"; Tasks: desktop

[Registry]
; JARVIS adds this itself when "Start with Windows" is on
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "JARVIS"; Flags: uninsdeletevalue dontcreatekey

[Run]
Filename: "{app}\Jarvis.exe"; Description: "Open JARVIS"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{#Kept}"
Type: filesandordirs; Name: "{localappdata}\JARVIS\updates"
Type: dirifempty; Name: "{localappdata}\JARVIS"

[Code]
function NotTheKeptCopy: Boolean;
begin
  Result := CompareText(ExpandConstant('{srcexe}'), ExpandConstant('{#Kept}\JARVIS-Setup-{#AppVersion}.exe')) <> 0;
end;
