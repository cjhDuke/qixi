Option Explicit

Dim files, shell, folder, pythonw, runtime, env
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
folder = files.GetParentFolderName(WScript.ScriptFullName)
If files.FileExists(files.BuildPath(folder, "app\desk.py")) Then
    shell.CurrentDirectory = files.BuildPath(folder, "app")
    runtime = files.BuildPath(folder, "runtime")
    pythonw = files.BuildPath(runtime, "pythonw.exe")
    If Not files.FileExists(pythonw) Then
        MsgBox "Please extract the entire ZIP before starting.", vbExclamation, "Qixi"
        WScript.Quit 1
    End If
    Set env = shell.Environment("Process")
    env("TCL_LIBRARY") = files.BuildPath(runtime, "tcl\tcl8.6")
    env("TK_LIBRARY") = files.BuildPath(runtime, "tcl\tk8.6")
Else
    shell.CurrentDirectory = folder
    pythonw = "D:\anaconda\pythonw.exe"
    If Not files.FileExists(pythonw) Then pythonw = "pythonw.exe"
End If
shell.Run """" & pythonw & """ -B -X utf8 desk.py", 1, False
