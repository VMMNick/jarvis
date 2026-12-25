using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading;
using Microsoft.Win32;

namespace JarvisSetup
{
    /// <summary>Помилка, текст якої можна показати користувачеві.</summary>
    public class SetupException : Exception
    {
        public SetupException(string message) : base(message) { }
    }

    public class Installer
    {
        const string UvUrl = "https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-pc-windows-msvc.zip";
        const string UvSha256 = "4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f";
        // Точна версія, щоб на кожному ПК було те саме, що перевірено.
        const string PythonVersion = "3.14";
        const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis";
        const string SetupName = "JarvisSetup.exe";

        readonly string folder;
        Plan plan;
        readonly bool shortcuts;
        readonly Action<string, double> report;
        string step = "";

        /// <param name="report">Назва кроку й частка від 0 до 1 або -1, якщо вона невідома.</param>
        public Installer(string folder, Plan plan, bool shortcuts, Action<string, double> report)
        {
            this.folder = Path.GetFullPath(folder);
            this.plan = plan;
            this.shortcuts = shortcuts;
            this.report = report;
        }

        public static string DefaultFolder
        {
            get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Jarvis"); }
        }

        string Python { get { return Path.Combine(folder, ".venv", "Scripts", "python.exe"); } }
        string Config { get { return Path.Combine(folder, "config.toml"); } }

        /// <summary>Повторний запуск безпечний: налаштування й розмови лишаються, готове не завантажується вдруге.</summary>
        public string Install()
        {
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            Step("Копіюю Jarvis");
            RequireClosed(folder);
            var firstTime = !File.Exists(Config);
            Unpack();

            Step("Встановлюю Python і бібліотеки");
            InstallPython();
            // Налаштування, які користувач уже змінив, не чіпаємо.
            if (firstTime)
                RunPython("-m jarvis.adapt --config \"" + Config + "\" --model " + plan.Model +
                          " --stt-model " + plan.SpeechModel + " --device " + plan.SpeechDevice +
                          (plan.Level == Level.Slow ? " --light" : ""));

            if (plan.InstallOllama)
            {
                Step("Завантажую Ollama");
                var setup = Path.Combine(Path.GetTempPath(), "OllamaSetup-" + OllamaTool.Tested + ".exe");
                Download(OllamaTool.Url, OllamaTool.Sha256, setup);
                Step("Встановлюю Ollama");
                int code;
                // Без перехоплення виводу: Ollama запускається одразу й успадкувала б його,
                // тож очікування тривало б, доки вона працює.
                using (var process = Process.Start(new ProcessStartInfo(setup, "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART") { UseShellExecute = false }))
                {
                    process.WaitForExit();
                    code = process.ExitCode;
                }
                if (code != 0) throw new SetupException("Інсталятор Ollama завершився з помилкою " + code + ".");
                File.Delete(setup);
            }
            Step("Запускаю Ollama");
            OllamaTool.EnsureRunning();
            Step("Завантажую мовну модель " + plan.Model);
            OllamaTool.Pull(plan.Model, share => report(step, share));

            if (shortcuts)
            {
                Step("Створюю ярлики");
                Register(true);
            }
            Step("Завантажую розпізнавання й голос, перевіряю швидкість");
            return RunPython("-m jarvis.check --voice --config \"" + Config + "\"");
        }

        public static string Version
        {
            get { return Assembly.GetExecutingAssembly().GetName().Version.ToString(3); }
        }

        // Файли попередньої версії, доки нова не перевірена.
        string Previous { get { return Path.Combine(folder, "tools", "previous"); } }

