Option Explicit

Dim files, shell, folder, runtime, firstRun, pythonw, registry, stream, line
Dim env, rc, probeRc, consolePython, venvConsole, venvPythonw
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
folder = files.GetParentFolderName(WScript.ScriptFullName)
runtime = files.BuildPath(folder, "runtime")

If Not files.FileExists(files.BuildPath(folder, "app\desk.py")) Then
    MsgBox "app\desk.py was not found. Extract the whole archive first.", vbExclamation, "Qixi"
    WScript.Quit 1
End If

Set env = shell.Environment("Process")
If WScript.Arguments.Named.Exists("select") Then env("QIXI_SELECT_PYTHON") = "1"
If WScript.Arguments.Named.Exists("gpu") Then env("QIXI_GPU_LAUNCH") = "1"
If WScript.Arguments.Named.Exists("resume") Then env("QIXI_RESUME_CUDA") = "1"

firstRun = files.BuildPath(folder, "tools\first_run.py")
If Not files.FileExists(firstRun) Then
    MsgBox "tools\first_run.py was not found. Extract the whole archive first.", vbExclamation, "Qixi"
    WScript.Quit 1
End If
shell.CurrentDirectory = folder

consolePython = files.BuildPath(runtime, "python.exe")
pythonw = files.BuildPath(runtime, "pythonw.exe")
If files.FileExists(consolePython) And files.FileExists(pythonw) Then
    SetTclEnvironment "runtime-tcl"
    probeRc = RunHiddenWait("""" & consolePython & """ -E -B -c ""import tkinter, venv, ensurepip""")
    If probeRc = 0 Then
        rc = RunFirstRunWait("""" & pythonw & """ -E -B -X utf8 """ & firstRun & """")
        WScript.Quit rc
    End If
End If

venvConsole = files.BuildPath(folder, ".venv\Scripts\python.exe")
venvPythonw = files.BuildPath(folder, ".venv\Scripts\pythonw.exe")
If files.FileExists(venvConsole) Then
    If UsesRuntimeTcl(folder) Then
        SetTclEnvironment "runtime-tcl"
    Else
        SetTclEnvironment "default"
    End If
    probeRc = RunHiddenWait("""" & venvConsole & """ -E -B -c ""import sys, tkinter; sys.exit(sys.version_info < (3,10))""")
    If probeRc = 0 Then
        If files.FileExists(venvPythonw) Then
            pythonw = venvPythonw
        Else
            pythonw = venvConsole
        End If
        rc = RunFirstRunWait("""" & pythonw & """ -E -B -X utf8 """ & firstRun & """")
        WScript.Quit rc
    End If
End If

SetTclEnvironment "default"
If env("QIXI_GPU_LAUNCH") = "1" Then TryPython env("QIXI_CUDA_PYTHONW")
TryPython env("QIXI_PYTHON")
If env("CONDA_PREFIX") <> "" Then TryPython files.BuildPath(env("CONDA_PREFIX"), "python.exe")
For Each line In Array("py -3.12", "py -3", "python")
    probeRc = RunHiddenWait(line & " -E -B -c ""import sys, tkinter; sys.exit(sys.version_info < (3,10))""")
    If probeRc = 0 Then
        rc = RunHiddenWait(line & " -E -B -X utf8 """ & firstRun & """")
        WScript.Quit rc
    End If
Next
registry = files.BuildPath(env("USERPROFILE"), ".conda\environments.txt")
If files.FileExists(registry) Then
    Set stream = CreateObject("ADODB.Stream")
    stream.Type = 2
    stream.Charset = "utf-8"
    stream.Open
    stream.LoadFromFile registry
    For Each line In Split(Replace(stream.ReadText, vbCr, ""), vbLf)
        If Trim(line) <> "" Then TryPython files.BuildPath(Trim(line), "python.exe")
    Next
    stream.Close
End If
MsgBox "Python 3.10+ with Tcl/Tk was not found. Extract the full release package or set QIXI_PYTHON.", vbExclamation, "Qixi"
WScript.Quit 1

Sub TryPython(ByVal candidate)
    If candidate = "" Then Exit Sub
    If files.FolderExists(candidate) Then
        If files.FileExists(files.BuildPath(candidate, "python.exe")) Then
            candidate = files.BuildPath(candidate, "python.exe")
        Else
            candidate = files.BuildPath(candidate, "Scripts\python.exe")
        End If
    End If
    If LCase(files.GetFileName(candidate)) = "pythonw.exe" Then candidate = files.BuildPath(files.GetParentFolderName(candidate), "python.exe")
    If Not files.FileExists(candidate) Then Exit Sub
    If RunHiddenWait("""" & candidate & """ -E -B -c ""import sys, tkinter; sys.exit(sys.version_info < (3,10))""") <> 0 Then Exit Sub
    rc = RunHiddenWait("""" & candidate & """ -E -B -X utf8 """ & firstRun & """")
    WScript.Quit rc
End Sub

Sub SetTclEnvironment(mode)
    On Error Resume Next
    Set env = shell.Environment("Process")
    If mode = "runtime-tcl" Then
        env("TCL_LIBRARY") = files.BuildPath(runtime, "tcl\tcl8.6")
        env("TK_LIBRARY") = files.BuildPath(runtime, "tcl\tk8.6")
    Else
        env.Remove "TCL_LIBRARY"
        env.Remove "TK_LIBRARY"
    End If
    Err.Clear
    On Error GoTo 0
End Sub

Function RunHiddenWait(command)
    RunHiddenWait = RunWait(command, 0)
End Function

Function RunFirstRunWait(command)
    RunFirstRunWait = RunWait(command, 1)
End Function

Function RunWait(command, windowStyle)
    Dim result
    On Error Resume Next
    result = shell.Run(command, windowStyle, True)
    If Err.Number <> 0 Then result = 1
    Err.Clear
    RunWait = result
End Function

Function UsesRuntimeTcl(rootFolder)
    Dim cfgPath, stream, content
    UsesRuntimeTcl = False
    cfgPath = files.BuildPath(rootFolder, ".venv\pyvenv.cfg")
    If Not files.FileExists(cfgPath) Then Exit Function
    On Error Resume Next
    Set stream = files.OpenTextFile(cfgPath, 1, False)
    content = stream.ReadAll
    stream.Close
    If Err.Number = 0 And InStr(1, LCase(content), "\runtime", 1) > 0 Then
        UsesRuntimeTcl = True
    End If
    Err.Clear
End Function
