Option Explicit

Dim files, shell, folder, pythonw, runtime, env, devPythonw
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
folder = files.GetParentFolderName(WScript.ScriptFullName)
If files.FileExists(files.BuildPath(folder, "app\desk.py")) Then
    shell.CurrentDirectory = files.BuildPath(folder, "app")
    runtime = files.BuildPath(folder, "runtime")
    pythonw = files.BuildPath(runtime, "pythonw.exe")
    If files.FileExists(pythonw) Then
        Set env = shell.Environment("Process")
        env("TCL_LIBRARY") = files.BuildPath(runtime, "tcl\tcl8.6")
        env("TK_LIBRARY") = files.BuildPath(runtime, "tcl\tk8.6")
    Else
        devPythonw = files.BuildPath(folder, ".venv\Scripts\pythonw.exe")
        If files.FileExists(devPythonw) Then
            pythonw = devPythonw
        Else
            MsgBox "Please extract the entire ZIP or prepare the development .venv before starting.", vbExclamation, "Qixi"
            WScript.Quit 1
        End If
    End If
Else
    shell.CurrentDirectory = folder
    pythonw = "D:\anaconda\pythonw.exe"
    If Not files.FileExists(pythonw) Then pythonw = "pythonw.exe"
End If
shell.Run """" & pythonw & """ -B -X utf8 desk.py", 1, False
