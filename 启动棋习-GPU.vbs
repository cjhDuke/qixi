Option Explicit

Dim files, shell, folder, env, pythonw, registry, stream, line, prefix
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
Set env = shell.Environment("Process")
folder = files.GetParentFolderName(WScript.ScriptFullName)
pythonw = env("QIXI_CUDA_PYTHONW")
registry = files.BuildPath(env("USERPROFILE"), ".conda\environments.txt")
If pythonw = "" And files.FileExists(registry) Then
    Set stream = CreateObject("ADODB.Stream")
    stream.Type = 2
    stream.Charset = "utf-8"
    stream.Open
    stream.LoadFromFile registry
    For Each line In Split(Replace(stream.ReadText, vbCr, ""), vbLf)
        prefix = Trim(line)
        If LCase(files.GetFileName(prefix)) = "pytorch_gpu" Then
            If files.FileExists(files.BuildPath(prefix, "pythonw.exe")) Then
                pythonw = files.BuildPath(prefix, "pythonw.exe")
                Exit For
            End If
        End If
    Next
    stream.Close
End If
If Not files.FileExists(pythonw) Then
    MsgBox "Set QIXI_CUDA_PYTHONW to your local CUDA environment's pythonw.exe, or use the regular CPU launcher.", vbExclamation, "Qixi"
    WScript.Quit 1
End If
prefix = files.GetParentFolderName(pythonw)
env("PATH") = prefix & ";" & files.BuildPath(prefix, "Library\bin") & ";" & env("PATH")
Dim sshLib
sshLib = files.BuildPath(folder, "runtime\gpu-ssh")
If files.FolderExists(sshLib) Then
    If env("PYTHONPATH") <> "" Then sshLib = sshLib & ";" & env("PYTHONPATH")
    env("PYTHONPATH") = sshLib
End If
Dim tritonLib, tritonCC
tritonLib = files.BuildPath(folder, "runtime\gpu-triton")
tritonCC = files.BuildPath(tritonLib, "triton\runtime\tcc\tcc.exe")
If files.FileExists(tritonCC) And env("QIXI_TRITON") <> "0" Then
    env("CC") = tritonCC
    env("CUDA_PATH") = files.BuildPath(tritonLib, "triton\backends\nvidia")
    env("TRITON_CACHE_DIR") = files.BuildPath(folder, "work\triton-cache")
    env("PYTHONPATH") = tritonLib & ";" & env("PYTHONPATH")
    env("QIXI_TRITON") = "1"
    If env("QIXI_SELFPLAY_ACTORS") = "" Then env("QIXI_SELFPLAY_ACTORS") = "4"
End If
If WScript.Arguments.Named.Exists("resume") Then env("QIXI_RESUME_CUDA") = "1"
shell.CurrentDirectory = files.BuildPath(folder, "app")
shell.Run """" & pythonw & """ -s -B -X utf8 desk.py", 1, False
