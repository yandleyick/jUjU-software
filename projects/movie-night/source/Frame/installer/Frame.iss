; Build through scripts/Build.ps1. It supplies the pinned release manifest.
#include ManifestInclude

[Setup]
AppId={{DDC01062-5ABC-48E2-A569-39C4C62BFCDF}
AppName=Frame
AppVersion={#FrameVersion}
AppPublisher=^jUjU software
#ifdef FrameSigning
SignTool=FrameRelease
SignedUninstaller=yes
#endif
VersionInfoVersion={#FrameVersion}.0
DefaultDirName={localappdata}\Programs\Frame
DisableProgramGroupPage=yes
DisableDirPage=no
AllowNoIcons=yes
PrivilegesRequired=lowest
MinVersion=10.0.22000
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
OutputDir={#OutputDirectory}
OutputBaseFilename=Frame-Setup-{#FrameVersion}
SetupIconFile=..\src\Frame.App\Assets\Frame.ico
UninstallDisplayIcon={app}\Frame.exe
WizardStyle=modern
Compression=lzma2/fast
SolidCompression=yes
CloseApplications=no
RestartApplications=no
Uninstallable=not PortableExtraction
CreateUninstallRegKey=not PortableExtraction
UsePreviousAppDir=no
InfoBeforeFile=BeforeInstall.txt

[Files]
Source: "{#PublishDirectory}\*"; DestDir: "{app}"; Excludes: "qbittorrent.exe,libmpv-2.dll,qt.conf,*.pdb"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceZip}"; DestDir: "{app}\source"; Flags: ignoreversion
Source: "{#BootstrapPath}"; DestName: "MicrosoftEdgeWebview2Setup.exe"; Flags: dontcopy
Source: "{tmp}\components\qbittorrent.exe"; DestDir: "{app}\native\qbittorrent"; ExternalSize: 46916608; Flags: external ignoreversion
Source: "{tmp}\components\qt.conf"; DestDir: "{app}\native\qbittorrent"; ExternalSize: 84; Flags: external ignoreversion
Source: "{tmp}\components\libmpv-2.dll"; DestDir: "{app}\native\mpv"; ExternalSize: 121789952; Flags: external ignoreversion

[Icons]
Name: "{userprograms}\Frame"; Filename: "{app}\Frame.exe"; Check: not PortableExtraction

[Code]
var
  DownloadPage: TDownloadWizardPage;

function PortableExtraction: Boolean;
begin
  Result := ExpandConstant('{param:PORTABLE|0}') = '1';
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage('Getting Frame ready',
    'Keep your internet connection on while setup downloads the components.', nil);
  DownloadPage.ShowBaseNameInsteadOfUrl := True;
end;

procedure VerifyFile(const Path, Expected: String);
begin
  if not FileExists(Path) or (CompareText(GetSHA256OfFile(Path), Expected) <> 0) then
    RaiseException('The integrity check failed for ' + ExtractFileName(Path) + '.');
end;

procedure RunTool(const FileName, Arguments, Directory: String);
var
  Code: Integer;
begin
  if not Exec(FileName, Arguments, Directory, SW_HIDE, ewWaitUntilTerminated, Code) then
    RaiseException('Could not start ' + ExtractFileName(FileName) + '. ' + SysErrorMessage(Code));
  if Code <> 0 then
    RaiseException(Format('%s exited with code %d.', [ExtractFileName(FileName), Code]));
end;

function WebViewInstalled: Boolean;
var
  V: String;
  Key: String;
begin
  Key := 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  Result := RegQueryStringValue(HKLM32, Key, 'pv', V) and (V <> '') and (V <> '0.0.0.0');
  if not Result then
    Result := RegQueryStringValue(HKCU32, Key, 'pv', V) and (V <> '') and (V <> '0.0.0.0');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Tmp, Target, Tool, RuntimeInstaller: String;
begin
  Result := '';
  Tmp := ExpandConstant('{tmp}');
  Target := Tmp + '\components';
  Tool := Target + '\7z.exe';
  DownloadPage.Clear;
  DownloadPage.Add('{#DecoderUrl}', '{#DecoderFile}', '{#DecoderHash}');
  DownloadPage.Add('{#QbitUrl}', '{#QbitFile}', '{#QbitHash}');
  DownloadPage.Add('{#MpvUrl}', '{#MpvFile}', '{#MpvHash}');
  DownloadPage.Show;
  try
    try
      DownloadPage.Download;
      if not ForceDirectories(Target) then RaiseException('Could not prepare the temporary directory.');
      RunTool(ExpandConstant('{sys}\tar.exe'), '-xf "' + Tmp + '\{#DecoderFile}" -C "' + Target + '" 7z.exe 7z.dll', Target);
      VerifyFile(Tool, '{#DecoderOutputHash}');
      VerifyFile(Target + '\7z.dll', '{#DecoderLibraryHash}');
      RunTool(Tool, 'x -y -bso0 "-o' + Target + '" "' + Tmp + '\{#QbitFile}" qbittorrent.exe qt.conf', Target);
      RunTool(Tool, 'x -y -bso0 "-o' + Target + '" "' + Tmp + '\{#MpvFile}" libmpv-2.dll', Target);
      VerifyFile(Target + '\qbittorrent.exe', '{#QbitOutputHash}');
      VerifyFile(Target + '\qt.conf', '{#QbitConfigHash}');
      VerifyFile(Target + '\libmpv-2.dll', '{#MpvOutputHash}');
      if not WebViewInstalled then begin
        if PortableExtraction then
          RaiseException('Install Microsoft Edge WebView2 Runtime before using portable mode on this computer.');
        ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe');
        RuntimeInstaller := Tmp + '\MicrosoftEdgeWebview2Setup.exe';
        VerifyFile(RuntimeInstaller, '{#WebviewHash}');
        RunTool(RuntimeInstaller, '/silent /install', Tmp);
        if not WebViewInstalled then RaiseException('Microsoft Edge WebView2 Runtime could not be detected after installation.');
      end;
    except
      Result := GetExceptionMessage;
    end;
  finally
    DownloadPage.Hide;
  end;
end;
