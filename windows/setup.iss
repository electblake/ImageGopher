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

[Files]
Source: "..\dist\ImageGopher\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\ImageGopher"; Filename: "{app}\ImageGopher.exe"; AppUserModelID: "ImageGopher"
Name: "{autodesktop}\ImageGopher"; Filename: "{app}\ImageGopher.exe"; AppUserModelID: "ImageGopher"

[Run]
Filename: "{app}\ImageGopher.exe"; Description: "Launch ImageGopher"; Flags: nowait postinstall skipifsilent
