using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("iTEST 助手安装程序")]

internal static class Setup
{
    [STAThread]
    private static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        bool test = args.Length == 2 && args[0] == "--verify-install";
        string folder = test ? Path.GetFullPath(args[1]) : Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "iTEST Assistant");
        try
        {
            if (!test)
            {
                while (true)
                {
                    using (var picker = new FolderBrowserDialog())
                    {
                        picker.Description = "请选择英文路径的父文件夹，安装程序会在其中创建 iTEST Assistant。";
                        string parent = Path.GetDirectoryName(folder);
                        picker.SelectedPath = parent.Any(c => c > 127) ? AppDomain.CurrentDomain.BaseDirectory : parent;
                        if (picker.ShowDialog() != DialogResult.OK) return 0;
                        folder = Path.Combine(picker.SelectedPath, "iTEST Assistant");
                    }
                    if (folder.Any(c => c > 127))
                        MessageBox.Show("内置运行环境需要英文安装路径。请选择例如 D:\\Apps 这样的目录。", "请选择安装位置");
                    else if (Directory.Exists(folder))
                        MessageBox.Show("此位置已安装。请选择其他父文件夹。", "请选择安装位置");
                    else break;
                }
            }

            if (Directory.Exists(folder)) throw new IOException("安装位置已存在。请选择其他位置以保留原有数据。\n" + folder);
            using (var progress = new Form())
            {
                progress.Text = "安装 iTEST 助手";
                progress.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                progress.ClientSize = new Size(470, 110);
                progress.StartPosition = FormStartPosition.CenterScreen;
                progress.ControlBox = false;
                var label = new Label { Text = "正在安装程序、运行环境和资料库…", Left = 18, Top = 18, AutoSize = true };
                var bar = new ProgressBar { Left = 18, Top = 53, Width = 434, Height = 23 };
                progress.Controls.Add(label);
                progress.Controls.Add(bar);
                if (!test) progress.Show();
                Extract(folder, delegate(int value) { bar.Value = value; Application.DoEvents(); });
            }
            if (!test)
            {
                string exe = Path.Combine(folder, "iTEST 助手.exe");
                TryShortcut(Environment.SpecialFolder.DesktopDirectory, exe);
                TryShortcut(Environment.SpecialFolder.Programs, exe);
                if (MessageBox.Show("安装完成。现在打开 iTEST 助手？", "iTEST 助手",
                    MessageBoxButtons.YesNo, MessageBoxIcon.Information) == DialogResult.Yes)
                    Process.Start(new ProcessStartInfo(exe) { WorkingDirectory = folder });
            }
            return 0;
        }
        catch (Exception ex)
        {
            if (test) File.WriteAllText(folder + ".error.txt", ex.ToString());
            else MessageBox.Show(ex.Message, "iTEST 助手安装失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static void TryShortcut(Environment.SpecialFolder location, string exe)
    {
        try
        {
            string directory = Environment.GetFolderPath(location);
            if (String.IsNullOrEmpty(directory)) return;
            dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
            dynamic link = shell.CreateShortcut(Path.Combine(directory, "iTEST 助手.lnk"));
            link.TargetPath = exe;
            link.WorkingDirectory = Path.GetDirectoryName(exe);
            link.IconLocation = exe + ",0";
            link.Save();
        }
        catch (Exception ex)
        {
            MessageBox.Show("应用已安装。快捷方式创建失败，可直接打开：\n" + exe + "\n" + ex.Message,
                            "iTEST 助手", MessageBoxButtons.OK, MessageBoxIcon.Warning);
        }
    }

    private static void Extract(string folder, Action<int> progress)
    {
        string stage = folder + ".installing-" + Guid.NewGuid().ToString("N");
        Directory.CreateDirectory(stage);
        try
        {
            using (var exe = File.OpenRead(Application.ExecutablePath))
            using (var footer = new BinaryReader(exe))
            {
                exe.Position = exe.Length - 16;
                long length = footer.ReadInt64();
                if (footer.ReadUInt64() != 0x49544553545A4950UL || length <= 0 || length > exe.Length - 16)
                    throw new InvalidDataException("安装包不完整，请重新取得完整文件。");
                long start = exe.Length - 16 - length;
                using (var archive = new ZipArchive(new PayloadStream(exe, start, length), ZipArchiveMode.Read))
                {
                    string prefix = stage + Path.DirectorySeparatorChar;
                    int index = 0;
                    foreach (var entry in archive.Entries)
                    {
                        string target = Path.GetFullPath(Path.Combine(stage, entry.FullName));
                        if (!target.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                            throw new InvalidDataException("安装包内含无效路径。");
                        Directory.CreateDirectory(Path.GetDirectoryName(target));
                        entry.ExtractToFile(target);
                        if (++index % 32 == 0) progress(index * 100 / archive.Entries.Count);
                    }
                }
            }
            Directory.Move(stage, folder);
            progress(100);
        }
        catch
        {
            if (stage.StartsWith(folder + ".installing-", StringComparison.OrdinalIgnoreCase) && Directory.Exists(stage))
                Directory.Delete(stage, true);
            throw;
        }
    }

    private sealed class PayloadStream : Stream
    {
        private readonly Stream source;
        private readonly long start;
        private readonly long length;
        public PayloadStream(Stream source, long start, long length)
        { this.source = source; this.start = start; this.length = length; Position = 0; }
        public override bool CanRead { get { return true; } }
        public override bool CanSeek { get { return true; } }
        public override bool CanWrite { get { return false; } }
        public override long Length { get { return length; } }
        public override long Position
        {
            get { return source.Position - start; }
            set { if (value < 0 || value > length) throw new IOException(); source.Position = start + value; }
        }
        public override long Seek(long offset, SeekOrigin origin)
        { Position = (origin == SeekOrigin.Begin ? 0 : origin == SeekOrigin.Current ? Position : length) + offset; return Position; }
        public override int Read(byte[] buffer, int offset, int count)
        { return source.Read(buffer, offset, (int)Math.Min(count, length - Position)); }
        public override void Flush() { }
        public override void SetLength(long value) { throw new NotSupportedException(); }
        public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
    }
}
