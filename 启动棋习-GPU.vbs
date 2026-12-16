Option Explicit

Dim files, shell, folder, launcher, options
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
folder = files.GetParentFolderName(WScript.ScriptFullName)
launcher = files.BuildPath(folder, ChrW(&H542F) & ChrW(&H52A8) & ChrW(&H68CB) & ChrW(&H4E60) & ".vbs")
options = " /gpu"
If WScript.Arguments.Named.Exists("resume") Then options = options & " /resume"
If WScript.Arguments.Named.Exists("select") Then options = options & " /select"
WScript.Quit shell.Run("wscript.exe """ & launcher & """" & options, 0, True)
