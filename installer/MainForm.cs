using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace JarvisSetup
{
    /// <summary>Одне вікно: перевірка ПК, встановлення, результат.</summary>
    public class MainForm : Form
    {
        static readonly Color Green = Color.FromArgb(24, 128, 56);
        static readonly Color Amber = Color.FromArgb(176, 96, 0);
        static readonly Color Red = Color.FromArgb(179, 38, 30);
        static readonly Color Muted = Color.FromArgb(95, 99, 104);

        readonly string folder;
        readonly bool shortcuts, update, run;
        readonly Label title = new Label { AutoSize = true, Margin = new Padding(0, 0, 0, 4) };
        readonly Label summary = new Label { AutoSize = true, ForeColor = Muted, Margin = new Padding(0, 0, 0, 12) };
        readonly TableLayoutPanel findings = new TableLayoutPanel { ColumnCount = 3, AutoSize = true, Dock = DockStyle.Top };
        readonly Panel scroll = new Panel { Dock = DockStyle.Fill, AutoScroll = true };
        readonly ProgressBar progress = new ProgressBar { Dock = DockStyle.Top, Height = 10, Visible = false };
        readonly Label status = new Label { AutoSize = true, ForeColor = Muted, Margin = new Padding(0, 8, 0, 8) };
        readonly Button main = new Button { AutoSize = true, Padding = new Padding(12, 4, 12, 4), Enabled = false };
        readonly Button second = new Button { AutoSize = true, Padding = new Padding(12, 4, 12, 4), Enabled = false };
        Action onMain, onSecond;
        Plan plan;
        bool busy;

        /// <param name="update">Одразу оновити встановлену копію, без перевірки ПК.</param>
        /// <param name="run">Після оновлення запустити Jarvis.</param>
        public MainForm(string folder, bool shortcuts, bool update, bool run)
        {
            this.folder = folder;
            this.shortcuts = shortcuts;
            this.update = update;
            this.run = run;
            Text = update ? "Оновлення Jarvis" : "Встановлення Jarvis";
            Font = new Font("Segoe UI", 9.75f);
            AutoScaleMode = AutoScaleMode.Font;
            BackColor = Color.White;
            ClientSize = update ? new Size(560, 240) : new Size(760, 600);
            MinimumSize = update ? new Size(480, 240) : new Size(640, 480);
            StartPosition = FormStartPosition.CenterScreen;
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); }
            catch (Exception) { } // без значка вікно теж працює

            title.Font = new Font("Segoe UI Semibold", 17f);
            findings.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            findings.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            findings.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            scroll.Controls.Add(findings);

            var buttons = new FlowLayoutPanel { AutoSize = true, FlowDirection = FlowDirection.RightToLeft, Dock = DockStyle.Fill };
            buttons.Controls.Add(main);
            buttons.Controls.Add(second);
            main.Click += (sender, args) => onMain();
            second.Click += (sender, args) => onSecond();

            var layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(24, 20, 24, 16), ColumnCount = 1 };
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (Control control in new Control[] { title, summary, scroll, progress, status, buttons })
            {
                layout.RowStyles.Add(control == scroll ? new RowStyle(SizeType.Percent, 100) : new RowStyle(SizeType.AutoSize));
                layout.Controls.Add(control);
            }
            Controls.Add(layout);
            // Довгі рядки переносяться за шириною вікна.
            layout.Layout += (sender, args) =>
            {
                var width = layout.ClientSize.Width - layout.Padding.Horizontal;
                title.MaximumSize = summary.MaximumSize = status.MaximumSize = new Size(width, 0);
            };
            FormClosing += ConfirmClose;
            Shown += (sender, args) =>
            {
                if (update) StartUpdate();
                else Check();
            };
        }

        async void Check()
        {
            Busy("Перевіряю цей ПК…", "Дивлюся на відеокарту, пам'ять, диск і мікрофон. Нічого не встановлюю.");
            findings.Controls.Clear();
            plan = await Task.Run(() => Plan.For(Device.Read(folder)));
            Done();
            Show(plan.Title, plan.Summary, plan.Level == Level.Full ? Green : plan.CanInstall ? Amber : Red);
            foreach (var finding in plan.Findings) AddFinding(finding);
            status.Text = plan.CanInstall
                ? "Буде завантажено близько " + Plan.Size(plan.DownloadGb) + ", права адміністратора не потрібні. Папка: " + folder
                : "";
            Buttons("Встановити", plan.CanInstall ? (Action)Install : null, "Перевірити ще раз", Check);
        }

        async void Install()
        {
            Busy("Встановлюю Jarvis", "Тривалість залежить від швидкості інтернету. Вікно можна згорнути.");
            var installer = new Installer(folder, plan, shortcuts, (step, share) => BeginInvoke((Action)(() => Progress(step, share))));
            try
            {
                var result = await Task.Run(() => installer.Install());
                Log.Write(Environment.NewLine + result);
                Done();
                // Рядки про завантаження вже показано під час встановлення.
                var lines = result.Split('\n').Select(line => line.Trim()).Where(line => line != "" && !line.StartsWith("Завантажую"));
                Show("Jarvis встановлено", string.Join("\n", lines), Green);
                status.Text = "Ярлик «Jarvis» на робочому столі запускає його у фоні, з іконкою біля годинника. Утримуйте Ctrl+Shift+Пробіл і говоріть.";
                Buttons("Запустити Jarvis", Launch, "Закрити", Close);
            }
            catch (Exception error)
            {
                Log.Write(error.ToString());
                Done();
                Show("Не вдалося встановити", error.Message, Red);
                status.Text = "Уже завантажене збережено. Подробиці: " + Log.File;
                Buttons("Спробувати ще раз", Install, "Відкрити журнал", () => Process.Start("notepad.exe", "\"" + Log.File + "\""));
            }
        }

        async void StartUpdate()
        {
            Busy("Оновлюю Jarvis до " + Installer.Version, "Налаштування, розмови й моделі лишаються. Зазвичай це триває кілька хвилин.");
            var installer = new Installer(folder, null, shortcuts, (step, share) => BeginInvoke((Action)(() => Progress(step, share))));
            Action openLog = () => Process.Start("notepad.exe", "\"" + Log.File + "\"");
            try
            {
                await Task.Run(() => installer.Update(run));
                Done();
                Show("Jarvis оновлено до " + Installer.Version, run ? "Він уже запускається, іконка з'явиться біля годинника." : "", Green);
                status.Text = "";
                if (run) Buttons("Закрити", Close, "Відкрити журнал", openLog);
                else Buttons("Запустити Jarvis", Launch, "Закрити", Close);
            }
            catch (Exception error)
            {
                Log.Write(error.ToString());
                Done();
                Show("Оновити не вдалося", error.Message, Red);
                status.Text = "Подробиці: " + Log.File;
                Buttons("Закрити", Close, "Відкрити журнал", openLog);
            }
        }

        void Launch()
        {
            Installer.Launch(folder);
            Close();
        }

        void AddFinding(Finding finding)
        {
            var good = finding.Verdict == Verdict.Good;
            var bad = finding.Verdict == Verdict.Bad;
            var mark = new Label { Text = good ? "✓" : bad ? "✕" : "!", ForeColor = good ? Green : bad ? Red : Amber, AutoSize = true, Font = new Font(Font, FontStyle.Bold), Margin = new Padding(0, 6, 8, 0) };
            var name = new Label { Text = finding.Name, AutoSize = true, Font = new Font(Font, FontStyle.Bold), Margin = new Padding(0, 6, 16, 0) };
            var text = finding.Note == "" ? finding.Value : finding.Value + "\n" + finding.Note;
            var value = new Label { Text = text, AutoSize = true, Dock = DockStyle.Fill, Margin = new Padding(0, 6, 0, 4) };
            findings.Controls.Add(mark);
            findings.Controls.Add(name);
            findings.Controls.Add(value);
        }

        void Busy(string text, string explanation)
        {
            busy = true;
            Show(text, explanation, Color.Black);
            status.Text = "";
            progress.Visible = true;
            progress.Style = ProgressBarStyle.Marquee;
            main.Enabled = second.Enabled = false;
        }

        void Done()
        {
            busy = false;
            progress.Visible = false;
        }

        void Progress(string step, double share)
        {
            if (!busy) return;
            progress.Style = share < 0 ? ProgressBarStyle.Marquee : ProgressBarStyle.Continuous;
            if (share >= 0) progress.Value = Math.Min(100, (int)(share * 100));
            status.Text = share < 0 ? step + "…" : step + ": " + progress.Value + "%";
        }

        void Show(string text, string explanation, Color color)
        {
            title.Text = text;
            title.ForeColor = color;
            summary.Text = explanation;
        }

        void Buttons(string mainText, Action mainAction, string secondText, Action secondAction)
        {
            main.Text = mainText;
            main.Enabled = mainAction != null;
            onMain = mainAction;
            second.Text = secondText;
            second.Enabled = true;
            onSecond = secondAction;
        }

        void ConfirmClose(object sender, FormClosingEventArgs args)
        {
            if (!busy || args.CloseReason != CloseReason.UserClosing) return;
            if (update)
            {
                args.Cancel = true;
                MessageBox.Show("Зачекайте, доки оновлення закінчиться.", Text, MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }
            if (plan == null) return;
            args.Cancel = MessageBox.Show(
                "Перервати встановлення? Його можна буде продовжити, запустивши інсталятор ще раз.",
                Text, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes;
        }
    }
}
