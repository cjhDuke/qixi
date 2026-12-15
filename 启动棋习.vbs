Option Explicit

Dim files, shell, folder, pythonw, runtime, env, devRoot, devPythonw, checkScript, rc, useCommand
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
folder = files.GetParentFolderName(WScript.ScriptFullName)
useCommand = False
If files.FileExists(files.BuildPath(folder, "app\desk.py")) Then
    shell.CurrentDirectory = files.BuildPath(folder, "app")
    runtime = files.BuildPath(folder, "runtime")
    If files.FileExists(files.BuildPath(runtime, "pythonw.exe")) And HasPackages(files, runtime) Then
        pythonw = files.BuildPath(runtime, "pythonw.exe")
        Set env = shell.Environment("Process")
        env("TCL_LIBRARY") = files.BuildPath(runtime, "tcl\tcl8.6")
        env("TK_LIBRARY") = files.BuildPath(runtime, "tcl\tk8.6")
    Else
        devRoot = files.BuildPath(folder, ".venv")
        devPythonw = files.BuildPath(devRoot, "Scripts\pythonw.exe")
        If files.FileExists(devPythonw) And HasPackages(files, devRoot) Then
            pythonw = devPythonw
        Else
            checkScript = files.BuildPath(folder, "tools\check_env.py")
            If files.FileExists(checkScript) Then
                shell.CurrentDirectory = folder
                rc = shell.Run("cmd.exe /c py -3.12 -B -X utf8 """ & checkScript & """ --no-prompt >nul 2>&1", 0, True)
                If rc = 0 Then
                    pythonw = "pyw.exe -3.12"
                    useCommand = True
                Else
                    rc = shell.Run("cmd.exe /c python -B -X utf8 """ & checkScript & """ --no-prompt >nul 2>&1", 0, True)
                    If rc = 0 Then
                        pythonw = "pythonw.exe"
                        useCommand = True
                    End If
                End If
                shell.CurrentDirectory = files.BuildPath(folder, "app")
            End If
            If Not useCommand Then
                MsgBox "No usable local runtime, .venv, or Python 3.12 environment found. From the repository root run: py -3.12 -B -X utf8 tools\check_env.py --install", vbExclamation, "Qixi"
                WScript.Quit 1
            End If
        End If
    End If
Else
    shell.CurrentDirectory = folder
    pythonw = "D:\anaconda\pythonw.exe"
    If Not files.FileExists(pythonw) Then pythonw = "pythonw.exe"
End If
If useCommand Then
    shell.Run pythonw & " -B -X utf8 desk.py", 1, False
Else
    shell.Run """" & pythonw & """ -B -X utf8 desk.py", 1, False
End If

Function HasPackages(fso, root)
    HasPackages = fso.FileExists(fso.BuildPath(root, "Lib\site-packages\torch\__init__.py")) _
        And fso.FileExists(fso.BuildPath(root, "Lib\site-packages\numpy\__init__.py"))
End Function
