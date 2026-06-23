' notify-claw - silent launcher (hidden, no console window).
' Portable: derives its own folder, so it works wherever you put the project.
Dim fso, here, sh
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = here
sh.Run """" & here & "\.venv\Scripts\pythonw.exe"" """ & here & "\forwarder.py""", 0, False
