using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("Interfaz Symbian S60 Emulator")]
[assembly: AssemblyProduct("Interfaz Symbian S60 Emulator")]
[assembly: AssemblyVersion("0.3.3.0")]

internal static class Launcher
{
    private static string findPythonExecutable(string applicationDirectory)
    {
        string bundledPython = Path.Combine(applicationDirectory, "runtime", "pythonw.exe");
        if (File.Exists(bundledPython))
        {
            return bundledPython;
        }

        string interpreterPathFile = Path.Combine(applicationDirectory, ".local", "pythonw.path");
        if (File.Exists(interpreterPathFile))
        {
            return File.ReadAllText(interpreterPathFile).Trim();
        }

        return "pythonw.exe";
    }

    [STAThread]
    private static void Main(string[] arguments)
    {
        string applicationDirectory = AppDomain.CurrentDomain.BaseDirectory;
        string pythonExecutable = findPythonExecutable(applicationDirectory);
        try
        {
            string entryPoint = Path.Combine(applicationDirectory, "app.py");
            string pythonArguments = "-B -X utf8 \"" + entryPoint + "\"";
            if (Array.IndexOf(arguments, "--start") >= 0)
            {
                pythonArguments = pythonArguments + " --start";
            }

            var startInfo = new ProcessStartInfo(pythonExecutable, pythonArguments)
            {
                WorkingDirectory = applicationDirectory,
                UseShellExecute = false,
                CreateNoWindow = true
            };
            Process.Start(startInfo);
        }
        catch (Exception error)
        {
            MessageBox.Show(
                error.Message,
                "Interfaz Symbian S60 Emulator",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
        }
    }
}