        /// <summary>
        /// Замінює код і бібліотеки. Налаштувань, даних, Ollama й моделей не чіпає.
        /// Якщо нова версія не встановилася або не запускається, повертає попередню.
        /// </summary>
        /// <param name="run">Потім запустити Jarvis, хоч би чим закінчилося оновлення.</param>
        public void Update(bool run)
        {
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            if (!File.Exists(Config) || !File.Exists(Python))
                throw new SetupException("У папці " + folder + " немає встановленого Jarvis.");
            try
            {
                Step("Чекаю, доки Jarvis закриється");
                WaitClosed();
                plan = Plan.For(Device.Read(folder));
                // Минуле оновлення могло обірватися, наприклад разом із живленням.
                if (Directory.Exists(Previous)) Restore();
                Step("Зберігаю попередню версію");
                Save();
                try
                {
                    Step("Копіюю Jarvis " + Version);
                    Unpack();
                    Step("Оновлюю бібліотеки");
                    InstallPython();
                    Step("Перевіряю нову версію");
                    RunPython("-m jarvis.check --quick --config \"" + Config + "\"");
                }
                catch (Exception error)
                {
                    Log.Write(error.ToString());
                    Step("Повертаю попередню версію");
                    Restore();
                    try { InstallPython(); }
                    catch (SetupException problem) { Log.Write(problem.ToString()); } // без інтернету бібліотеки могли й не змінитися
                    throw new SetupException("Повернуто попередню версію, вона працює як раніше. " + error.Message);
                }
                DeleteTree(new DirectoryInfo(Previous));
                if (shortcuts && SamePath(InstalledFolder(), folder)) Register(File.Exists(DesktopShortcut));
            }
            finally
            {
                if (run) Launch(folder);
            }
        }

        static bool SamePath(string one, string two)
        {
            return one != null && string.Equals(Path.GetFullPath(one).TrimEnd('\\'), two.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase);
        }

        void WaitClosed()
        {
            // Вікно налаштувань, з якого почалося оновлення, закривається за мить.
            for (var attempt = 1; ; attempt++)
            {
                try
                {
                    RequireClosed(folder);
                    return;
                }
                catch (SetupException)
                {
                    if (attempt == 20) throw;
                    Thread.Sleep(1000);
                }
            }
        }

        static List<string> PayloadFiles()
        {
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
            using (var archive = new ZipArchive(stream))
                return archive.Entries.Select(entry => entry.FullName.Replace('/', '\\')).Where(name => name != "config.toml").ToList();
        }

        /// <summary>Копія з'являється одразу повною: папку перейменовано, коли в ній уже все є.</summary>
        void Save()
        {
            var draft = Previous + ".tmp";
            if (Directory.Exists(draft)) DeleteTree(new DirectoryInfo(draft));
            Directory.CreateDirectory(draft);
            foreach (var name in PayloadFiles().Where(name => File.Exists(Path.Combine(folder, name))))
            {
                var target = Path.Combine(draft, name);
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                File.Copy(Path.Combine(folder, name), target);
            }
            Directory.Move(draft, Previous);
        }

        void Restore()
        {
            foreach (var name in PayloadFiles())
            {
                var target = Path.Combine(folder, name);
                var saved = Path.Combine(Previous, name);
                if (File.Exists(saved)) File.Copy(saved, target, true);
                else File.Delete(target); // цього файла в попередній версії не було
            }
            DeleteTree(new DirectoryInfo(Previous));
        }

        public static void Launch(string folder)
        {
            var python = Path.Combine(folder, ".venv", "Scripts", "pythonw.exe");
            Process.Start(new ProcessStartInfo(python, "-m jarvis --config \"" + Path.Combine(folder, "config.toml") + "\" --tray")
            {
                WorkingDirectory = folder,
                UseShellExecute = false,
            });
        }

        void Step(string name)
        {
            step = name;
            Log.Write("== " + name);
            report(name, -1);
        }

        void Unpack()
        {
            Directory.CreateDirectory(folder);
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
            using (var archive = new ZipArchive(stream))
                foreach (var entry in archive.Entries)
                {
                    var target = Path.Combine(folder, entry.FullName.Replace('/', '\\'));
                    if (target == Config && File.Exists(target)) continue;
                    Directory.CreateDirectory(Path.GetDirectoryName(target));
                    entry.ExtractToFile(target, true);
                }
        }

        void InstallPython()
        {
            var tools = Path.Combine(folder, "tools");
            var uv = Path.Combine(tools, "uv.exe");
            if (!File.Exists(uv))
            {
                Directory.CreateDirectory(tools);
                var zip = Path.Combine(tools, "uv.zip");
                Download(UvUrl, UvSha256, zip);
                using (var archive = ZipFile.OpenRead(zip)) archive.GetEntry("uv.exe").ExtractToFile(uv, true);
                File.Delete(zip);
            }
            report(step, -1);
            var cache = Path.Combine(folder, "tools", "cache");
            // Python лежить у папці Jarvis і не зачіпає іншого Python на ПК.
            var environment = new Dictionary<string, string>
            {
                { "UV_PYTHON_INSTALL_DIR", Path.Combine(folder, "python") },
                { "UV_PYTHON_INSTALL_BIN", "0" },
                { "UV_PYTHON_INSTALL_REGISTRY", "0" },
                { "UV_CACHE_DIR", cache },
                { "UV_NO_CONFIG", "1" },
                { "UV_NO_PROGRESS", "1" },
            };
            var venv = Path.Combine(folder, ".venv");
            if (!File.Exists(Python))
                Require(uv, "venv --clear --managed-python --python " + PythonVersion + " \"" + venv + "\"", environment);
            Require(uv, "pip install --python \"" + Python + "\" -c \"" + Path.Combine(folder, "installer", "constraints.txt") +
                "\" -e \"" + folder + "[" + (plan.SpeechDevice == "cuda" ? "speech,cuda" : "speech") + "]\"", environment);
            if (Directory.Exists(cache)) DeleteTree(new DirectoryInfo(cache));
        }

