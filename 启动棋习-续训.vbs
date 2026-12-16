Option Explicit
Dim files, shell, folder, launcher
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
folder = files.GetParentFolderName(WScript.ScriptFullName)
launcher = files.BuildPath(folder, ChrW(&H542F) & ChrW(&H52A8) & ChrW(&H68CB) & ChrW(&H4E60) & "-GPU.vbs")
shell.Run "wscript.exe """ & launcher & """ /resume", 0, False
