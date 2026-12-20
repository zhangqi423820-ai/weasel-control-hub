Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
dirPath = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dirPath
sh.Run "pythonw """ & dirPath & "\rime_bar.py""", 0, False