        string RunPython(string arguments)
        {
            return Require(Python, arguments, new Dictionary<string, string>
            {
                { "PYTHONUTF8", "1" },
                { "PYTHONWARNINGS", "ignore" },
                { "HF_HUB_DISABLE_PROGRESS_BARS", "1" },
                { "HF_HUB_VERBOSITY", "error" },
            });
        }

        string Require(string file, string arguments, IDictionary<string, string> environment)
        {
            string output;
            Log.Write(file + " " + arguments);
            var code = Shell.Run(file, arguments, environment, Log.Write, out output);
            if (code == 0) return output;
            var last = output.Trim().Split('\n').LastOrDefault() ?? "";
            throw new SetupException("Крок «" + step + "» не вдався: " + last.Trim());
        }

        void Download(string url, string sha256, string target)
        {
            for (var attempt = 1; ; attempt++)
            {
                try
                {
                    Fetch(url, target);
                    break;
                }
                catch (Exception error)
                {
                    if (!(error is WebException || error is IOException)) throw;
                    Log.Write("Спроба " + attempt + ": " + error.Message);
                    if (attempt == 5) throw new SetupException("Не вдалося завантажити " + url + ": " + error.Message);
                    Thread.Sleep(3000);
                }
            }
            using (var hash = SHA256.Create())
            using (var stream = File.OpenRead(target))
                if (BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", "").ToLowerInvariant() == sha256) return;
            File.Delete(target);
            throw new SetupException("Завантажений файл пошкоджено: " + url + ". Запустіть інсталятор ще раз.");
        }

        /// <summary>Продовжує з того місця, де завантаження обірвалося.</summary>
        void Fetch(string url, string target)
        {
            var done = File.Exists(target) ? new FileInfo(target).Length : 0;
            var request = (HttpWebRequest)WebRequest.Create(url);
            request.UserAgent = "JarvisSetup";
            request.ReadWriteTimeout = 60 * 1000;
            if (done > 0) request.AddRange(done);
            HttpWebResponse response;
            try { response = (HttpWebResponse)request.GetResponse(); }
            catch (WebException error)
            {
                // 416: файл уже завантажено повністю.
                var answer = error.Response as HttpWebResponse;
                if (answer != null && answer.StatusCode == HttpStatusCode.RequestedRangeNotSatisfiable) return;
                throw;
            }
            using (response)
            using (var source = response.GetResponseStream())
            {
                if (response.StatusCode != HttpStatusCode.PartialContent) done = 0;
                var total = done + response.ContentLength;
                using (var file = new FileStream(target, done > 0 ? FileMode.Append : FileMode.Create))
                {
                    var buffer = new byte[1 << 20];
                    int read;
                    while ((read = source.Read(buffer, 0, buffer.Length)) > 0)
                    {
                        file.Write(buffer, 0, read);
                        done += read;
                        report(step, (double)done / total);
                    }
                }
                if (done != total) throw new IOException("з'єднання обірвалося");
            }
        }

        void Register(bool desktop)
        {
            var setup = Path.Combine(folder, SetupName);
            var current = Assembly.GetExecutingAssembly().Location;
            if (!string.Equals(current, setup, StringComparison.OrdinalIgnoreCase)) File.Copy(current, setup, true);

            Directory.CreateDirectory(MenuFolder);
            var run = "-m jarvis --config \"" + Config + "\" ";
            var pythonw = Path.Combine(folder, ".venv", "Scripts", "pythonw.exe");
            Shortcut(Path.Combine(MenuFolder, "Jarvis, голос.lnk"), pythonw, run + "--tray");
            Shortcut(Path.Combine(MenuFolder, "Jarvis, текст.lnk"), Python, run + "--pause");
            Shortcut(Path.Combine(MenuFolder, "Налаштування Jarvis.lnk"), pythonw, run + "--settings");
            if (desktop) Shortcut(DesktopShortcut, pythonw, run + "--tray");

            using (var key = Registry.CurrentUser.CreateSubKey(UninstallKey))
            {
                key.SetValue("DisplayName", "Jarvis");
                key.SetValue("DisplayVersion", Version);
                key.SetValue("DisplayIcon", setup);
                key.SetValue("InstallLocation", folder);
                key.SetValue("UninstallString", "\"" + setup + "\" /uninstall");
                key.SetValue("NoModify", 1);
                key.SetValue("NoRepair", 1);
            }
        }

        /// <summary>Автозапуск вмикають у вікні налаштувань. Запис іншої копії Jarvis не чіпаємо.</summary>
        static void RemoveAutostart(string folder)
        {
            using (var key = Registry.CurrentUser.OpenSubKey(RunKey, true))
            {
                var command = key == null ? null : key.GetValue("Jarvis") as string;
                if (command != null && command.IndexOf(folder + "\\", StringComparison.OrdinalIgnoreCase) >= 0)
                    key.DeleteValue("Jarvis", false);
            }
        }

        static string MenuFolder
        {
            get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "Jarvis"); }
        }

