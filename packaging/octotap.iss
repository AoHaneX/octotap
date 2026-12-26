; Inno Setup script for the Windows installer of OctoTap.
; Built by scripts/build_windows.ps1, which passes AppVersion, OutputBaseName, SourceDir, OutputDir and IconFile.
; Saved as UTF-8 with BOM so that Inno Setup reads the French messages correctly.

#ifndef AppVersion
  #error AppVersion must be defined: run scripts/build_windows.ps1
#endif
#ifndef OutputBaseName
  #error OutputBaseName must be defined: run scripts/build_windows.ps1
#endif

#define AppName "OctoTap"
#define AppExe "OctoTap.exe"

[Setup]
; Never change AppId: Windows uses it to recognise updates and the uninstaller.
AppId={{8F218C98-A9A5-4202-998B-9B01AF2240D9}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=AoHane
AppPublisherURL=https://github.com/AoHaneX/octotap
AppSupportURL=https://github.com/AoHaneX/octotap/issues
AppUpdatesURL=https://github.com/AoHaneX/octotap/releases
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\OctoTap
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Installs for the current user without administrator rights; an administrator can choose all users.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
LicenseFile=..\LICENSE
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBaseName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; OctoTap lives in the notification area: close it (releasing any held input) before updating or uninstalling.
CloseApplications=yes

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
french.RemoveUserData=Supprimer aussi vos réglages, profils, macros, planifications et historique OctoTap ?%n%nChoisissez « Non » pour les conserver en vue d'une réinstallation.
english.RemoveUserData=Also remove your OctoTap settings, profiles, macros, schedules and history?%n%nChoose "No" to keep them for a later reinstallation.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Remove the runtime of a previous version so that no outdated library is left behind.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "BlueShrimp.OctoTap"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "BlueShrimp.OctoTap"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Code]
// Same location as octotap.store.data_directory().
const
  DataFolder = '{localappdata}\BlueShrimp\OctoTap';

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Folder: String;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;
  // Personal data is kept unless the user explicitly asks otherwise; silent uninstalls always keep it.
  if UninstallSilent then
    Exit;
  if MsgBox(CustomMessage('RemoveUserData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) <> IDYES then
    Exit;
  Folder := ExpandConstant(DataFolder);
  DelTree(Folder, True, True, True);
  RemoveDir(ExtractFileDir(Folder));
end;
