Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
petScript = fso.BuildPath(scriptDir, "pet_app.py")
Set WshShell = CreateObject("WScript.Shell")
WshShell.Run "pythonw """ & petScript & """", 0, False
