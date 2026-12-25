using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("Інсталятор Jarvis")]
[assembly: AssemblyProduct("Jarvis")]
// Без цього .NET вмикає застарілу поведінку, зокрема старі версії TLS.
[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]

namespace JarvisSetup
{
    /// <summary>
    /// JarvisSetup.exe                      вікно
    /// JarvisSetup.exe /check               лише перевірка ПК, результат у /log
    /// JarvisSetup.exe /quiet               встановлення без вікна
    /// JarvisSetup.exe /update              оновлення встановленої копії (з /run потім запускає Jarvis)
    /// JarvisSetup.exe /uninstall           видалення (з /quiet без запитань)
    /// Додатково: /dir=ПАПКА /log=ФАЙЛ /noshortcuts
    /// </summary>
    static class Program
    {
        [STAThread]
        static int Main(string[] args)
        {
            var folder = Value(args, "/dir=") ?? Installer.InstalledFolder() ?? Installer.DefaultFolder;
            Log.File = Value(args, "/log=") ?? Log.File;
            var quiet = args.Contains("/quiet");
            var shortcuts = !args.Contains("/noshortcuts");
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            try
            {
                if (args.Contains("/uninstall")) return Uninstall(folder, quiet);
                if (args.Contains("/update"))
                {
                    var run = args.Contains("/run");
                    if (quiet) new Installer(folder, null, shortcuts, (step, share) => { }).Update(run);
                    else Application.Run(new MainForm(folder, shortcuts, true, run));
                    return 0;
                }
                if (args.Contains("/check") || quiet)
                {
                    var plan = Plan.For(Device.Read(folder));
                    Log.Write(Environment.NewLine + plan);
                    if (!quiet) return plan.CanInstall ? 0 : 2;
                    if (!plan.CanInstall) return 2;
                    Log.Write(Environment.NewLine + new Installer(folder, plan, shortcuts, (step, share) => { }).Install());
                    return 0;
                }
                Application.Run(new MainForm(folder, shortcuts, false, false));
                return 0;
            }
            catch (Exception error)
            {
                Log.Write(error.ToString());
                if (!quiet && !args.Contains("/check"))
                    MessageBox.Show(error.Message, "Jarvis", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }

        static string Value(string[] args, string name)
        {
            var found = args.FirstOrDefault(arg => arg.StartsWith(name));
            return found == null ? null : found.Substring(name.Length);
        }

        static int Uninstall(string folder, bool quiet)
        {
            var current = Assembly.GetExecutingAssembly().Location;
            if (!quiet && MessageBox.Show(
                    "Видалити Jarvis разом із налаштуваннями й історією розмов?\n\n" +
                    "Ollama та завантажені моделі залишаться: їх можуть використовувати інші програми. " +
                    "Ollama можна видалити окремо в параметрах Windows.",
                    "Jarvis", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
                return 0;
            // Запущений .exe не може видалити сам себе, тому працює його копія.
            if (current.StartsWith(Path.GetFullPath(folder), StringComparison.OrdinalIgnoreCase))
            {
                var copy = Path.Combine(Path.GetTempPath(), "JarvisUninstall.exe");
                File.Copy(current, copy, true);
                Process.Start(copy, "/uninstall /quiet /dir=\"" + folder + "\" /log=\"" + Log.File + "\"");
                return 0;
            }
            System.Threading.Thread.Sleep(1500);
            Installer.Uninstall(folder);
            return 0;
        }
    }
}
