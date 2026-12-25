using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace JarvisSetup
{
    public enum Verdict { Good, Warning, Bad }

    /// <summary>Наскільки повно Jarvis працюватиме на цьому ПК.</summary>
    public enum Level { Full, Limited, Slow, Impossible }

    public class Finding
    {
        public Verdict Verdict;
        public string Name;
        public string Value;
        public string Note = "";
    }

    /// <summary>Висновки з перевірки пристрою: що працюватиме і з якими налаштуваннями встановлювати.</summary>
    public class Plan
    {
        public const double Gb = 1024.0 * 1024 * 1024;
        const int Windows10Version22H2 = 19045;

        // Модель розпізнавання і її папка в кеші Hugging Face.
        public static readonly Dictionary<string, string> SpeechFolders = new Dictionary<string, string>
        {
            { "turbo", "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo" },
            { "small", "models--Systran--faster-whisper-small" },
        };

        public Level Level;
        public string Title;
        public string Summary;
        public List<Finding> Findings = new List<Finding>();
        public string Model;
        public string SpeechModel;
        public string SpeechDevice;
        public bool InstallOllama;
        public double DownloadGb;
        public double DiskGb;

        public bool CanInstall { get { return Level != Level.Impossible; } }

        public static Plan For(Device device)
        {
            var plan = new Plan();
            plan.CheckWindows(device);
            plan.CheckGpu(device);
            plan.CheckProcessor(device);
            plan.CheckMemory(device);
            plan.CheckOllama(device);
            plan.CheckDisk(device);
            plan.CheckMicrophone(device);
            if (plan.Findings.Any(finding => finding.Verdict == Verdict.Bad)) plan.Level = Level.Impossible;
            plan.Describe();
            return plan;
        }

        void CheckWindows(Device device)
        {
            if (!device.X64)
                Add(Verdict.Bad, "Система", device.Windows, "Jarvis працює лише на процесорах Intel та AMD, а тут ARM.");
            else if (device.Build < Windows10Version22H2)
                Add(Verdict.Bad, "Система", device.Windows, "Потрібна Windows 10 22H2 або новіша. Оновіть Windows.");
            else
                Add(Verdict.Good, "Система", device.Windows);
        }

        /// <summary>Вибирає моделі: насамперед від відеопам'яті залежить, що поміститься й наскільки швидко.</summary>
        void CheckGpu(Device device)
        {
            // На процесорі більша модель лише на третину повільніша (25 с проти 18 с), але значно точніша.
            Use(Level.Slow, device.RamGb >= 15 ? "qwen3.5:4b" : "qwen3.5:2b", "small", "cpu");
            var gpu = device.Gpus.OrderByDescending(item => item.Nvidia).ThenByDescending(item => item.MemoryGb).FirstOrDefault();
            if (gpu == null)
            {
                Add(Verdict.Warning, "Відеокарта", "не знайдено", "Усе працюватиме на процесорі, тому повільно.");
                return;
            }
            var value = gpu.MemoryGb >= 1 ? gpu.Name + ", " + Size(gpu.MemoryGb) : gpu.Name;
            if (gpu.Nvidia)
            {
                var problem = NvidiaProblem(gpu);
                if (problem != null)
                {
                    Add(Verdict.Warning, "Відеокарта", value, problem);
                    return;
                }
                // Виміряно: qwen3.5:4b разом із turbo займають до 6 ГБ, включно з робочим столом.
                if (gpu.MemoryGb >= 7.5)
                {
                    Use(Level.Full, "qwen3.5:4b", "turbo", "cuda");
                    Add(Verdict.Good, "Відеокарта", value, "Поміщаються мовна модель і точне розпізнавання.");
                }
                else if (gpu.MemoryGb >= 5.5)
                {
                    Use(Level.Full, "qwen3.5:4b", "turbo", "cuda");
                    Add(Verdict.Warning, "Відеокарта", value, "Відеопам'яті впритул: ігри та важкі програми краще закривати.");
                }
                else if (gpu.MemoryGb >= 3.5)
                {
                    Use(Level.Limited, "qwen3.5:2b", "small", "cpu");
                    Add(Verdict.Warning, "Відеокарта", value, "Поміститься лише менша мовна модель, розпізнавання буде на процесорі.");
                }
                else
                    Add(Verdict.Warning, "Відеокарта", value, "Замало відеопам'яті, усе працюватиме на процесорі.");
                return;
            }
            // Вбудовані відеокарти теж мають трохи власної пам'яті, тому межа така сама, як для NVIDIA.
            if (gpu.MemoryGb >= 3.5)
            {
                Use(Level.Limited, gpu.MemoryGb >= 5.5 ? "qwen3.5:4b" : "qwen3.5:2b", "small", "cpu");
                Add(Verdict.Warning, "Відеокарта", value,
                    "Не NVIDIA: мовна модель має працювати на ній, але це ще не перевірено. Розпізнавання буде на процесорі.");
            }
            else
                Add(Verdict.Warning, "Відеокарта", value, "Для моделей не підходить, усе працюватиме на процесорі.");
        }

        /// <summary>Вимоги Ollama: docs.ollama.com/gpu</summary>
        static string NvidiaProblem(Gpu gpu)
        {
            if (gpu.Driver == null)
                return "Драйвер NVIDIA не відповідає. Оновіть його й перевірте ПК ще раз, інакше все працюватиме на процесорі.";
            if (gpu.Compute > 0 && gpu.Compute < 5.0)
                return "Карта застара для моделей, усе працюватиме на процесорі.";
            var needed = gpu.Compute > 0 && gpu.Compute < 7.0 ? 570 : 552;
            if (gpu.Driver.Major < needed)
                return "Драйвер " + gpu.Driver + " застарий, потрібен " + needed + " або новіший. Оновіть його й перевірте ПК ще раз.";
            return null;
        }

        void Use(Level level, string model, string speechModel, string speechDevice)
        {
            Level = level;
            Model = model;
            SpeechModel = speechModel;
            SpeechDevice = speechDevice;
        }

        void CheckProcessor(Device device)
        {
            var value = device.Cores > 0 ? device.Cpu + ", ядер: " + device.Cores : device.Cpu;
            if (device.Cores < 4 && SpeechDevice == "cpu")
                Add(Verdict.Warning, "Процесор", value, "Мало ядер, відповіді будуть ще повільнішими.");
            else
                Add(Verdict.Good, "Процесор", value);
        }

        void CheckMemory(Device device)
        {
            // Windows показує трохи менше, ніж встановлено.
            if (device.RamGb < 7)
                Add(Verdict.Bad, "Оперативна пам'ять", Size(device.RamGb), "Потрібно щонайменше 8 ГБ.");
            else if (device.RamGb < 15)
                Add(Verdict.Warning, "Оперативна пам'ять", Size(device.RamGb), "Вистачить, якщо закрити важкі програми.");
            else
                Add(Verdict.Good, "Оперативна пам'ять", Size(device.RamGb));
        }

        void CheckOllama(Device device)
        {
            InstallOllama = device.Ollama == null || device.Ollama < OllamaTool.Tested;
            if (device.Ollama == null) return;
            Add(Verdict.Good, "Ollama", device.Ollama.ToString(),
                InstallOllama ? "Буде оновлено до " + OllamaTool.Tested + "." : "Уже встановлено, вдруге не завантажуватиметься.");
        }

        void CheckDisk(Device device)
        {
            // Розміри в ГБ: завантаження і місце після встановлення.
            Count(0.3, 1.0);  // Python, бібліотеки, голос
            if (SpeechDevice == "cuda") Count(0.5, 0.6);  // cuBLAS
            if (InstallOllama) Count(2.0, 5.7);  // разом з інсталятором Ollama, який потім видаляється
            if (!device.Models.Contains(Model)) Count(Model == "qwen3.5:4b" ? 3.1 : 2.5);
            if (!device.SpeechModels.Contains(SpeechModel)) Count(SpeechModel == "turbo" ? 1.5 : 0.5);

            var value = "вільно " + Size(device.FreeGb) + " на " + device.Drive;
            // Запас, щоб Windows не лишилася без місця.
            var needed = DiskGb + 3;
            if (device.FreeGb < needed)
                Add(Verdict.Bad, "Диск", value, "Потрібно " + Size(needed) + ". Звільніть місце й перевірте ПК ще раз.");
            else
                Add(Verdict.Good, "Диск", value, "Jarvis займе близько " + Size(DiskGb) + ".");
        }

        void Count(double download, double disk = 0)
        {
            DownloadGb += download;
            DiskGb += disk > 0 ? disk : download;
        }

        void CheckMicrophone(Device device)
        {
            if (device.Microphones == 0)
                Add(Verdict.Warning, "Мікрофон", "не знайдено", "Текстовий режим працюватиме. Для голосу підключіть мікрофон.");
            else if (!device.MicrophoneAllowed)
                Add(Verdict.Warning, "Мікрофон", "заборонено у Windows", "Дозвольте його: Параметри > Конфіденційність > Мікрофон.");
            else
                Add(Verdict.Good, "Мікрофон", "є");
        }

        void Describe()
        {
            switch (Level)
            {
                case Level.Full:
                    Title = "Jarvis працюватиме повністю";
                    Summary = "Голос, текст і всі команди. Орієнтир: на GTX 1070 відповідь на голосову команду починається приблизно за 4 с.";
                    break;
                case Level.Limited:
                    Title = "Jarvis працюватиме з обмеженнями";
                    Summary = "Голос і текст є, але моделі менші, тому помилок буде більше, а голосові команди триватимуть довше.";
                    break;
                case Level.Slow:
                    Title = "Jarvis працюватиме повільно";
                    Summary = "Без потужної відеокарти команда виконується довго: виміряно від 12 с на сучасному процесорі до 30 с на Core i7 2018 року.";
                    break;
                default:
                    Title = "На цьому ПК Jarvis поки не запрацює";
                    Summary = "Виправте позначене червоним і натисніть «Перевірити ще раз».";
                    break;
            }
            if (!CanInstall) return;
            Summary += " Точний час інсталятор виміряє наприкінці.";
        }

        void Add(Verdict verdict, string name, string value, string note = "")
        {
            Findings.Add(new Finding { Verdict = verdict, Name = name, Value = value, Note = note });
        }

        public static string Size(double gb)
        {
            return gb.ToString(gb < 9.95 ? "0.#" : "0", CultureInfo.GetCultureInfo("uk-UA")) + " ГБ";
        }

        public override string ToString()
        {
            var marks = new Dictionary<Verdict, string> { { Verdict.Good, "+" }, { Verdict.Warning, "!" }, { Verdict.Bad, "-" } };
            var lines = new List<string> { Title, Summary, "" };
            lines.AddRange(Findings.Select(item => (marks[item.Verdict] + " " + item.Name + ": " + item.Value + ". " + item.Note).TrimEnd()));
            if (CanInstall)
            {
                lines.Add("");
                lines.Add("Мовна модель: " + Model + ". Розпізнавання: " + SpeechModel + ", " + (SpeechDevice == "cuda" ? "на відеокарті" : "на процесорі") + ".");
                lines.Add("Завантажити: близько " + Size(DownloadGb) + ".");
            }
            return string.Join(Environment.NewLine, lines);
        }
    }
}
