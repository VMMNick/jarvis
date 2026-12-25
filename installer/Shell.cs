using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;

namespace JarvisSetup
{
    public static class Log
    {
        public static string File = Path.Combine(Path.GetTempPath(), "JarvisSetup.log");
        static readonly object Lock = new object();

        public static void Write(string text)
        {
            lock (Lock)
            {
                try { System.IO.File.AppendAllText(File, DateTime.Now.ToString("HH:mm:ss ") + text + Environment.NewLine); }
                catch (IOException) { }
            }
        }
    }

    public static class Shell
    {
        /// <summary>Виконує програму без вікна; кожен рядок виводу віддає в onLine.</summary>
        public static int Run(string file, string arguments, IDictionary<string, string> environment, Action<string> onLine, out string output)
        {
            var info = new ProcessStartInfo(file, arguments)
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8,
            };
            if (environment != null)
                foreach (var pair in environment) info.EnvironmentVariables[pair.Key] = pair.Value;
            var text = new StringBuilder();
            using (var process = new Process { StartInfo = info })
            {
                DataReceivedEventHandler collect = (sender, args) =>
                {
                    if (string.IsNullOrWhiteSpace(args.Data)) return;
                    lock (text) text.AppendLine(args.Data);
                    if (onLine != null) onLine(args.Data);
                };
                process.OutputDataReceived += collect;
                process.ErrorDataReceived += collect;
                process.Start();
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                process.WaitForExit();
                output = text.ToString();
                return process.ExitCode;
            }
        }
    }
}
