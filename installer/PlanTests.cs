using System;
using System.Linq;

namespace JarvisSetup
{
    /// <summary>Перевірка висновків на вигаданих ПК: python installer/build.py --test</summary>
    static class PlanTests
    {
        static int failures;

        static Device Pc(double ram = 15.8, double free = 150, params Gpu[] gpus)
        {
            var device = new Device { Build = 26100, Cores = 6, RamGb = ram, FreeGb = free, Microphones = 1 };
            device.Gpus.AddRange(gpus);
            return device;
        }

        static Gpu Nvidia(double memory, string driver = "582.78", double compute = 6.1)
        {
            return new Gpu { Name = "NVIDIA", Nvidia = true, MemoryGb = memory, Driver = driver == null ? null : new Version(driver), Compute = compute };
        }

        static Gpu Other(double memory) { return new Gpu { Name = "AMD", MemoryGb = memory }; }

        static Plan Expect(string name, Device device, Level level, string model, string speech, string where)
        {
            var plan = Plan.For(device);
            Check(name, plan.Level == level && plan.Model == model && plan.SpeechModel == speech && plan.SpeechDevice == where, plan);
            return plan;
        }

        static void Check(string name, bool passed, Plan plan)
        {
            Console.WriteLine((passed ? "ok   " : "FAIL ") + name);
            if (passed) return;
            failures++;
            Console.WriteLine(plan);
        }

        static int Main()
        {
            Console.OutputEncoding = System.Text.Encoding.UTF8;
            const string large = "qwen3.5:4b", small = "qwen3.5:2b";
            Expect("NVIDIA 8 ГБ", Pc(gpus: Nvidia(8)), Level.Full, large, "parakeet-uk", "cuda");
            Expect("NVIDIA 6 ГБ", Pc(gpus: Nvidia(6)), Level.Full, large, "parakeet-uk", "cuda");
            Expect("NVIDIA 4 ГБ", Pc(gpus: Nvidia(4)), Level.Limited, small, "parakeet-uk", "cpu");
            Expect("NVIDIA 2 ГБ", Pc(gpus: Nvidia(2)), Level.Slow, large, "parakeet-uk", "cpu");
            Expect("старий драйвер для GTX 10xx", Pc(gpus: Nvidia(8, "560.94")), Level.Slow, large, "parakeet-uk", "cpu");
            Expect("той самий драйвер для RTX", Pc(gpus: Nvidia(8, "560.94", 8.6)), Level.Full, large, "parakeet-uk", "cuda");
            Expect("NVIDIA без драйвера", Pc(gpus: Nvidia(8, null)), Level.Slow, large, "parakeet-uk", "cpu");
            Expect("дуже стара NVIDIA", Pc(gpus: Nvidia(6, "582.78", 3.5)), Level.Slow, large, "parakeet-uk", "cpu");
            Expect("вбудована і NVIDIA", Pc(15.8, 150, Other(0.5), Nvidia(8)), Level.Full, large, "parakeet-uk", "cuda");
            Expect("AMD 8 ГБ", Pc(gpus: Other(8)), Level.Limited, large, "parakeet-uk", "cpu");
            Expect("вбудована відеокарта", Pc(gpus: Other(0.5)), Level.Slow, large, "parakeet-uk", "cpu");
            Expect("без відеокарти", Pc(), Level.Slow, large, "parakeet-uk", "cpu");
            Expect("без відеокарти, 8 ГБ RAM", Pc(ram: 7.8), Level.Slow, small, "parakeet-uk", "cpu");

            Check("4 ГБ RAM", !Plan.For(Pc(ram: 3.9)).CanInstall, Plan.For(Pc(ram: 3.9)));
            Check("8 ГБ RAM", Plan.For(Pc(ram: 7.8)).CanInstall, Plan.For(Pc(ram: 7.8)));
            Check("мало місця", !Plan.For(Pc(free: 8)).CanInstall, Plan.For(Pc(free: 8)));

            var old = Pc(gpus: Nvidia(8));
            old.Build = 19044;
            Check("Windows 10 21H2", !Plan.For(old).CanInstall, Plan.For(old));
            var arm = Pc(gpus: Nvidia(8));
            arm.X64 = false;
            Check("ARM", !Plan.For(arm).CanInstall, Plan.For(arm));
            var silent = Pc(gpus: Nvidia(8));
            silent.Microphones = 0;
            Check("без мікрофона встановити можна", Plan.For(silent).Level == Level.Full, Plan.For(silent));

            var ready = Pc(gpus: Nvidia(8));
            ready.Ollama = OllamaTool.Tested;
            ready.Models.Add(large);
            ready.SpeechModels.Add("parakeet-uk");
            var fresh = Plan.For(Pc(gpus: Nvidia(8)));
            var again = Plan.For(ready);
            Check("готове не завантажується", !again.InstallOllama && again.DownloadGb < 1.5 && fresh.DownloadGb > 6, again);
            ready.Ollama = new Version(0, 17, 0);
            Check("стара Ollama оновлюється", Plan.For(ready).InstallOllama, Plan.For(ready));

            Console.WriteLine(failures == 0 ? "Усе гаразд" : "Помилок: " + failures);
            return failures;
        }
    }
}
