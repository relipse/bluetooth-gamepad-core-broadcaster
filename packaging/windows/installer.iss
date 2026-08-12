; Inno Setup script for the Windows receiver.
;
;   iscc packaging\windows\installer.iss
;
; Expects dist\btgc-receiver.exe to already exist (build it with
; `pyinstaller packaging\receiver.spec` first). CI does both in one job.

#define AppName "Bluetooth Gamepad Core Broadcaster"
#define AppShort "BTGC Receiver"
#define AppVersion "1.0.0"
#define AppPublisher "James Kinsman"
#define ExeName "btgc-receiver.exe"

[Setup]
AppId={{9F2C41A8-7D3E-4B16-A8C5-2E7B94D10F33}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppShort}
DefaultGroupName={#AppShort}
OutputDir=..\..\dist
OutputBaseFilename=BTGCReceiver-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; The firewall rule needs elevation; without it the receiver installs fine and
; then is never discovered, which is the single most confusing failure mode.
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
LicenseFile=
UninstallDisplayIcon={app}\{#ExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "startupicon"; Description: "Start the receiver when I sign in"; \
    GroupDescription: "Startup"; Flags: unchecked
Name: "firewall"; Description: "Allow through Windows Firewall on private networks (recommended)"; \
    GroupDescription: "Network"

[Files]
Source: "..\..\dist\{#ExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\README.md"; DestDir: "{app}"; DestName: "README.txt"; Flags: ignoreversion
Source: "..\..\PROTOCOL.md"; DestDir: "{app}"; DestName: "PROTOCOL.txt"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppShort}"; Filename: "{app}\{#ExeName}"
Name: "{group}\Uninstall {#AppShort}"; Filename: "{uninstallexe}"
Name: "{userstartup}\{#AppShort}"; Filename: "{app}\{#ExeName}"; Tasks: startupicon

[Run]
; Scoped to private networks only. A gamepad receiver has no business being
; reachable from a public one.
Filename: "netsh"; \
    Parameters: "advfirewall firewall add rule name=""{#AppShort}"" dir=in action=allow program=""{app}\{#ExeName}"" enable=yes profile=private protocol=udp"; \
    Flags: runhidden; Tasks: firewall; StatusMsg: "Adding firewall rule..."
Filename: "{app}\{#ExeName}"; Description: "Start {#AppShort} now"; \
    Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "netsh"; \
    Parameters: "advfirewall firewall delete rule name=""{#AppShort}"""; \
    Flags: runhidden; RunOnceId: "DelFirewallRule"

[Code]
// ViGEmBus is what turns packets into a gamepad Windows actually believes in.
// vgamepad bundles the client DLL but not the driver, so warn rather than fail
// silently at first launch.
function InitializeSetup(): Boolean;
var
  Names: TArrayOfString;
  Found: Boolean;
begin
  Found := RegGetSubkeyNames(HKLM, 'SYSTEM\CurrentControlSet\Services\ViGEmBus', Names)
           or RegKeyExists(HKLM, 'SYSTEM\CurrentControlSet\Services\ViGEmBus');
  if not Found then
    MsgBox('ViGEmBus was not detected.'#13#10#13#10 +
           'The receiver needs it to create the virtual gamepad. Install it from'#13#10 +
           'https://github.com/nefarius/ViGEmBus/releases, then run this setup again'#13#10 +
           'or simply continue and install ViGEmBus afterwards.',
           mbInformation, MB_OK);
  Result := True;
end;
