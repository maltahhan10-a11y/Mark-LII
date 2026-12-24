; Installs for the current user, so it needs no administrator and Jarvis may
; write next to itself (settings, memory, its own updates).
[Setup]
AppId={{6E0B7B0C-7C1E-4C53-9C55-0D3E5A5B52A1}
AppName=Jarvis
AppVersion=52.0
AppPublisher=Mark LII
DefaultDirName={localappdata}\Programs\Jarvis
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
OutputBaseFilename=Jarvis-Setup
SetupIconFile=..\..\config\jarvis.ico
UninstallDisplayIcon={app}\runtime\Jarvis.exe
UninstallDisplayName=Jarvis
Compression=lzma2/fast
SolidCompression=yes
LZMANumBlockThreads=4
WizardStyle=modern
CloseApplications=force
; Never restart the computer, not even in a silent install, which would not ask.
AlwaysRestart=no
RestartIfNeededByRun=no

[Tasks]
Name: desktop; Description: "Put Jarvis on the desktop"
Name: autostart; Description: "Start Jarvis when I sign in"; Flags: unchecked

[InstallDelete]
; An update brings its own packages; leftovers of the old ones would mix with them.
Type: filesandordirs; Name: "{app}\runtime"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Jarvis"; Filename: "{app}\runtime\Jarvis.exe"; WorkingDir: "{app}"; AppUserModelID: "MarkLII.Jarvis"
Name: "{autodesktop}\Jarvis"; Filename: "{app}\runtime\Jarvis.exe"; WorkingDir: "{app}"; AppUserModelID: "MarkLII.Jarvis"; Tasks: desktop

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "JARVIS_AI"; ValueData: """{app}\runtime\Jarvis.exe"""; Tasks: autostart
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "JARVIS_AI"; Flags: uninsdeletevalue dontcreatekey; ValueType: none

[Run]
Filename: "{app}\runtime\python.exe"; Parameters: "-m playwright install chromium"; StatusMsg: "Downloading the browser Jarvis drives..."; Flags: runhidden; Check: not Quick
Filename: "{app}\runtime\Jarvis.exe"; Description: "Start Jarvis"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\runtime"

[Code]
function Quick: Boolean;
begin
  Result := ExpandConstant('{param:NOBROWSER|0}') = '1';
end;

procedure StopJarvis;
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM Jarvis.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopJarvis;
  Result := '';
end;

function InitializeUninstall: Boolean;
begin
  StopJarvis;
  Result := True;
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if Step = usPostUninstall then
    if DirExists(ExpandConstant('{app}')) then
      if SuppressibleMsgBox('Also delete Jarvis''s settings, memory, saved face and voice on this PC? This cannot be undone.',
                            mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
        DelTree(ExpandConstant('{app}'), True, True, True);
end;
