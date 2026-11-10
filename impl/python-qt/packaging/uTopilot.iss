; uTopilot 安装包脚本（PRD §15.1 / PK-4~PK-6）
;
; 设计取舍：
; - 按用户安装（PrivilegesRequired=lowest）：装到 %LOCALAPPDATA%\Programs\uih.topilot，
;   全程不弹 UAC。目标是「发给同事，双击就装好」，不该要求管理员口令。
; - 程序与数据分离：安装/升级/卸载都不碰 %APPDATA%\uih.topilot；
;   卸载时单独问一次「要不要连数据一起删」，默认「否」（PK-5）。
; - 版本号由 build_exe.py 用 /DAppVersion=x.y.z 传进来，不在这里写死（PK-3）。

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

; 显示名（产品名）：开始菜单、卸载列表、属性页都用它，**不随 exe 文件名变**。
#define AppName "uTopilot"
; 可执行文件名 / 安装目录名（PK-10）：UIH 出品的程序一律 `uih.` 前缀。
; 真源是 app/config.py 的 APP_NAME / APP_EXE，构建脚本用
; /DAppDirName= /DAppExe= 传进来；下面这两段默认值只服务「直接拿 ISCC 编译本文件」
; 的场景，自检盯着它与 config 一致，避免两处漂移。
#ifndef AppDirName
  #define AppDirName "uih.topilot"
#endif
#ifndef AppExe
  #define AppExe "uih.topilot.exe"
#endif
#define AppPublisher "UIH"
#define AppId "{{B4C2E7A1-5D3F-4E8B-9A62-7F1D0C4E5B93}"
; 必须与 app/config.py::APP_ID 完全一致（自检 test_installer_script_contract 盯着）。
#define AppUserModelId "UIH.uTopilot"

[Setup]
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} 安装程序
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\{#AppDirName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename={#AppDirName}-{#AppVersion}-setup
SetupIconFile=..\app\assets\uTopilot.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName} {#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes
ChangesAssociations=no

[Languages]
; 官方 Inno Setup 安装包不自带简体中文，语言文件随仓库走（packaging\languages\），
; 保证换台机器构建时向导还是中文，不用临时去下载。
Name: "zhcn"; MessagesFile: "languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"; Flags: unchecked
Name: "startupicon"; Description: "开机自动启动（托盘常驻）"; GroupDescription: "附加任务:"; Flags: unchecked

[Files]
Source: "..\dist\{#AppDirName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; AppUserModelID 写进快捷方式：任务栏按它归组、按它取显示名与图标。
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; AppUserModelID: "{#AppUserModelId}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon; AppUserModelID: "{#AppUserModelId}"
Name: "{userstartup}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: startupicon; AppUserModelID: "{#AppUserModelId}"

[Registry]
; 运行期 main.py 调 SetCurrentProcessExplicitAppUserModelID("UIH.uTopilot")。
; 只声明不注册时，Windows 找不到这个 AppID 的显示名与图标资源，任务栏按钮
; 会退回一块空白/黑块 —— 正是「图标全黑」最容易被误判成「图标没打包」的原因。
; IconUri 指 exe：图标取自 exe 内嵌资源（--icon 那一份），不依赖 %APPDATA% 数据。
Root: HKCU; Subkey: "Software\Classes\AppUserModelId\{#AppUserModelId}"; ValueType: string; ValueName: "DisplayName"; ValueData: "{#AppName}"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\AppUserModelId\{#AppUserModelId}"; ValueType: string; ValueName: "IconUri"; ValueData: "{app}\{#AppExe}"

[Run]
Filename: "{app}\{#AppExe}"; Description: "启动 {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
{ 用户数据目录：与运行时一致（UTOPILOT_DATA_DIR 覆盖优先，否则 %APPDATA%\uih.topilot）。
  安装、升级都不是它的属主，只有「卸载 + 明确勾选」才会删（PK-5）。 }
function DataDir(): String;
var
  D: String;
begin
  D := GetEnv('UTOPILOT_DATA_DIR');
  if D <> '' then
    Result := D
  else
    Result := AddBackslash(GetEnv('APPDATA')) + 'uih.topilot';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  D: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    D := DataDir();
    if DirExists(D) then
    begin
      { 静默卸载（/VERYSILENT）不弹询问、一律保留数据：自动化里没人能回答这个框，
        把默认动作设成「删」是灾难，设成「留」才是可预期的。 }
      if WizardSilent then
        Exit;
      if MsgBox('是否同时删除你的数据？' + #13#10 + #13#10 +
                '包含：笔记、备忘录、聊天记录、收藏、已保存的 API Key、AI 采纳日志。' + #13#10 +
                '位置：' + D + #13#10 + #13#10 +
                '选择「否」将保留数据，重新安装后可继续使用。',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(D, True, True, True);
    end;
  end;
end;
