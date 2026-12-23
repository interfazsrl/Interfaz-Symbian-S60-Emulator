using System;
using System.IO;
using System.Diagnostics;
using System.Windows.Forms;
using System.Reflection;
[assembly: AssemblyTitle("Interfaz Symbian S60 Emulator")]
[assembly: AssemblyProduct("Interfaz Symbian S60 Emulator")]
[assembly: AssemblyVersion("0.2.0.0")]
internal static class Launcher {
    [STAThread]
    static void Main(string[] args) {
        string root=AppDomain.CurrentDomain.BaseDirectory;
        string local=Path.Combine(root,".local","pythonw.path");
        string bundled=Path.Combine(root,"runtime","pythonw.exe");
        string py=File.Exists(bundled) ? bundled :
            (File.Exists(local) ? File.ReadAllText(local).Trim() : "pythonw.exe");
        try {
            var start=new ProcessStartInfo(py, "-B -X utf8 \""+Path.Combine(root,"app.py")+"\"");
            if (Array.IndexOf(args,"--start")>=0) start.Arguments+=" --start";
            start.WorkingDirectory=root;
            start.UseShellExecute=false;
            start.CreateNoWindow=true;
            Process.Start(start);
        } catch(Exception e) {
            MessageBox.Show(e.Message,"Interfaz Symbian S60 Emulator",MessageBoxButtons.OK,MessageBoxIcon.Error);
        }
    }
}
