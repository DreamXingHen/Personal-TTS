using System;
using System.IO;
using System.Windows.Forms;
using System.Diagnostics;

internal static class Launcher {
    [STAThread]
    private static int Main(string[] args) {
        string root=AppDomain.CurrentDomain.BaseDirectory;
        string python=Path.Combine(root, @"python\pythonw.exe");
        string panel=Path.Combine(root, @"app\panel.py");
        if (!File.Exists(python)) python=Path.Combine(root, @".venv\Scripts\pythonw.exe");
        if (!File.Exists(python) || !File.Exists(panel)) {
            MessageBox.Show("缺少面板运行文件。请完整解压 Personal-TTS-Windows-x64.zip。源码开发环境见 setup/README.md。", "Personal-TTS");
            return 1;
        }
        try {
            var start = new ProcessStartInfo(python, "-B -E -s \"" + panel + "\"") {
                WorkingDirectory=root, UseShellExecute=false, CreateNoWindow=true
            };
            Process.Start(start);
            return 0;
        } catch (Exception ex) {
            MessageBox.Show(ex.Message, "Personal-TTS 启动失败");
            return 1;
        }
    }
}
