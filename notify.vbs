' notify.vbs
' Usage: wscript notify.vbs "Title" "Message"

Set args = WScript.Arguments
title = args(0)
message = args(1)

Set WshShell = WScript.CreateObject("WScript.Shell")
WshShell.Popup message, 10, title, 64
