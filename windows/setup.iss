[Setup]
AppId=ImageGopher
AppName=ImageGopher
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\ImageGopher
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\ImageGopher.exe
SetupIconFile=..\assets\ImageGopher-mascot.ico
OutputDir=..\dist
OutputBaseFilename=ImageGopher-{#AppVersion}-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UsePreviousTasks=no

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked
Name: "startmenuicon"; Description: "Create a &Start menu shortcut"; Flags: unchecked

[Files]
Source: "..\dist\ImageGopher\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\ImageGopher"; Filename: "{app}\ImageGopher.exe"; AppUserModelID: "ImageGopher"; Tasks: startmenuicon
Name: "{autodesktop}\ImageGopher"; Filename: "{app}\ImageGopher.exe"; AppUserModelID: "ImageGopher"; Tasks: desktopicon

[Run]
Filename: "{app}\ImageGopher.exe"; Description: "Launch ImageGopher"; Flags: nowait postinstall skipifsilent
