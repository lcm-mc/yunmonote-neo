#define MyAppName "yunmo note neo"
#define MyAppVersion "1.0.1r"
#define MyAppPublisher "LCM_MC"
#define MyAppURL "https://github.com/lcm-mc/yunmonote-neo"
#define MyAppExeName "YunmoNote.exe"
#define DoubleAmp(Value) StringChange(Value, "&", "&&")
#define EscapeConstArgument(Value) StringChange(StringChange(StringChange(Value, "%", "%25"), ",", "%2c"), "}", "%7d")
#call EmitLanguagesSection

[Setup]

AppId={{D0339537-3F5D-4EB6-97B6-9CCEDA7F51F2}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
; "ArchitecturesAllowed=x64compatible" 指定安装程序只能在 x64 和 Windows 11 on Arm 上运行。
ArchitecturesAllowed=x64compatible
; "ArchitecturesInstallIn64BitMode=x64compatible" 请求在 x64 或 Windows 11 on Arm 上以"64 位模式"安装。
; 即使用原生 64 位 Program Files 目录和注册表的 64 位视图。
ArchitecturesInstallIn64BitMode=x64compatible
; 取消注释以下行以使用 64 位安装程序。
;SetupArchitecture=x64
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
LicenseFile=C:\Users\lcm_m\PycharmProjects\ymn\LICENSE
; 取消注释以下行以非管理员模式运行 (仅为当前用户安装)。
;PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=C:\Users\lcm_m\PycharmProjects\ymn\
OutputBaseFilename=yunmo-note-neo-1.0.1
SetupIconFile=C:\Users\lcm_m\PycharmProjects\ymn\src\favicon.ico
SolidCompression=yes
WizardStyle=modern zircon

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "C:\Users\lcm_m\PycharmProjects\ymn\build_nuitka\main.dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "C:\Users\lcm_m\PycharmProjects\ymn\build_nuitka\main.dist\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs


[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:ProgramOnTheWeb,{#MyAppName}}"; Filename: "{#MyAppURL}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#DoubleAmp(MyAppName)}}"; Flags: nowait postinstall skipifsilent

