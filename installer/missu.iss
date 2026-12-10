#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
[Setup]
AppId={{6F3B8A52-4C1E-4D9B-9C2A-5D7E10A00001}
AppName=Missu
AppVersion={#AppVersion}
AppPublisher=Missu AI
DefaultDirName={autopf}\Missu
DefaultGroupName=Missu
OutputDir=Output
OutputBaseFilename=MissuSetup
SetupIconFile=..\assets\missu.ico
UninstallDisplayIcon={app}\Missu.exe
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Desktop shortcut"; Flags: checkedonce
Name: "minishortcut"; Description: "Desktop shortcut: Missu Mini (side popup)"; Flags: checkedonce
Name: "autostart"; Description: "Start Missu mini popup with Windows"; Flags: unchecked

[Files]
Source: "..\dist\Missu\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion createallsubdirs

[Icons]
Name: "{group}\Missu"; Filename: "{app}\Missu.exe"
Name: "{group}\Missu Mini"; Filename: "{app}\Missu.exe"; Parameters: "--mini"
Name: "{autodesktop}\Missu"; Filename: "{app}\Missu.exe"; Tasks: desktopicon
Name: "{autodesktop}\Missu Mini"; Filename: "{app}\Missu.exe"; Parameters: "--mini"; Tasks: minishortcut

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "MissuMini"; ValueData: """{app}\Missu.exe"" --mini"; Tasks: autostart; Flags: uninsdeletevalue

[Run]
Filename: "{tmp}\MicrosoftEdgeWebview2Setup.exe"; Parameters: "/silent /install"; StatusMsg: "Installing WebView2 runtime..."; Flags: waituntilterminated skipifdoesntexist; Check: NeedsWebView2
Filename: "{app}\Missu.exe"; Description: "Launch Missu (first run downloads engine + model)"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; user data (%LOCALAPPDATA%\MissuAI: memories, model) is kept on uninstall on purpose

[Code]
var DownloadPage: TDownloadWizardPage;

function NeedsWebView2: Boolean;
var v: String;
begin
  Result := not (
    (RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', v) and (v <> '') and (v <> '0.0.0.0')) or
    (RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', v) and (v <> '') and (v <> '0.0.0.0')));
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage(SetupMessage(msgWizardPreparing), SetupMessage(msgPreparingDesc), nil);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpReady) and NeedsWebView2 then begin
    DownloadPage.Clear;
    DownloadPage.Add('https://go.microsoft.com/fwlink/p/?LinkId=2124703', 'MicrosoftEdgeWebview2Setup.exe', '');
    DownloadPage.Show;
    try
      try
        DownloadPage.Download;
      except
        SuppressibleMsgBox('WebView2 download failed (' + GetExceptionMessage + '). Missu will open in your browser instead.', mbError, MB_OK, IDOK);
      end;
    finally
      DownloadPage.Hide;
    end;
  end;
end;
