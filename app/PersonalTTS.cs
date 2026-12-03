using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class PersonalTTS
{
    [STAThread]
    private static void Main()
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(root, "python", "pythonw.exe");
        string panel = Path.Combine(root, "app", "panel.py");
        if (!File.Exists(python) || !File.Exists(panel))
        {
            MessageBox.Show("请将 EXE 放在完整的Personal-TTS便携目录中。", "Personal-TTS");
            return;
        }
        try
        {
            var start = new ProcessStartInfo(python, "\"" + panel + "\"");
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            Process.Start(start);
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Personal-TTS启动失败");
        }
    }
}
