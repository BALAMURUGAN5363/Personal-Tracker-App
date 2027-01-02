; Inno Setup 6 script. Made by: python scripts/build_windows.py --installer
;
; The program goes to Program Files. Everything the user records stays in
; %LOCALAPPDATA%\PersonalPulse, which the app makes on its first start. This script never
; touches that folder: an update keeps it, and so does uninstalling.

#ifndef AppName
  #define AppName "PersonalPulse"
#endif
#ifndef AppVersion
  #error Run scripts/build_windows.py --installer, which passes the version.
#endif
#ifndef AppMutex
  #define AppMutex "PersonalPulseIsRunning"
#endif
#ifndef ProgramDir
  #define ProgramDir "..\dist\PersonalPulse"
#endif
#ifndef IconFile
  #define IconFile "..\app\ui\assets\personal_pulse.ico"
#endif

[Setup]
; Never change AppId, or an update would install a second copy.
AppId={{6E0B5C52-3B0E-4C57-9D0A-5B8B1F2C7A41}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; The oldest Windows 10 that Qt 6 runs on.
MinVersion=10.0.17763
; Asks the user to close the app first, so that no file is in use.
AppMutex={#AppMutex}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppName}.exe
UninstallDisplayName={#AppName}
OutputBaseFilename={#AppName}-{#AppVersion}-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
ConfirmUninstall=Remove %1 from this computer?%n%nWhat you recorded, your backups and your reports are kept in the PersonalPulse folder of your Local AppData.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Libraries left over from an earlier version could be loaded by mistake.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#ProgramDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppName}.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppName}.exe"; Tasks: desktopicon

[Run]
; As the user and not as the administrator, so that the data goes to the right profile.
Filename: "{app}\{#AppName}.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent runasoriginaluser
