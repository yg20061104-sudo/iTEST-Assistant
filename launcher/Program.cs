using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("iTEST 助手")]
[assembly: System.Reflection.AssemblyDescription("iTEST Windows 桌面启动器")]
[assembly: System.Reflection.AssemblyVersion("1.0.0.0")]

internal static class Program
{
    [STAThread]
    private static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(root, "runtime", "python.exe");
        string entry = Path.Combine(root, "start.py");
        bool smokeTest = args.Length == 1 && args[0] == "--smoke-test";

        try
        {
            if (!File.Exists(python) || !File.Exists(entry) ||
                !File.Exists(Path.Combine(root, "app", "main_gui.py")))
            {
                throw new FileNotFoundException("应用文件不完整。请将启动器与 app、runtime 和 start.py 放在同一文件夹。");
            }

            var info = new ProcessStartInfo
            {
                FileName = python,
                Arguments = "-E -s -B \"" + entry + "\"" + (smokeTest ? " --smoke-test" : ""),
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true
            };
            using (var app = new Process { StartInfo = info })
            {
                // Drain both streams so the app cannot block on a full pipe.
                var errors = new Queue<string>();
                app.OutputDataReceived += (sender, line) => { };
                app.ErrorDataReceived += (sender, line) =>
                {
                    if (line.Data == null) return;
                    if (errors.Count == 8) errors.Dequeue();
                    errors.Enqueue(line.Data.Length > 220 ? line.Data.Substring(0, 220) : line.Data);
                };
                app.Start();
                app.BeginOutputReadLine();
                app.BeginErrorReadLine();
                app.WaitForExit();
                if (app.ExitCode != 0)
                {
                    string detail = string.Join(Environment.NewLine, errors.ToArray());
                    ShowError("应用退出，代码 " + app.ExitCode + "。可用 01_双击启动.cmd 查看日志。" +
                              (detail.Length > 0 ? Environment.NewLine + Environment.NewLine + detail : ""), smokeTest);
                }
                return app.ExitCode;
            }
        }
        catch (Exception error)
        {
            ShowError(error.Message, smokeTest);
            return 1;
        }
    }

    private static void ShowError(string message, bool smokeTest)
    {
        if (!smokeTest)
            MessageBox.Show(message, "iTEST 助手启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
    }
}
