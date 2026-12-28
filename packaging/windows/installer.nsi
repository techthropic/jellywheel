; SPDX-FileCopyrightText: 2026 Techthropic
; SPDX-License-Identifier: GPL-3.0-or-later
;
; Jellywheel's installer: for this user only, without administrator rights. Built by build.sh (makensis -DVERSION -DROOT).
Unicode true
SetCompressor /SOLID lzma
!include MUI2.nsh
!include LogicLib.nsh

Name "Jellywheel"
OutFile "${ROOT}\dist\Jellywheel-Setup-${VERSION}.exe"
InstallDir "$LOCALAPPDATA\Programs\Jellywheel"
InstallDirRegKey HKCU "Software\Jellywheel" "InstallDir"
RequestExecutionLevel user
ManifestDPIAware true
!define UNINST "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jellywheel"

!define MUI_ICON "${ROOT}\build\icon.ico"
!define MUI_UNICON "${ROOT}\build\icon.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEFINISHPAGE_BITMAP "${ROOT}\build\side.bmp"
!define MUI_FINISHPAGE_RUN "$INSTDIR\Jellywheel.exe"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "SpanishInternational"

LangString Closing ${LANG_ENGLISH} "Closing Jellywheel (if a player is syncing, it finishes the song and saves first)…"
LangString Closing ${LANG_SPANISHINTERNATIONAL} "Cerrando Jellywheel (si un reproductor se está sincronizando, termina la canción y guarda antes)…"
LangString Busy ${LANG_ENGLISH} "Jellywheel is still running. Close its window and choose Quit in its tray icon, then try again."
LangString Busy ${LANG_SPANISHINTERNATIONAL} "Jellywheel sigue abierto. Cierra su ventana, elige Salir en su ícono de la barra y vuelve a intentarlo."
LangString Giving ${LANG_ENGLISH} "Giving the connected players back their own settings…"
LangString Giving ${LANG_SPANISHINTERNATIONAL} "Devolviendo su configuración a los reproductores conectados…"
LangString Kept ${LANG_ENGLISH} "Your settings stay in $APPDATA\jellywheel and $APPDATA\music-sync (with your Jellyfin and Audiobookshelf keys). Delete those folders if you don't want them."
LangString Kept ${LANG_SPANISHINTERNATIONAL} "Tu configuración queda en $APPDATA\jellywheel y $APPDATA\music-sync (con tus claves de Jellyfin y Audiobookshelf). Borra esas carpetas si no las quieres."

; The tray icon is asked to quit (a sync ends safely), and nothing goes on while the program's file is in use
!macro CloseJellywheel
  !define /redef ID ${__LINE__}
  ${If} ${FileExists} "$INSTDIR\Jellywheel.exe"
    DetailPrint "$(Closing)"
    ExecWait '"$INSTDIR\Jellywheel.exe" quit' $0
    ; (the file can stay in use for a moment after the program ends: up to 15 seconds before saying anything)
    retry${ID}:
    StrCpy $2 0
    again${ID}:
    ClearErrors
    FileOpen $1 "$INSTDIR\Jellywheel.exe" a
    ${If} ${Errors}
      ${If} $2 < 30
        IntOp $2 $2 + 1
        Sleep 500
        Goto again${ID}
      ${EndIf}
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$(Busy)" /SD IDCANCEL IDRETRY retry${ID}
      Abort
    ${EndIf}
    FileClose $1
  ${EndIf}
!macroend

Function .onInit
  !insertmacro MUI_LANGDLL_DISPLAY
FunctionEnd

Section
  !insertmacro CloseJellywheel
  ; (only what an earlier version installed: these two are the whole of it)
  RMDir /r "$INSTDIR\_internal"
  Delete "$INSTDIR\Jellywheel.exe"
  SetOutPath "$INSTDIR"
  File /r "${ROOT}\dist\Jellywheel\*.*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\Jellywheel.lnk" "$INSTDIR\Jellywheel.exe"
  WriteRegStr HKCU "Software\Jellywheel" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINST}" "DisplayName" "Jellywheel"
  WriteRegStr HKCU "${UNINST}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST}" "Publisher" "Techthropic"
  WriteRegStr HKCU "${UNINST}" "DisplayIcon" "$INSTDIR\Jellywheel.exe"
  WriteRegStr HKCU "${UNINST}" "URLInfoAbout" "https://github.com/techthropic/jellywheel"
  WriteRegStr HKCU "${UNINST}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINST}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINST}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  !insertmacro CloseJellywheel
  DetailPrint "$(Giving)"
  ExecWait '"$INSTDIR\Jellywheel.exe" release-players' $0
  ExecWait '"$INSTDIR\Jellywheel.exe" autostart off' $0
  RMDir /r "$INSTDIR\_internal"
  Delete "$INSTDIR\Jellywheel.exe"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\Jellywheel.lnk"
  DeleteRegKey HKCU "${UNINST}"
  DeleteRegKey HKCU "Software\Jellywheel"
  MessageBox MB_OK "$(Kept)" /SD IDOK
SectionEnd
