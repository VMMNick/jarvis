using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32;

namespace JarvisSetup
{
    /// <summary>Встановлення Ollama й завантаження моделей.</summary>
    public static class OllamaTool
    {
        // Версія, з якою Jarvis перевірено. Старішу інсталятор оновлює.
        public static readonly Version Tested = new Version(0, 40, 26);
        public const string Url = "https://github.com/ollama/ollama/releases/download/v0.40.26/OllamaSetup.exe";
        public const string Sha256 = "c9863bd8abebee1edc956b10513ee80e553e8a9e23c23b3b2ba342e9d4ffcd66";
        const string Host = "http://127.0.0.1:11434";

        static string Folder
        {
            get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Ollama"); }
        }

        public static Version InstalledVersion()
        {
            foreach (var root in new[] { Registry.CurrentUser, Registry.LocalMachine })
                using (var list = root.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall"))
                {
                    if (list == null) continue;
                    foreach (var name in list.GetSubKeyNames())
                        using (var key = list.OpenSubKey(name))
                        {
                            var title = key.GetValue("DisplayName") as string;
                            Version version;
                            if (title != null && title.StartsWith("Ollama") &&
                                Version.TryParse(key.GetValue("DisplayVersion") as string, out version))
                                return version;
                        }
                }
            return null;
        }

        public static void EnsureRunning()
        {
            if (Responds()) return;
            var app = Path.Combine(Folder, "ollama app.exe");
            var server = Path.Combine(Folder, "ollama.exe");
            if (File.Exists(app)) Process.Start(new ProcessStartInfo(app, "hidden") { UseShellExecute = false });
            for (var second = 0; second < 60; second++)
            {
                // Якщо програма в треї не підняла сервер, запускаємо його напряму.
                if (second == 30 && File.Exists(server))
                    Process.Start(new ProcessStartInfo(server, "serve") { UseShellExecute = false, CreateNoWindow = true });
                Thread.Sleep(1000);
                if (Responds()) return;
            }
            throw new SetupException("Ollama встановлено, але вона не відповідає. Перезавантажте ПК і запустіть інсталятор ще раз.");
        }

        static bool Responds()
        {
            try
            {
                var request = Request("/api/version");
                request.Timeout = 3000;
                using (request.GetResponse()) return true;
            }
            catch (WebException) { return false; }
        }

        static HttpWebRequest Request(string path)
        {
            var request = (HttpWebRequest)WebRequest.Create(Host + path);
            request.Proxy = null;
            return request;
        }

        public static void Pull(string model, Action<double> progress)
        {
            var json = new JavaScriptSerializer();
            var request = Request("/api/pull");
            request.Method = "POST";
            request.ContentType = "application/json";
            request.Timeout = Timeout.Infinite;
            request.ReadWriteTimeout = 5 * 60 * 1000;
            var body = Encoding.UTF8.GetBytes(json.Serialize(new Dictionary<string, object> { { "model", model } }));
            using (var stream = request.GetRequestStream()) stream.Write(body, 0, body.Length);
            var success = false;
            using (var response = request.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8))
            {
                string line;
                while ((line = reader.ReadLine()) != null)
                {
                    var item = json.Deserialize<Dictionary<string, object>>(line);
                    object value, total, completed;
                    if (item.TryGetValue("error", out value))
                        throw new SetupException("Ollama не змогла завантажити " + model + ": " + value);
                    if (item.TryGetValue("status", out value) && (string)value == "success") success = true;
                    if (item.TryGetValue("total", out total) && item.TryGetValue("completed", out completed) && Convert.ToDouble(total) > 0)
                        progress(Convert.ToDouble(completed) / Convert.ToDouble(total));
                }
            }
            if (!success) throw new SetupException("Завантаження моделі " + model + " обірвалося. Запустіть інсталятор ще раз.");
        }
    }
}
