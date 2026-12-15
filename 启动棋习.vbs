Option Explicit

Dim files, shell, folder, runtime, firstRun, pythonw, markerPath, marker, firstLine, secondLine
Dim env, rc, launchWindow, probeRc, consolePython, venvConsole, venvPythonw
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
folder = files.GetParentFolderName(WScript.ScriptFullName)
runtime = files.BuildPath(folder, "runtime")

If Not files.FileExists(files.BuildPath(folder, "app\desk.py")) Then
    MsgBox "app\desk.py was not found. Extract the whole archive first.", vbExclamation, "Qixi"
    WScript.Quit 1
End If

markerPath = files.BuildPath(folder, ".qixi-launcher.txt")
pythonw = ""
secondLine = ""
If files.FileExists(markerPath) Then
    On Error Resume Next
    Set marker = files.OpenTextFile(markerPath, 1, False, -1)
    If Err.Number = 0 Then
        firstLine = marker.ReadLine
        secondLine = marker.ReadLine
        marker.Close
        pythonw = Trim(Replace(firstLine, ChrW(&HFEFF), ""))
        secondLine = Trim(Replace(secondLine, ChrW(&HFEFF), ""))
    End If
    Err.Clear
    On Error GoTo 0
End If

If pythonw <> "" And files.FileExists(pythonw) Then
    Set env = shell.Environment("Process")
    If secondLine = "runtime-tcl" Then
        env("TCL_LIBRARY") = files.BuildPath(runtime, "tcl\tcl8.6")
        env("TK_LIBRARY") = files.BuildPath(runtime, "tcl\tk8.6")
    Else
        env("TCL_LIBRARY") = ""
        env("TK_LIBRARY") = ""
    End If
    shell.CurrentDirectory = files.BuildPath(folder, "app")
    If LCase(files.GetFileName(pythonw)) = "pythonw.exe" Then
        launchWindow = 1
    Else
        launchWindow = 0
    End If
    On Error Resume Next
    rc = shell.Run("""" & pythonw & """ -E -B -X utf8 desk.py", launchWindow, False)
    If Err.Number = 0 Then WScript.Quit 0
    Err.Clear
    On Error GoTo 0
End If

firstRun = files.BuildPath(folder, "tools\first_run.py")
If Not files.FileExists(firstRun) Then
    MsgBox "tools\first_run.py was not found. Extract the whole archive first.", vbExclamation, "Qixi"
    WScript.Quit 1
End If
shell.CurrentDirectory = folder

consolePython = files.BuildPath(runtime, "python.exe")
pythonw = files.BuildPath(runtime, "pythonw.exe")
If files.FileExists(consolePython) And files.FileExists(pythonw) Then
    Set env = shell.Environment("Process")
    env("TCL_LIBRARY") = files.BuildPath(runtime, "tcl\tcl8.6")
    env("TK_LIBRARY") = files.BuildPath(runtime, "tcl\tk8.6")
    probeRc = RunHiddenWait("""" & consolePython & """ -E -B -c ""import tkinter, venv, ensurepip""")
    If probeRc = 0 Then
        rc = RunFirstRunWait("""" & pythonw & """ -E -B -X utf8 """ & firstRun & """")
        WScript.Quit rc
    End If
End If

venvConsole = files.BuildPath(folder, ".venv\Scripts\python.exe")
venvPythonw = files.BuildPath(folder, ".venv\Scripts\pythonw.exe")
If files.FileExists(venvConsole) Then
    Set env = shell.Environment("Process")
    If UsesRuntimeTcl(folder) Then
        env("TCL_LIBRARY") = files.BuildPath(runtime, "tcl\tcl8.6")
        env("TK_LIBRARY") = files.BuildPath(runtime, "tcl\tk8.6")
    Else
        env("TCL_LIBRARY") = ""
        env("TK_LIBRARY") = ""
    End If
    probeRc = RunHiddenWait("""" & venvConsole & """ -E -B -c ""import tkinter""")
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

Set env = shell.Environment("Process")
env("TCL_LIBRARY") = ""
env("TK_LIBRARY") = ""
probeRc = RunHiddenWait("py -3.12 -E -B -c ""import tkinter""")
If probeRc = 0 Then
    rc = RunFirstRunWait("py -3.12 -E -B -X utf8 """ & firstRun & """")
    WScript.Quit rc
End If
probeRc = RunHiddenWait("python -E -B -c ""import sys, tkinter; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)""")
If probeRc = 0 Then
    rc = RunFirstRunWait("python -E -B -X utf8 """ & firstRun & """")
    WScript.Quit rc
End If

MsgBox "CPython 3.12 with Tcl/Tk was not found. Extract the full release package, or install 64-bit CPython 3.12 with Tcl/Tk.", vbExclamation, "Qixi"
WScript.Quit 1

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
