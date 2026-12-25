using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Management;
using System.Runtime.InteropServices;
using Microsoft.Win32;

namespace JarvisSetup
{
    public class Gpu
    {
        public string Name;
        public double MemoryGb;
        public bool Nvidia;
        // Порожньо, якщо драйвер NVIDIA не відповідає.
        public Version Driver;
        public double Compute;
    }

    /// <summary>Що є на цьому ПК. Лише факти, висновки робить Plan.</summary>
    public class Device
    {
        public string Windows = "Windows";
        public int Build;
        public bool X64 = true;
        public string Cpu = "невідомий";
        public int Cores;
        public double RamGb;
        public double FreeGb;
        public string Drive = "C:";
        public List<Gpu> Gpus = new List<Gpu>();
        public int Microphones;
        public bool MicrophoneAllowed = true;
        public Version Ollama;
        // Що вже завантажено раніше і вдруге не потрібне.
        public HashSet<string> Models = new HashSet<string>();
        public HashSet<string> SpeechModels = new HashSet<string>();

        public static Device Read(string folder)
        {
            var device = new Device();
            // Збій однієї перевірки не має приховати решту.
            Try(() => device.ReadWindows());
            Try(() => device.ReadProcessor());
            Try(() => device.ReadMemory());
            Try(() => device.ReadDisk(folder));
            Try(() => device.ReadGpus());
            Try(() => device.ReadMicrophone());
            Try(() => device.ReadInstalled());
            return device;
        }

        static void Try(Action read)
        {
            try { read(); }
            catch (Exception error) { Log.Write("Перевірка пристрою: " + error); }
        }

        void ReadWindows()
        {
            using (var key = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion"))
            {
                Build = int.Parse((string)key.GetValue("CurrentBuildNumber"));
                // У реєстрі Windows 11 досі записана як Windows 10.
                Windows = ((string)key.GetValue("ProductName")).Replace("Windows 10", Build >= 22000 ? "Windows 11" : "Windows 10");
                Windows += " " + key.GetValue("DisplayVersion");
            }
            using (var key = Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"))
                X64 = (string)key.GetValue("PROCESSOR_ARCHITECTURE") == "AMD64";
        }

        void ReadProcessor()
        {
            foreach (var item in Query("SELECT Name, NumberOfCores FROM Win32_Processor"))
            {
                Cpu = ((string)item["Name"]).Trim();
                Cores += Convert.ToInt32(item["NumberOfCores"]);
            }
        }

        void ReadMemory()
        {
            foreach (var item in Query("SELECT TotalPhysicalMemory FROM Win32_ComputerSystem"))
                RamGb = Convert.ToDouble(item["TotalPhysicalMemory"]) / Plan.Gb;
        }

        void ReadDisk(string folder)
        {
            var drive = new DriveInfo(Path.GetPathRoot(Path.GetFullPath(folder)));
            Drive = drive.Name.TrimEnd('\\');
            FreeGb = drive.AvailableFreeSpace / Plan.Gb;
        }

        void ReadGpus()
        {
            var nvidia = ReadNvidia();
            Gpus.AddRange(nvidia);
            var memory = RegistryGpuMemory();
            foreach (var item in Query("SELECT Name FROM Win32_VideoController"))
            {
                var name = (string)item["Name"];
                var isNvidia = name.IndexOf("NVIDIA", StringComparison.OrdinalIgnoreCase) >= 0;
                if (isNvidia && nvidia.Count > 0) continue;
                double size;
                memory.TryGetValue(name, out size);
                Gpus.Add(new Gpu { Name = name, MemoryGb = size, Nvidia = isNvidia });
            }
        }

        static List<Gpu> ReadNvidia()
        {
            var result = new List<Gpu>();
            var tool = Path.Combine(Environment.SystemDirectory, "nvidia-smi.exe");
            if (!File.Exists(tool)) return result;
            string output;
            if (Shell.Run(tool, "--query-gpu=name,memory.total,driver_version,compute_cap --format=csv,noheader,nounits", null, null, out output) != 0)
                return result;
            foreach (var line in output.Split('\n'))
            {
                var parts = line.Split(',').Select(part => part.Trim()).ToArray();
                if (parts.Length != 4) continue;
                var gpu = new Gpu { Name = parts[0], Nvidia = true };
                double.TryParse(parts[1], NumberStyles.Float, CultureInfo.InvariantCulture, out gpu.MemoryGb);
                gpu.MemoryGb /= 1024;
                Version.TryParse(parts[2], out gpu.Driver);
                double.TryParse(parts[3], NumberStyles.Float, CultureInfo.InvariantCulture, out gpu.Compute);
                result.Add(gpu);
            }
            return result;
        }

        /// <summary>WMI показує щонайбільше 4 ГБ, тому обсяг беремо з реєстру.</summary>
        static Dictionary<string, double> RegistryGpuMemory()
        {
            var result = new Dictionary<string, double>();
            using (var root = Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"))
            {
                foreach (var number in root.GetSubKeyNames().Where(name => name.StartsWith("0")))
                    using (var key = root.OpenSubKey(number))
                    {
                        var name = key.GetValue("DriverDesc") as string;
                        var size = key.GetValue("HardwareInformation.qwMemorySize");
                        if (name != null && size is long) result[name] = (long)size / Plan.Gb;
                    }
            }
            return result;
        }

        void ReadMicrophone()
        {
            Microphones = waveInGetNumDevs();
            const string consent = @"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone";
            foreach (var path in new[] { consent, consent + @"\NonPackaged" })
                using (var key = Registry.CurrentUser.OpenSubKey(path))
                    if (key != null && (string)key.GetValue("Value") == "Deny") MicrophoneAllowed = false;
        }

        void ReadInstalled()
        {
            Ollama = OllamaTool.InstalledVersion();
            var home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            var models = Environment.GetEnvironmentVariable("OLLAMA_MODELS") ?? Path.Combine(home, ".ollama", "models");
            var family = Path.Combine(models, "manifests", "registry.ollama.ai", "library", "qwen3.5");
            if (Directory.Exists(family))
                foreach (var file in Directory.GetFiles(family)) Models.Add("qwen3.5:" + Path.GetFileName(file));
            var hub = Path.Combine(home, ".cache", "huggingface", "hub");
            foreach (var model in Plan.SpeechFolders)
                if (Directory.Exists(Path.Combine(hub, model.Value, "snapshots"))) SpeechModels.Add(model.Key);
        }

        static IEnumerable<ManagementBaseObject> Query(string text)
        {
            using (var searcher = new ManagementObjectSearcher(text))
                return searcher.Get().Cast<ManagementBaseObject>().ToList();
        }

        [DllImport("winmm.dll")]
        static extern int waveInGetNumDevs();
    }
}
