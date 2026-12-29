; Inno Setup script for the decode-rust-gui Windows installer.
; Installs the launcher's folder bundle: decode-rust-gui.exe with _internal beside it.
; Build: iscc /DAppVersion=4.2.0 /DArch=x86_64 /DSourceDir=%CD%\dist\decode-rust-gui /DOutDir=%CD% resources\windows\decode-rust-gui.iss
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Arch
  #define Arch "x86_64"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\decode-rust-gui"
#endif
#ifndef OutDir
  #define OutDir "."
#endif

[Setup]
AppId={{6C1B7A52-3D8E-4F0B-9B55-DEC0DE5A11E0}
AppName=decode-rust-gui
AppVersion={#AppVersion}
AppPublisher=harrypm
AppPublisherURL=https://github.com/harrypm/tape-decode-rust-gui
AppSupportURL=https://github.com/harrypm/tape-decode-rust-gui/issues
AppUpdatesURL=https://github.com/harrypm/tape-decode-rust-gui/releases
DefaultDirName={autopf}\decode-rust-gui
DefaultGroupName=decode-rust-gui
UninstallDisplayIcon={app}\decode-rust-gui.exe
LicenseFile=..\..\COPYING
OutputDir={#OutDir}
OutputBaseFilename=decode-rust-gui-windows_{#AppVersion}_{#Arch}_setup
SetupIconFile=..\icon\tape-decode-rust.ico
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
WizardStyle=modern
#if Arch == "arm64"
ArchitecturesAllowed=arm64
ArchitecturesInstallIn64BitMode=arm64
#else
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#endif

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked

[InstallDelete]
; Files of the installed version that this one no longer has.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\decode-rust-gui"; Filename: "{app}\decode-rust-gui.exe"
Name: "{group}\Uninstall decode-rust-gui"; Filename: "{uninstallexe}"
Name: "{autodesktop}\decode-rust-gui"; Filename: "{app}\decode-rust-gui.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\decode-rust-gui.exe"; Description: "Launch decode-rust-gui"; Flags: nowait postinstall skipifsilent