        static string DesktopShortcut
        {
            get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "Jarvis.lnk"); }
        }

        void Shortcut(string path, string target, string arguments)
        {
            ShellLink.Save(path, target, arguments, folder, Path.Combine(folder, SetupName));
        }

        /// <summary>Directory.Delete у .NET Framework не вміє видаляти посилання на папки, які створює uv.</summary>
        static void DeleteTree(DirectoryInfo directory)
        {
            // У посилання не заходимо: видаляється воно саме, а не папка, на яку воно вказує.
            if ((directory.Attributes & FileAttributes.ReparsePoint) == 0)
            {
                foreach (var file in directory.GetFiles())
                {
                    file.Attributes = FileAttributes.Normal;
                    file.Delete();
                }
                foreach (var child in directory.GetDirectories()) DeleteTree(child);
            }
            directory.Delete();
        }

        static void RequireClosed(string folder)
        {
            var prefix = Path.GetFullPath(folder).TrimEnd('\\') + "\\";
            foreach (var process in Process.GetProcesses())
                using (process)
                {
                    string file;
                    try { file = process.MainModule.FileName; }
                    catch (Exception) { continue; } // системні процеси
                    if (file.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) && process.Id != Process.GetCurrentProcess().Id)
                        throw new SetupException("Jarvis зараз працює. Закрийте його вікна, у меню іконки біля годинника виберіть «Вийти» і спробуйте ще раз.");
                }
        }

        public static string InstalledFolder()
        {
            using (var key = Registry.CurrentUser.OpenSubKey(UninstallKey))
                return key == null ? null : key.GetValue("InstallLocation") as string;
        }

        /// <summary>Видаляє лише те, що створив інсталятор; чужі файли в папці лишаються.</summary>
        public static void Uninstall(string folder)
        {
            RequireClosed(folder);
            foreach (var name in new[] { ".venv", "python", "tools", "data", "jarvis", "installer", "jarvis.egg-info" })
            {
                var path = Path.Combine(folder, name);
                if (Directory.Exists(path)) DeleteTree(new DirectoryInfo(path));
            }
            foreach (var name in new[] { "config.toml", "pyproject.toml", "README.md", "settings.cmd", SetupName })
                File.Delete(Path.Combine(folder, name));
            if (Directory.Exists(folder) && !Directory.EnumerateFileSystemEntries(folder).Any()) Directory.Delete(folder);
            if (Directory.Exists(MenuFolder)) Directory.Delete(MenuFolder, true);
            File.Delete(DesktopShortcut);
            Registry.CurrentUser.DeleteSubKeyTree(UninstallKey, false);
            RemoveAutostart(folder);
            // Підключені календарі й пошта, назви з jarvis/vault.py. Якщо їх не було, помилка нічого не значить.
            foreach (var name in new[] { "Jarvis/calendars", "Jarvis/mail", "Jarvis/home", "Jarvis/devices" }) CredDelete(name, 1, 0);
        }

        [DllImport("advapi32.dll", EntryPoint = "CredDeleteW", CharSet = CharSet.Unicode)]
        static extern bool CredDelete(string target, int type, int flags);
    }
}
